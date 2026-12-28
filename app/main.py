import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import List
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.admin_catalog import (
    filter_delivery_catalog,
    filter_public_catalog,
    router as admin_router,
)
from app.config import settings
from app.delivery_client import DeliveryAPIError, DeliveryClient
from app.delivery_service import (
    PAYMENT_METHODS,
    DeliveryOrderError,
    apply_existing_delivery_client,
    build_delivery_order,
    extract_delivery_client,
    extract_delivery_order_result,
    find_delivery_client,
    normalize_delivery_catalog,
)
from app.miniapp import router as miniapp_router
from app.order_store import (
    create_attempt,
    ensure_schema,
    get_attempt,
    update_attempt,
)
from app.rate_limit import SlidingWindowLimiter
from app.resto_client import RestoAPIError, RestoClient
from app.telegram_auth import validate_init_data

MOSCOW_TZ = ZoneInfo("Europe/Moscow")
MAX_PRODUCT_QUANTITY = Decimal("50")
MONEY_STEP = Decimal("0.01")

# Лимиты хранятся в памяти процесса. Для нескольких воркеров нужен Redis/внешний limiter.
AUTH_REQUEST_LIMIT = SlidingWindowLimiter(limit=30, window_seconds=60)
AUTH_VALIDATION_LIMIT = SlidingWindowLimiter(limit=120, window_seconds=60)
MENU_LIMIT = SlidingWindowLimiter(limit=60, window_seconds=60)
PREVIEW_LIMIT = SlidingWindowLimiter(limit=20, window_seconds=60)
SUBMIT_LIMIT = SlidingWindowLimiter(limit=10, window_seconds=60)
ORDER_READ_LIMIT = SlidingWindowLimiter(limit=60, window_seconds=60)


def reset_rate_limits() -> None:
    for limiter in (
        AUTH_REQUEST_LIMIT,
        AUTH_VALIDATION_LIMIT,
        MENU_LIMIT,
        PREVIEW_LIMIT,
        SUBMIT_LIMIT,
        ORDER_READ_LIMIT,
    ):
        limiter.reset()


