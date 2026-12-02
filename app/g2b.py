"""조달청 나라장터 입찰공고정보서비스(data.go.kr) 조회와 응답 해석.

2026-11-10 개정본(v1.3) 기준입니다.
- 기본 주소: https://apis.data.go.kr/1230000/ad/BidPublicInfoService02
- 물품 검색: getBidPblancListInfoThngPPSSrch02
- 용역 검색: getBidPblancListInfoServcPPSSrch02
- 기타 검색: getBidPblancListInfoEtcPPSSrch02
- 필수 파라미터: serviceKey, pageNo, numOfRows, inqryDiv, type=json
- inqryDiv=1 은 공고게시일시. inqryBgnDt/inqryEndDt 형식은 YYYYMMDDHHMM.
- 조회 기간은 한 요청에 최대 7일. 더 길면 나눠 호출합니다.
- 공고명 검색 파라미터는 bidNtceNm 입니다.
- 응답은 response.header.resultCode (00 정상, 03 데이터 없음)와 response.body.items.
  items 는 배열, 공고 객체 하나, 또는 {"item": ...} 로 옵니다.
"""

from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

import httpx

logger = logging.getLogger(__name__)

USER_AGENT = "asak-nongwon-kss/1.0"
NUM_OF_ROWS = 100
MAX_PAGES = 20

_CONTEXT_WORDS = (
    "급식",
    "학교",
    "초등",
    "중학",
    "고등",
    "유치원",
    "어린이집",
    "군",
    "병영",
    "부대",
    "식자재",
    "농산물",
)


class G2bError(Exception):
    """한 번의 조회가 실패했을 때. 다른 키워드 조회는 계속할 수 있습니다."""


class G2bAuthError(G2bError):
    """인증키 문제. 수집 전체를 중단합니다."""


@dataclass
class Notice:
    notice_no: str
    notice_ord: str
    title: str
    org: str
    ntce_instt: str
    item: str
    qty: str
    deadline: str
    price: str
    price_num: int | None
    region: str
    link: str
    delivery: str
    category: str
    keyword: str
    fit: int
    note: str
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


def fit_score(title: str, item: str, org: str, category: str = "") -> tuple[int, str]:
    """콩나물·숙주 생산자 기준으로 1~5 적합도를 매깁니다. category 는 문구에만 씁니다."""
    blob = " ".join(part for part in (title, item, org) if part)
    reasons: list[str] = []
    if "콩나물" in blob or "숙주" in blob:
        score = 4
        reasons.append("콩나물·숙주가 공고에 포함됩니다")
    elif "녹두" in blob:
        score = 3
        reasons.append("녹두(숙주 원료) 공고입니다")
    elif "나물" in blob:
        score = 3
        reasons.append("나물류 공고입니다")
    else:
        score = 1
        reasons.append("콩나물·숙주가 제목에 없어 넓은 키워드로 수집했습니다")
    if any(word in blob for word in _CONTEXT_WORDS):
        score += 1
        reasons.append("학교·군·급식·식자재 납품으로 보입니다")
    if category and score >= 4 and category == "물품" and ("콩나물" in blob or "숙주" in blob):
        reasons.append("물품 공고입니다")
    return max(1, min(5, score)), " ".join(reasons)


def date_windows(today: date, lookback_days: int) -> list[tuple[str, str]]:
    """오늘을 포함한 lookback_days 일을 7일(양 끝 포함 7일) 이하 구간으로 나눕니다."""
    lookback_days = max(1, lookback_days)
    start = today - timedelta(days=lookback_days - 1)
    windows: list[tuple[str, str]] = []
    cursor = start
    while cursor <= today:
        end = min(cursor + timedelta(days=6), today)
        windows.append((cursor.strftime("%Y%m%d") + "0000", end.strftime("%Y%m%d") + "2359"))
        cursor = end + timedelta(days=1)
    return windows


def build_request_url(base: str, operation: str, service_key: str, params: dict[str, Any]) -> str:
    """serviceKey 는 httpx 가 한 번 더 인코딩하지 않도록 직접 붙입니다.

    '%' 가 있으면 이미 인코딩된 키로 보고 그대로 두고, 아니면 한 번만 quote 합니다.
    """
    query = urlencode(params, doseq=True, encoding="utf-8")
    key = service_key if "%" in service_key else quote(service_key, safe="")
    return f"{base.rstrip('/')}/{operation}?serviceKey={key}&{query}"


