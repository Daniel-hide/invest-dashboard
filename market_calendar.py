from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
NY_TZ = ZoneInfo("America/New_York")

KR_HOLIDAYS = {
    date(2026, 1, 1), date(2026, 2, 16), date(2026, 2, 17), date(2026, 2, 18),
    date(2026, 3, 2), date(2026, 5, 1), date(2026, 5, 5), date(2026, 5, 25),
    date(2026, 6, 3), date(2026, 8, 17), date(2026, 9, 24), date(2026, 9, 25),
    date(2026, 10, 5), date(2026, 10, 9), date(2026, 12, 25), date(2026, 12, 31),
}

US_HOLIDAYS = {
    date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3),
    date(2026, 5, 25), date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7),
    date(2026, 11, 26), date(2026, 12, 25),
}


def is_trading_day(market: str, d: date) -> bool:
    if d.weekday() >= 5:
        return False
    holidays = KR_HOLIDAYS if market == "KR" else US_HOLIDAYS
    return d not in holidays


def market_now(market: str, now_utc: datetime | None = None) -> datetime:
    base = now_utc or datetime.now(ZoneInfo("UTC"))
    return base.astimezone(KST if market == "KR" else NY_TZ)


def is_dst_active_us(now_utc: datetime | None = None) -> bool:
    ny_dt = market_now("US", now_utc)
    return bool(ny_dt.dst() and ny_dt.dst() != timedelta(0))


def is_market_closed_for_date(market: str, trade_d: date, now_utc: datetime | None = None) -> bool:
    local_now = market_now(market, now_utc)
    today_local = local_now.date()
    if trade_d < today_local:
        return True
    if trade_d > today_local:
        return False
    close_time = time(15, 35) if market == "KR" else time(16, 10)
    return local_now.time() >= close_time


def trading_days_between(market: str, start_d: date, end_d: date) -> int:
    if end_d <= start_d:
        return 0
    count = 0
    cur = start_d + timedelta(days=1)
    while cur <= end_d:
        if is_trading_day(market, cur):
            count += 1
        cur += timedelta(days=1)
    return count


def is_quote_stale(market: str, trade_date_str: str, max_trading_days: int = 3, now_utc: datetime | None = None) -> bool:
    try:
        td = date.fromisoformat(trade_date_str)
    except ValueError:
        return True
    local_today = market_now(market, now_utc).date()
    return trading_days_between(market, td, local_today) > max_trading_days
