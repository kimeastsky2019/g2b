import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from app.g2b import (
    G2bAuthError,
    build_request_url,
    date_windows,
    dedupe_notices,
    extract_items,
    fetch_all_pages,
    fit_score,
    interpret_response,
    normalize_notice,
)

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_fit_scores():
    assert fit_score("학교급식 콩나물 구매", "콩나물", "용인초등학교", "물품")[0] == 5
    assert fit_score("숙주 납품", "숙주", "식당", "물품")[0] == 4
    assert fit_score("나물류 구매", "나물", "구청", "물품")[0] == 3
    assert fit_score("녹두 급식", "녹두", "교육청", "용역")[0] == 4
    assert fit_score("식자재 농산물 납품", "농산물", "교육청", "물품")[0] == 2
    score, note = fit_score("복사지 구매", "복사지", "시청", "물품")
    assert score == 1
    assert note


def test_windows_are_at_most_seven_days():
    assert date_windows(date(2026, 12, 2), 7) == [("202611260000", "202612022359")]
    assert date_windows(date(2026, 12, 2), 8) == [
        ("202611250000", "202612012359"),
        ("202612020000", "202612022359"),
    ]
    assert date_windows(date(2026, 12, 2), 1) == [("202612020000", "202612022359")]
    for bgn, end in date_windows(date(2026, 12, 2), 31):
        start = date(int(bgn[0:4]), int(bgn[4:6]), int(bgn[6:8]))
        stop = date(int(end[0:4]), int(end[4:6]), int(end[6:8]))
        assert (stop - start).days <= 6
        assert bgn.endswith("0000")
        assert end.endswith("2359")


def test_service_key_is_encoded_once():
    url = build_request_url(
        "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02",
        "getBidPblancListInfoThngPPSSrch02",
        "abc+def/=",
        {"bidNtceNm": "콩나물", "inqryDiv": "1"},
    )
    key = url.split("serviceKey=", 1)[1].split("&", 1)[0]
    assert key == "abc%2Bdef%2F%3D"
    assert "%EC%BD%A9%EB%82%98%EB%AC%BC" in url

    encoded = build_request_url(
        "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02",
        "getBidPblancListInfoServcPPSSrch02",
        "abc%2Bdef",
        {"type": "json"},
    )
    assert "serviceKey=abc%2Bdef" in encoded
    assert "abc%252B" not in encoded


def test_parse_list_single_wrapped_and_empty():
    items, total = extract_items(load("thng_list.json"))
    assert total == 3
    assert len(items) == 3

    single, total = extract_items(load("servc_single.json"))
    assert total == 1
    assert single[0]["bidNtceNo"] == "20261234567"
    notice = normalize_notice(single[0], category="용역", keyword="나물")
    assert notice is not None
    assert notice.deadline == "2027-01-15T10:00"
    assert notice.price.startswith("배정예산")
    assert notice.org == "서울특별시교육청"
    assert notice.fit == 4

    wrapped, total = extract_items(load("wrapped_items.json"))
    assert total == 2
    assert len(wrapped) == 2

    empty, total = extract_items(load("empty.json"))
    assert empty == []
    assert total == 0


def test_dedupe_keeps_higher_order_and_merges_keywords():
    items, _ = extract_items(load("thng_list.json"))
    notices = []
    for item in items:
        keywords = ["콩나물", "나물"] if "콩나물" in item["bidNtceNm"] else ["숙주"]
        for keyword in keywords:
            notice = normalize_notice(item, category="물품", keyword=keyword)
            assert notice is not None
            notices.append(notice)
    deduped = {notice.notice_no: notice for notice in dedupe_notices(notices)}
    assert set(deduped) == {"R26BK01551394", "R26BK01552001"}
    school = deduped["R26BK01551394"]
    assert school.notice_ord == "001"
    assert "재공고" in school.title
    assert school.price_num == 8700000
    assert school.deadline == "2027-01-12T10:00"
    assert school.region == "경기도"
    assert school.link.startswith("https://")
    assert school.org == "용인초등학교"
    assert school.qty == "520kg"
    assert "콩나물" in school.keyword and "나물" in school.keyword
    assert school.fit == 5
    military = deduped["R26BK01552001"]
    assert military.fit == 5
    assert military.keyword == "숙주" or "숙주" in military.keyword


def test_auth_xml_and_json():
    xml = (FIXTURES / "auth_error.xml").read_text(encoding="utf-8")
    with pytest.raises(G2bAuthError) as caught:
        interpret_response(xml)
    assert "G2B_SERVICE_KEY" in str(caught.value)
    with pytest.raises(G2bAuthError):
        extract_items(
            {"response": {"header": {"resultCode": "30", "resultMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}}}
        )


def test_fetch_encodes_key_and_pages_fixture():
    page1 = {
        "response": {
            "header": {"resultCode": "00", "resultMsg": "정상"},
            "body": {
                "items": [{"bidNtceNo": "R26BK00000001", "bidNtceOrd": "000", "bidNtceNm": "콩나물"}],
                "totalCount": 2,
            },
        }
    }
    page2 = {
        "response": {
            "header": {"resultCode": "00", "resultMsg": "정상"},
            "body": {
                "items": [{"bidNtceNo": "R26BK00000002", "bidNtceOrd": "000", "bidNtceNm": "숙주"}],
                "totalCount": 2,
            },
        }
    }
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.query.decode())
        assert request.url.path.endswith("/getBidPblancListInfoThngPPSSrch02")
        page = request.url.params.get("pageNo")
        return httpx.Response(200, json=page1 if page == "1" else page2)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rows = fetch_all_pages(
            client,
            base="https://apis.data.go.kr/1230000/ad/BidPublicInfoService02",
            operation="getBidPblancListInfoThngPPSSrch02",
            service_key="abc+def",
            keyword="콩나물",
            bgn="202611260000",
            end="202612022359",
            num_of_rows=1,
        )
    assert [row["bidNtceNo"] for row in rows] == ["R26BK00000001", "R26BK00000002"]
    assert len(seen) == 2
    assert "serviceKey=abc%2Bdef" in seen[0]
    assert "inqryDiv=1" in seen[0]
    assert "inqryBgnDt=202611260000" in seen[0]
    assert "inqryEndDt=202612022359" in seen[0]
    assert "bidNtceNm=" in seen[0]
    assert "type=json" in seen[0]
