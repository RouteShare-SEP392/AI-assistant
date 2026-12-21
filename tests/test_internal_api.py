import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException, Response

from assistant_api import app, interpret_turn, lifespan
from openai_provider import OpenAiInterpreter


class InternalApiTests(unittest.IsolatedAsyncioTestCase):
    def test_only_exposes_internal_routes(self):
        self.assertEqual({route.path for route in app.routes}, {"/internal/v1/interpret", "/health/ready"})

    async def test_requires_service_secret_at_startup(self):
        for secret in ("", "short"):
            with patch.dict(os.environ, {"ASSISTANT_INTERNAL_SECRET": secret}):
                with self.assertRaisesRegex(ValueError, "ASSISTANT_INTERNAL_SECRET"):
                    async with lifespan(app):
                        self.fail("Started without a valid internal secret")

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
        response = Response()
        result = await interpret_turn(self.request("x" * 32, body), response)
        self.assertEqual(json.loads(response.headers["x-assistant-usage"]), {"source": "local"})
        self.assertEqual(result.model_dump(exclude_none=True), {
            "status": "INTERPRETED",
            "intent": "SEARCH_TRIPS",
            "patch": {"destinationText": "Biên Hòa", "seatsNeeded": 2},
        })

    async def test_reports_billable_tokens_even_when_provider_result_is_invalid(self):
        body = json.dumps({"text": "hello", "vietnamNow": "2026-11-25T08:00:00+07:00"}).encode()
        request = self.request("x" * 32, body)
        request.app.state.provider = OpenAiInterpreter("test-key", "test-model")
        provider_response = {"usage": {"prompt_tokens": 100, "completion_tokens": 20, "prompt_tokens_details": {"cached_tokens": 40}}, "choices": [{"finish_reason": "length"}]}
        with patch("openai_provider.urlopen") as call:
            call.return_value.__enter__.return_value.read.return_value = json.dumps(provider_response).encode()
            response = Response()
            result = await interpret_turn(request, response)
        self.assertEqual(result.status, "UNAVAILABLE")
        self.assertEqual(json.loads(response.headers["x-assistant-usage"]), {"source": "model", "model": "test-model", "inputTokens": 100, "outputTokens": 20, "cachedInputTokens": 40})