def _client_key(request: Request, prefix: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{prefix}:{host}"


def _consume_or_429(limiter: SlidingWindowLimiter, key: str) -> None:
    allowed, retry_after = limiter.consume(key)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Слишком много запросов. Повторите попытку позже.",
            headers={"Retry-After": str(retry_after)},
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_schema()
    print("SQLite: таблица order_attempts готова")
    yield


app = FastAPI(
    title="9Bar Online API",
    version="0.6.0",
    lifespan=lifespan
)

app.include_router(admin_router)
app.include_router(miniapp_router)


@app.get("/")
async def root():
    return {"status": "ok", "message": "9Bar API работает"}


def _require_resto_enabled() -> None:
    if not settings.resto_enabled:
        raise HTTPException(
            status_code=503,
            detail="Самовывоз (Resto) временно отключён",
        )


def client():
    try:
        return RestoClient()
    except RestoAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


def delivery_client():
    if not settings.delivery_api_token:
        raise HTTPException(
            status_code=503,
            detail="DELIVERY_API_TOKEN не настроен",
        )
    try:
        return DeliveryClient()
    except DeliveryAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


async def require_telegram_user(
    request: Request,
    x_telegram_init_data: str | None = Header(
        default=None,
        alias="X-Telegram-Init-Data",
    ),
) -> int:
    _consume_or_429(
        AUTH_VALIDATION_LIMIT,
        _client_key(request, "telegram-validation"),
    )
    if not x_telegram_init_data:
        raise HTTPException(
            status_code=401,
            detail="Требуется авторизация Telegram"
        )

    try:
        auth = validate_init_data(
            x_telegram_init_data,
            settings.bot_token
        )
    except ValueError:
        raise HTTPException(
            status_code=401,
            detail="Ошибка авторизации Telegram"
        )

    return auth["user_id"]


@app.get("/health")
async def health():
    return {"status": "ok", "service": "9bar-online"}


@app.get("/integration/resto/menu")
async def get_menu(
    user_id: int = Depends(require_telegram_user)
):
    _consume_or_429(MENU_LIMIT, f"user:{user_id}")
    _require_resto_enabled()
    if not settings.store_uuid:
        raise HTTPException(status_code=503, detail="RESTO_STORE_UUID не настроен")
    try:
        raw = await client().menu(settings.store_uuid)
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return filter_public_catalog(raw or [])


def _delivery_ready() -> bool:
    return bool(
        settings.delivery_enabled
        and settings.delivery_api_token
        and settings.delivery_store_uuid
    )


@app.get("/integration/delivery/config")
async def get_delivery_config(
    user_id: int = Depends(require_telegram_user)
):
    _consume_or_429(MENU_LIMIT, f"delivery-config:{user_id}")
    return {
        "enabled": _delivery_ready(),
        "fixed_address": (settings.delivery_fixed_address or "").strip(),
    }


@app.get("/integration/delivery/menu")
async def get_delivery_menu(
    user_id: int = Depends(require_telegram_user)
):
    _consume_or_429(MENU_LIMIT, f"delivery-menu:{user_id}")
    if not settings.delivery_enabled:
        raise HTTPException(status_code=503, detail="Доставка временно отключена")
    if not settings.delivery_store_uuid:
        raise HTTPException(
            status_code=503,
            detail="DELIVERY_STORE_UUID не настроен",
        )

    delivery = delivery_client()
    try:
        menu_raw, groups_raw = await asyncio.gather(
            delivery.menu(settings.delivery_store_uuid),
            delivery.groups(settings.delivery_store_uuid),
        )
    except DeliveryAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    catalog = normalize_delivery_catalog(menu_raw, groups_raw)
    return filter_delivery_catalog(catalog)


class CartPosition(BaseModel):
    product_uuid: str = Field(min_length=1, max_length=100)
    quantity: float = Field(gt=0, le=50)


class TelegramAuthRequest(BaseModel):
    init_data: str = Field(min_length=1, max_length=10000)


@app.post("/telegram/auth")
async def telegram_auth(body: TelegramAuthRequest, request: Request):
    _consume_or_429(
        AUTH_REQUEST_LIMIT,
        _client_key(request, "telegram-auth"),
    )
    try:
        auth = validate_init_data(
            body.init_data,
            settings.bot_token
        )
    except ValueError:
        raise HTTPException(
            status_code=401,
            detail="Ошибка авторизации Telegram"
        )

    return {
        "authenticated": True,
        "user_id": auth["user_id"]
    }


class OrderPreviewRequest(BaseModel):
    customer_name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=7, max_length=30)
    pickup_time: str = Field(min_length=10, max_length=50)
    positions: List[CartPosition] = Field(min_length=1, max_length=100)

    @field_validator("customer_name", "phone", "pickup_time")
    @classmethod
    def strip_values(cls, value: str) -> str:
        return value.strip()


class OrderSubmitRequest(OrderPreviewRequest):
    request_key: UUID


def _parse_price(product: dict) -> Decimal:
    try:
        price = Decimal(str(product.get("price")))
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(
            status_code=502,
            detail=f"У товара {product.get('name') or product.get('uuid')} некорректная цена.",
        )
    if not price.is_finite() or price < 0:
        raise HTTPException(
            status_code=502,
            detail="Некорректная цена товара"
        )
    try:
        return price.quantize(MONEY_STEP, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise HTTPException(
            status_code=502,
            detail="Некорректная цена товара"
        )


def _aggregate_positions(positions) -> list[tuple[str, Decimal]]:
    totals: dict[str, Decimal] = {}
    order: list[str] = []
    for position in positions:
        quantity = Decimal(str(position.quantity))
        if position.product_uuid not in totals:
            totals[position.product_uuid] = Decimal("0")
            order.append(position.product_uuid)
        totals[position.product_uuid] += quantity
        if totals[position.product_uuid] > MAX_PRODUCT_QUANTITY:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Слишком большое количество товара "
                    f"{position.product_uuid}: максимум {int(MAX_PRODUCT_QUANTITY)}"
                ),
            )
    return [(product_uuid, totals[product_uuid]) for product_uuid in order]


