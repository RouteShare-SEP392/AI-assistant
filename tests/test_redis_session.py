import os
import unittest
from types import SimpleNamespace
from uuid import UUID, uuid4


@unittest.skipUnless(os.getenv("ASSISTANT_TEST_REDIS_URL"), "Local Redis not configured")
class RedisSessionTests(unittest.TestCase):
    def test_owner_context_replay_and_rate_limit(self):
        from fastapi import HTTPException
        from redis import Redis

        from assistant_api import Turn, get_conversation, open_conversation, prefix, send_turn

        store = Redis.from_url(os.environ["ASSISTANT_TEST_REDIS_URL"], decode_responses=True)
        self.addCleanup(store.close)
        owner = str(uuid4())
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=store)))
        first_session = UUID(open_conversation(request, owner)["conversationId"])
        self.addCleanup(
            lambda: store.delete(*list(store.scan_iter(match=f"{prefix(owner)}:*")))
        )
        with self.assertRaises(HTTPException) as denied:
            get_conversation(first_session, request, str(uuid4()))
        self.assertEqual(denied.exception.status_code, 404)

        first = Turn(messageId=uuid4(), text="Tìm hai ghế đi Biên Hòa")
        initial = send_turn(first_session, first, request, owner)
        self.assertEqual(initial["messages"][-1]["text"], "Bạn muốn đón ở đâu?")
        self.assertEqual(send_turn(first_session, first, request, owner), initial)
        second = Turn(messageId=uuid4(), text="Ở Bến Thành")
        self.assertEqual(send_turn(first_session, second, request, owner)["messages"][-1]["text"],
                         "Bạn muốn đi ngày nào, lúc mấy giờ?")
        next_session = UUID(open_conversation(request, owner)["conversationId"])
        with self.assertRaises(HTTPException) as expired:
            get_conversation(first_session, request, owner)
        self.assertEqual(expired.exception.status_code, 404)

        for _ in range(8):
            send_turn(next_session, Turn(messageId=uuid4(), text="Xin chào"), request, owner)
        with self.assertRaises(HTTPException) as limited:
            send_turn(next_session, Turn(messageId=uuid4(), text="Xin chào"), request, owner)
        self.assertEqual(limited.exception.status_code, 429)
