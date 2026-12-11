from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from typing import List
from app.config import settings
from app.resto_client import RestoClient, RestoAPIError

app = FastAPI(title="9Bar Online API", version="0.1.0")
@app.get("/")
async def root():
    return {"status": "ok", "message": "9Bar API работает"}

def client():
    try:
        return RestoClient()
    except RestoAPIError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

@app.get("/health")
async def health():
    return {"status": "ok", "service": "9bar-online"}

@app.get("/integration/resto/stores")
async def get_stores():
    try:
        return await client().stores()
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

@app.get("/integration/resto/menu")
async def get_menu():
    if not settings.store_uuid:
        raise HTTPException(status_code=503, detail="RESTO_STORE_UUID не настроен")
    try:
        raw = await client().menu(settings.store_uuid)
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    # API возвращает группы и товары вперемешку.
    # Скрываем только явно запрещённые или находящиеся в стоп-листе позиции.
    visible = []
    for item in raw or []:
        if item.get("group") is True:
            visible.append(item)
            continue
        if item.get("allowToSell") is False:
            continue
        if item.get("isUnavailable") is True:
            continue
        visible.append(item)
    return visible

class OrderPosition(BaseModel):
    product_uuid: str
    product_name: str
    price: float = Field(ge=0)
    quantity: float = Field(gt=0)
    priceWithDiscount: float | None = Field(default=None, ge=0)

class CreateOrderRequest(BaseModel):
    external_id: str
    phone: str
    positions: List[OrderPosition] = Field(min_length=1)
    comment: str | None = None

@app.post("/orders")
async def create_order(body: CreateOrderRequest):
    if not settings.store_uuid:
        raise HTTPException(status_code=503, detail="RESTO_STORE_UUID не настроен")

    positions = []
    for p in body.positions:
        positions.append({
            "product_uuid": p.product_uuid,
            "product_name": p.product_name,
            "price": p.price,
            "priceWithDiscount": (
                p.priceWithDiscount if p.priceWithDiscount is not None else p.price
            ),
            "quantity": p.quantity,
        })

    payload = {
        "id": body.external_id,
        "contacts": {"phone": body.phone},
        "positions": positions,
        "state": "new",
    }
    if body.comment:
        payload["comment"] = body.comment

    try:
        return await client().create_order(settings.store_uuid, payload)
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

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
    import os

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=3000
    )
