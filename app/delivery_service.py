from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from uuid import NAMESPACE_URL, uuid5

MONEY_STEP = Decimal("0.01")
PAYMENT_METHODS = ("cash", "card", "online")
UNCATEGORIZED_ID = "__uncategorized__"
UNCATEGORIZED_NAME = "Без категории"

DELIVERY_STATUS_LABELS = {
    "new": "Новый",
    "confirmed": "Подтверждён",
    "preparing": "Готовится",
    "prepared": "Готов",
    "delivering": "Доставляется",
    "delivered": "Доставлен",
    "canceled": "Отменён",
}

# Коды единиц измерения по ФФД и точность количества.
_MEASURE_CODES = {
    "шт": (796, 0),
    "кг": (166, 3),
    "г": (163, 3),
    "л": (112, 3),
    "мл": (111, 3),
}


class DeliveryOrderError(Exception):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def extract_items(raw: Any, key: str) -> list[dict[str, Any]]:
    """Достаёт список сущностей из ответа Delivery API.

    Контракт возвращает объекты вида {"products": [...]} / {"groups": [...]}.
    Списки и ключ items поддерживаются как запасные варианты.
    """
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        for candidate in (key, "items", "data"):
            value = raw.get(candidate)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def normalize_delivery_catalog(menu_raw: Any, groups_raw: Any) -> list[dict]:
    """
    Приводит меню Delivery API к формату публичного меню Mini App:
    сначала группы (group=true), затем товары (group=false, parentUuid).
    """
    raw_groups = extract_items(groups_raw, "groups")
    raw_products = extract_items(menu_raw, "products")

    groups: list[dict] = []
    group_ids: set[str] = set()

    def add_group(uuid_value: Any, name: Any) -> None:
        group_uuid = str(uuid_value or "")
        if not group_uuid or group_uuid in group_ids:
            return
        group_ids.add(group_uuid)
        groups.append({
            "uuid": group_uuid,
            "name": name or "Категория",
            "group": True,
        })

    for group in raw_groups:
        if group.get("group") is False:
            continue
        add_group(group.get("uuid"), group.get("name") or group.get("fullname"))

    # Некоторые ответы меню содержат группы прямо в списке products.
    for product in raw_products:
        if product.get("group") is True:
            add_group(
                product.get("uuid"),
                product.get("name") or product.get("fullname"),
            )

    products: list[dict] = []
    has_uncategorized = False
    for product in raw_products:
        if product.get("group") is True or not product.get("uuid"):
            continue
        if product.get("allowToSell") is False or product.get("isUnavailable") is True:
            continue

        parent = str(product.get("parentUuid") or "")
        if parent not in group_ids:
            parent = UNCATEGORIZED_ID
            has_uncategorized = True

        products.append({
            **product,
            "uuid": str(product["uuid"]),
            "name": product.get("name") or product.get("fullname") or "Товар",
            "group": False,
            "parentUuid": parent,
        })

    if has_uncategorized:
        groups.append({
            "uuid": UNCATEGORIZED_ID,
            "name": UNCATEGORIZED_NAME,
            "group": True,
        })

    return [*groups, *products]