async def _prepare_order(body: OrderPreviewRequest) -> dict:
    """Проверяет заказ по актуальному меню. Ничего не отправляет в Resto."""

    _require_resto_enabled()
    if not settings.store_uuid:
        raise HTTPException(
            status_code=503,
            detail="RESTO_STORE_UUID не настроен"
        )

    try:
        pickup_dt = datetime.fromisoformat(
            body.pickup_time.replace("Z", "+00:00")
        )
        if pickup_dt.tzinfo is None:
            pickup_dt = pickup_dt.replace(tzinfo=MOSCOW_TZ)
        else:
            pickup_dt = pickup_dt.astimezone(MOSCOW_TZ)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail="Некорректное время самовывоза"
        )

    if pickup_dt <= datetime.now(MOSCOW_TZ):
        raise HTTPException(
            status_code=422,
            detail="Время самовывоза должно быть в будущем"
        )

    pickup_time_moscow = pickup_dt.isoformat(timespec="seconds")

    if not body.customer_name:
        raise HTTPException(
            status_code=422,
            detail="Укажите имя"
        )

    if len("".join(ch for ch in body.phone if ch.isdigit())) < 7:
        raise HTTPException(
            status_code=422,
            detail="Проверьте номер телефона"
        )

    requested_positions = _aggregate_positions(body.positions)

    try:
        raw = await client().menu(settings.store_uuid)
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    public_catalog = filter_public_catalog(raw or [])

    available = {
        str(item.get("uuid")): item
        for item in public_catalog
        if item.get("group") is not True and item.get("uuid")
    }

    normalized = []
    total = Decimal("0")

    for product_uuid, quantity in requested_positions:
        product = available.get(product_uuid)
        if not product:
            raise HTTPException(
                status_code=409,
                detail=f"Товар {product_uuid} больше недоступен. Обновите меню.",
            )

        price = _parse_price(product)
        try:
            line_total = (price * quantity).quantize(
                MONEY_STEP, rounding=ROUND_HALF_UP
            )
            total = (total + line_total).quantize(
                MONEY_STEP, rounding=ROUND_HALF_UP
            )
        except InvalidOperation:
            raise HTTPException(
                status_code=502,
                detail="Некорректная цена товара"
            )

        normalized.append({
            "product_uuid": str(product["uuid"]),
            "product_name": product.get("name") or product.get("fullname") or "Товар",
            "price": float(price),
            "priceWithDiscount": float(price),
            "quantity": float(quantity),
        })

    comment = (
        f"Заказ через 9Bar Online. Имя: {body.customer_name}. "
        f"Самовывоз: {pickup_time_moscow}."
    )

    payload = {
        "id": str(uuid4()),
        "contacts": {"phone": body.phone},
        "positions": normalized,
        "state": "new",
        "comment": comment,
    }

    return {
        "valid": True,
        "pickup_time_moscow": pickup_time_moscow,
        "sent": False,
        "message": "Проверка пройдена. Заказ пока НЕ отправлен в «Мой Ресторан».",
        "total": float(total),
        "items_count": len(normalized),
        "prepared_order": payload,
    }


@app.post("/orders/preview")
async def preview_order(
    body: OrderPreviewRequest,
    user_id: int = Depends(require_telegram_user)
):
    """Safely validate and prepare an order; this endpoint NEVER sends it to Resto."""
    _consume_or_429(PREVIEW_LIMIT, f"user:{user_id}")
    _require_resto_enabled()
    return await _prepare_order(body)


