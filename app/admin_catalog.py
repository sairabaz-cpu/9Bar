import asyncio
import hashlib
import hmac
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.delivery_client import DeliveryClient, DeliveryAPIError
from app.delivery_service import (
    extract_delivery_order_result,
    find_delivery_order_in_list,
    normalize_delivery_catalog,
)
from app.order_store import (
    ALLOWED_ORDER_TYPES,
    ALLOWED_STATUSES,
    get_attempt,
    list_attempts,
    update_attempt,
)
from app.rate_limit import SlidingWindowLimiter
from app.resto_client import RestoClient, RestoAPIError

router = APIRouter()
SESSION_COOKIE = "9bar_admin_session"
SESSION_TTL = 12 * 60 * 60
UNCATEGORIZED_ID = "__uncategorized__"
UNCATEGORIZED_NAME = "Без категории"

login_failures = SlidingWindowLimiter(limit=5, window_seconds=15 * 60)


def _db_path() -> Path:
    # Set ADMIN_DB_PATH to a file on the persistent Bothost volume.
    return Path(os.getenv("ADMIN_DB_PATH", "./data/9bar_admin.sqlite3"))


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("""
        CREATE TABLE IF NOT EXISTS product_visibility (
            product_uuid TEXT PRIMARY KEY,
            visible INTEGER NOT NULL DEFAULT 0
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS category_visibility (
            category_uuid TEXT PRIMARY KEY,
            visible INTEGER NOT NULL DEFAULT 1
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS category_order (
            category_uuid TEXT PRIMARY KEY,
            position INTEGER NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS delivery_hidden_products (
            product_uuid TEXT PRIMARY KEY
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS delivery_hidden_groups (
            group_uuid TEXT PRIMARY KEY
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS delivery_group_order (
            group_uuid TEXT PRIMARY KEY,
            position INTEGER NOT NULL
        )
    """)
    db.commit()
    return db


def _session_secret() -> bytes:
    secret = os.getenv("ADMIN_SESSION_SECRET") or settings.app_secret
    if not secret:
        raise HTTPException(
            status_code=503,
            detail="Настройте ADMIN_SESSION_SECRET в переменных окружения Bothost",
        )
    return secret.encode("utf-8")


def _make_session() -> str:
    expires = str(int(time.time()) + SESSION_TTL)
    signature = hmac.new(_session_secret(), expires.encode(), hashlib.sha256).hexdigest()
    return f"{expires}.{signature}"


def _valid_session(request: Request) -> bool:
    value = request.cookies.get(SESSION_COOKIE, "")
    try:
        expires, signature = value.split(".", 1)
        if int(expires) < int(time.time()):
            return False
        expected = hmac.new(
            _session_secret(), expires.encode(), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(signature, expected)
    except (ValueError, HTTPException):
        return False


def require_admin(request: Request) -> None:
    if not _valid_session(request):
        raise HTTPException(status_code=401, detail="Требуется вход администратора")


def _rate_limit_key(request: Request, prefix: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{prefix}:{host}"


def _delivery_client():
    try:
        return DeliveryClient()
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc)
        )


def _require_resto_enabled() -> None:
    if not settings.resto_enabled:
        raise HTTPException(
            status_code=503,
            detail="Самовывоз (Resto) временно отключён",
        )


@router.get("/admin/api/resto/stores")
async def resto_stores(request: Request):
    require_admin(request)
    _require_resto_enabled()
    if not settings.resto_api_token:
        raise HTTPException(status_code=503, detail="RESTO_API_TOKEN не настроен")
    try:
        return await RestoClient().stores()
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/admin/api/delivery/stores")
async def delivery_stores(request: Request):
    require_admin(request)

    try:
        return await _delivery_client().stores()
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )


@router.get("/admin/api/delivery/menu")
async def delivery_menu(request: Request):
    require_admin(request)

    if not settings.delivery_store_uuid:
        raise HTTPException(
            status_code=503,
            detail="DELIVERY_STORE_UUID не настроен"
        )

    try:
        return await _delivery_client().menu(
            settings.delivery_store_uuid
        )
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )


@router.get("/admin/api/delivery/groups")
async def delivery_groups(request: Request):
    require_admin(request)

    if not settings.delivery_store_uuid:
        raise HTTPException(
            status_code=503,
            detail="DELIVERY_STORE_UUID не настроен"
        )

    try:
        return await _delivery_client().groups(
            settings.delivery_store_uuid
        )
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )


@router.get("/admin/api/delivery/catalog")
async def delivery_catalog(request: Request):
    require_admin(request)

    if not settings.delivery_store_uuid:
        raise HTTPException(
            status_code=503,
            detail="DELIVERY_STORE_UUID не настроен",
        )

    delivery = _delivery_client()
    try:
        menu_raw, groups_raw = await asyncio.gather(
            delivery.menu(settings.delivery_store_uuid),
            delivery.groups(settings.delivery_store_uuid),
        )
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        )

    catalog = normalize_delivery_catalog(menu_raw, groups_raw)
    return _delivery_catalog_view(catalog)


