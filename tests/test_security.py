import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from assistant_api import actor


class TokenTests(unittest.TestCase):
    def test_verifies_scope_audience_and_expiry(self):
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        request = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(public_key=private.public_key()))
        )
        owner = str(uuid4())
        now = datetime.now(timezone.utc)
        claims = {
            "sub": owner, "iss": "routeshare", "aud": "routeshare-assistant-chat",
            "scope": "assistant:chat", "iat": now, "exp": now + timedelta(minutes=1),
        }

        def credentials(overrides):
            return HTTPAuthorizationCredentials(
                scheme="Bearer", credentials=jwt.encode(claims | overrides, private, algorithm="RS256")
            )

        self.assertEqual(actor(request, credentials({})), owner)
        for overrides in [
            {"scope": "assistant:write"},
            {"aud": "wrong-service"},
            {"exp": now - timedelta(seconds=1)},
        ]:
            with self.subTest(overrides=overrides), self.assertRaises(HTTPException) as denied:
                actor(request, credentials(overrides))
            self.assertEqual(denied.exception.status_code, 401)