@app.post("/orders/submit")
async def submit_order(
    body: OrderSubmitRequest,
    user_id: int = Depends(require_telegram_user)
):
    _consume_or_429(SUBMIT_LIMIT, f"user:{user_id}")
    _require_resto_enabled()

    if not settings.orders_enabled:
        raise HTTPException(
            status_code=503,
            detail="Приём заказов временно отключён"
        )

    if not settings.store_uuid:
        raise HTTPException(
            status_code=503,
            detail="RESTO_STORE_UUID не настроен"
        )

    preview = await _prepare_order(body)
    payload = preview["prepared_order"]

    order_uuid = str(
        uuid5(NAMESPACE_URL, f"9bar-order:{body.request_key}")
    )
    payload["id"] = order_uuid

    try:
        attempt, is_new = create_attempt(
            str(body.request_key),
            order_uuid,
            payload,
            user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if not is_new:
        return {
            "sent": attempt["status"] == "sent",
            "status": attempt["status"],
            "message": "Эта попытка уже зарегистрирована. Повторная отправка не выполнялась.",
            "order_uuid": attempt["order_uuid"],
            "external_uuid": attempt.get("external_uuid"),
            "external_number": attempt.get("external_number"),
        }

    try:
        result = await client().create_order(
            settings.store_uuid,
            payload
        )
    except Exception as exc:
        update_attempt(
            order_uuid,
            "unknown",
            error_message=str(exc)[:1000]
        )
        raise HTTPException(
            status_code=502,
            detail="Результат отправки неизвестен. Не повторяйте заказ автоматически."
        )

    external_uuid = None
    external_number = None

    if isinstance(result, dict):
        external_uuid = result.get("uuid") or result.get("id")
        external_number = result.get("number")

    update_attempt(
        order_uuid,
        "sent",
        external_uuid=external_uuid,
        external_number=external_number
    )

    return {
        "sent": True,
        "status": "sent",
        "order_uuid": order_uuid,
        "external_uuid": external_uuid,
        "external_number": external_number,
        "message": "Заказ отправлен в Мой Ресторан"
    }


class DeliveryPosition(BaseModel):
    product_uuid: str = Field(min_length=1, max_length=100)
    quantity: float = Field(gt=0, le=50)


class DeliveryPreviewRequest(BaseModel):
    customer_name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=7, max_length=30)
    address: str = Field(min_length=1, max_length=300)
    comment: str = Field(default="", max_length=500)
    delivery_at: str | None = Field(default=None, max_length=50)
    payment_method: str | None = Field(default=None, max_length=20)
    positions: List[DeliveryPosition] = Field(min_length=1, max_length=100)

    @field_validator("customer_name", "phone", "address", "comment")
    @classmethod
    def strip_delivery_values(cls, value: str) -> str:
        return value.strip()

    @field_validator("delivery_at", "payment_method")
    @classmethod
    def strip_optional_delivery_values(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class DeliverySubmitRequest(DeliveryPreviewRequest):
    request_key: UUID


def _parse_delivery_at(value: str | None) -> tuple[int | None, str | None]:
    if not value:
        return None, None
    try:
        delivery_dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail="Некорректное время доставки",
        )
    if delivery_dt.tzinfo is None:
        delivery_dt = delivery_dt.replace(tzinfo=MOSCOW_TZ)
    else:
        delivery_dt = delivery_dt.astimezone(MOSCOW_TZ)
    if delivery_dt <= datetime.now(MOSCOW_TZ):
        raise HTTPException(
            status_code=422,
            detail="Время доставки должно быть в будущем",
        )
    return int(delivery_dt.timestamp()), delivery_dt.isoformat(timespec="seconds")


def _delivery_address(body: DeliveryPreviewRequest) -> str:
    fixed_address = (settings.delivery_fixed_address or "").strip()
    return fixed_address or body.address.strip()


def _delivery_payment_method(body: DeliveryPreviewRequest) -> str:
    if body.payment_method:
        method = body.payment_method.strip().lower()
        if method not in PAYMENT_METHODS:
            raise HTTPException(
                status_code=422,
                detail="Недопустимый способ оплаты",
            )
        return method

    method = (settings.delivery_payment_method or "cash").strip().lower()
    if method not in PAYMENT_METHODS:
        raise HTTPException(
            status_code=503,
            detail="Некорректный DELIVERY_PAYMENT_METHOD",
        )
    return method


async def _prepare_delivery_order(
    body: DeliveryPreviewRequest,
    order_uuid: str,
) -> dict:
    """Проверяет заказ доставки по меню Delivery API. Ничего не отправляет."""

    if not settings.delivery_enabled:
        raise HTTPException(status_code=503, detail="Доставка временно отключена")
    if not settings.delivery_store_uuid:
        raise HTTPException(
            status_code=503,
            detail="DELIVERY_STORE_UUID не настроен",
        )
    if not body.customer_name:
        raise HTTPException(status_code=422, detail="Укажите имя")
    if len("".join(ch for ch in body.phone if ch.isdigit())) < 7:
        raise HTTPException(status_code=422, detail="Проверьте номер телефона")
    address = _delivery_address(body)
    if len(address) < 5:
        raise HTTPException(
            status_code=422,
            detail="Укажите адрес доставки полностью",
        )

    delivery_at_ts, delivery_at_moscow = _parse_delivery_at(body.delivery_at)
    payment_method = _delivery_payment_method(body)
    requested_positions = _aggregate_positions(body.positions)

    delivery = delivery_client()
    try:
        menu_raw, groups_raw = await asyncio.gather(
            delivery.menu(settings.delivery_store_uuid),
            delivery.groups(settings.delivery_store_uuid),
        )
    except DeliveryAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    catalog = normalize_delivery_catalog(menu_raw, groups_raw)
    visible_catalog = filter_delivery_catalog(catalog)

    try:
        prepared = build_delivery_order(
            order_uuid=order_uuid,
            store_uuid=settings.delivery_store_uuid,
            customer_name=body.customer_name,
            phone=body.phone,
            address=address,
            comment=body.comment,
            payment_method=payment_method,
            delivery_at=delivery_at_ts,
            requested_positions=requested_positions,
            menu_raw=visible_catalog,
        )
    except DeliveryOrderError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)

    prepared["delivery_at"] = delivery_at_ts
    prepared["delivery_at_moscow"] = delivery_at_moscow
    prepared["payment_method"] = payment_method
    return prepared


