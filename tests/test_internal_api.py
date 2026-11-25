import json
import unittest
from types import SimpleNamespace

from fastapi import HTTPException

from assistant_api import interpret_turn


class InternalApiTests(unittest.IsolatedAsyncioTestCase):
    def request(self, key, payload=b""):
        async def stream():
            yield payload

        state = SimpleNamespace(internal_secret="x" * 32, provider=None)
        return SimpleNamespace(
            app=SimpleNamespace(state=state), headers={"x-assistant-service-key": key}, stream=stream,
        )

    async def test_authenticates_before_reading_invalid_body(self):
        with self.assertRaises(HTTPException) as denied:
            await interpret_turn(self.request("wrong", b"invalid body"))
        self.assertEqual(denied.exception.status_code, 401)

    async def test_matches_the_nestjs_contract_without_a_provider_key(self):
        body = json.dumps({
            "text": "Tìm hai ghế đi Biên Hòa",
            "vietnamNow": "2026-11-25T08:00:00+07:00",
        }).encode()
        result = await interpret_turn(self.request("x" * 32, body))
        self.assertEqual(result.model_dump(exclude_none=True), {
            "status": "INTERPRETED",
            "intent": "SEARCH_TRIPS",
            "patch": {"destinationText": "Biên Hòa", "seatsNeeded": 2},
        })
