from typing import Any
import httpx
from app.config import settings

class RestoAPIError(RuntimeError):
    pass

class RestoClient:
    def __init__(self):
        if not settings.resto_api_token:
            raise RestoAPIError("RESTO_API_TOKEN не настроен")
        self.base_url = settings.resto_base_url.rstrip("/")
        self.headers = {"Authorization": settings.resto_api_token}

    async def _request(self, method: str, path: str, **kwargs) -> Any:
        timeout = httpx.Timeout(20.0, connect=10.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.request(
                method, f"{self.base_url}{path}",
                headers=self.headers, **kwargs
            )
        if response.is_error:
            raise RestoAPIError(
                f"API Мой Ресторан вернул HTTP {response.status_code}: "
                f"{response.text[:1000]}"
            )
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    async def stores(self):
        return await self._request("GET", "/store")

    async def menu(self, store_uuid: str):
        return await self._request("GET", f"/product/{store_uuid}")

    async def get_order(self, store_uuid: str, order_uuid: str):
        return await self._request("GET", f"/order/{store_uuid}/{order_uuid}")

    async def create_order(self, store_uuid: str, payload: dict):
        return await self._request("POST", f"/order/{store_uuid}", json=payload)
