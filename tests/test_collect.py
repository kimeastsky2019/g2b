import json
import logging
from datetime import date
from pathlib import Path

import pytest

from app.collect import MISSING_KEY_MESSAGE, main, run_collection
from app.db import connect, get_setting, init_db, update_bid_status
from app.g2b import G2bAuthError

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "thng_list.json").read_text(encoding="utf-8"))
ITEMS = FIXTURE["response"]["body"]["items"]


@pytest.fixture
def db_env(tmp_path, monkeypatch):
    monkeypatch.setenv("KSS_DB_PATH", str(tmp_path / "kss.db"))
    monkeypatch.setenv("G2B_EXTRA_KEYWORDS", "")
    monkeypatch.setenv("G2B_CATEGORIES", "thng,servc")
    monkeypatch.setenv("G2B_LOOKBACK_DAYS", "7")
    monkeypatch.delenv("G2B_SERVICE_KEY", raising=False)
    return tmp_path


def test_missing_key_exits_nonzero(db_env, caplog):
    caplog.set_level(logging.ERROR)
    assert main() == 1
    assert "G2B_SERVICE_KEY" in caplog.text
    assert MISSING_KEY_MESSAGE.split(".", 1)[0] in caplog.text


def test_blank_key_is_missing(db_env, monkeypatch):
    monkeypatch.setenv("G2B_SERVICE_KEY", "   ")
    assert main() == 1


def test_collect_dedupes_and_keeps_status(db_env, monkeypatch):
    monkeypatch.setenv("G2B_SERVICE_KEY", "test-key")
    phase = {"n": 0}
    calls = []

    def fake(client, *, base, operation, service_key, keyword, bgn, end):
        calls.append((operation, keyword, bgn, end, service_key))
        if "Thng" not in operation:
            return []
        if phase["n"] == 0:
            return ITEMS
        if phase["n"] == 1:
            return [
                {
                    "bidNtceNo": "R26BK01551394",
                    "bidNtceOrd": "002",
                    "bidNtceNm": "콩나물 급식 재재공고",
                    "dminsttNm": "용인초등학교",
                    "bidClseDt": "2027-01-20 10:00:00",
                    "presmptPrce": "9000000",
                    "prtcptLmtRgnNm": "경기도",
                    "dtilPrdctClsfcNoNm": "콩나물",
                }
            ]
        return [
            {
                "bidNtceNo": "R26BK01551394",
                "bidNtceOrd": "000",
                "bidNtceNm": "오래된 콩나물 공고",
                "dminsttNm": "용인초등학교",
                "bidClseDt": "2027-01-01 10:00:00",
                "presmptPrce": "1",
            }
        ]

    first = run_collection(fetch_all=fake, today=date(2026, 12, 2))
    assert first.ok
    assert first.inserted == 2
    assert first.kept == 2
    assert ("202611260000", "202612022359") == (calls[0][2], calls[0][3])
    assert calls[0][4] == "test-key"
    ops = {call[0] for call in calls}
    assert "getBidPblancListInfoThngPPSSrch02" in ops
    assert "getBidPblancListInfoServcPPSSrch02" in ops

    init_db()
    with connect() as conn:
        assert update_bid_status(conn, "R26BK01551394", "참여")
        rows = conn.execute("SELECT notice_no, notice_ord, keyword, status FROM bids").fetchall()
    by_no = {row["notice_no"]: row for row in rows}
    assert set(by_no) == {"R26BK01551394", "R26BK01552001"}
    assert by_no["R26BK01551394"]["notice_ord"] == "001"
    assert "콩나물" in by_no["R26BK01551394"]["keyword"]
    assert "나물" in by_no["R26BK01551394"]["keyword"]

    phase["n"] = 1
    second = run_collection(fetch_all=fake, today=date(2026, 12, 2))
    assert second.updated >= 1
    assert second.inserted == 0
    with connect() as conn:
        row = conn.execute("SELECT title, status, notice_ord FROM bids WHERE notice_no = ?", ("R26BK01551394",)).fetchone()
    assert row["status"] == "참여"
    assert row["notice_ord"] == "002"
    assert "재재공고" in row["title"]

    phase["n"] = 2
    third = run_collection(fetch_all=fake, today=date(2026, 12, 2))
    assert third.skipped >= 1
    with connect() as conn:
        row = conn.execute("SELECT title, status, notice_ord FROM bids WHERE notice_no = ?", ("R26BK01551394",)).fetchone()
    assert row["notice_ord"] == "002"
    assert row["status"] == "참여"
    assert "오래된" not in row["title"]


def test_auth_failure_is_nonzero(db_env, monkeypatch, caplog):
    monkeypatch.setenv("G2B_SERVICE_KEY", "bad-key")

    def boom(*args, **kwargs):
        raise G2bAuthError("나라장터 인증에 실패했습니다. G2B_SERVICE_KEY 를 확인해 주세요.")

    monkeypatch.setattr("app.collect.fetch_all_pages", boom)
    caplog.set_level(logging.ERROR)
    assert main() == 1
    assert "G2B_SERVICE_KEY" in caplog.text
    with connect() as conn:
        assert get_setting(conn, "last_collect_ok") == "0"


def test_extra_keywords_from_env_and_admin(db_env, monkeypatch):
    monkeypatch.setenv("G2B_EXTRA_KEYWORDS", "식자재,콩나물")
    from app.db import active_keywords, set_setting

    init_db()
    with connect() as conn:
        set_setting(conn, "extra_keywords", "군납, 식자재")
        words = active_keywords(conn)
    assert words[:3] == ["콩나물", "숙주", "나물"]
    assert words.count("콩나물") == 1
    assert words.count("식자재") == 1
    assert "군납" in words
