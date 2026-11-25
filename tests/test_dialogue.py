import unittest

from dialogue import reply


class DialogueTests(unittest.TestCase):
    def test_retains_destination_and_seats_across_turns(self):
        draft = {}
        self.assertEqual(
            reply("Tìm hai ghế đi Biên Hòa", draft),
            "Bạn muốn đón ở đâu?",
        )
        self.assertEqual(draft, {"destination": "Biên Hòa", "seats": 2})
        self.assertEqual(reply("Ở Bến Thành", draft), "Bạn muốn đi ngày nào, lúc mấy giờ?")
        self.assertEqual(draft["pickup"], "Bến Thành")

    def test_does_not_treat_unrelated_sentence_as_answer(self):
        draft = {"destination": "Biên Hòa", "seats": 2}
        reply("Viết giúp tôi một bài luận", draft)
        self.assertNotIn("pickup", draft)
