import ssl
import unittest
from unittest.mock import patch

import httpx

from src.parser.megapolis.megapolis_client import ClientMP


class MegapolisClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_get_objects(self):
        payload = {"total": 1, "items": [{"plan_object_id": 42}]}
        tls = ssl.create_default_context()

        def handle(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/ext/v1/objects")
            self.assertEqual(request.url.params["limit"], "1")
            self.assertEqual(request.url.params["offset"], "10")
            self.assertEqual(request.headers["X-API-Key"], "test-token")
            return httpx.Response(200, json=payload)

        async_client = httpx.AsyncClient
        with patch.object(httpx, "AsyncClient") as constructor:
            constructor.side_effect = lambda **kwargs: async_client(
                transport=httpx.MockTransport(handle), **kwargs
            )
            client = ClientMP("https://megapolis.example", "test-token", verify=tls, api_prefix="/ext/v1")

        self.addAsyncCleanup(client.aclose)
        self.assertIs(constructor.call_args.kwargs["verify"], tls)
        self.assertEqual(await client.get_objects(limit=1, offset=10), payload)
