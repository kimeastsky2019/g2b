"""나라장터 입찰공고 수집. `python -m app.collect` 로 실행합니다."""

from __future__ import annotations

import logging
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx

from app.config import OPERATIONS, g2b_api_base, g2b_categories, g2b_lookback_days, g2b_service_key, g2b_timeout
from app.db import active_keywords, connect, init_db, now_iso, save_bid, set_setting
from app.g2b import (
    G2bAuthError,
    G2bError,
    Notice,
    date_windows,
    dedupe_notices,
    fetch_all_pages,
    keyword_blob,
    normalize_notice,
    notice_to_fields,
)

logger = logging.getLogger("app.collect")

MISSING_KEY_MESSAGE = (
    "G2B_SERVICE_KEY가 없습니다. 공공데이터포털(data.go.kr)에서 "
    "'조달청_나라장터 입찰공고정보서비스' 인증키를 발급해 /etc/kss.env 의 "
    "G2B_SERVICE_KEY 에 넣은 뒤 다시 실행하세요. 키 없이는 입찰 공고를 수집할 수 없습니다."
)

KST = ZoneInfo("Asia/Seoul")


@dataclass
class CollectResult:
    ok: bool
    summary: str
    inserted: int = 0
    updated: int = 0
    skipped: int = 0
    received: int = 0
    matched: int = 0
    kept: int = 0
    errors: list[str] = field(default_factory=list)


def run_collection(fetch_all=None, today: date | None = None) -> CollectResult:
    """키워드로 물품·용역 공고를 모아 공고번호 기준 저장합니다.

    fetch_all 을 넘기면 HTTP 대신 그 함수를 씁니다. 테스트용입니다.
    """
    init_db()
    today = today or datetime.now(KST).date()
    key = g2b_service_key()
    categories = g2b_categories()
    windows = date_windows(today, g2b_lookback_days())
    base = g2b_api_base()
    with connect() as conn:
        keywords = active_keywords(conn)
    if not keywords or not categories or not windows:
        return CollectResult(ok=False, summary="검색어 또는 조회 기간이 없습니다.")

    fetch = fetch_all or fetch_all_pages
    found: list[Notice] = []
    errors: list[str] = []
    received = 0
    ok_calls = 0
    calls = 0
    client_cm = nullcontext(None) if fetch_all is not None else httpx.Client(timeout=g2b_timeout())
    with client_cm as client:
        for category in categories:
            operation, label = OPERATIONS[category]
            for keyword in keywords:
                for bgn, end in windows:
                    calls += 1
                    logger.info("조회 %s keyword=%s %s-%s", label, keyword, bgn, end)
                    try:
                        items = fetch(
                            client,
                            base=base,
                            operation=operation,
                            service_key=key,
                            keyword=keyword,
                            bgn=bgn,
                            end=end,
                        )
                    except G2bAuthError:
                        raise
                    except G2bError as exc:
                        logger.warning("%s", exc)
                        errors.append(str(exc))
                        continue
                    ok_calls += 1
                    received += len(items)
                    for item in items:
                        if keyword not in keyword_blob(item):
                            continue
                        notice = normalize_notice(item, category=label, keyword=keyword)
                        if notice is not None:
                            found.append(notice)

    deduped = dedupe_notices(found)
    inserted = updated = skipped = 0
    with connect() as conn:
        for notice in deduped:
            result = save_bid(conn, notice.notice_no, notice_to_fields(notice))
            if result == "inserted":
                inserted += 1
            elif result == "updated":
                updated += 1
            else:
                skipped += 1

    ok = ok_calls > 0
    summary = (
        f"신규 {inserted}건, 갱신 {updated}건, 건너뜀 {skipped}건 "
        f"(수신 {received}건, 키워드 일치 {len(found)}건, 공고번호 기준 {len(deduped)}건)."
    )
    if errors:
        summary += f" 일부 조회 실패 {len(errors)}건."
    if not ok:
        detail = errors[0] if errors else "조회 결과가 없습니다."
        summary = f"조회에 실패했습니다. {summary} {detail}"
    return CollectResult(
        ok=ok,
        summary=summary,
        inserted=inserted,
        updated=updated,
        skipped=skipped,
        received=received,
        matched=len(found),
        kept=len(deduped),
        errors=errors,
    )


def record_collect(result: CollectResult) -> None:
    try:
        init_db()
        with connect() as conn:
            set_setting(conn, "last_collect_at", now_iso())
            set_setting(conn, "last_collect_ok", "1" if result.ok else "0")
            set_setting(conn, "last_collect_summary", result.summary[:500])
    except Exception:
        logger.exception("수집 결과를 저장하지 못했습니다.")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    if not g2b_service_key():
        logger.error(MISSING_KEY_MESSAGE)
        return 1
    try:
        result = run_collection()
    except G2bAuthError as exc:
        logger.error("%s", exc)
        record_collect(CollectResult(ok=False, summary=str(exc)))
        return 1
    except Exception as exc:
        logger.exception("수집 중 오류")
        record_collect(CollectResult(ok=False, summary=f"수집 중 오류가 났습니다: {type(exc).__name__}"))
        return 1
    record_collect(result)
    if result.ok:
        logger.info("%s", result.summary)
        return 0
    logger.error("%s", result.summary)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
