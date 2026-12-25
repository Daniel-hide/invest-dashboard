from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient

from app.database import init_db
from app.engine import compute_target_price, evaluate_item_steps
from app.providers import QuoteResult
from app.security import hash_password


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_file = str(tmp_path / "test_invest.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setenv("DISABLE_SCHEDULER", "true")
    monkeypatch.setenv("ADMIN_USERNAME", "tester")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", hash_password("StrongPass!123"))
    init_db(db_file)

    from app.main import app
    with TestClient(app) as c:
        yield c, db_file


def _login(c: TestClient) -> dict:
    r = c.post("/api/auth/login", json={"username": "tester", "password": "StrongPass!123"})
    assert r.status_code == 200
    return {"X-CSRF-Token": r.json()["csrf_token"]}


def test_1_auth_protection_and_csrf(client):
    c, _ = client
    assert c.get("/api/watchlist").status_code == 401
    assert c.get("/api/trades").status_code == 401
    headers = _login(c)
    r_no_csrf = c.post("/api/watchlist", json={"market": "US", "symbol": "AAPL", "name": "Apple", "base_price": 100, "currency": "USD"})
    assert r_no_csrf.status_code == 403
    r_ok = c.post("/api/watchlist", headers=headers, json={"market": "US", "symbol": "AAPL", "name": "Apple", "base_price": 100, "currency": "USD"})
    assert r_ok.status_code == 201


def test_2_base_price_and_percent_calculation():
    assert compute_target_price(100.0, "PERCENT", -10) == 90.0
    assert compute_target_price(100.0, "PERCENT", 15) == 115.0


def test_office_summary_is_read_only_and_aggregate_only(client, monkeypatch):
    c, _ = client
    path = "/internal/invest-summary"
    monkeypatch.delenv("INVEST_INTERNAL_TOKEN", raising=False)
    assert c.get(path).status_code == 404
    import secrets
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("INVEST_INTERNAL_TOKEN", token)
    assert c.get(path).status_code == 401
    assert c.get(path, headers={"Authorization": "Bearer incorrect"}).status_code == 401
    bearer = {"Authorization": "Bearer " + token}
    assert c.get(path, headers=bearer).json()["watchlist_count"] == 0
    headers = _login(c)
    for symbol, demo in (("AAPL", False), ("MSFT", True)):
        assert c.post("/api/watchlist", headers=headers, json={
            "market": "US", "symbol": symbol, "name": symbol,
            "base_price": 100, "currency": "USD", "is_demo": demo,
        }).status_code == 201
    result = c.get(path, headers=bearer)
    assert result.headers["cache-control"] == "no-store, private"
    assert result.json().keys() == {"checked_at", "watchlist_count"}
    assert result.json()["watchlist_count"] == 1
    assert c.post(path, headers=bearer).status_code == 405
    assert compute_target_price(100.0, "ABSOLUTE", 82.5) == 82.5


def test_3_duplicate_alert_prevention_and_reactivation(client):
    c, _ = client
    headers = _login(c)
    item_id = c.post("/api/watchlist", headers=headers, json={"market": "US", "symbol": "MSFT", "name": "Microsoft", "base_price": 100, "currency": "USD"}).json()["id"]
    step_id = c.post(f"/api/watchlist/{item_id}/steps", headers=headers, json={"side": "BUY", "mode": "PERCENT", "value": -10, "memo": "1차 매수"}).json()["id"]

    today_str = datetime.now(timezone.utc).date().isoformat()
    q_hit = QuoteResult(price=88.0, prev_close=95.0, trade_date=today_str, fetched_at=datetime.now(timezone.utc).isoformat(), source="테스트", is_unofficial=False, is_delayed=True, is_eod_final=True)

    alerts1 = evaluate_item_steps(item_id, "US", 100.0, q_hit)
    assert len(alerts1) == 1

    alerts2 = evaluate_item_steps(item_id, "US", 100.0, q_hit)
    assert len(alerts2) == 0

    assert c.post(f"/api/steps/{step_id}/reactivate", headers=headers).status_code == 200
    alerts3 = evaluate_item_steps(item_id, "US", 100.0, q_hit)
    assert len(alerts3) == 1


def test_4_quote_failure_intraday_and_split_block_alerts(client):
    c, _ = client
    headers = _login(c)
    item_id = c.post("/api/watchlist", headers=headers, json={"market": "KR", "symbol": "005930", "name": "삼성전자", "base_price": 70000, "currency": "KRW"}).json()["id"]
    c.post(f"/api/watchlist/{item_id}/steps", headers=headers, json={"side": "BUY", "mode": "PERCENT", "value": -10})

    now_iso = datetime.now(timezone.utc).isoformat()
    today_str = datetime.now(timezone.utc).date().isoformat()

    q_fail = QuoteResult(None, None, None, now_iso, "실패", False, True, False, status="FAILED", error_message="timeout")
    assert evaluate_item_steps(item_id, "KR", 70000, q_fail) == []

    q_intraday = QuoteResult(60000, 68000, today_str, now_iso, "테스트", False, True, is_eod_final=False)
    assert evaluate_item_steps(item_id, "KR", 70000, q_intraday) == []

    q_split = QuoteResult(35000, 70000, today_str, now_iso, "테스트", False, True, is_eod_final=True, split_factor=2.0)
    assert evaluate_item_steps(item_id, "KR", 70000, q_split) == []


def test_5_persistence_after_restart(client):
    c, db_file = client
    headers = _login(c)
    c.post("/api/watchlist", headers=headers, json={"market": "KR", "symbol": "000660", "name": "SK하이닉스", "base_price": 200000, "currency": "KRW"})

    from app.main import app
    with TestClient(app) as c2:
        _login(c2)
        items = c2.get("/api/watchlist").json()["items"]
        assert any(i["symbol"] == "000660" for i in items)
