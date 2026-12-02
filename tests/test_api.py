from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("KSS_DB_PATH", str(tmp_path / "kss.db"))
    monkeypatch.setenv("ADMIN_PASSWORD", "test-admin-pw")
    monkeypatch.delenv("AI_API_KEY", raising=False)
    monkeypatch.delenv("G2B_SERVICE_KEY", raising=False)
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


def auth_header(client):
    response = client.post("/api/admin/login", json={"password": "test-admin-pw"})
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["token"]}


def test_health_and_home(client):
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"ok": True}
    page = client.get("/")
    assert page.status_code == 200
    assert "아삭농원" in page.text
    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    assert "claude.use" not in html + js


def test_order_totals_and_lookup(client):
    small = client.post(
        "/api/orders",
        json={
            "name": "김아삭",
            "phone": "010-1234-5678",
            "addr": "서울시 종로구 1",
            "date": "2026-12-05",
            "memo": "문 앞",
            "items": [{"id": "kn300", "qty": 1}],
            "client_token": "browser-token-1",
        },
    )
    assert small.status_code == 200
    body = small.json()
    assert body["total"] == 1900 + 3000
    assert body["shipping"] == 3000
    assert body["status"] == "접수"
    assert body["id"].startswith("AS-")

    bulk = client.post(
        "/api/orders",
        json={
            "name": "김아삭",
            "phone": "01012345678",
            "addr": "서울시 종로구 1",
            "date": "2026-12-06",
            "items": [{"id": "kn1k", "qty": 7}],
            "client_token": "browser-token-1",
        },
    )
    assert bulk.status_code == 200
    assert bulk.json()["subtotal"] == 7 * 4500
    assert bulk.json()["shipping"] == 0

    mine = client.get("/api/orders", params={"token": "browser-token-1"})
    assert len(mine.json()["orders"]) == 2
    by_phone = client.get("/api/orders", params={"phone": "010-1234-5678"})
    assert len(by_phone.json()["orders"]) == 2
    assert client.get("/api/orders").status_code == 400


def test_admin_gate_chat_and_bids(client, monkeypatch):
    assert client.get("/api/admin/bids").status_code == 401
    assert client.post("/api/admin/login", json={"password": "nope"}).status_code == 401

    chat = client.post("/api/chat", json={"message": "식당 정기배송 문의합니다", "history": []})
    assert chat.status_code == 200
    assert chat.json()["ai"] is False
    assert "접수" in chat.json()["reply"]

    placed = client.post(
        "/api/orders",
        json={
            "name": "박숙주",
            "phone": "010-9999-0000",
            "addr": "부산시 해운대구 2",
            "date": "2026-12-08",
            "items": [{"id": "sj300", "qty": 2}],
            "client_token": "browser-token-9",
        },
    )
    assert placed.status_code == 200

    headers = auth_header(client)
    inquiries = client.get("/api/admin/inquiries", headers=headers).json()["inquiries"]
    assert inquiries[0]["summary"] == "식당 정기배송 문의합니다"
    assert inquiries[0]["category"] == "기타"

    orders = client.get("/api/admin/orders", headers=headers).json()["orders"]
    target = next(order for order in orders if order["id"] == placed.json()["id"])
    patched = client.patch(
        f"/api/admin/orders/{target['id']}",
        headers=headers,
        json={"status": "출고"},
    )
    assert patched.status_code == 200
    again = client.get("/api/orders", params={"phone": target["phone"]})
    found = next(order for order in again.json()["orders"] if order["id"] == target["id"])
    assert found["status"] == "출고"

    created = client.post(
        "/api/admin/bids",
        headers=headers,
        json={
            "title": "학교급식 콩나물",
            "org": "용인초등학교",
            "notice_no": "R26BK01551394",
            "deadline": "2027-01-08T10:00",
            "price": "8,500,000원",
            "region": "경기도",
            "item": "콩나물",
            "qty": "500kg",
        },
    )
    assert created.status_code == 200
    assert created.json()["action"] == "inserted"
    assert created.json()["bid"]["fit"] == 5
    assert created.json()["bid"]["price"] == "8,500,000원"
    assert created.json()["bid"]["deadline"] == "2027-01-08T10:00"
    assert created.json()["bid"]["status"] == "검토"

    status = client.patch(
        "/api/admin/bids/R26BK01551394",
        headers=headers,
        json={"status": "참여"},
    )
    assert status.status_code == 200
    updated = client.post(
        "/api/admin/bids",
        headers=headers,
        json={"title": "학교급식 콩나물 수정", "org": "용인초등학교", "notice_no": "R26BK01551394"},
    )
    assert updated.json()["action"] == "updated"
    assert updated.json()["bid"]["status"] == "참여"
    listed = client.get("/api/admin/bids", headers=headers).json()
    matches = [bid for bid in listed["bids"] if bid["notice_no"] == "R26BK01551394"]
    assert len(matches) == 1
    assert "core_keywords" in listed
    assert listed["last_collect_at"] == ""

    saved = client.put(
        "/api/admin/keywords",
        headers=headers,
        json={"extra_keywords": "식자재, 농산물, 식자재"},
    )
    assert saved.json()["extra_keywords"] == "식자재,농산물"
    assert saved.json()["keywords"][:3] == ["콩나물", "숙주", "나물"]

    monkeypatch.setenv("ADMIN_PASSWORD", "")
    assert client.get("/api/admin/bids", headers=headers).status_code == 503

    monkeypatch.setenv("ADMIN_PASSWORD", "test-admin-pw")
    summary = client.post("/api/admin/summary", headers=headers)
    assert summary.status_code == 409
