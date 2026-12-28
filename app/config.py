import os
from dataclasses import dataclass

from dotenv import load_dotenv


# Локальный .env подхватывается при запуске вне Bothost.
# В production переменные окружения имеют приоритет (override=False).
load_dotenv()


@dataclass
class Settings:
    # Устаревшая интеграция «Мой Ресторан» (самовывоз) отключена по умолчанию.
    # Рабочий сценарий сейчас — только Delivery API.
    resto_enabled: bool = os.getenv(
        "RESTO_ENABLED",
        "false"
    ).lower() in ("1", "true", "yes", "on")
    resto_base_url: str = os.getenv(
        "RESTO_BASE_URL",
        "https://resto.evotor.tech/api/3rdparty"
    )
    resto_api_token: str = os.getenv("RESTO_API_TOKEN", "")
    store_uuid: str = os.getenv("RESTO_STORE_UUID", "")
    delivery_base_url: str = os.getenv(
        "DELIVERY_BASE_URL",
        "https://delivery.evotor.tech/api/3rdparty"
    )
    delivery_api_token: str = os.getenv("DELIVERY_API_TOKEN", "")
    delivery_store_uuid: str = os.getenv("DELIVERY_STORE_UUID", "")
    delivery_enabled: bool = os.getenv(
        "DELIVERY_ENABLED",
        "false"
    ).lower() in ("1", "true", "yes", "on")
    delivery_payment_method: str = os.getenv(
        "DELIVERY_PAYMENT_METHOD",
        "cash"
    ).strip().lower()
    # Если задан, адрес доставки в Mini App заполняется им и блокируется,
    # а сервер использует только этот адрес при проверке и отправке заказа.
    delivery_fixed_address: str = os.getenv(
        "DELIVERY_FIXED_ADDRESS",
        ""
    ).strip()
    app_secret: str = os.getenv("APP_SECRET", "")
    bot_token: str = os.getenv("BOT_TOKEN", "")
    orders_enabled: bool = os.getenv(
        "ORDERS_ENABLED",
        "false"
    ).lower() in ("1", "true", "yes", "on")


settings = Settings()