@router.get("/admin/api/delivery/orders")
async def delivery_orders(
    request: Request,
    client_uuid: str | None = None,
):
    require_admin(request)

    try:
        return await _delivery_client().orders(client_uuid=client_uuid)
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )


@router.get("/admin/api/delivery/orders/{order_uuid}")
async def delivery_order(order_uuid: UUID, request: Request):
    require_admin(request)

    try:
        return await _delivery_client().order(str(order_uuid))
    except DeliveryAPIError as exc:
        if exc.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail="Заказ не найден в Delivery API",
            )
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )


@router.patch("/admin/api/delivery/orders/{order_uuid}/cancel")
async def cancel_delivery_order(order_uuid: UUID, request: Request):
    require_admin(request)

    try:
        return await _delivery_client().cancel_order(str(order_uuid))
    except DeliveryAPIError as exc:
        if exc.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail="Заказ не найден в Delivery API",
            )
        if exc.status_code == 409:
            raise HTTPException(status_code=409, detail=str(exc))
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )


@router.get("/admin/api/orders")
async def admin_orders(
    request: Request,
    status: str | None = None,
    order_type: str | None = None,
    limit: int = 100,
):
    require_admin(request)
    if status is not None and status not in ALLOWED_STATUSES:
        raise HTTPException(status_code=422, detail="Недопустимый статус заказа")
    if order_type is not None and order_type not in ALLOWED_ORDER_TYPES:
        raise HTTPException(status_code=422, detail="Недопустимый тип заказа")
    try:
        attempts = list_attempts(
            status=status,
            limit=limit,
            order_type=order_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"orders": attempts}


@router.post("/admin/api/orders/{order_uuid}/reconcile")
async def reconcile_order(order_uuid: UUID, request: Request):
    require_admin(request)

    attempt = get_attempt(str(order_uuid))
    if not attempt:
        raise HTTPException(status_code=404, detail="Заказ не найден в журнале")
    if attempt["status"] == "sent":
        return {
            "order": attempt,
            "message": "Заказ уже отмечен как отправленный.",
        }

    if attempt.get("order_type") == "delivery":
        delivery = _delivery_client()
        known_external_uuid = attempt.get("external_uuid")
        candidate_uuid = known_external_uuid or str(order_uuid)
        try:
            result = await delivery.order(candidate_uuid)
        except DeliveryAPIError as exc:
            if exc.status_code != 404:
                raise HTTPException(status_code=502, detail=str(exc))
            if known_external_uuid:
                raise HTTPException(
                    status_code=409,
                    detail="Заказ не найден в Delivery API. Статус не изменён.",
                )
            # Заказ создаётся без order.uuid, поэтому при неоднозначной
            # отправке ищем его в списке по внутреннему маркеру в комментарии.
            try:
                orders_result = await delivery.orders()
            except DeliveryAPIError as list_exc:
                raise HTTPException(status_code=502, detail=str(list_exc))
            found_order = find_delivery_order_in_list(
                orders_result, str(order_uuid)
            )
            if not found_order:
                raise HTTPException(
                    status_code=409,
                    detail="Заказ не найден в Delivery API. Статус не изменён.",
                )
            result = {"order": found_order}

        external_uuid, external_number, _, _ = extract_delivery_order_result(result)
        update_attempt(
            str(order_uuid),
            "sent",
            external_uuid=external_uuid or candidate_uuid,
            external_number=external_number,
        )
        return {
            "order": get_attempt(str(order_uuid)),
            "message": "Заказ найден в Delivery API, статус обновлён на sent.",
        }

    _require_resto_enabled()
    if not settings.store_uuid:
        raise HTTPException(status_code=503, detail="RESTO_STORE_UUID не настроен")

    if not settings.resto_api_token:
        raise HTTPException(status_code=503, detail="RESTO_API_TOKEN не настроен")

    try:
        result = await RestoClient().get_order(settings.store_uuid, str(order_uuid))
    except RestoAPIError as exc:
        if exc.status_code == 404:
            raise HTTPException(
                status_code=409,
                detail="Заказ не найден в «Мой Ресторан». Статус не изменён.",
            )
        raise HTTPException(status_code=502, detail=str(exc))

    external_uuid = None
    external_number = None
    if isinstance(result, dict):
        external_uuid = result.get("uuid") or result.get("id")
        external_number = result.get("number")

    update_attempt(
        str(order_uuid),
        "sent",
        external_uuid=external_uuid,
        external_number=external_number,
    )
    return {
        "order": get_attempt(str(order_uuid)),
        "message": "Заказ найден в «Мой Ресторан», статус обновлён на sent.",
    }