def normalize_deadline(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    compact = re.sub(r"\D", "", raw)
    if len(compact) >= 12:
        return f"{compact[0:4]}-{compact[4:6]}-{compact[6:8]}T{compact[8:10]}:{compact[10:12]}"
    if len(compact) == 8:
        return f"{compact[0:4]}-{compact[4:6]}-{compact[6:8]}T00:00"
    return ""


def _parse_amount(value: Any) -> int | None:
    digits = re.sub(r"[^0-9]", "", str(value or ""))
    if not digits:
        return None
    number = int(digits)
    return number or None


def pick_price(item: dict[str, Any]) -> tuple[str, int | None]:
    estimated = _parse_amount(item.get("presmptPrce"))
    if estimated:
        return f"{estimated:,}원", estimated
    budget = _parse_amount(item.get("asignBdgtAmt"))
    if budget:
        return f"배정예산 {budget:,}원", budget
    return "", None


def notice_link(item: dict[str, Any]) -> str:
    for key in ("bidNtceDtlUrl", "bidNtceUrl"):
        url = str(item.get(key) or "").strip()
        if url.startswith("https://") or url.startswith("http://"):
            return url
    notice_no = str(item.get("bidNtceNo") or "").strip()
    if not notice_no:
        return ""
    notice_ord = str(item.get("bidNtceOrd") or "000").strip() or "000"
    return (
        "https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo="
        + quote(notice_no, safe="")
        + "&bidPbancOrd="
        + quote(notice_ord, safe="")
    )


def _xml_text(root: ET.Element, name: str) -> str:
    for element in root.iter():
        if element.tag.split("}")[-1] == name and element.text:
            return element.text.strip()
    return ""


def _is_auth(code: str, message: str) -> bool:
    blob = f"{code} {message}".upper()
    if str(code).strip() in {"20", "30", "31", "32"}:
        return True
    return "SERVICE_KEY" in blob or "SERVICE KEY" in blob


def interpret_response(text: str) -> tuple[list[dict[str, Any]], int]:
    """JSON 또는 게이트웨이 XML 오류를 공고 목록과 totalCount 로 바꿉니다."""
    body = (text or "").strip()
    if not body:
        raise G2bError("나라장터 API가 빈 응답을 보냈습니다.")
    if body.startswith("<"):
        _raise_xml(body)
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise G2bError("나라장터 API 응답이 JSON이 아닙니다.") from exc
    return extract_items(payload)


def _raise_xml(body: str) -> None:
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise G2bError("나라장터 API XML 응답을 읽지 못했습니다.") from exc
    code = _xml_text(root, "returnReasonCode") or _xml_text(root, "resultCode")
    message = _xml_text(root, "returnAuthMsg") or _xml_text(root, "errMsg") or _xml_text(root, "resultMsg")
    if _is_auth(code, message):
        raise G2bAuthError(
            "나라장터 인증에 실패했습니다 "
            f"({code} {message}). G2B_SERVICE_KEY 와 입찰공고정보서비스 활용신청을 확인해 주세요."
        )
    raise G2bError(f"나라장터 API 오류 ({code} {message}).")


def extract_items(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    if not isinstance(payload, dict) or "response" not in payload:
        blob = json.dumps(payload, ensure_ascii=False)[:300] if isinstance(payload, dict) else ""
        if _is_auth("", blob):
            raise G2bAuthError(
                "나라장터 인증에 실패했습니다. G2B_SERVICE_KEY 와 활용신청 상태를 확인해 주세요."
            )
        raise G2bError("나라장터 API 응답 형식이 예상과 다릅니다.")
    header = payload["response"].get("header") or {}
    code = str(header.get("resultCode") or "")
    message = str(header.get("resultMsg") or "")
    if code == "03":
        return [], 0
    if code not in {"00", ""}:
        if _is_auth(code, message):
            raise G2bAuthError(
                "나라장터 인증에 실패했습니다 "
                f"({code} {message}). G2B_SERVICE_KEY 를 확인해 주세요."
            )
        raise G2bError(f"나라장터 API 결과 코드 {code}: {message}")
    body = payload["response"].get("body") or {}
    items = coerce_items(body.get("items"))
    total = body.get("totalCount")
    if total is None or total == "":
        total_n = len(items)
    else:
        total_n = int(total)
    if total_n == 0:
        return [], 0
    return items, total_n


def coerce_items(items: Any) -> list[dict[str, Any]]:
    if items is None or items == "" or items == "null":
        return []
    if isinstance(items, list):
        return [item for item in items if isinstance(item, dict)]
    if isinstance(items, dict):
        if "item" in items and "bidNtceNo" not in items:
            return coerce_items(items.get("item"))
        if "bidNtceNo" in items:
            return [items]
    return []


def keyword_blob(item: dict[str, Any]) -> str:
    return " ".join(
        str(item.get(key) or "")
        for key in ("bidNtceNm", "dtilPrdctClsfcNoNm", "prdctClsfcNoNm", "dminsttNm", "ntceInsttNm")
    )


def normalize_notice(item: dict[str, Any], *, category: str, keyword: str) -> Notice | None:
    notice_no = str(item.get("bidNtceNo") or "").strip()
    if not notice_no:
        return None
    title = str(item.get("bidNtceNm") or "").strip()
    org = str(item.get("dminsttNm") or item.get("ntceInsttNm") or "").strip()
    ntce_instt = str(item.get("ntceInsttNm") or "").strip()
    item_name = str(item.get("dtilPrdctClsfcNoNm") or item.get("prdctClsfcNoNm") or "").strip()
    qty_n = str(item.get("prdctQty") or item.get("qty") or "").strip()
    unit = str(item.get("prdctUnit") or item.get("unit") or "").strip()
    qty = f"{qty_n}{unit}" if qty_n else ""
    if qty_n and unit and unit in qty_n:
        qty = qty_n
    price, price_num = pick_price(item)
    place = str(item.get("dlvrPlce") or "").strip()
    term = normalize_deadline(str(item.get("dlvrTmlmtDt") or ""))
    delivery = " · ".join(part for part in (place, term) if part)
    fit, note = fit_score(title, item_name, org, category)
    return Notice(
        notice_no=notice_no[:40],
        notice_ord=str(item.get("bidNtceOrd") or "").strip()[:10],
        title=title[:300],
        org=org[:200],
        ntce_instt=ntce_instt[:200],
        item=item_name[:200],
        qty=qty[:100],
        deadline=normalize_deadline(str(item.get("bidClseDt") or "")),
        price=price[:80],
        price_num=price_num,
        region=str(item.get("prtcptLmtRgnNm") or "").strip()[:80],
        link=notice_link(item)[:500],
        delivery=delivery[:200],
        category=category[:20],
        keyword=keyword[:30],
        fit=fit,
        note=note[:500],
        raw=item,
    )


def dedupe_notices(notices: list[Notice]) -> list[Notice]:
    """입찰공고번호 기준 1건. 차수가 높거나, 같으면 마감이 늦은 쪽을 남깁니다."""
    best: dict[str, Notice] = {}
    for notice in notices:
        current = best.get(notice.notice_no)
        if current is None:
            best[notice.notice_no] = notice
            continue
        keyword = merge_keyword_text(current.keyword, notice.keyword)
        current_key = (ord_number(current.notice_ord), current.deadline)
        new_key = (ord_number(notice.notice_ord), notice.deadline)
        winner = notice if new_key >= current_key else current
        winner.keyword = keyword
        best[notice.notice_no] = winner
    return list(best.values())


def merge_keyword_text(left: str, right: str) -> str:
    from app.db import merge_keywords

    return merge_keywords(left, right)


def ord_number(value: str) -> int:
    from app.db import ord_value

    return ord_value(value)


def notice_to_fields(notice: Notice) -> dict[str, Any]:
    raw = json.dumps(notice.raw, ensure_ascii=False)
    if len(raw) > 20_000:
        raw = raw[:20_000]
    return {
        "notice_ord": notice.notice_ord,
        "title": notice.title or "(제목 없음)",
        "org": notice.org,
        "ntce_instt": notice.ntce_instt,
        "item": notice.item,
        "qty": notice.qty,
        "deadline": notice.deadline,
        "price": notice.price,
        "price_num": notice.price_num,
        "region": notice.region,
        "link": notice.link,
        "delivery": notice.delivery,
        "category": notice.category,
        "keyword": notice.keyword,
        "fit": notice.fit,
        "note": notice.note,
        "source": "g2b",
        "raw_json": raw,
        "status": "검토",
    }


def fetch_page(
    client: httpx.Client,
    *,
    base: str,
    operation: str,
    service_key: str,
    params: dict[str, Any],
) -> tuple[list[dict[str, Any]], int]:
    url = build_request_url(base, operation, service_key, params)
    try:
        response = client.get(url, headers={"User-Agent": USER_AGENT})
    except httpx.HTTPError as exc:
        raise G2bError(f"나라장터 API 연결 실패 ({operation}): {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise G2bError(f"나라장터 API HTTP {response.status_code} ({operation})")
    return interpret_response(response.text)


def fetch_all_pages(
    client: httpx.Client,
    *,
    base: str,
    operation: str,
    service_key: str,
    keyword: str,
    bgn: str,
    end: str,
    num_of_rows: int = NUM_OF_ROWS,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    page = 1
    while page <= MAX_PAGES:
        items, total = fetch_page(
            client,
            base=base,
            operation=operation,
            service_key=service_key,
            params={
                "pageNo": page,
                "numOfRows": num_of_rows,
                "type": "json",
                "inqryDiv": "1",
                "inqryBgnDt": bgn,
                "inqryEndDt": end,
                "bidNtceNm": keyword,
            },
        )
        added = 0
        for item in items:
            key = f"{item.get('bidNtceNo')}:{item.get('bidNtceOrd')}"
            if key in seen:
                continue
            seen.add(key)
            rows.append(item)
            added += 1
        if not items or added == 0 or page * num_of_rows >= total:
            break
        page += 1
    return rows
