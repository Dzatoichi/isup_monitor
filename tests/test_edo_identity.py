import asyncio
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from src.parser.isup.auth import RegistryOpenError
from src.parser.isup.edo_identity import EdoProjectResolver


class EdoIdentityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixture = Path(__file__).parent / "fixtures" / "edo_projects.json"
        rows = json.loads(fixture.read_text(encoding="utf-8"))
        self.response = SimpleNamespace(
            ok=True, json=AsyncMock(return_value=rows), dispose=AsyncMock()
        )
        self.request = AsyncMock(return_value=self.response)
        self.resolver = EdoProjectResolver(self.request)

    async def test_parallel_lookups_share_the_directory(self):
        first = "00000000-0000-4000-8000-000000000001"
        results = await asyncio.gather(
            self.resolver.resolve({"attr_3369_": first}),
            self.resolver.resolve({"attr_5459_": first}),
        )
        self.assertEqual(results, [("000000000000000000000001", first)] * 2)
        self.request.assert_awaited_once_with("/api/project-service/projects")
        self.response.dispose.assert_awaited_once()

    async def test_ambiguous_match_is_rejected(self):
        with self.assertRaisesRegex(RegistryOpenError, "нескольким проектам"):
            await self.resolver.resolve({"attr_3369_": "00000000-0000-4000-8000-000000000002"})
