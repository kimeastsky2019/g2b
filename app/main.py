"""아삭농원 콩나물·숙주. FastAPI가 정적 페이지와 API를 함께 제공합니다."""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.ai import AiDisabled, AiError, parse_bid_text, run_chat, summarize
from app.auth import admin_configured, issue_token, password_ok, require_admin
from app.config import (
    BID_STATUSES,
    CORE_KEYWORDS,
    FREE_SHIPPING,
    ORDER_STATUSES,
    SHIPPING_FEE,
    ai_enabled,
    split_keywords,
)
from app.db import (
    connect,
    active_keywords,
    get_setting,
    init_db,
    insert_order,
    list_all_orders,
    list_bids,
    list_inquiries,
    list_orders_by_phone,
    list_orders_by_token,
    new_id,
    now_iso,
    save_bid,
    set_setting,
    update_bid_status,
    update_order_status,
)
from app.g2b import fit_score, normalize_deadline
from app.products import BY_ID, PRODUCTS

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
INDEX = STATIC / "index.html"
_NOTICE_RE = re.compile(r"^[A-Za-z0-9-]{4,40}$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
_G2B_NO_RE = re.compile(r"\b(R\d{2}[A-Z]{2}\d{5,})\b")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="아삭농원", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


class ItemIn(BaseModel):
    id: str
    qty: int = Field(ge=1, le=99)


class OrderIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    phone: str = Field(min_length=8, max_length=20)
    addr: str = Field(min_length=1, max_length=200)
    date: str
    memo: str = Field(default="", max_length=500)
    items: list[ItemIn] = Field(min_length=1, max_length=20)
    client_token: str = ""


class LoginIn(BaseModel):
    password: str = ""


class StatusIn(BaseModel):
    status: str


class BidIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    org: str = Field(default="", max_length=200)
    item: str = Field(default="", max_length=200)
    qty: str = Field(default="", max_length=100)
    deadline: str = Field(default="", max_length=40)
    price: str = Field(default="", max_length=80)
    region: str = Field(default="", max_length=80)
    link: str = Field(default="", max_length=500)
    delivery: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=500)
    notice_no: str = Field(default="", max_length=40)
    fit: int | None = None


class BidTextIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


class KeywordsIn(BaseModel):
    extra_keywords: str = Field(default="", max_length=500)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[dict[str, Any]] = Field(default_factory=list)
    client_token: str = ""
    phone: str = ""


def norm_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) < 8 or len(digits) > 15:
        raise HTTPException(status_code=400, detail="연락처를 확인해 주세요.")
    return digits


def parse_day(value: str) -> str:
    from datetime import datetime

    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="받을 날짜를 확인해 주세요.") from exc
    return value


def clean_token(value: str) -> str:
    value = (value or "").strip()
    return value if _TOKEN_RE.fullmatch(value) else ""


