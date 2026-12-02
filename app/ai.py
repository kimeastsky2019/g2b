"""OpenAI Chat Completions 호환 API. AI_API_KEY 가 없으면 호출하지 않습니다."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from app.config import (
    FREE_SHIPPING,
    INQUIRY_CATEGORIES,
    SHIPPING_FEE,
    ai_api_key,
    ai_base_url,
    ai_enabled,
    ai_model,
)
from app.db import connect, insert_inquiry, list_orders_by_phone, list_orders_by_token, new_id, now_iso
from app.products import BY_ID, PRODUCTS

logger = logging.getLogger(__name__)


class AiDisabled(Exception):
    pass


class AiError(Exception):
    pass


def _save_inquiry(category: str, summary: str, contact: str, source: str) -> dict[str, Any]:
    if category not in INQUIRY_CATEGORIES:
        category = "기타"
    inquiry = {
        "id": new_id("Q"),
        "created_at": now_iso(),
        "category": category,
        "summary": (summary or "").strip()[:500],
        "contact": (contact or "").strip()[:60],
        "source": source,
    }
    with connect() as conn:
        insert_inquiry(conn, inquiry)
    return inquiry


def _post(body: dict[str, Any]) -> dict[str, Any]:
    key = ai_api_key()
    if not key:
        raise AiDisabled()
    url = ai_base_url() + "/chat/completions"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    try:
        with httpx.Client(timeout=40) as client:
            response = client.post(url, headers=headers, json=body)
            if response.status_code == 400 and "response_format" in body:
                retry = dict(body)
                retry.pop("response_format", None)
                response = client.post(url, headers=headers, json=retry)
    except httpx.HTTPError as exc:
        logger.warning("AI 연결 실패: %s", type(exc).__name__)
        raise AiError("AI 서비스에 연결하지 못했습니다.") from exc
    if response.status_code >= 400:
        logger.warning("AI HTTP %s", response.status_code)
        raise AiError("AI 응답을 받지 못했습니다.")
    try:
        return response.json()
    except json.JSONDecodeError as exc:
        raise AiError("AI 응답 형식이 올바르지 않습니다.") from exc


def _message_text(payload: dict[str, Any]) -> str:
    try:
        message = payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AiError("AI 응답 형식이 올바르지 않습니다.") from exc
    content = message.get("content") or ""
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content).strip()


def extract_json(text: str) -> dict[str, Any]:
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?", "", raw, flags=re.IGNORECASE).strip()
        raw = re.sub(r"```$", "", raw).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end < start:
        raise AiError("AI가 공고 항목을 JSON으로 돌려주지 않았습니다.")
    try:
        value = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        raise AiError("AI가 돌려준 공고 항목을 읽지 못했습니다.") from exc
    if not isinstance(value, dict):
        raise AiError("AI가 공고 항목을 객체로 돌려주지 않았습니다.")
    return value


def clean_history(history: list[Any]) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    if not isinstance(history, list):
        return cleaned
    for item in history[-12:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in {"user", "assistant"} or not isinstance(content, str):
            continue
        content = content.strip()[:2000]
        if content:
            cleaned.append({"role": role, "content": content})
    return cleaned


def _system_prompt() -> str:
    catalog = " / ".join(f"{item['id']}={item['name']} {item['price']}원({item['desc']})" for item in PRODUCTS)
    return (
        '너는 콩나물·숙주 산지직송몰 "아삭농원"의 AI 상담원 "아삭이"야. '
        "한국어로 짧고 친절하게(3~5문장) 답해.\n"
        f"상품: {catalog}.\n"
        f"배송: 오후 2시 전 주문 당일 출고, {FREE_SHIPPING}원 이상 무료, 미만 {SHIPPING_FEE}원. "
        "콩나물 냉장 3~4일, 숙주 2~3일.\n"
        "업소 대량·정기배송, 반품·교환, 품질 불만, 사람 상담 요청은 반드시 log_inquiry 도구로 접수하고 "
        "접수번호를 알려줘. 연락처가 없으면 먼저 물어봐.\n"
        "고객이 담아 달라고 하면 add_to_cart를 써. 주문 상태 질문엔 my_orders를 써. "
        "모르는 건 지어내지 말고 log_inquiry로 사람 담당자에게 넘겨. 결제정보·카드번호는 절대 받지 마."
    )


_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_products",
            "description": "판매 중인 상품 목록과 가격",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_to_cart",
            "description": "상품을 장바구니에 담는다",
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "enum": [item["id"] for item in PRODUCTS]},
                    "qty": {"type": "integer", "minimum": 1, "maximum": 50},
                },
                "required": ["id", "qty"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "my_orders",
            "description": "이 고객의 주문 내역과 상태",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "log_inquiry",
            "description": "상담 건을 관리자에게 접수한다",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": list(INQUIRY_CATEGORIES)},
                    "summary": {"type": "string"},
                    "contact": {"type": "string"},
                },
                "required": ["category", "summary"],
            },
        },
    },
]


def _tool_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _run_tool(
    name: str,
    args: dict[str, Any],
    *,
    client_token: str,
    phone: str,
    actions: list[dict[str, Any]],
) -> tuple[dict[str, Any], str | None]:
    if name == "list_products":
        return {
            "products": [
                {"id": item["id"], "name": item["name"], "price": item["price"], "desc": item["desc"]}
                for item in PRODUCTS
            ]
        }, None
    if name == "add_to_cart":
        product_id = str(args.get("id") or "")
        try:
            qty = int(args.get("qty") or 0)
        except (TypeError, ValueError):
            qty = 0
        if product_id not in BY_ID or qty < 1 or qty > 50:
            return {"error": "없는 상품이거나 수량이 맞지 않습니다."}, None
        actions.append({"type": "add_to_cart", "id": product_id, "qty": qty})
        product = BY_ID[product_id]
        return {"id": product_id, "name": product["name"], "qty": qty, "price": product["price"]}, None
    if name == "my_orders":
        with connect() as conn:
            if client_token:
                rows = list_orders_by_token(conn, client_token)
            elif phone:
                rows = list_orders_by_phone(conn, phone)
            else:
                rows = []
        return {
            "orders": [
                {
                    "id": row["id"],
                    "date": row["deliver_date"],
                    "total": row["total"],
                    "status": row["status"],
                    "items": row["items"],
                }
                for row in rows[:20]
            ]
        }, None
    if name == "log_inquiry":
        inquiry = _save_inquiry(
            str(args.get("category") or "기타"),
            str(args.get("summary") or ""),
            str(args.get("contact") or phone or ""),
            "chat",
        )
        return {"접수번호": inquiry["id"]}, inquiry["id"]
    return {"error": "지원하지 않는 도구입니다."}, None


def _loop(message: str, history: list[dict[str, str]], *, client_token: str, phone: str) -> tuple[str, list[dict[str, Any]], str | None]:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _system_prompt()},
        *history,
        {"role": "user", "content": message},
    ]
    actions: list[dict[str, Any]] = []
    inquiry_id = None
    for _ in range(4):
        payload = _post({"model": ai_model(), "temperature": 0.3, "messages": messages, "tools": _TOOLS})
        try:
            assistant = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AiError("AI 응답 형식이 올바르지 않습니다.") from exc
        tool_calls = assistant.get("tool_calls") or []
        if not tool_calls:
            content = assistant.get("content") or ""
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
            return str(content).strip(), actions, inquiry_id
        messages.append(
            {
                "role": "assistant",
                "content": assistant.get("content") or "",
                "tool_calls": tool_calls,
            }
        )
        for call in tool_calls:
            function = call.get("function") or {}
            result, logged = _run_tool(
                str(function.get("name") or ""),
                _tool_args(function.get("arguments")),
                client_token=client_token,
                phone=phone,
                actions=actions,
            )
            if logged:
                inquiry_id = logged
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id") or "",
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )
    return "답변을 마무리하지 못했어요. 다시 한번 물어봐 주세요.", actions, inquiry_id


def run_chat(
    message: str,
    history: list[Any],
    *,
    client_token: str,
    phone: str,
) -> dict[str, Any]:
    text = message.strip()
    if not ai_enabled():
        inquiry = _save_inquiry("기타", text, phone, "chat")
        return {
            "reply": (
                f"지금은 AI 상담을 쓸 수 없어 문의로 접수했어요. 접수번호 {inquiry['id']}. "
                "담당자가 확인한 뒤 연락드릴게요."
            ),
            "ai": False,
            "inquiry_id": inquiry["id"],
            "actions": [],
        }
    try:
        reply, actions, inquiry_id = _loop(text, clean_history(history), client_token=client_token, phone=phone)
    except (AiError, AiDisabled):
        inquiry = _save_inquiry("기타", text, phone, "chat")
        return {
            "reply": f"답변을 가져오지 못해 문의로 접수했어요. 접수번호 {inquiry['id']}.",
            "ai": False,
            "inquiry_id": inquiry["id"],
            "actions": [],
        }
    if not reply:
        reply = "무엇을 도와드릴까요? 상품, 보관, 주문, 대량주문 중에 궁금한 점을 적어 주세요."
    return {"reply": reply, "ai": True, "inquiry_id": inquiry_id, "actions": actions}


def parse_bid_text(text: str) -> dict[str, Any]:
    if not ai_enabled():
        raise AiDisabled()
    prompt = (
        "아래 입찰 공고문에서 정보를 뽑아 JSON 객체 하나만 출력해. "
        "키: notice_no, title, org, item, qty, deadline, price, delivery, region, link, fit, note.\n"
        "notice_no는 입찰공고번호(없으면 \"\"), title은 공고명, org는 발주기관, "
        "item은 콩나물·숙주 관련 품목, qty는 수량·규격, "
        'deadline은 입찰마감 YYYY-MM-DDTHH:MM(모르면 ""), '
        'price는 추정·기초가격 문자열(모르면 ""), delivery는 납품 기간·장소, region은 지역, '
        'link는 https 공고 URL(없으면 ""), fit은 1~5 정수(콩나물·숙주 생산자 참여 적합도), '
        "note는 판단 근거 한 문장. 공고문에 없는 값은 지어내지 말고 \"\".\n공고문:\n"
        + text.strip()[:8000]
    )
    payload = _post(
        {
            "model": ai_model(),
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
        }
    )
    return extract_json(_message_text(payload))


def summarize(orders: list[dict[str, Any]], inquiries: list[dict[str, Any]]) -> str:
    if not ai_enabled():
        raise AiDisabled()
    order_view = [
        {
            "id": row["id"],
            "at": row["created_at"],
            "name": row["name"],
            "items": row["items"],
            "total": row["total"],
            "status": row["status"],
            "date": row["deliver_date"],
        }
        for row in orders[:60]
    ]
    inquiry_view = [
        {
            "id": row["id"],
            "at": row["created_at"],
            "category": row["category"],
            "summary": row["summary"],
            "contact": row["contact"],
        }
        for row in inquiries[:60]
    ]
    prompt = (
        "콩나물·숙주 쇼핑몰 운영자용으로 아래 데이터를 한국어로 정리해. "
        "1) 오늘 처리할 일(출고·입금확인) 2) 문의 유형별 요약과 답변 초안 "
        "3) 단골·대량 고객 관리 제안. 간결한 목록으로.\n"
        f"주문: {json.dumps(order_view, ensure_ascii=False)}\n"
        f"문의: {json.dumps(inquiry_view, ensure_ascii=False)}"
    )
    payload = _post(
        {
            "model": ai_model(),
            "temperature": 0.2,
            "messages": [{"role": "user", "content": prompt}],
        }
    )
    text = _message_text(payload)
    if not text:
        raise AiError("AI가 빈 정리를 돌려줬습니다.")
    return text
