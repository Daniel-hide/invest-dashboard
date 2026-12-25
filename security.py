import hashlib
import hmac
import os
import secrets
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from fastapi import Depends, HTTPException, Request, status
from app.database import get_conn

SESSION_COOKIE_NAME = "invest_session"
SESSION_TTL_HOURS = 12
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_WINDOW_SEC = 900

_failed_attempts: dict[str, list[float]] = defaultdict(list)


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, n_s, r_s, p_s, salt_hex, dk_hex = stored_hash.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=32,
        )
        return hmac.compare_digest(dk.hex(), dk_hex)
    except Exception:
        return False


def check_rate_limit(client_ip: str) -> None:
    now = time.time()
    recent = [t for t in _failed_attempts[client_ip] if now - t < LOCKOUT_WINDOW_SEC]
    _failed_attempts[client_ip] = recent
    if len(recent) >= MAX_LOGIN_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="로그인 시도가 너무 많습니다. 15분 후 다시 시도해주세요.",
        )


def record_failed_login(client_ip: str) -> None:
    _failed_attempts[client_ip].append(time.time())


def clear_failed_logins(client_ip: str) -> None:
    _failed_attempts.pop(client_ip, None)


def create_session(username: str) -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(24)
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=SESSION_TTL_HOURS)).isoformat()
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO sessions (token, username, csrf_token, expires_at) VALUES (?, ?, ?, ?)",
            (token, username, csrf_token, expires_at),
        )
    return token, csrf_token


def delete_session(token: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def get_current_session(request: Request) -> dict:
    gateway_token = os.getenv("INVEST_OFFICE_TOKEN", "")
    if request.headers.get("authorization", "").startswith("Bearer "):
        supplied = request.headers["authorization"].encode()
        if len(gateway_token) >= 32 and hmac.compare_digest(
            supplied, ("Bearer " + gateway_token).encode()
        ):
            return {"username": "office-owner", "office_gateway": True, "csrf_token": ""}
        raise HTTPException(status_code=401, detail="인증이 필요합니다.")
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="로그인이 필요합니다.")
    with get_conn() as conn:
        row = conn.execute(
            "SELECT token, username, csrf_token, expires_at FROM sessions WHERE token = ?",
            (token,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="유효하지 않은 세션입니다.")
    if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
        delete_session(token)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="세션이 만료되었습니다.")
    return dict(row)


def verify_csrf(request: Request, session: dict = Depends(get_current_session)) -> dict:
    if session.get("office_gateway"):
        # Office checks browser origin and CSRF before forwarding a write.
        if request.url.path == "/api/auth/logout":
            raise HTTPException(status_code=403, detail="사무실에서 로그아웃하세요.")
        return session
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        header_token = request.headers.get("X-CSRF-Token", "")
        if not header_token or not hmac.compare_digest(header_token, session["csrf_token"]):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF 토큰이 유효하지 않습니다.")
    return session


def authenticate_credentials(username: str, password: str) -> bool:
    expected_user = os.getenv("ADMIN_USERNAME", "")
    expected_hash = os.getenv("ADMIN_PASSWORD_HASH", "")
    if not expected_user or not expected_hash:
        return False
    user_ok = hmac.compare_digest(username, expected_user)
    pass_ok = verify_password(password, expected_hash)
    return user_ok and pass_ok
