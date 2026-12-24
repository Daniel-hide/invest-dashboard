import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
import httpx
from app.market_calendar import is_market_closed_for_date


@dataclass
class QuoteResult:
    price: float | None
    prev_close: float | None
    trade_date: str | None
    fetched_at: str
    source: str
    is_unofficial: bool
    is_delayed: bool
    is_eod_final: bool
    split_factor: float = 1.0
    status: str = "OK"
    error_message: str = ""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def fetch_quote(market: str, symbol: str) -> QuoteResult:
    errors: list[str] = []

    if market == "KR" and os.getenv("DATA_GO_KR_API_KEY"):
        res = await _fetch_kr_fsc(symbol, os.getenv("DATA_GO_KR_API_KEY", ""))
        if res.status == "OK":
            return res
        errors.append(f"금융위API: {res.error_message}")

    if market == "US" and os.getenv("TWELVE_DATA_API_KEY"):
        res = await _fetch_us_twelvedata(symbol, os.getenv("TWELVE_DATA_API_KEY", ""))
        if res.status == "OK":
            return res
        errors.append(f"TwelveData: {res.error_message}")

    if os.getenv("ALLOW_UNOFFICIAL_YAHOO", "true").lower() == "true":
        res = await _fetch_yahoo_unofficial(market, symbol)
        if res.status == "OK":
            return res
        errors.append(f"Yahoo(비공식): {res.error_message}")

    return QuoteResult(
        price=None,
        prev_close=None,
        trade_date=None,
        fetched_at=_now_iso(),
        source="조회 실패",
        is_unofficial=False,
        is_delayed=True,
        is_eod_final=False,
        status="FAILED",
        error_message=" / ".join(errors) or "설정된 시세 공급원이 없습니다.",
    )


async def _fetch_kr_fsc(symbol: str, api_key: str) -> QuoteResult:
    url = "https://apis.data.go.kr/1160100/service/GetStockSecuritiesInfoService/getStockPriceInfo"
    params = {"serviceKey": api_key, "numOfRows": 2, "pageNo": 1, "resultType": "json", "likeSrtnCd": symbol}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(url, params=params)
            r.raise_for_status()
            items = r.json()["response"]["body"]["items"]["item"]
            exact = [i for i in items if i.get("srtnCd", "").endswith(symbol)]
            if not exact:
                raise ValueError("종목코드를 찾을 수 없습니다.")
            latest = exact[0]
            prev = exact[1] if len(exact) > 1 else None
            bas_dt = latest["basDt"]
            td = f"{bas_dt[:4]}-{bas_dt[4:6]}-{bas_dt[6:8]}"
            return QuoteResult(
                price=float(latest["clpr"]),
                prev_close=float(prev["clpr"]) if prev else None,
                trade_date=td,
                fetched_at=_now_iso(),
                source="금융위원회_주식시세정보(공식)",
                is_unofficial=False,
                is_delayed=True,
                is_eod_final=True,
            )
    except Exception as exc:
        return QuoteResult(None, None, None, _now_iso(), "금융위원회_주식시세정보(공식)", False, True, False, status="FAILED", error_message=str(exc))


async def _fetch_us_twelvedata(symbol: str, api_key: str) -> QuoteResult:
    url = "https://api.twelvedata.com/time_series"
    params = {"symbol": symbol, "interval": "1day", "outputsize": 2, "apikey": api_key}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(url, params=params)
            r.raise_for_status()
            data = r.json()
            if data.get("status") == "error":
                raise ValueError(data.get("message", "API 오류"))
            values = data["values"]
            latest = values[0]
            prev = values[1] if len(values) > 1 else None
            td = latest["datetime"][:10]
            eod = is_market_closed_for_date("US", date.fromisoformat(td))
            return QuoteResult(
                price=float(latest["close"]),
                prev_close=float(prev["close"]) if prev else None,
                trade_date=td,
                fetched_at=_now_iso(),
                source="Twelve Data(공식 무료)",
                is_unofficial=False,
                is_delayed=True,
                is_eod_final=eod,
            )
    except Exception as exc:
        return QuoteResult(None, None, None, _now_iso(), "Twelve Data(공식 무료)", False, True, False, status="FAILED", error_message=str(exc))


async def _fetch_yahoo_unofficial(market: str, symbol: str) -> QuoteResult:
    yahoo_sym = f"{symbol}.KS" if market == "KR" and symbol.isdigit() else symbol
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_sym}"
    params = {"range": "5d", "interval": "1d", "events": "splits"}
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
            r = await client.get(url, params=params)
            r.raise_for_status()
            result = r.json()["chart"]["result"][0]
            timestamps = result["timestamp"]
            closes = result["indicators"]["quote"][0]["close"]
            valid = [(ts, c) for ts, c in zip(timestamps, closes) if c is not None]
            if not valid:
                raise ValueError("유효한 종가 데이터가 없습니다.")
            last_ts, last_close = valid[-1]
            prev_close = valid[-2][1] if len(valid) >= 2 else None
            td_date = datetime.fromtimestamp(last_ts, tz=timezone.utc).date()
            splits = result.get("events", {}).get("splits", {})
            split_factor = 1.0
            if splits:
                latest_split = list(splits.values())[-1]
                num = float(latest_split.get("numerator", 1))
                den = float(latest_split.get("denominator", 1))
                if den > 0:
                    split_factor = num / den
            eod = is_market_closed_for_date(market, td_date)
            return QuoteResult(
                price=round(float(last_close), 4),
                prev_close=round(float(prev_close), 4) if prev_close else None,
                trade_date=td_date.isoformat(),
                fetched_at=_now_iso(),
                source="Yahoo Finance [비공식]",
                is_unofficial=True,
                is_delayed=True,
                is_eod_final=eod,
                split_factor=split_factor,
            )
    except Exception as exc:
        return QuoteResult(None, None, None, _now_iso(), "Yahoo Finance [비공식]", True, True, False, status="FAILED", error_message=str(exc))
