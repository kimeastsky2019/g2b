"""관리자 비밀번호는 ADMIN_PASSWORD 환경 변수에서만 읽습니다."""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import Header, HTTPException

TOKEN_TTL = 12 * 60 * 60


def admin_configured() -> bool:
    return bool(os.environ.get("ADMIN_PASSWORD", ""))


def password_ok(given: str) -> bool:
    expected = os.environ.get("ADMIN_PASSWORD", "")
    if not expected or not given:
        return False
    try:
        return hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))
    except Exception:
        return False


def _secret() -> bytes:
    password = os.environ.get("ADMIN_PASSWORD", "").encode("utf-8")
    return hashlib.sha256(b"kss-admin-token-v1\n" + password).digest()


def issue_token() -> tuple[str, str]:
    exp = int(time.time()) + TOKEN_TTL
    msg = str(exp).encode("ascii")
    sig = hmac.new(_secret(), msg, hashlib.sha256).hexdigest()
    expires = datetime.fromtimestamp(exp, ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")
    return f"{exp}.{sig}", expires


def token_ok(token: str) -> bool:
    if not admin_configured() or not token or len(token) > 200 or token.count(".") != 1:
        return False
    exp_s, sig = token.split(".", 1)
    if not exp_s.isdigit() or int(exp_s) < int(time.time()):
        return False
    expected = hmac.new(_secret(), exp_s.encode("ascii"), hashlib.sha256).hexdigest()
    try:
        return hmac.compare_digest(expected, sig)
    except Exception:
        return False


def require_admin(authorization: str | None = Header(default=None)) -> None:
    if not admin_configured():
        raise HTTPException(
            status_code=503,
            detail="관리자 비밀번호(ADMIN_PASSWORD)가 설정되지 않았습니다.",
        )
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token_ok(token):
        raise HTTPException(status_code=401, detail="관리자 인증이 필요합니다.")