class LoginBody(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class CatalogSettingsBody(BaseModel):
    visible_products: list[str] = Field(default_factory=list, max_length=5000)
    hidden_categories: list[str] = Field(default_factory=list, max_length=5000)
    category_order: list[str] = Field(default_factory=list, max_length=5000)


class DeliveryCatalogSettingsBody(BaseModel):
    hidden_groups: list[str] = Field(default_factory=list, max_length=5000)
    hidden_products: list[str] = Field(default_factory=list, max_length=5000)
    group_order: list[str] = Field(default_factory=list, max_length=5000)


def _category_ids(item: dict[str, Any]) -> list[str]:
    result = []
    parent = item.get("parentUuid")
    if parent:
        result.append(str(parent))
    parents = item.get("parents") or []
    if isinstance(parents, list):
        for value in parents:
            if isinstance(value, dict):
                value = value.get("uuid") or value.get("id")
            if value:
                value = str(value)
                if value not in result:
                    result.append(value)
    return result


def _resolve_category_id(item: dict[str, Any], group_ids: set[str]) -> str | None:
    """Выбирает категорию так же, как Mini App: parentUuid, затем ближайший родитель."""
    parent = item.get("parentUuid")
    if parent and str(parent) in group_ids:
        return str(parent)
    for value in reversed(_category_ids(item)):
        if value in group_ids:
            return value
    return None


def _product_view(product: dict[str, Any]) -> dict[str, Any]:
    return {
        "uuid": str(product.get("uuid")),
        "name": product.get("name") or product.get("fullname") or "Без названия",
        "fullname": product.get("fullname") or product.get("name") or "",
        "price": product.get("price"),
        "measure_name": product.get("measure_name"),
    }


def _catalog_groups(raw: list[dict[str, Any]]) -> tuple[list[dict], list[dict]]:
    groups = [
        x for x in raw
        if isinstance(x, dict) and x.get("group") is True and x.get("uuid")
    ]
    products = [
        x for x in raw
        if isinstance(x, dict)
        and x.get("group") is not True
        and x.get("uuid")
        and x.get("allowToSell") is not False
        and x.get("isUnavailable") is not True
    ]
    group_ids = {str(x.get("uuid")) for x in groups}
    buckets: dict[str, list[dict]] = {gid: [] for gid in group_ids}
    uncategorized = []

    for product in products:
        category_id = _resolve_category_id(product, group_ids)
        if category_id:
            buckets[category_id].append(product)
        else:
            uncategorized.append(product)

    categories = []
    for group in groups:
        gid = str(group.get("uuid"))
        categories.append({
            "uuid": gid,
            "name": group.get("name") or group.get("fullname") or "Категория",
            "products": [_product_view(p) for p in buckets.get(gid, [])],
        })

    # Products without a recognized parent category remain manageable.
    if uncategorized:
        categories.append({
            "uuid": UNCATEGORIZED_ID,
            "name": UNCATEGORIZED_NAME,
            "products": [_product_view(p) for p in uncategorized],
        })
    return categories, products


def _load_settings() -> tuple[set[str], set[str], dict[str, int]]:
    with _connect() as db:
        visible_products = {
            row["product_uuid"] for row in
            db.execute("SELECT product_uuid FROM product_visibility WHERE visible=1")
        }
        hidden_categories = {
            row["category_uuid"] for row in
            db.execute("SELECT category_uuid FROM category_visibility WHERE visible=0")
        }
        order = {
            row["category_uuid"]: row["position"] for row in
            db.execute("SELECT category_uuid, position FROM category_order")
        }
    return visible_products, hidden_categories, order


def _load_delivery_settings() -> tuple[set[str], set[str], dict[str, int]]:
    with _connect() as db:
        hidden_products = {
            row["product_uuid"] for row in
            db.execute("SELECT product_uuid FROM delivery_hidden_products")
        }
        hidden_groups = {
            row["group_uuid"] for row in
            db.execute("SELECT group_uuid FROM delivery_hidden_groups")
        }
        order = {
            row["group_uuid"]: row["position"] for row in
            db.execute("SELECT group_uuid, position FROM delivery_group_order")
        }
    return hidden_products, hidden_groups, order


def _sort_delivery_groups(
    groups: list[dict[str, Any]],
    order: dict[str, int],
) -> list[dict[str, Any]]:
    indexed = list(enumerate(groups))
    indexed.sort(
        key=lambda pair: (
            order.get(str(pair[1].get("uuid")), 10**9),
            pair[0],
        )
    )
    return [group for _, group in indexed]


def _delivery_catalog_view(raw: list[dict[str, Any]]) -> dict[str, Any]:
    """Каталог Delivery API для админки: все доступные группы и товары."""
    hidden_products, hidden_groups, order = _load_delivery_settings()
    items = [item for item in (raw or []) if isinstance(item, dict)]
    categories: list[dict[str, Any]] = []
    by_uuid: dict[str, dict[str, Any]] = {}

    for item in items:
        if item.get("group") is not True or not item.get("uuid"):
            continue
        group_uuid = str(item["uuid"])
        category = {
            "uuid": group_uuid,
            "name": item.get("name") or item.get("fullname") or "Категория",
            "visible": group_uuid not in hidden_groups,
            "products": [],
        }
        categories.append(category)
        by_uuid[group_uuid] = category

    for item in items:
        if item.get("group") is True or not item.get("uuid"):
            continue
        product_uuid = str(item["uuid"])
        category = by_uuid.get(str(item.get("parentUuid") or ""))
        if not category:
            continue
        category["products"].append({
            "uuid": product_uuid,
            "name": item.get("name") or item.get("fullname") or "Товар",
            "price": item.get("price"),
            "visible": product_uuid not in hidden_products,
        })

    return {"categories": _sort_delivery_groups(categories, order)}


def filter_delivery_catalog(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Скрывает группы и товары, отмеченные администратором, и применяет порядок групп."""
    hidden_products, hidden_groups, order = _load_delivery_settings()
    items = [item for item in (raw or []) if isinstance(item, dict)]

    groups = [
        item for item in items
        if item.get("group") is True
        and item.get("uuid")
        and str(item["uuid"]) not in hidden_groups
    ]
    group_ids = {str(group["uuid"]) for group in groups}

    products = []
    for item in items:
        if item.get("group") is True or not item.get("uuid"):
            continue
        product_uuid = str(item["uuid"])
        if product_uuid in hidden_products:
            continue
        if str(item.get("parentUuid") or "") not in group_ids:
            continue
        products.append(item)

    return [*_sort_delivery_groups(groups, order), *products]


@router.get("/admin", response_class=HTMLResponse)
async def admin_page():
    return HTMLResponse(ADMIN_HTML)


@router.post("/admin/api/login")
async def admin_login(body: LoginBody, request: Request, response: Response):
    configured = os.getenv("ADMIN_PASSWORD", "")
    if not configured:
        raise HTTPException(
            status_code=503,
            detail="Настройте ADMIN_PASSWORD в переменных окружения Bothost",
        )

    key = _rate_limit_key(request, "login")
    allowed, retry_after = login_failures.check(key)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Слишком много неудачных попыток входа. Повторите попытку позже.",
            headers={"Retry-After": str(retry_after)},
        )

    if not hmac.compare_digest(body.password, configured):
        login_failures.record(key)
        raise HTTPException(status_code=401, detail="Неверный пароль")

    login_failures.reset(key)
    response.set_cookie(
        SESSION_COOKIE,
        _make_session(),
        max_age=SESSION_TTL,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/admin",
    )
    return {"ok": True}


@router.post("/admin/api/logout")
async def admin_logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/admin")
    return {"ok": True}


@router.get("/admin/api/catalog")
async def admin_catalog(request: Request):
    require_admin(request)
    _require_resto_enabled()
    if not settings.store_uuid:
        raise HTTPException(status_code=503, detail="RESTO_STORE_UUID не настроен")
    if not settings.resto_api_token:
        raise HTTPException(status_code=503, detail="RESTO_API_TOKEN не настроен")
    try:
        raw = await RestoClient().menu(settings.store_uuid)
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    categories, _ = _catalog_groups(raw or [])
    visible_products, hidden_categories, order = _load_settings()

    for category in categories:
        category["visible"] = category["uuid"] not in hidden_categories
        category["products"] = [
            {**p, "visible": p["uuid"] in visible_products}
            for p in category["products"]
        ]
    categories.sort(
        key=lambda c: (order.get(c["uuid"], 10**9), c["name"].casefold())
    )
    return {"categories": categories}


@router.put("/admin/api/catalog")
async def save_catalog_settings(body: CatalogSettingsBody, request: Request):
    require_admin(request)
    _require_resto_enabled()
    with _connect() as db:
        db.execute("DELETE FROM product_visibility")
        db.executemany(
            "INSERT INTO product_visibility(product_uuid, visible) VALUES (?, 1)",
            [(str(uuid),) for uuid in set(body.visible_products)],
        )
        db.execute("DELETE FROM category_visibility")
        db.executemany(
            "INSERT INTO category_visibility(category_uuid, visible) VALUES (?, 0)",
            [(str(uuid),) for uuid in set(body.hidden_categories)],
        )
        db.execute("DELETE FROM category_order")
        db.executemany(
            "INSERT INTO category_order(category_uuid, position) VALUES (?, ?)",
            [(str(uuid), i) for i, uuid in enumerate(body.category_order)],
        )
        db.commit()
    return {"ok": True}


@router.put("/admin/api/delivery/catalog")
async def save_delivery_catalog_settings(
    body: DeliveryCatalogSettingsBody,
    request: Request,
):
    require_admin(request)
    with _connect() as db:
        db.execute("DELETE FROM delivery_hidden_groups")
        db.executemany(
            "INSERT INTO delivery_hidden_groups(group_uuid) VALUES (?)",
            [(str(group_uuid),) for group_uuid in dict.fromkeys(body.hidden_groups)],
        )
        db.execute("DELETE FROM delivery_hidden_products")
        db.executemany(
            "INSERT INTO delivery_hidden_products(product_uuid) VALUES (?)",
            [(str(product_uuid),) for product_uuid in dict.fromkeys(body.hidden_products)],
        )
        db.execute("DELETE FROM delivery_group_order")
        db.executemany(
            "INSERT INTO delivery_group_order(group_uuid, position) VALUES (?, ?)",
            [
                (str(group_uuid), position)
                for position, group_uuid in enumerate(dict.fromkeys(body.group_order))
            ],
        )
        db.commit()
    return {"ok": True}


def filter_public_catalog(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only explicitly selected products are returned to the customer Mini App."""
    visible_products, hidden_categories, order = _load_settings()
    if not visible_products:
        return []

    raw_items = [x for x in raw if isinstance(x, dict)]
    groups = {
        str(x.get("uuid")): x for x in raw_items
        if x.get("group") is True and x.get("uuid")
    }
    group_ids = set(groups)
    selected_groups: set[str] = set()
    visible_items: list[dict[str, Any]] = []

    for item in raw_items:
        if item.get("group") is True:
            continue
        uuid = str(item.get("uuid") or "")
        if not uuid or uuid not in visible_products:
            continue
        if item.get("allowToSell") is False or item.get("isUnavailable") is True:
            continue
        category_path = _category_ids(item)
        if any(cid in hidden_categories for cid in category_path):
            continue

        category_id = _resolve_category_id(item, group_ids)
        output_item = item
        if category_id is None:
            if UNCATEGORIZED_ID in hidden_categories:
                continue
            category_id = UNCATEGORIZED_ID
            output_item = {**item, "parentUuid": UNCATEGORIZED_ID}

        selected_groups.add(category_id)
        visible_items.append(output_item)

    result_groups: list[dict[str, Any]] = [
        group for gid, group in groups.items() if gid in selected_groups
    ]
    if UNCATEGORIZED_ID in selected_groups:
        result_groups.append({
            "uuid": UNCATEGORIZED_ID,
            "name": UNCATEGORIZED_NAME,
            "group": True,
        })

    result_groups.sort(
        key=lambda group: (
            order.get(str(group.get("uuid")), 10**9),
            str(group.get("name") or group.get("fullname") or "").casefold(),
        )
    )
    return [*result_groups, *visible_items]


ADMIN_HTML = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>9Bar — админ-панель</title>
<style>
:root{font-family:Arial,sans-serif;color:#171717;background:#f5f5f5}
*{box-sizing:border-box}body{margin:0;padding:20px}
.wrap{max-width:850px;margin:auto}.card{background:#fff;border:1px solid #ddd;border-radius:12px;padding:18px;margin:12px 0}
h1{font-size:24px;margin:4px 0 16px}h2{font-size:18px;margin:0 0 10px}
input,button,select{font:inherit}input[type=password],input[type=search]{width:100%;padding:12px;border:1px solid #bbb;border-radius:8px;margin:8px 0}
select{padding:10px;border:1px solid #bbb;border-radius:8px;background:#fff}
button{border:0;border-radius:8px;padding:10px 14px;background:#171717;color:white;cursor:pointer}
button.secondary{background:#e9e9e9;color:#171717}button:disabled{opacity:.5;cursor:default}
.row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.row .grow{flex:1;min-width:180px}
.tabs{display:flex;gap:8px;margin:12px 0;flex-wrap:wrap}
.tab{background:#e9e9e9;color:#171717}.tab.active{background:#171717;color:#fff}
.category{border:1px solid #ddd;border-radius:10px;margin:12px 0;background:white;overflow:hidden}
.cathead{padding:14px;background:#eee;display:flex;align-items:center;gap:10px}
.products{padding:4px 14px}.product{display:flex;gap:12px;align-items:center;padding:12px 0;border-bottom:1px solid #eee}
.product:last-child{border:0}.product .name{flex:1}.muted{color:#666;font-size:13px;line-height:1.45}
.actions{display:flex;gap:8px;flex-wrap:wrap}.status{margin:10px 0;color:#176b32;min-height:20px;line-height:1.45}
.hidden{display:none!important}.price{white-space:nowrap}
.json-output{white-space:pre-wrap;word-break:break-word;max-height:480px;overflow:auto;background:#f5f5f5;border:1px solid #e3e3e3;border-radius:8px;padding:12px;font-size:12px;line-height:1.45;margin:10px 0 0}
.order{border:1px solid #ddd;border-radius:10px;margin:10px 0;padding:12px;background:#fff}
.order-head{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.order-head b{font-size:12px;word-break:break-all;flex:1;min-width:180px}
.badge{border-radius:20px;padding:4px 9px;font-size:12px;font-weight:700;background:#eee;color:#333}
.badge.sent{background:#e3f4e7;color:#176b32}.badge.unknown{background:#fff1cc;color:#7a5300}
.badge.failed{background:#fde7e7;color:#a21b1b}.badge.sending{background:#e7effd;color:#1d4f9a}
.error-text{color:#a21b1b;font-size:13px;margin-top:8px;line-height:1.45;word-break:break-word}
@media(max-width:520px){body{padding:10px}.cathead{flex-wrap:wrap}.product{align-items:flex-start}.price{font-size:13px}}
</style>
</head>
<body><div class="wrap">
<h1>9Bar — админ-панель</h1>
<section id="login" class="card">
<h2>Вход администратора</h2>
<form id="loginForm"><input id="password" type="password" placeholder="Пароль администратора" autocomplete="current-password" required><button>Войти</button></form>
<div id="loginError" class="status"></div>
</section>
<section id="panel" class="hidden">
<div class="card row"><div class="grow"><b>Управление доставкой 9Bar Online</b><div class="muted">Проверка Delivery API и журнал заказов доставки.</div></div><button class="secondary" id="logout" type="button">Выйти</button></div>
<div class="tabs" role="tablist">
<button class="tab active" data-tab="delivery" type="button">Доставка</button>
<button class="tab" data-tab="orders" type="button">Заказы</button>
</div>
<section id="tab-delivery">
<div class="card">
<h2>Меню в приложении</h2>
<div class="muted">Отметьте группы и товары, которые показывать в Telegram Mini App. Порядок групп меняется стрелками. Если снять галочку с группы, все её товары скрываются.</div>
<div class="row" style="margin-top:12px">
<input id="catalogSearch" type="search" placeholder="Поиск по меню" style="flex:1;min-width:180px;margin:0">
<button id="reloadCatalog" class="secondary" type="button">Обновить из Delivery API</button>
<button id="saveCatalog" type="button">Сохранить</button>
</div>
<div id="catalogStatus" class="status"></div>
<div id="categories"></div>
</div>
<div class="card">
<h2>Диагностика Delivery API</h2>
<div class="muted">Проверка подключения и структуры данных точки доставки. Адрес, токен и UUID точки задаются переменными DELIVERY_BASE_URL, DELIVERY_API_TOKEN и DELIVERY_STORE_UUID.</div>
<div class="actions" style="margin-top:12px">
<button id="deliveryStores" class="secondary" type="button">Точки доставки</button>
<button id="deliveryOrders" class="secondary" type="button">Заказы доставки</button>
</div>
<div id="deliveryStatus" class="status"></div>
<pre id="deliveryOutput" class="json-output hidden"></pre>
</div>
</section>
<section id="tab-orders" class="hidden">
<div class="card">
<div class="row"><div class="grow"><b>Журнал заказов доставки</b><div class="muted">Попытки отправки в Delivery API. Для статусов sending, unknown и failed доступна сверка с Delivery API.</div></div><select id="orderFilter" aria-label="Фильтр по статусу"><option value="">Все статусы</option><option value="unknown">unknown — неизвестно</option><option value="sending">sending — отправляется</option><option value="failed">failed — ошибка</option><option value="sent">sent — отправлен</option></select><button id="reloadOrders" class="secondary" type="button">Обновить</button></div>
<div id="ordersStatus" class="status"></div>
<div id="orders"></div>
</div>
</section>
</section></div>
<script>
const $=id=>document.getElementById(id);
async function api(url,opts={}) {
 const r=await fetch(url,{credentials:'same-origin',headers:{'Content-Type':'application/json',...(opts.headers||{})},...opts});
 let data={};try{data=await r.json()}catch{}
 if(!r.ok){const err=new Error(data.detail||('Ошибка HTTP '+r.status));err.status=r.status;throw err;}
 return data;
}
function showPanel(on){$('login').classList.toggle('hidden',on);$('panel').classList.toggle('hidden',!on);}
function selectTab(name){
 document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('active',t.dataset.tab===name));
 ['delivery','orders'].forEach(n=>$('tab-'+n).classList.toggle('hidden',n!==name));
 if(name==='orders')loadOrders();
}
document.querySelectorAll('.tab').forEach(t=>t.onclick=()=>selectTab(t.dataset.tab));
function handleAuthError(err){
 if(err.status===401){showPanel(false);$('loginError').textContent='Сессия истекла. Войдите снова.';}
}
let deliveryCatalog=[];
let catalogBusy=false;
function setCatalogBusy(busy){
 catalogBusy=busy;
 ['reloadCatalog','saveCatalog','catalogSearch'].forEach(id=>{$(id).disabled=busy;});
}
function renderCatalog(){
 const query=$('catalogSearch').value.trim().toLowerCase();
 const host=$('categories');host.innerHTML='';
 if(!deliveryCatalog.length){
   const empty=document.createElement('div');empty.className='muted';empty.style.padding='18px 0';
   empty.textContent='Меню пусто или ещё не загружено. Нажмите «Обновить из Delivery API».';
   host.append(empty);return;
 }
 let shown=0;
 deliveryCatalog.forEach((cat,index)=>{
   const catName=String(cat.name||'Категория');
   const catMatches=catName.toLowerCase().includes(query);
   const allProducts=cat.products||[];
   const products=allProducts.filter(p=>!query||catMatches||String(p.name||'').toLowerCase().includes(query));
   if(query && !catMatches && !products.length)return;
   shown++;
   const section=document.createElement('section');section.className='category';
   const head=document.createElement('div');head.className='cathead';
   const toggle=document.createElement('input');toggle.type='checkbox';toggle.checked=cat.visible;toggle.title='Показывать группу';
   toggle.addEventListener('change',()=>{cat.visible=toggle.checked;renderCatalog();});
   const title=document.createElement('b');title.className='grow';title.textContent=catName+' ('+allProducts.length+')';
   const up=document.createElement('button');up.className='secondary';up.type='button';up.textContent='↑';up.title='Выше';up.disabled=index===0||!!query;up.onclick=()=>moveCategory(index,-1);
   const down=document.createElement('button');down.className='secondary';down.type='button';down.textContent='↓';down.title='Ниже';down.disabled=index===deliveryCatalog.length-1||!!query;down.onclick=()=>moveCategory(index,1);
   head.append(toggle,title,up,down);section.append(head);
   const list=document.createElement('div');list.className='products';
   if(!products.length){
     const empty=document.createElement('div');empty.className='muted';empty.style.padding='10px 0';empty.textContent='В группе нет доступных товаров';
     list.append(empty);
   }
   products.forEach(p=>{
     const row=document.createElement('label');row.className='product';
     if(!cat.visible)row.style.opacity='.5';
     const cb=document.createElement('input');cb.type='checkbox';cb.checked=!!p.visible;cb.disabled=!cat.visible;
     cb.addEventListener('change',()=>{p.visible=cb.checked;});
     const name=document.createElement('span');name.className='name';name.textContent=p.name||'Товар';
     const price=document.createElement('span');price.className='price muted';price.textContent=p.price==null?'':String(p.price)+' ₽';
     row.append(cb,name,price);list.append(row);
   });
   section.append(list);host.append(section);
 });
 if(!shown){
   const empty=document.createElement('div');empty.className='muted';empty.style.padding='18px 0';
   empty.textContent='Ничего не найдено.';host.append(empty);
 }
}
async function loadCatalog(){
 if(catalogBusy)return;
 const status=$('catalogStatus');setCatalogBusy(true);status.textContent='Загружаю меню из Delivery API…';
 try{
   const data=await api('/admin/api/delivery/catalog');
   deliveryCatalog=data.categories||[];
   renderCatalog();
   const totalProducts=deliveryCatalog.reduce((sum,c)=>sum+(c.products||[]).length,0);
   status.textContent='Загружено групп: '+deliveryCatalog.length+', товаров: '+totalProducts+'. Отметьте нужное и нажмите «Сохранить».';
 }catch(e){
   if(e.status===401){handleAuthError(e);}
   else{status.textContent='Ошибка: '+e.message;}
 }
 finally{setCatalogBusy(false);}
}
async function saveCatalog(){
 if(catalogBusy)return;
 const status=$('catalogStatus');setCatalogBusy(true);status.textContent='Сохраняю…';
 try{
   const hidden_groups=deliveryCatalog.filter(c=>!c.visible).map(c=>c.uuid);
   const hidden_products=deliveryCatalog.flatMap(c=>(c.products||[]).filter(p=>!p.visible).map(p=>p.uuid));
   const group_order=deliveryCatalog.map(c=>c.uuid);
   await api('/admin/api/delivery/catalog',{method:'PUT',body:JSON.stringify({hidden_groups,hidden_products,group_order})});
   const visibleProducts=deliveryCatalog.reduce((sum,c)=>sum+(c.visible?(c.products||[]).filter(p=>p.visible).length:0),0);
   status.textContent='Настройки сохранены. В приложении будет показано товаров: '+visibleProducts+'.';
 }catch(e){
   if(e.status===401){handleAuthError(e);}
   else{status.textContent='Ошибка: '+e.message;}
 }
 finally{setCatalogBusy(false);}
}
function moveCategory(index,delta){
 const target=index+delta;
 if(target<0||target>=deliveryCatalog.length)return;
 [deliveryCatalog[index],deliveryCatalog[target]]=[deliveryCatalog[target],deliveryCatalog[index]];
 renderCatalog();
}
$('catalogSearch').oninput=renderCatalog;
$('reloadCatalog').onclick=loadCatalog;
$('saveCatalog').onclick=saveCatalog;
$('loginForm').addEventListener('submit',async e=>{
 e.preventDefault();$('loginError').textContent='';
 try{await api('/admin/api/login',{method:'POST',body:JSON.stringify({password:$('password').value})});}
 catch(err){$('loginError').textContent=err.message;return;}
 $('password').value='';showPanel(true);selectTab('delivery');loadCatalog();
});
$('logout').onclick=async()=>{try{await api('/admin/api/logout',{method:'POST'});}finally{showPanel(false);deliveryCatalog=[];$('categories').innerHTML='';$('catalogStatus').textContent='';$('catalogSearch').value='';$('orders').innerHTML='';$('ordersStatus').textContent='';$('deliveryOutput').classList.add('hidden');$('deliveryStatus').textContent='';}};
let deliveryBusy=false;
function setDeliveryBusy(busy){
 deliveryBusy=busy;['deliveryStores','deliveryOrders'].forEach(id=>{$(id).disabled=busy;});
}
async function loadDelivery(title,url){
 if(deliveryBusy)return;
 const output=$('deliveryOutput'),status=$('deliveryStatus');
 setDeliveryBusy(true);status.textContent='Загружаю…';output.classList.add('hidden');
 try{
   const data=await api(url);
   let count=null;
   if(Array.isArray(data))count=data.length;
   else if(data&&Array.isArray(data.items))count=data.items.length;
   else if(data&&Array.isArray(data.products))count=data.products.length;
   else if(data&&Array.isArray(data.orders))count=data.orders.length;
   status.textContent=title+(count===null?'':' — записей: '+count);
   output.textContent=JSON.stringify(data,null,2)||'null';
   output.classList.remove('hidden');
 }catch(e){
   if(e.status===401){handleAuthError(e);}
   else{status.textContent='Ошибка: '+e.message;}
 }
 finally{setDeliveryBusy(false);}
}
$('deliveryStores').onclick=()=>loadDelivery('Точки доставки','/admin/api/delivery/stores');
$('deliveryOrders').onclick=()=>loadDelivery('Заказы доставки','/admin/api/delivery/orders');
const STATUS_LABELS={sending:'отправляется',sent:'отправлен',failed:'ошибка',unknown:'неизвестно'};
function orderNode(order){
 const card=document.createElement('div');card.className='order';
 const head=document.createElement('div');head.className='order-head';
 const badge=document.createElement('span');badge.className='badge '+(order.status||'');badge.textContent=STATUS_LABELS[order.status]||order.status||'';
 const id=document.createElement('b');id.textContent=order.order_uuid||'';
 head.append(badge,id);
 if(order.status!=='sent'){
   const btn=document.createElement('button');btn.className='secondary';btn.type='button';btn.textContent='Сверить';btn.onclick=()=>reconcileOrder(order.order_uuid,btn);head.append(btn);
 }
 const meta=document.createElement('div');meta.className='muted';meta.style.marginTop='8px';
 meta.textContent='Создан: '+(order.created_at||'—')+' · Обновлён: '+(order.updated_at||'—')+(order.external_number?' · Номер: '+order.external_number:'')+(order.external_uuid?' · UUID: '+order.external_uuid:'');
 card.append(head,meta);
 if(order.error_message){const err=document.createElement('div');err.className='error-text';err.textContent='Ошибка: '+order.error_message;card.append(err);}
 return card;
}
async function loadOrders(){
 const host=$('orders'),status=$('ordersStatus');status.textContent='Загружаю заказы…';host.innerHTML='';
 try{
   const filter=$('orderFilter').value;
   const params=['order_type=delivery'];if(filter)params.push('status='+encodeURIComponent(filter));
   const data=await api('/admin/api/orders?'+params.join('&'));
   host.innerHTML='';
   if(!data.orders||!data.orders.length){status.textContent='Заказов нет.';return;}
   status.textContent='Показано: '+data.orders.length;
   data.orders.forEach(o=>host.append(orderNode(o)));
 }catch(e){
   if(e.status===401){handleAuthError(e);}
   else{status.textContent='Ошибка: '+e.message;}
 }
}
async function reconcileOrder(orderUuid,button){
 button.disabled=true;const status=$('ordersStatus');status.textContent='Сверяю заказ '+orderUuid+'…';
 try{
   const result=await api('/admin/api/orders/'+encodeURIComponent(orderUuid)+'/reconcile',{method:'POST'});
   const message=result.message||'Готово';
   await loadOrders();
   $('ordersStatus').textContent=message+' · '+$('ordersStatus').textContent;
 }catch(e){
   if(e.status===401){handleAuthError(e);}
   else{status.textContent='Ошибка: '+e.message;}
   button.disabled=false;
 }
}
$('orderFilter').onchange=loadOrders;
$('reloadOrders').onclick=loadOrders;
(async()=>{try{await api('/admin/api/orders?limit=1');showPanel(true);selectTab('delivery');loadCatalog();}catch(e){if(e.status===401){showPanel(false);return;}showPanel(true);selectTab('delivery');$('catalogStatus').textContent='Ошибка: '+e.message;}})();
</script></body></html>"""
