import hmac
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.database import get_conn, init_db
from app.engine import build_item_summary, evaluate_item_steps
from app.market_calendar import is_dst_active_us, market_now
from app.providers import fetch_quote
from app.symbols import search_kr_listings
from app.security import (
    SESSION_COOKIE_NAME,
    authenticate_credentials,
    check_rate_limit,
    clear_failed_logins,
    create_session,
    delete_session,
    get_current_session,
    record_failed_login,
    verify_csrf,
)

load_dotenv()

scheduler = AsyncIOScheduler()


async def scheduled_quote_sync() -> None:
    with get_conn() as conn:
        items = conn.execute("SELECT id, market, symbol, base_price, is_demo FROM watchlist_items WHERE is_demo = 0").fetchall()
    for item in items:
        quote = await fetch_quote(item["market"], item["symbol"])
        evaluate_item_steps(item["id"], item["market"], item["base_price"], quote)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if os.getenv("DISABLE_SCHEDULER", "false").lower() != "true":
        scheduler.add_job(scheduled_quote_sync, "cron", hour=16, minute=0, timezone="Asia/Seoul", id="kr_eod", replace_existing=True)
        scheduler.add_job(scheduled_quote_sync, "cron", hour=6, minute=30, timezone="Asia/Seoul", id="us_eod", replace_existing=True)
        scheduler.start()
    yield
    if scheduler.running:
        scheduler.shutdown()


app = FastAPI(title="개인 투자관리 대시보드", lifespan=lifespan)
STATIC_DIR = Path(__file__).parent / "static"


class LoginReq(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class ItemCreate(BaseModel):
    market: Literal["KR", "US"]
    symbol: str = Field(..., min_length=1, max_length=20)
    name: str = Field(..., min_length=1, max_length=100)
    base_price: float = Field(..., gt=0)
    currency: Literal["KRW", "USD"]
    memo: str = Field(default="", max_length=500)
    is_demo: bool = False


class ItemUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    base_price: float = Field(..., gt=0)
    memo: str = Field(default="", max_length=500)


class StepCreate(BaseModel):
    side: Literal["BUY", "SELL"]
    mode: Literal["PERCENT", "ABSOLUTE"]
    value: float
    target_qty: float | None = Field(default=None, ge=0)
    target_amount: float | None = Field(default=None, ge=0)
    memo: str = Field(default="", max_length=300)


class TradeCreate(BaseModel):
    item_id: int
    side: Literal["BUY", "SELL"]
    trade_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    price: float = Field(..., gt=0)
    quantity: float = Field(..., gt=0)
    fee: float = Field(default=0, ge=0)
    memo: str = Field(default="", max_length=300)


class NewsCreate(BaseModel):
    item_id: int
    category: Literal["NEWS", "DISCLOSURE"]
    title: str = Field(..., min_length=1, max_length=200)
    published_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    source_name: str = Field(..., min_length=1, max_length=100)
    url: str = Field(..., pattern=r"^https?://.+")


@app.get("/")
def serve_ui():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/internal/invest-summary", include_in_schema=False)
def office_summary(request: Request):
    headers = {"Cache-Control": "no-store, private"}
    token = os.getenv("INVEST_INTERNAL_TOKEN", "")
    if len(token) < 32:
        return Response(status_code=404, headers=headers)
    expected = ("Bearer " + token).encode()
    supplied = request.headers.get("authorization", "").encode()
    if not hmac.compare_digest(supplied, expected):
        return Response(status_code=401, headers=headers)
    with get_conn() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM watchlist_items WHERE is_demo = 0"
        ).fetchone()[0]
    return JSONResponse(
        {"checked_at": datetime.now(timezone.utc).isoformat(), "watchlist_count": count},
        headers=headers,
    )