def parse_product_price(product: dict) -> Decimal:
    try:
        price = Decimal(str(product.get("price")))
    except (InvalidOperation, TypeError, ValueError):
        raise DeliveryOrderError(
            f"У товара {product.get('name') or product.get('uuid')} некорректная цена.",
            status_code=502,
        )
    if not price.is_finite() or price < 0:
        raise DeliveryOrderError("Некорректная цена товара", status_code=502)
    try:
        return price.quantize(MONEY_STEP, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise DeliveryOrderError("Некорректная цена товара", status_code=502)


def _measure_fields(product: dict) -> tuple[str, int, int]:
    measure_name = str(product.get("measureName") or "шт").strip() or "шт"
    key = measure_name.lower().rstrip(".")
    precision = 0
    code = 796
    if key in _MEASURE_CODES:
        code, precision = _MEASURE_CODES[key]
    return measure_name, precision, code


def _build_position(
    product: dict,
    product_uuid: str,
    quantity: Decimal,
    price: Decimal,
    order_uuid: str,
) -> dict:
    measure_name, precision, measure_code = _measure_fields(product)
    return {
        "uuid": str(
            uuid5(
                NAMESPACE_URL,
                f"9bar-delivery-position:{order_uuid}:{product_uuid}",
            )
        ),
        "productUuid": product_uuid,
        "name": product.get("name") or product.get("fullname") or "Товар",
        "price": float(price),
        "priceWithDiscountPosition": float(price),
        "quantity": float(quantity),
        "measureName": measure_name,
        "measurePrecision": precision,
        "measure": {
            "name": measure_name,
            "precision": precision,
            "code": measure_code,
        },
        "productType": product.get("type") or "NORMAL",
        "taxNumber": product.get("tax") or "NO_VAT",
        "settlementMethod": {"class": "FULL_PAYMENT"},
    }


def build_delivery_order(
    *,
    order_uuid: str,
    store_uuid: str,
    customer_name: str,
    phone: str,
    address: str,
    comment: str,
    payment_method: str,
    delivery_at: int | None,
    requested_positions: list[tuple[str, Decimal]],
    menu_raw: Any,
) -> dict:
    """
    Проверяет состав заказа по меню Delivery API и собирает тело POST /order.
    Цены и сумма считаются на сервере, данные браузера о цене не принимаются.
    """
    products = extract_items(menu_raw, "products")
    available = {
        str(product["uuid"]): product
        for product in products
        if product.get("uuid")
        and product.get("group") is not True
        and product.get("allowToSell") is not False
        and product.get("isUnavailable") is not True
    }

    position_payloads: list[dict] = []
    items: list[dict] = []
    total = Decimal("0")

    for product_uuid, quantity in requested_positions:
        product = available.get(product_uuid)
        if not product:
            raise DeliveryOrderError(
                f"Товар {product_uuid} больше недоступен. Обновите меню.",
                status_code=409,
            )

        price = parse_product_price(product)
        try:
            line_total = (price * quantity).quantize(
                MONEY_STEP, rounding=ROUND_HALF_UP
            )
            total = (total + line_total).quantize(
                MONEY_STEP, rounding=ROUND_HALF_UP
            )
        except InvalidOperation:
            raise DeliveryOrderError("Некорректная цена товара", status_code=502)

        position_payloads.append(
            _build_position(product, product_uuid, quantity, price, order_uuid)
        )
        items.append({
            "product_uuid": product_uuid,
            "product_name": product.get("name") or product.get("fullname") or "Товар",
            "price": float(price),
            "quantity": float(quantity),
            "line_total": float(line_total),
        })

    if not position_payloads:
        raise DeliveryOrderError("Корзина пуста", status_code=422)

    # Delivery API воспринимает наличие order.uuid как обновление
    # существующего заказа и возвращает 404, если такого заказа ещё нет.
    # Поэтому при создании uuid не передаём, а сохраняем внутренний код
    # в комментарии, чтобы можно было найти заказ при сверке.
    comment_parts = ["Заказ через 9Bar Online."]
    if comment:
        comment_parts.append(comment)
    comment_parts.append(delivery_order_marker(order_uuid))

    order = {
        "store_uuid": store_uuid,
        "payment_method": payment_method,
        "delivery_at": delivery_at,
        "comment": " ".join(comment_parts),
        "positions": position_payloads,
    }
    client = {
        "phone": phone,
        "name": customer_name,
        "addresses": [{"address": address}],
    }

    return {
        "payload": {"order": order, "client": client},
        "total": total,
        "items": items,
    }


def delivery_order_marker(order_uuid: str) -> str:
    return f"[9bar:{order_uuid}]"


def normalize_delivery_address(value: Any) -> str:
    return " ".join(str(value or "").strip().casefold().split())


def _phone_digits(value: Any) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def extract_delivery_client(result: Any) -> dict[str, Any] | None:
    if isinstance(result, dict):
        client = result.get("client")
        if isinstance(client, dict):
            return client
        if result.get("uuid"):
            return result
    if isinstance(result, list):
        clients = [item for item in result if isinstance(item, dict)]
        if len(clients) == 1:
            return clients[0]
    return None


def find_delivery_client(
    clients_result: Any,
    phone: str,
) -> dict[str, Any] | None:
    """Находит существующего клиента по номеру телефона в ответе GET /client."""
    clients = extract_items(clients_result, "clients")
    target = _phone_digits(phone)

    def same_phone(value: Any) -> bool:
        candidate = _phone_digits(value)
        if not target or not candidate:
            return False
        if candidate == target:
            return True
        return (
            len(target) >= 10
            and len(candidate) >= 10
            and candidate[-10:] == target[-10:]
        )

    for client in clients:
        if same_phone(client.get("phone")):
            return client
    if len(clients) == 1:
        return clients[0]
    return None


def apply_existing_delivery_client(
    payload: dict[str, Any],
    existing_client: dict[str, Any] | None,
    *,
    customer_name: str,
    phone: str,
    address: str,
) -> None:
    """
    Перестраивает payload заказа под существующего клиента.

    Delivery API создаёт нового клиента при передаче блока client без uuid
    и падает с duplicate entry по account_phone, если телефон уже есть.
    Для существующего клиента передаём его uuid и полный список адресов,
    поставив нужный адрес первым: API подставит его в order.address_uuid.
    """
    if not isinstance(existing_client, dict) or not existing_client.get("uuid"):
        return

    client_uuid = str(existing_client["uuid"])
    order = payload.setdefault("order", {})
    order["client_uuid"] = client_uuid

    addresses: list[dict[str, Any]] = []
    for value in existing_client.get("addresses") or []:
        if not isinstance(value, dict):
            continue
        raw_address = str(value.get("address") or "").strip()
        if not raw_address:
            continue
        item: dict[str, Any] = {"address": raw_address}
        if value.get("uuid"):
            item["uuid"] = str(value["uuid"])
        if value.get("name"):
            item["name"] = str(value["name"])
        if value.get("comment") is not None:
            item["comment"] = value["comment"]
        addresses.append(item)

    target = normalize_delivery_address(address)
    matching = next(
        (
            item for item in addresses
            if normalize_delivery_address(item["address"]) == target
            and item.get("uuid")
        ),
        None,
    )
    if matching is not None:
        order["address_uuid"] = matching["uuid"]
        ordered_addresses = [
            matching,
            *[item for item in addresses if item is not matching],
        ]
    else:
        ordered_addresses = [
            {"address": str(address).strip()},
            *[
                item for item in addresses
                if normalize_delivery_address(item["address"]) != target
            ],
        ]

    payload["client"] = {
        "uuid": client_uuid,
        "phone": existing_client.get("phone") or phone,
        "name": customer_name or existing_client.get("name") or "",
        "addresses": ordered_addresses,
    }


def find_delivery_order_in_list(
    orders_result: Any,
    order_uuid: str,
) -> dict[str, Any] | None:
    """Ищет заказ в ответе GET /order по uuid или внутреннему маркеру."""
    marker = delivery_order_marker(order_uuid)
    for order in extract_items(orders_result, "orders"):
        if str(order.get("uuid") or "") == str(order_uuid):
            return order
        if marker in str(order.get("comment") or ""):
            return order
    return None


def extract_delivery_order_result(
    result: Any,
) -> tuple[str | None, str | None, str | None, float | None]:
    """Возвращает (uuid, number, status, total) из ответа POST/GET /order."""
    if not isinstance(result, dict):
        return None, None, None, None

    order = result.get("order")
    if not isinstance(order, dict):
        order = {}

    external_uuid = order.get("uuid")
    external_number = order.get("number")
    delivery_status = order.get("status")

    status_object = result.get("status")
    if not delivery_status and isinstance(status_object, dict):
        delivery_status = status_object.get("id")

    total = order.get("total")
    if total is not None:
        try:
            total = float(total)
        except (TypeError, ValueError):
            total = None

    return external_uuid, external_number, delivery_status, total
