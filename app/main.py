from datetime import datetime
from zoneinfo import ZoneInfo
from uuid import uuid4, UUID, uuid5, NAMESPACE_URL
from typing import List
from contextlib import asynccontextmanager
from app.order_store import ensure_schema
from app.order_store import create_attempt, update_attempt

from fastapi import FastAPI, HTTPException, Request, Depends, Header
from pydantic import BaseModel, Field, field_validator

from app.config import settings
from app.telegram_auth import validate_init_data
from app.resto_client import RestoClient, RestoAPIError
from app.delivery_client import DeliveryClient, DeliveryAPIError
from app.admin_catalog import router as admin_router, filter_public_catalog
from app.miniapp import router as miniapp_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_schema()
    print("SQLite: таблица order_attempts готова")
    yield


app = FastAPI(
    title="9Bar Online API",
    version="0.5.0",
    lifespan=lifespan
)

app.include_router(admin_router)
app.include_router(miniapp_router)


@app.get("/")
async def root():
    return {"status": "ok", "message": "9Bar API работает"}


def client():
    try:
        return RestoClient()
    except RestoAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
def delivery_client():
    try:
        return DeliveryClient()
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc)
        )
async def require_telegram_user(
    x_telegram_init_data: str = Header(...)
):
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
@app.get("/integration/delivery/stores")
async def get_delivery_stores():
    try:
        return await delivery_client().stores()
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )
@app.get("/integration/delivery/menu")
async def get_delivery_menu():
    if not settings.delivery_store_uuid:
        raise HTTPException(
            status_code=503,
            detail="DELIVERY_STORE_UUID не настроен"
        )

    try:
        return await delivery_client().menu(
            settings.delivery_store_uuid
        )
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )


@app.get("/integration/delivery/groups")
async def get_delivery_groups():
    if not settings.delivery_store_uuid:
        raise HTTPException(
            status_code=503,
            detail="DELIVERY_STORE_UUID не настроен"
        )

    try:
        return await delivery_client().groups(
            settings.delivery_store_uuid
        )
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )


@app.get("/integration/resto/stores")
async def get_stores():
    try:
        return await client().stores()
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/integration/resto/menu")
async def get_menu(
    user_id: int = Depends(require_telegram_user)
):
    if not settings.store_uuid:
        raise HTTPException(status_code=503, detail="RESTO_STORE_UUID не настроен")
    try:
        raw = await client().menu(settings.store_uuid)
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return filter_public_catalog(raw or [])


class CartPosition(BaseModel):
    product_uuid: str = Field(min_length=1, max_length=100)
    quantity: float = Field(gt=0, le=50)
class TelegramAuthRequest(BaseModel):
    init_data: str = Field(min_length=1, max_length=10000)
@app.post("/telegram/auth")
async def telegram_auth(body: TelegramAuthRequest):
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
def order_payload_hash(payload: dict) -> str:
    import hashlib
    import json

    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":")
    ).encode("utf-8")

    return hashlib.sha256(encoded).hexdigest()


@app.post("/orders/preview")
async def preview_order(
    body: OrderPreviewRequest,
    user_id: int = Depends(require_telegram_user)
):
    """Safely validate and prepare an order; this endpoint NEVER sends it to Resto."""

    if not settings.store_uuid:
        raise HTTPException(
            status_code=503,
            detail="RESTO_STORE_UUID не настроен"
        )

    moscow_tz = ZoneInfo("Europe/Moscow")

    try:
        pickup_dt = datetime.fromisoformat(
            body.pickup_time.replace("Z", "+00:00")
        )

        if pickup_dt.tzinfo is None:
            pickup_dt = pickup_dt.replace(tzinfo=moscow_tz)
        else:
            pickup_dt = pickup_dt.astimezone(moscow_tz)

    except ValueError:
        raise HTTPException(
            status_code=422,
            detail="Некорректное время самовывоза"
        )

    if pickup_dt <= datetime.now(moscow_tz):
        raise HTTPException(
            status_code=422,
            detail="Время самовывоза должно быть в будущем"
        )

    pickup_time_moscow = pickup_dt.isoformat(timespec="minutes")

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
    total = 0.0

    for position in body.positions:
        product = available.get(position.product_uuid)

        if not product:
            raise HTTPException(
                status_code=409,
                detail=f"Товар {position.product_uuid} больше недоступен. Обновите меню.",
            )

        try:
            price = float(product.get("price"))
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=502,
                detail=f"У товара {product.get('name') or position.product_uuid} некорректная цена.",
            )

        if price < 0:
            raise HTTPException(
                status_code=502,
                detail="Некорректная цена товара"
            )

        line_total = round(price * position.quantity, 2)
        total = round(total + line_total, 2)

        normalized.append({
            "product_uuid": str(product["uuid"]),
            "product_name": product.get("name") or product.get("fullname") or "Товар",
            "price": price,
            "priceWithDiscount": price,
            "quantity": position.quantity,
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
        "total": total,
        "items_count": len(normalized),
        "prepared_order": payload,
    }

@app.post("/orders/submit")
async def submit_order(
    body: OrderSubmitRequest,
    user_id: int = Depends(require_telegram_user)
):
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

    preview = await preview_order(body, user_id)

    if not preview.get("valid"):
        raise HTTPException(status_code=422, detail="Заказ не прошёл проверку")

    payload = preview["prepared_order"]

    order_uuid = str(
        uuid5(NAMESPACE_URL, f"9bar-order:{body.request_key}")
    )
    payload["id"] = order_uuid

    try:
        attempt, is_new = create_attempt(
            str(body.request_key),
            order_uuid,
            payload
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if not is_new:
        return {
            "sent": attempt["status"] == "sent",
            "status": attempt["status"],
            "message": "Эта попытка уже зарегистрирована. Повторная отправка не выполнялась.",
            "order_uuid": attempt["order_uuid"]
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
@app.get("/orders/{order_uuid}")
async def get_order(order_uuid: str):
    if not settings.store_uuid:
        raise HTTPException(status_code=503, detail="RESTO_STORE_UUID не настроен")
    try:
        return await client().get_order(settings.store_uuid, order_uuid)
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=3000)
