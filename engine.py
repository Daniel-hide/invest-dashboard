from datetime import datetime, timezone
from app.database import get_conn
from app.market_calendar import is_quote_stale
from app.providers import QuoteResult


def compute_target_price(base_price: float, mode: str, value: float) -> float:
    if mode == "PERCENT":
        return round(base_price * (1.0 + value / 100.0), 4)
    return round(value, 4)


def detect_split_warning(quote: QuoteResult) -> bool:
    if quote.split_factor != 1.0:
        return True
    if quote.price and quote.prev_close and quote.prev_close > 0:
        ratio = abs(quote.price - quote.prev_close) / quote.prev_close
        if ratio > 0.45:
            return True
    return False


def evaluate_item_steps(item_id: int, market: str, base_price: float, quote: QuoteResult) -> list[dict]:
    split_warn = detect_split_warning(quote)
    status = quote.status
    if status == "OK" and quote.trade_date and is_quote_stale(market, quote.trade_date):
        status = "STALE"

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO quote_snapshots
            (item_id, price, prev_close, trade_date, fetched_at, source, is_unofficial,
             is_delayed, is_eod_final, split_factor, split_warning, status, error_message)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item_id, quote.price, quote.prev_close, quote.trade_date, quote.fetched_at,
                quote.source, int(quote.is_unofficial), int(quote.is_delayed),
                int(quote.is_eod_final), quote.split_factor, int(split_warn),
                status, quote.error_message,
            ),
        )

        if status != "OK" or quote.price is None or not quote.is_eod_final or split_warn:
            return []

        steps = conn.execute(
            "SELECT * FROM price_steps WHERE item_id = ? AND is_active = 1",
            (item_id,),
        ).fetchall()

        created_alerts: list[dict] = []
        now_iso = datetime.now(timezone.utc).isoformat()

        for step in steps:
            target = compute_target_price(base_price, step["mode"], step["value"])
            matched = (
                (step["side"] == "BUY" and quote.price <= target)
                or (step["side"] == "SELL" and quote.price >= target)
            )
            if matched:
                side_kr = "분할매수" if step["side"] == "BUY" else "분할매도"
                msg = (
                    f"[{side_kr} 조건 충족] 확인 종가 {quote.price:,.2f} "
                    f"(목표가 {target:,.2f}, 기준일 {quote.trade_date}) — {step['memo'] or '메모 없음'}"
                )
                conn.execute(
                    """
                    INSERT INTO alert_logs
                    (step_id, item_id, triggered_price, target_price, trade_date, message, channel, delivery_status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'IN_APP', 'RECORDED_ONLY', ?)
                    """,
                    (step["id"], item_id, quote.price, target, quote.trade_date, msg, now_iso),
                )
                conn.execute(
                    "UPDATE price_steps SET is_active = 0, last_triggered_at = ? WHERE id = ?",
                    (now_iso, step["id"]),
                )
                created_alerts.append({"step_id": step["id"], "target_price": target, "message": msg})

        return created_alerts


def build_item_summary(item: dict, steps: list[dict], latest_quote: dict | None) -> dict:
    base = item["base_price"]
    cur_price = latest_quote["price"] if (latest_quote and latest_quote["status"] == "OK") else None
    change_pct = round(((cur_price - base) / base) * 100, 2) if cur_price is not None else None

    enriched_steps = []
    reached_steps = []
    next_buy = None
    next_sell = None

    for s in steps:
        target = compute_target_price(base, s["mode"], s["value"])
        diff_pct = round(((target - cur_price) / cur_price) * 100, 2) if cur_price else None
        is_reached = False
        if cur_price is not None:
            is_reached = (s["side"] == "BUY" and cur_price <= target) or (s["side"] == "SELL" and cur_price >= target)

        step_info = {**s, "target_price": target, "diff_pct_from_current": diff_pct, "is_reached": is_reached}
        enriched_steps.append(step_info)

        if is_reached:
            reached_steps.append(step_info)
        elif cur_price is not None:
            if s["side"] == "BUY":
                if next_buy is None or target > next_buy["target_price"]:
                    next_buy = step_info
            else:
                if next_sell is None or target < next_sell["target_price"]:
                    next_sell = step_info

    return {
        **item,
        "latest_quote": latest_quote,
        "change_pct_from_base": change_pct,
        "steps": enriched_steps,
        "reached_steps": reached_steps,
        "next_buy_step": next_buy,
        "next_sell_step": next_sell,
    }
