import os
from dataclasses import dataclass

@dataclass
class Settings:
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
    app_secret: str = os.getenv("APP_SECRET", "")
    bot_token: str = os.getenv("BOT_TOKEN", "")
    orders_enabled: bool = os.getenv(
        "ORDERS_ENABLED",
        "false"
    ).lower() in ("1", "true", "yes", "on")

settings = Settings()