@app.post("/delivery/preview")
async def preview_delivery_order(
    body: DeliveryPreviewRequest,
    user_id: int = Depends(require_telegram_user)
):
    _consume_or_429(PREVIEW_LIMIT, f"delivery-preview:{user_id}")
    prepared = await _prepare_delivery_order(body, str(uuid4()))
    return {
        "valid": True,
        "sent": False,
        "total": float(prepared["total"]),
        "items_count": len(prepared["items"]),
        "items": prepared["items"],
        "delivery_at": prepared["delivery_at"],
        "delivery_at_moscow": prepared["delivery_at_moscow"],
        "payment_method": prepared["payment_method"],
        "message": "Проверка пройдена. Заказ пока НЕ отправлен в Delivery API.",
        "prepared_order": prepared["payload"]["order"],
        "prepared_client": prepared["payload"]["client"],
    }


def _is_duplicate_client_error(exc: DeliveryAPIError) -> bool:
    text = f"{exc.api_message or ''} {exc}".lower()
    return "duplicate entry" in text and "account_phone" in text


async def _find_existing_delivery_client(
    delivery: DeliveryClient,
    phone: str,
) -> dict | None:
    stripped_phone = phone.strip()
    digits = "".join(ch for ch in stripped_phone if ch.isdigit())
    queries: list[str] = []
    for candidate in (
        digits,
        digits[-10:] if len(digits) > 10 else "",
        stripped_phone,
    ):
        if candidate and candidate not in queries:
            queries.append(candidate)

    for query in queries:
        result = await delivery.clients(phone=query)
        client = find_delivery_client(result, phone)
        if not client:
            continue
        client_uuid = str(client.get("uuid") or "")
        if not client_uuid:
            continue
        try:
            details = await delivery.client(client_uuid)
        except DeliveryAPIError as exc:
            if exc.status_code == 404:
                continue
            raise
        full_client = extract_delivery_client(details) or client
        if not full_client.get("addresses") and client.get("addresses"):
            full_client = {**full_client, "addresses": client["addresses"]}
        return full_client
    return None


def _apply_existing_client_to_payload(
    payload: dict,
    existing_client: dict | None,
    body: DeliverySubmitRequest,
) -> None:
    apply_existing_delivery_client(
        payload,
        existing_client,
        customer_name=body.customer_name,
        phone=body.phone,
        address=_delivery_address(body),
    )