def clean_link(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    if not (url.startswith("https://") or url.startswith("http://")):
        raise HTTPException(status_code=400, detail="공고 링크는 http(s) 주소만 저장할 수 있어요.")
    return url[:500]


def price_cart(items: list[ItemIn]) -> tuple[int, int, int, list[dict[str, Any]]]:
    merged: dict[str, int] = {}
    for item in items:
        merged[item.id] = merged.get(item.id, 0) + item.qty
    normalized: list[dict[str, Any]] = []
    subtotal = 0
    for product_id, qty in merged.items():
        product = BY_ID.get(product_id)
        if product is None:
            raise HTTPException(status_code=400, detail="없는 상품이 담겨 있어요.")
        if qty > 99:
            raise HTTPException(status_code=400, detail="한 상품은 99개까지 주문할 수 있어요.")
        subtotal += product["price"] * qty
        normalized.append(
            {"id": product_id, "name": product["name"], "qty": qty, "price": product["price"]}
        )
    shipping = 0 if subtotal == 0 or subtotal >= FREE_SHIPPING else SHIPPING_FEE
    return subtotal, shipping, subtotal + shipping, normalized


def public_order(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "at": row["created_at"],
        "name": row["name"],
        "phone": row["phone"],
        "addr": row["addr"],
        "date": row["deliver_date"],
        "memo": row["memo"],
        "items": row["items"],
        "subtotal": row["subtotal"],
        "shipping": row["shipping"],
        "total": row["total"],
        "status": row["status"],
    }


def bid_out(row: Any) -> dict[str, Any]:
    data = dict(row)
    data.pop("raw_json", None)
    shown, amount = _display_price(str(data.get("price") or ""))
    if amount is not None:
        data["price"] = shown
    return data


def _text(value: Any, limit: int) -> str:
    return str(value or "").replace("\x00", "").strip()[:limit]


def guess_notice_no(text: str, parsed: str) -> str:
    candidate = (parsed or "").strip()
    if _NOTICE_RE.fullmatch(candidate or "") and len(candidate) >= 6:
        return candidate
    match = _G2B_NO_RE.search(text or "")
    if match:
        return match.group(1)[:40]
    return new_id("M")


def bid_fields(
    *,
    title: str,
    org: str,
    item: str,
    qty: str,
    deadline: str,
    price: str,
    region: str,
    link: str,
    delivery: str,
    note: str,
    keyword: str,
    source: str,
    raw_json: str,
    fit: int | None,
    notice_ord: str = "000",
    ntce_instt: str = "",
    category: str = "직접",
) -> dict[str, Any]:
    scored, reason = fit_score(title, item, org, category if category in {"물품", "용역"} else "")
    chosen = scored
    if fit is not None and 1 <= fit <= 5:
        chosen = fit
    price, amount = _display_price(price)
    return {
        "notice_ord": notice_ord[:10],
        "title": title[:300] or "(제목 없음)",
        "org": org[:200],
        "ntce_instt": ntce_instt[:200],
        "item": item[:200],
        "qty": qty[:100],
        "deadline": normalize_deadline(deadline),
        "price": price[:80],
        "price_num": amount,
        "region": region[:80],
        "link": link[:500],
        "delivery": delivery[:200],
        "category": category[:20],
        "keyword": keyword[:30],
        "fit": chosen,
        "note": (note or reason)[:500],
        "source": source,
        "raw_json": raw_json[:20000],
        "status": "검토",
    }


def _amount_from_text(price: str) -> int | None:
    raw = (price or "").strip().replace(",", "").replace("원", "").replace(" ", "")
    if not raw.isdigit():
        return None
    number = int(raw)
    return number or None


def _display_price(price: str) -> tuple[str, int | None]:
    amount = _amount_from_text(price)
    if amount is None:
        return (price or "").strip()[:80], None
    return f"{amount:,}원", amount


@app.exception_handler(StarletteHTTPException)
async def handle_http(_request, exc: StarletteHTTPException):
    detail = exc.detail
    if detail == "Not Found":
        detail = "요청한 주소를 찾을 수 없어요."
    return JSONResponse({"detail": detail}, status_code=exc.status_code)


@app.get("/healthz")
def healthz():
    with connect() as conn:
        conn.execute("SELECT 1")
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(INDEX)


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.get("/api/meta")
def meta():
    return {
        "ai_enabled": ai_enabled(),
        "free_shipping": FREE_SHIPPING,
        "shipping_fee": SHIPPING_FEE,
        "products": PRODUCTS,
    }


@app.post("/api/orders")
def create_order(body: OrderIn):
    subtotal, shipping, total, items = price_cart(body.items)
    order = {
        "id": new_id("AS"),
        "created_at": now_iso(),
        "client_token": clean_token(body.client_token),
        "name": body.name.strip(),
        "phone": body.phone.strip(),
        "phone_norm": norm_phone(body.phone),
        "addr": body.addr.strip(),
        "deliver_date": parse_day(body.date),
        "memo": body.memo.strip(),
        "items": items,
        "subtotal": subtotal,
        "shipping": shipping,
        "total": total,
        "status": "접수",
    }
    with connect() as conn:
        insert_order(conn, order)
    return public_order(order)


@app.get("/api/orders")
def my_orders(token: str = "", phone: str = ""):
    with connect() as conn:
        if phone.strip():
            rows = list_orders_by_phone(conn, norm_phone(phone))
        elif clean_token(token):
            rows = list_orders_by_token(conn, clean_token(token))
        else:
            raise HTTPException(status_code=400, detail="주문 조회에는 연락처나 이 브라우저의 주문 기록이 필요해요.")
    return {"orders": [public_order(row) for row in rows]}


@app.post("/api/chat")
def chat(body: ChatIn):
    phone = ""
    if body.phone.strip():
        digits = re.sub(r"\D", "", body.phone)
        if 8 <= len(digits) <= 15:
            phone = digits
    return run_chat(
        body.message,
        body.history,
        client_token=clean_token(body.client_token),
        phone=phone,
    )


@app.post("/api/admin/login")
def login(body: LoginIn):
    if not admin_configured():
        raise HTTPException(status_code=503, detail="관리자 비밀번호(ADMIN_PASSWORD)가 설정되지 않았습니다.")
    if not password_ok(body.password):
        raise HTTPException(status_code=401, detail="비밀번호가 맞지 않아요.")
    token, expires = issue_token()
    return {"token": token, "expires_at": expires}


def _require_status(value: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise HTTPException(status_code=400, detail="상태를 다시 선택해 주세요.")
    return value


admin = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])


@admin.get("/orders")
def admin_orders():
    with connect() as conn:
        rows = list_all_orders(conn)
    return {"orders": [public_order(row) for row in rows]}


@admin.patch("/orders/{order_id}")
def patch_order(order_id: str, body: StatusIn):
    status = _require_status(body.status, ORDER_STATUSES)
    with connect() as conn:
        if not update_order_status(conn, order_id, status):
            raise HTTPException(status_code=404, detail="주문을 찾을 수 없어요.")
    return {"id": order_id, "status": status}