@app.post("/api/auth/login")
def login(body: LoginReq, request: Request, response: Response):
    client_ip = request.client.host if request.client else "unknown"
    check_rate_limit(client_ip)
    if not authenticate_credentials(body.username, body.password):
        record_failed_login(client_ip)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="아이디 또는 비밀번호가 올바르지 않습니다.")
    clear_failed_logins(client_ip)
    token, csrf_token = create_session(body.username)
    secure_cookie = os.getenv("COOKIE_SECURE", "false").lower() == "true"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=secure_cookie,
        samesite="lax",
        max_age=43200,
    )
    return {"username": body.username, "csrf_token": csrf_token}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, session: dict = Depends(verify_csrf)):
    delete_session(session["token"])
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(session: dict = Depends(get_current_session)):
    return {
        "username": session["username"],
        "csrf_token": session["csrf_token"],
        "market_status": {
            "kr_time": market_now("KR").strftime("%Y-%m-%d %H:%M KST"),
            "us_time": market_now("US").strftime("%Y-%m-%d %H:%M %Z"),
            "us_dst_active": is_dst_active_us(),
        },
        "external_notification": {
            "connected": False,
            "note": "현재 앱 내 알림 이력 저장만 활성화되어 있습니다. 외부 발송 채널은 미연결 상태입니다.",
        },
    }


@app.get("/api/symbols/search")
async def search_symbols(q: str = Query(min_length=1, max_length=40),
                         session: dict = Depends(get_current_session)):
    try:
        result = await search_kr_listings(q)
        return JSONResponse(result, headers={"Cache-Control": "no-store, private"})
    except LookupError:
        raise HTTPException(status_code=503, detail="KRX 종목 목록을 조회할 수 없습니다.")


@app.get("/api/watchlist")
def list_watchlist(session: dict = Depends(get_current_session)):
    with get_conn() as conn:
        items = [dict(r) for r in conn.execute("SELECT * FROM watchlist_items ORDER BY id DESC").fetchall()]
        result = []
        for it in items:
            steps = [dict(r) for r in conn.execute("SELECT * FROM price_steps WHERE item_id = ? ORDER BY side, value", (it["id"],)).fetchall()]
            q_row = conn.execute("SELECT * FROM quote_snapshots WHERE item_id = ? ORDER BY id DESC LIMIT 1", (it["id"],)).fetchone()
            result.append(build_item_summary(it, steps, dict(q_row) if q_row else None))
    return {"items": result}


