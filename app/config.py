"""환경 변수만으로 비밀과 경로를 읽습니다. 기본 비밀번호나 인증키는 없습니다."""

from __future__ import annotations

import os

CORE_KEYWORDS = ("콩나물", "숙주", "나물")

DEFAULT_API_BASE = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02"

# 2026-11-10 개정(v1.3) 나라장터검색조건 오퍼레이션. 조회 기간은 최대 7일.
OPERATIONS = {
    "thng": ("getBidPblancListInfoThngPPSSrch02", "물품"),
    "servc": ("getBidPblancListInfoServcPPSSrch02", "용역"),
    "etc": ("getBidPblancListInfoEtcPPSSrch02", "기타"),
}

FREE_SHIPPING = 30_000
SHIPPING_FEE = 3_000

ORDER_STATUSES = ("접수", "입금확인", "출고", "배송완료", "취소")
BID_STATUSES = ("검토", "참여", "포기", "낙찰", "유찰")
INQUIRY_CATEGORIES = ("대량주문", "정기배송", "반품·교환", "품질불만", "기타")

CLOSED_BID_STATUSES = ("포기", "낙찰", "유찰")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def db_path():
    from pathlib import Path

    raw = os.environ.get("KSS_DB_PATH", "").strip()
    return Path(raw or "data/kss.db")


def admin_password() -> str:
    return os.environ.get("ADMIN_PASSWORD", "")


def g2b_service_key() -> str:
    return os.environ.get("G2B_SERVICE_KEY", "").strip()


def g2b_api_base() -> str:
    return env("G2B_API_BASE", DEFAULT_API_BASE) or DEFAULT_API_BASE


def g2b_timeout() -> float:
    try:
        value = float(env("G2B_TIMEOUT_SEC", "20") or "20")
    except ValueError:
        value = 20.0
    return min(60.0, max(3.0, value))


def g2b_lookback_days() -> int:
    try:
        value = int(env("G2B_LOOKBACK_DAYS", "7") or "7")
    except ValueError:
        value = 7
    return min(31, max(1, value))


def g2b_categories() -> list[str]:
    raw = env("G2B_CATEGORIES", "thng,servc") or "thng,servc"
    picked: list[str] = []
    for part in raw.split(","):
        key = part.strip().lower()
        if key in OPERATIONS and key not in picked:
            picked.append(key)
    return picked or ["thng", "servc"]


def split_keywords(raw: str, *, limit: int = 20) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for part in (raw or "").replace("\n", ",").split(","):
        word = part.strip()
        if not word or word in seen:
            continue
        word = word[:30]
        seen.add(word)
        out.append(word)
        if len(out) >= limit:
            break
    return out


def extra_keywords_from_env() -> list[str]:
    return split_keywords(os.environ.get("G2B_EXTRA_KEYWORDS", ""))


def ai_api_key() -> str:
    return os.environ.get("AI_API_KEY", "").strip()


def ai_base_url() -> str:
    return (env("AI_BASE_URL", "https://api.openai.com/v1") or "https://api.openai.com/v1").rstrip("/")


def ai_model() -> str:
    return env("AI_MODEL", "gpt-4o-mini") or "gpt-4o-mini"


def ai_enabled() -> bool:
    return bool(ai_api_key())