@app.post("/delivery/submit")
async def submit_delivery_order(
    body: DeliverySubmitRequest,
    user_id: int = Depends(require_telegram_user)
):
    _consume_or_429(SUBMIT_LIMIT, f"delivery-submit:{user_id}")

    order_uuid = str(
        uuid5(NAMESPACE_URL, f"9bar-delivery:{body.request_key}")
    )
    prepared = await _prepare_delivery_order(body, order_uuid)
    payload = prepared["payload"]

    try:
        attempt, is_new = create_attempt(
            str(body.request_key),
            order_uuid,
            payload,
            user_id,
            order_type="delivery",
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if not is_new:
        return {
            "sent": attempt["status"] == "sent",
            "status": attempt["status"],
            "message": "Эта попытка уже зарегистрирована. Повторная отправка не выполнялась.",
            "order_uuid": attempt["order_uuid"],
            "external_uuid": attempt.get("external_uuid"),
            "external_number": attempt.get("external_number"),
        }

    delivery = delivery_client()
    try:
        existing_client = await _find_existing_delivery_client(delivery, body.phone)
    except DeliveryAPIError as exc:
        # Заказ ещё не отправлялся, поэтому попытка точно не создана.
        update_attempt(
            order_uuid,
            "failed",
            error_message=str(exc)[:1000],
        )
        reason = exc.api_message or str(exc)
        raise HTTPException(
            status_code=502,
            detail=f"Не удалось проверить клиента в Delivery API: {reason}",
            headers={"X-Order-Attempt-Status": "failed"},
        )
    _apply_existing_client_to_payload(payload, existing_client, body)

    try:
        try:
            result = await delivery.save_order(
                payload["order"],
                payload.get("client"),
            )
        except DeliveryAPIError as exc:
            if not _is_duplicate_client_error(exc):
                raise
            # Клиент мог быть создан параллельным запросом между поиском
            # и отправкой заказа: находим его и повторяем отправку один раз.
            existing_client = await _find_existing_delivery_client(
                delivery, body.phone
            )
            if not existing_client:
                raise
            _apply_existing_client_to_payload(payload, existing_client, body)
            result = await delivery.save_order(
                payload["order"],
                payload.get("client"),
            )
    except DeliveryAPIError as exc:
        deterministic = _is_duplicate_client_error(exc) or (
            exc.status_code is not None
            and 400 <= exc.status_code < 500
            and exc.status_code not in (408, 429)
        )
        if deterministic:
            # API однозначно отклонил запрос: заказ не создан, попытку
            # можно безопасно повторить с новым ключом после исправления.
            update_attempt(
                order_uuid,
                "failed",
                error_message=str(exc)[:1000],
            )
            if exc.status_code in (401, 403):
                reason = "проверьте DELIVERY_API_TOKEN"
            else:
                reason = exc.api_message or str(exc)
            raise HTTPException(
                status_code=502,
                detail=f"Delivery API отклонил заказ: {reason}",
                headers={"X-Order-Attempt-Status": "failed"},
            )
        update_attempt(
            order_uuid,
            "unknown",
            error_message=str(exc)[:1000],
        )
        raise HTTPException(
            status_code=502,
            detail="Результат отправки неизвестен. Не повторяйте заказ автоматически.",
        )
    except Exception as exc:
        update_attempt(
            order_uuid,
            "unknown",
            error_message=str(exc)[:1000],
        )
        raise HTTPException(
            status_code=502,
            detail="Результат отправки неизвестен. Не повторяйте заказ автоматически.",
        )

    external_uuid, external_number, delivery_status, api_total = (
        extract_delivery_order_result(result)
    )
    update_attempt(
        order_uuid,
        "sent",
        external_uuid=external_uuid or order_uuid,
        external_number=external_number,
    )

    return {
        "sent": True,
        "status": "sent",
        "order_uuid": order_uuid,
        "external_uuid": external_uuid or order_uuid,
        "external_number": external_number,
        "delivery_status": delivery_status,
        "total": float(prepared["total"]),
        "api_total": api_total,
        "message": "Заказ доставки отправлен в Delivery API",
    }


@app.get("/orders/{order_uuid}")
async def get_order(
    order_uuid: UUID,
    user_id: int = Depends(require_telegram_user)
):
    _consume_or_429(ORDER_READ_LIMIT, f"user:{user_id}")

    attempt = get_attempt(str(order_uuid))
    if not attempt or attempt.get("telegram_user_id") != user_id:
        raise HTTPException(status_code=404, detail="Заказ не найден")

    if attempt["status"] != "sent":
        raise HTTPException(
            status_code=409,
            detail=(
                "Заказ ещё не подтверждён как отправленный "
                f"(статус: {attempt['status']})"
            ),
        )

    if attempt.get("order_type") == "delivery":
        external_uuid = attempt.get("external_uuid") or str(order_uuid)
        try:
            return await delivery_client().order(str(external_uuid))
        except DeliveryAPIError as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    _require_resto_enabled()
    if not settings.store_uuid:
        raise HTTPException(status_code=503, detail="RESTO_STORE_UUID не настроен")

    try:
        return await client().get_order(settings.store_uuid, str(order_uuid))
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=3000)