@admin.get("/inquiries")
def admin_inquiries():
    with connect() as conn:
        rows = list_inquiries(conn)
    return {"inquiries": rows}


@admin.post("/summary")
def admin_summary():
    with connect() as conn:
        orders = list_all_orders(conn)
        inquiries = list_inquiries(conn)
    try:
        text = summarize(orders, inquiries)
    except AiDisabled as exc:
        raise HTTPException(
            status_code=409,
            detail="AI API 키가 설정되지 않아 정리할 수 없어요. AI_API_KEY를 확인해 주세요.",
        ) from exc
    except AiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"text": text}


@admin.get("/bids")
def admin_bids():
    with connect() as conn:
        rows = list_bids(conn)
        payload = {
            "bids": [bid_out(row) for row in rows],
            "last_collect_at": get_setting(conn, "last_collect_at", ""),
            "last_collect_ok": get_setting(conn, "last_collect_ok", ""),
            "last_collect_summary": get_setting(conn, "last_collect_summary", ""),
            "extra_keywords": get_setting(conn, "extra_keywords", ""),
            "core_keywords": list(CORE_KEYWORDS),
            "ai_enabled": ai_enabled(),
        }
    return payload


@admin.put("/keywords")
def put_keywords(body: KeywordsIn):
    words = split_keywords(body.extra_keywords)
    with connect() as conn:
        set_setting(conn, "extra_keywords", ",".join(words))
        return {"extra_keywords": ",".join(words), "keywords": active_keywords(conn)}


@admin.post("/bids")
def create_bid(body: BidIn):
    notice_no = body.notice_no.strip()
    if notice_no and not _NOTICE_RE.fullmatch(notice_no):
        raise HTTPException(status_code=400, detail="공고번호는 영문, 숫자, 하이픈만 쓸 수 있어요.")
    if not notice_no:
        notice_no = new_id("M")
    fields = bid_fields(
        title=body.title.strip(),
        org=body.org.strip(),
        item=body.item.strip(),
        qty=body.qty.strip(),
        deadline=body.deadline,
        price=body.price.strip(),
        region=body.region.strip(),
        link=clean_link(body.link),
        delivery=body.delivery.strip(),
        note=body.note.strip(),
        keyword="",
        source="manual",
        raw_json="",
        fit=body.fit,
    )
    with connect() as conn:
        action = save_bid(conn, notice_no, fields)
        row = conn.execute("SELECT * FROM bids WHERE notice_no = ?", (notice_no,)).fetchone()
    return {"action": action, "bid": bid_out(row)}


@admin.post("/bids/parse")
def parse_bid(body: BidTextIn):
    try:
        parsed = parse_bid_text(body.text)
    except AiDisabled as exc:
        raise HTTPException(
            status_code=409,
            detail="AI API 키가 없습니다. 아래 항목으로 직접 입력해 주세요.",
        ) from exc
    except AiError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"{exc} 아래 항목으로 직접 저장해 주세요.",
        ) from exc
    fit_raw = parsed.get("fit")
    try:
        fit = int(fit_raw)
    except (TypeError, ValueError):
        fit = None
    notice_no = guess_notice_no(body.text, _text(parsed.get("notice_no"), 40))
    link = _text(parsed.get("link"), 500)
    if link and not (link.startswith("https://") or link.startswith("http://")):
        link = ""
    fields = bid_fields(
        title=_text(parsed.get("title"), 300) or "붙여넣은 공고",
        org=_text(parsed.get("org"), 200),
        item=_text(parsed.get("item"), 200),
        qty=_text(parsed.get("qty"), 100),
        deadline=_text(parsed.get("deadline"), 40),
        price=_text(parsed.get("price"), 80),
        region=_text(parsed.get("region"), 80),
        link=link,
        delivery=_text(parsed.get("delivery"), 200),
        note=_text(parsed.get("note"), 500),
        keyword="붙여넣기",
        source="manual",
        raw_json=body.text[:8000],
        fit=fit,
        category="직접",
    )
    with connect() as conn:
        action = save_bid(conn, notice_no, fields)
        row = conn.execute("SELECT * FROM bids WHERE notice_no = ?", (notice_no,)).fetchone()
    return {"action": action, "bid": bid_out(row)}


@admin.patch("/bids/{notice_no}")
def patch_bid(notice_no: str, body: StatusIn):
    if not _NOTICE_RE.fullmatch(notice_no):
        raise HTTPException(status_code=400, detail="공고번호를 확인해 주세요.")
    status = _require_status(body.status, BID_STATUSES)
    with connect() as conn:
        if not update_bid_status(conn, notice_no, status):
            raise HTTPException(status_code=404, detail="공고를 찾을 수 없어요.")
    return {"notice_no": notice_no, "status": status}


app.include_router(admin)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
