import re

SEATS = {"một": 1, "hai": 2, "ba": 3, "bốn": 4}
PLACE = r"[^\W\d_][\w .,'’\-/]{0,79}"
TIME = r"\d{1,2}\s*(?:giờ|h|:\d{2})(?:\s+(?:sáng|chiều|tối))?(?:\s+(?:hôm nay|ngày mai|mai))?"


def reply(text: str, draft: dict) -> str:
    """Collect a draft only. Canonical places and trips come from RouteShare."""
    search = re.fullmatch(
        rf"(?:tìm|tìm chuyến|tìm cho tôi)(?:\s+(?P<seats>[1-4]|một|hai|ba|bốn)\s+ghế)?\s+đi\s+(?P<destination>{PLACE})",
        text, re.IGNORECASE,
    )
    pickup = re.fullmatch(rf"(?:ở|đón ở|đón tại)\s+({PLACE})", text, re.IGNORECASE)
    if search:
        destination = search["destination"].strip()
        if draft.get("destination") != destination:
            draft.clear()
        draft["destination"] = destination
        if search["seats"]:
            seats = search["seats"].lower()
            draft["seats"] = SEATS.get(seats) or int(seats)
    elif draft.get("destination") and pickup:
        draft["pickup"] = pickup[1].strip()
    elif draft.get("pickup") and re.fullmatch(TIME, text, re.IGNORECASE):
        draft["departureText"] = text
    elif (draft.get("departureText") and not draft.get("seats")
          and re.fullmatch(r"[1-4]", text)):
        draft["seats"] = int(text)
    else:
        return 'Bạn có thể nhập “Tìm hai ghế đi Biên Hòa”, rồi bổ sung điểm đón và giờ đi.'

    if not draft.get("pickup"):
        return "Bạn muốn đón ở đâu?"
    if not draft.get("departureText"):
        return "Bạn muốn đi ngày nào, lúc mấy giờ?"
    if not draft.get("seats"):
        return "Bạn cần bao nhiêu ghế?"
    return "Mình đã ghi nhận tiêu chí. Tra cứu trong chat chưa kết nối. Bạn có thể mở Tìm chuyến để tiếp tục."