@app.post("/api/watchlist", status_code=201)
def create_watchlist_item(body: ItemCreate, session: dict = Depends(verify_csrf)):
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        try:
            cur = conn.execute(
                """
                INSERT INTO watchlist_items (market, symbol, name, base_price, currency, memo, is_demo, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (body.market, body.symbol.upper().strip(), body.name.strip(), body.base_price, body.currency, body.memo, int(body.is_demo), now, now),
            )
            return {"id": cur.lastrowid}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"종목 등록 실패 (중복 여부 확인): {exc}")


@app.put("/api/watchlist/{item_id}")
def update_watchlist_item(item_id: int, body: ItemUpdate, session: dict = Depends(verify_csrf)):
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE watchlist_items SET name = ?, base_price = ?, memo = ?, updated_at = ? WHERE id = ?",
            (body.name.strip(), body.base_price, body.memo, now, item_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="종목을 찾을 수 없습니다.")
    return {"ok": True}


@app.delete("/api/watchlist/{item_id}")
def delete_watchlist_item(item_id: int, session: dict = Depends(verify_csrf)):
    with get_conn() as conn:
        conn.execute("DELETE FROM watchlist_items WHERE id = ?", (item_id,))
    return {"ok": True}


@app.post("/api/watchlist/{item_id}/steps", status_code=201)
def add_step(item_id: int, body: StepCreate, session: dict = Depends(verify_csrf)):
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO price_steps (item_id, side, mode, value, target_qty, target_amount, memo, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (item_id, body.side, body.mode, body.value, body.target_qty, body.target_amount, body.memo, now),
        )
    return {"id": cur.lastrowid}


@app.post("/api/steps/{step_id}/reactivate")
def reactivate_step(step_id: int, session: dict = Depends(verify_csrf)):
    with get_conn() as conn:
        cur = conn.execute("UPDATE price_steps SET is_active = 1 WHERE id = ?", (step_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="단계를 찾을 수 없습니다.")
    return {"ok": True}


@app.delete("/api/steps/{step_id}")
def delete_step(step_id: int, session: dict = Depends(verify_csrf)):
    with get_conn() as conn:
        conn.execute("DELETE FROM price_steps WHERE id = ?", (step_id,))
    return {"ok": True}


@app.post("/api/watchlist/{item_id}/refresh-quote")
async def refresh_quote(item_id: int, session: dict = Depends(verify_csrf)):
    with get_conn() as conn:
        item = conn.execute("SELECT * FROM watchlist_items WHERE id = ?", (item_id,)).fetchone()
    if not item:
        raise HTTPException(status_code=404, detail="종목을 찾을 수 없습니다.")
    quote = await fetch_quote(item["market"], item["symbol"])
    alerts = evaluate_item_steps(item["id"], item["market"], item["base_price"], quote)
    return {"quote": quote.__dict__, "new_alerts": alerts}


@app.get("/api/trades")
def list_trades(session: dict = Depends(get_current_session)):
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT t.*, w.symbol, w.name, w.currency
            FROM trade_logs t JOIN watchlist_items w ON t.item_id = w.id
            ORDER BY t.trade_date DESC, t.id DESC
            """
        ).fetchall()
    return {"trades": [dict(r) for r in rows]}


@app.post("/api/trades", status_code=201)
def create_trade(body: TradeCreate, session: dict = Depends(verify_csrf)):
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO trade_logs (item_id, side, trade_date, price, quantity, fee, memo, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (body.item_id, body.side, body.trade_date, body.price, body.quantity, body.fee, body.memo, now),
        )
    return {"id": cur.lastrowid}


@app.delete("/api/trades/{trade_id}")
def delete_trade(trade_id: int, session: dict = Depends(verify_csrf)):
    with get_conn() as conn:
        conn.execute("DELETE FROM trade_logs WHERE id = ?", (trade_id,))
    return {"ok": True}


@app.get("/api/news")
def list_news(session: dict = Depends(get_current_session)):
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT n.*, w.symbol, w.name
            FROM news_disclosures n JOIN watchlist_items w ON n.item_id = w.id
            ORDER BY n.published_date DESC, n.id DESC
            """
        ).fetchall()
    return {"news": [dict(r) for r in rows]}


@app.post("/api/news", status_code=201)
def create_news(body: NewsCreate, session: dict = Depends(verify_csrf)):
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO news_disclosures (item_id, category, title, published_date, source_name, url, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (body.item_id, body.category, body.title, body.published_date, body.source_name, body.url, now),
        )
    return {"id": cur.lastrowid}


@app.get("/api/alerts")
def list_alerts(session: dict = Depends(get_current_session)):
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT a.*, w.symbol, w.name
            FROM alert_logs a JOIN watchlist_items w ON a.item_id = w.id
            ORDER BY a.id DESC LIMIT 100
            """
        ).fetchall()
    return {"alerts": [dict(r) for r in rows]}


@app.get("/api/backup/export")
def export_backup(session: dict = Depends(get_current_session)):
    tables = ["watchlist_items", "price_steps", "trade_logs", "news_disclosures", "alert_logs"]
    data = {"exported_at": datetime.now(timezone.utc).isoformat()}
    with get_conn() as conn:
        for t in tables:
            data[t] = [dict(r) for r in conn.execute(f"SELECT * FROM {t}").fetchall()]
    return JSONResponse(content=data, headers={"Content-Disposition": "attachment; filename=invest_backup.json"})
