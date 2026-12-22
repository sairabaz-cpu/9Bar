import httpx

from app.config import settings


class DeliveryAPIError(Exception):
    pass


class DeliveryClient:
    def __init__(self):
        if not settings.delivery_api_token:
            raise DeliveryAPIError(
                "DELIVERY_API_TOKEN не настроен"
            )

        self.base_url = settings.delivery_base_url.rstrip("/")
        self.headers = {
            "Authorization": settings.delivery_api_token
        }

    async def _get(self, path):
        try:
            async with httpx.AsyncClient(
                timeout=30.0
            ) as http:
                response = await http.get(
                    f"{self.base_url}{path}",
                    headers=self.headers
                )

                response.raise_for_status()
                return response.json()

        except httpx.HTTPStatusError as exc:
            raise DeliveryAPIError(
                f"HTTP {exc.response.status_code}: "
                f"{exc.response.text[:1000]}"
            ) from exc

        except httpx.RequestError as exc:
            raise DeliveryAPIError(
                f"Ошибка подключения: {exc}"
            ) from exc

        except ValueError as exc:
            raise DeliveryAPIError(
                "API вернул некорректный JSON"
            ) from exc

    async def stores(self):
        return await self._get("/store")

    async def menu(self, store_uuid):
        return await self._get(
            f"/product/{store_uuid}"
        )

    async def groups(self, store_uuid):
        return await self._get(
            f"/product/groups/{store_uuid}"
        )