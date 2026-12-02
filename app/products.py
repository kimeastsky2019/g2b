"""판매 상품. 프로토타입과 같은 예시 가격입니다."""

from __future__ import annotations

PRODUCTS: list[dict] = [
    {
        "id": "kn300",
        "group": "home",
        "kind": "kong",
        "name": "국산 콩나물 300g",
        "desc": "1~2인 국·무침 한 번 분량",
        "price": 1900,
        "tag": "베스트",
    },
    {
        "id": "kn1k",
        "group": "home",
        "kind": "kong",
        "name": "국산 콩나물 1kg",
        "desc": "김장철·대가족 반찬용",
        "price": 4500,
        "tag": "",
    },
    {
        "id": "sj300",
        "group": "home",
        "kind": "sukju",
        "name": "녹두 숙주 300g",
        "desc": "쌀국수·볶음 한 접시",
        "price": 1800,
        "tag": "",
    },
    {
        "id": "sj1k",
        "group": "home",
        "kind": "sukju",
        "name": "녹두 숙주 1kg",
        "desc": "전·만두소 넉넉히",
        "price": 4200,
        "tag": "",
    },
    {
        "id": "set",
        "group": "set",
        "kind": "kong",
        "name": "반반 세트",
        "desc": "콩나물 500g + 숙주 500g",
        "price": 4300,
        "tag": "추천",
    },
    {
        "id": "biz4",
        "group": "biz",
        "kind": "kong",
        "name": "업소용 콩나물 4kg",
        "desc": "식당·급식용 박스, 매일 정기배송 가능",
        "price": 12000,
        "tag": "",
    },
    {
        "id": "biz4s",
        "group": "biz",
        "kind": "sukju",
        "name": "업소용 숙주 4kg",
        "desc": "쌀국수·중식당용 박스",
        "price": 11000,
        "tag": "",
    },
]

BY_ID = {item["id"]: item for item in PRODUCTS}
