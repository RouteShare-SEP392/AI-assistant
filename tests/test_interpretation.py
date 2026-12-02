import unittest
from unittest.mock import Mock

from interpretation import Context, Interpretation, interpret


class InterpretationTests(unittest.TestCase):
    def context(self, text, **extra):
        return Context(text=text, vietnamNow="2026-11-25T08:00:00+07:00", **extra)

    def test_driver_help_topics_accepted_during_publication_draft(self):
        for text, topic in (
            ("Làm sao để được duyệt tài xế?", "DRIVER_ONBOARDING"),
            ("Đăng chuyến cần những gì?", "DRIVER_PUBLISHING"),
            ("Ví phải còn bao nhiêu?", "DRIVER_FEE_BALANCE"),
            ("Nạp ví ở đâu?", "DRIVER_FEE_TOPUP"),
        ):
            with self.subTest(topic=topic):
                context = self.context(text, activeIntent="PUBLISH_TRIP")
                provider = Mock(return_value={
                    "status": "INTERPRETED", "intent": "APP_HELP", "helpTopic": topic,
                })
                result = interpret(context, provider)
                self.assertEqual(result.helpTopic, topic)
                self.assertIsNone(result.publicationPatch)

    def test_simple_search_skips_provider(self):
        provider = Mock()
        result = interpret(self.context("Tìm hai ghế đi Biên Hòa"), provider)
        self.assertEqual(result.status, "INTERPRETED")
        self.assertEqual(result.patch, {"destinationText": "Biên Hòa", "seatsNeeded": 2})
        provider.assert_not_called()

    def test_publication_turn_is_interpreted_by_provider(self):
        context = self.context(
            "Sáng 1/12/2026 mình lái xe từ Công viên Gia Định đến Quảng trường Lâm Viên. Mình khởi hành lúc 7 giờ.",
            activeIntent="PUBLISH_TRIP",
        )
        provider = Mock(return_value={
            "status": "INTERPRETED", "intent": "PUBLISH_TRIP",
            "publicationPatch": {
                "origin": "Công viên Gia Định", "destination": "Quảng trường Lâm Viên",
                "departure": "01/12/2026 07:00",
            },
        })
        result = interpret(context, provider)
        provider.assert_called_once_with(context)
        self.assertEqual(result.publicationPatch.departure, "01/12/2026 07:00")

    def test_search_with_pickup_and_time_uses_provider(self):
        context = self.context(
            "Tìm 1 ghế đi nhà văn hóa sinh viên thủ đức, đón ở FPT university HCM 7h30 ngày mai"
        )
        patch = {
            "pickupText": "FPT university HCM",
            "destinationText": "nhà văn hóa sinh viên thủ đức",
            "departureText": "2026-11-26T07:30+07:00",
            "seatsNeeded": 1,
        }
        provider = Mock(return_value={
            "status": "INTERPRETED", "intent": "SEARCH_TRIPS", "patch": patch,
        })
        self.assertEqual(interpret(context, provider).patch, patch)
        provider.assert_called_once_with(context)

    def test_complex_edit_uses_provider_once(self):
        context = self.context("Dời trễ hơn một tiếng, chỉ còn một ghế",
                               activeIntent="SEARCH_TRIPS")
        provider = Mock(return_value={
            "status": "INTERPRETED", "intent": "SEARCH_TRIPS",
            "patch": {"departureShiftMinutes": 60, "seatsNeeded": 1},
        })
        result = interpret(context, provider)
        self.assertEqual(result.patch["departureShiftMinutes"], 60)
        provider.assert_called_once_with(context)

    def test_untrusted_action_or_invalid_patch_is_unavailable(self):
        for patch in [{"bookingId": "abc"}, {"seatsNeeded": 9}, {"seatsNeeded": "2"}]:
            provider = Mock(return_value={
                "status": "INTERPRETED", "intent": "SEARCH_TRIPS", "patch": patch,
            })
            self.assertEqual(interpret(self.context("Xin chuyển sang chuyến tiếp theo"), provider),
                             Interpretation(status="UNAVAILABLE"))

    def test_ambiguous_pickup_remains_ambiguous(self):
        provider = Mock(return_value={"status": "AMBIGUOUS", "reason": "AMBIGUOUS_PICKUP"})
        result = interpret(self.context("Ngay cổng chợ nha", pendingField="PICKUP"), provider)
        self.assertEqual(result.reason, "AMBIGUOUS_PICKUP")

    def test_app_help_accepts_only_known_topics(self):
        context = self.context("Ứng dụng này có giống dịch vụ gọi xe thông thường không?")
        provider = Mock(return_value={
            "status": "INTERPRETED", "intent": "APP_HELP", "helpTopic": "OVERVIEW",
        })
        self.assertEqual(interpret(context, provider).helpTopic, "OVERVIEW")
        provider.return_value["helpTopic"] = "ADMIN_SECRET"
        self.assertEqual(interpret(context, provider).status, "UNAVAILABLE")

    def test_off_topic_and_missing_provider(self):
        reply = "Mình chưa thể giúp viết bài luận. Mình có thể giúp bạn tìm chuyến hoặc đăng chuyến lẻ trên RouteShare."
        provider = Mock(return_value={"status": "OUT_OF_SCOPE", "scopeReply": reply})
        context = self.context("Viết giúp tôi một bài luận")
        result = interpret(context, provider)
        self.assertEqual(result.status, "OUT_OF_SCOPE")
        self.assertEqual(result.scopeReply, reply)
        provider.assert_called_once_with(context)
        self.assertEqual(interpret(self.context("Cho tôi ghé bên cổng sau"), None).status,
                         "UNAVAILABLE")
