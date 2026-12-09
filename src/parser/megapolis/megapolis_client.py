from ssl import SSLContext

import httpx


class ClientMP:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout: float = 10.0,
        *,
        verify: SSLContext | bool = True,
        api_prefix: str = "/ext/v2",
    ):
        self.api_prefix = api_prefix.rstrip("/")
        self.client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            verify=verify,
            headers={
                "Accept": "application/json",
                "X-API-Key": api_key,
            },
        )

    async def get_objects(self, limit: int = 50, offset: int = 0) -> dict:
        response = await self.client.get(f"{self.api_prefix}/objects", params={"limit": limit, "offset": offset})
        response.raise_for_status()
        return response.json()

    async def get_fields(self) -> dict:
        response = await self.client.get(f"{self.api_prefix}/fields")
        response.raise_for_status()
        return response.json()

    async def aclose(self) -> None:
        await self.client.aclose()
