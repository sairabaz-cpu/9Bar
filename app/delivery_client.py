from typing import Any

import httpx

from app.config import settings


class DeliveryAPIError(RuntimeError):
    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        api_message: str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.api_message = api_message


class DeliveryClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        if not settings.delivery_api_token:
            raise DeliveryAPIError(
                "DELIVERY_API_TOKEN не настроен"
            )

        self.base_url = settings.delivery_base_url.rstrip("/")
        self.headers = {
            "Authorization": settings.delivery_api_token
        }
        self._transport = transport

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ):
        timeout = httpx.Timeout(30.0, connect=10.0)
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                transport=self._transport,
            ) as http:
                response = await http.request(
                    method,
                    f"{self.base_url}{path}",
                    headers=self.headers,
                    params=params,
                    json=json,
                )

            if response.is_error:
                api_message = None
                try:
                    error_payload = response.json()
                except ValueError:
                    error_payload = None
                if isinstance(error_payload, dict):
                    raw_message = (
                        error_payload.get("message")
                        or error_payload.get("detail")
                    )
                    if isinstance(raw_message, str) and raw_message.strip():
                        api_message = raw_message.strip()
                raise DeliveryAPIError(
                    f"HTTP {response.status_code}: "
                    f"{response.text[:1000]}",
                    status_code=response.status_code,
                    api_message=api_message,
                )
            if response.status_code == 204 or not response.content:
                return None
            try:
                return response.json()
            except ValueError as exc:
                raise DeliveryAPIError(
                    "API доставки вернул некорректный JSON"
                ) from exc

        except httpx.RequestError as exc:
            raise DeliveryAPIError(
                f"Ошибка подключения к API доставки: {exc}"
            ) from exc

    async def _get(self, path: str):
        return await self._request("GET", path)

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

    async def clients(self, phone: str | None = None):
        params = {"phone": phone} if phone else None
        return await self._request("GET", "/client", params=params)

    async def client(self, client_uuid: str):
        return await self._get(f"/client/{client_uuid}")

    async def save_client(self, client: dict[str, Any]):
        return await self._request(
            "POST",
            "/client",
            json={"client": client},
        )

    async def delete_client(self, client_uuid: str):
        return await self._request("DELETE", f"/client/{client_uuid}")

    async def orders(self, client_uuid: str | None = None):
        params = {"client_uuid": client_uuid} if client_uuid else None
        return await self._request("GET", "/order", params=params)

    async def order(self, order_uuid: str):
        return await self._get(f"/order/{order_uuid}")

    async def save_order(
        self,
        order: dict[str, Any],
        client: dict[str, Any] | None = None,
    ):
        """
        Создаёт или обновляет заказ.

        По контракту при создании заказа с новым клиентом передаётся
        блок `client` с адресом; при обновлении существующего заказа
        достаточно `order`.
        """
        body: dict[str, Any] = {"order": order}
        if client is not None:
            body["client"] = client
        return await self._request("POST", "/order", json=body)

    async def cancel_order(self, order_uuid: str):
        return await self._request(
            "PATCH",
            f"/order/cancel/{order_uuid}",
        )
