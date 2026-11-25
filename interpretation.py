import re
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal
from urllib.error import URLError

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

SEATS = {"một": 1, "hai": 2, "ba": 3, "bốn": 4}
PLACE = r"[^\W\d_][\w .,'’\-/]{0,79}"
TIME = r"\d{1,2}\s*(?:giờ|h|:\d{2})(?:\s+(?:sáng|chiều|tối))?(?:\s+(?:hôm nay|ngày mai|mai))?"

Intent = Literal["SEARCH_TRIPS", "VIEW_UPCOMING", "VIEW_HISTORY"]
PendingField = Literal["PICKUP", "DESTINATION", "DEPARTURE", "SEATS"]
PlaceText = Annotated[str, Field(min_length=1, max_length=120)]
SlotText = Annotated[str, Field(min_length=1, max_length=100)]


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    pickupText: PlaceText | None = None
    destinationText: PlaceText | None = None
    departureText: SlotText | None = None
    seatsNeeded: Annotated[int, Field(ge=1, le=4)] | None = None
    departureShiftMinutes: Annotated[int, Field(ge=-1440, le=1440)] | None = None


class Context(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=2000)
    activeIntent: Intent | None = None
    pendingField: PendingField | None = None
    draft: Draft = Field(default_factory=Draft)
    vietnamNow: str = Field(max_length=35)

    @field_validator("vietnamNow")
    @classmethod
    def validate_clock(cls, value: str) -> str:
        if not value.endswith("+07:00"):
            raise ValueError("Expected Vietnam time")
        datetime.fromisoformat(value)
        return value


class Interpretation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["INTERPRETED", "AMBIGUOUS", "OUT_OF_SCOPE", "UNAVAILABLE"]
    intent: Intent | None = None
    patch: dict = Field(default_factory=dict)
    reason: Literal["AMBIGUOUS_INTENT", "AMBIGUOUS_PICKUP", "AMBIGUOUS_DESTINATION", "AMBIGUOUS_TIME"] | None = None

    @model_validator(mode="after")
    def validate_outcome(self):
        if self.status == "INTERPRETED" and self.intent is not None and self.reason is None:
            self.patch = Draft.model_validate(self.patch).model_dump(exclude_none=True)
            if self.patch and self.intent != "SEARCH_TRIPS":
                raise ValueError("Only searches accept patches")
        elif self.status == "AMBIGUOUS" and self.reason and self.intent is None and not self.patch:
            pass
        elif self.status in ("OUT_OF_SCOPE", "UNAVAILABLE") and not (self.intent or self.patch or self.reason):
            pass
        else:
            raise ValueError("Invalid interpretation outcome")
        return self


def parse(context: Context) -> Interpretation | None:
    text = context.text.casefold().strip(" .?!")
    direct = {
        "xem lịch sử": "VIEW_HISTORY",
        "chuyến sắp tới": "VIEW_UPCOMING",
        "xem chuyến sắp tới": "VIEW_UPCOMING",
        "tìm chuyến": "SEARCH_TRIPS",
    }
    if text in direct:
        return Interpretation(status="INTERPRETED", intent=direct[text])
    if re.fullmatch(r"(?:viết|soạn)(?: giúp)?(?: tôi| mình)? (?:một )?(?:bài luận|cv|bài văn)", text):
        return Interpretation(status="OUT_OF_SCOPE")
    search = re.fullmatch(
        rf"(?:tìm|tìm chuyến|tìm cho tôi)(?:\s+(?P<seats>[1-4]|một|hai|ba|bốn)\s+ghế)?\s+đi\s+(?P<destination>{PLACE})",
        context.text, re.IGNORECASE,
    )
    if search:
        patch = {"destinationText": search["destination"].strip()}
        if search["seats"]:
            seats = search["seats"].casefold()
            patch["seatsNeeded"] = SEATS.get(seats) or int(seats)
        return Interpretation(status="INTERPRETED", intent="SEARCH_TRIPS", patch=patch)
    if context.activeIntent != "SEARCH_TRIPS":
        return None
    pickup = re.fullmatch(rf"(?:ở|đón ở|đón tại)\s+({PLACE})", context.text, re.IGNORECASE)
    if context.pendingField == "PICKUP" and pickup:
        return Interpretation(status="INTERPRETED", intent="SEARCH_TRIPS", patch={"pickupText": pickup[1]})
    if context.pendingField == "SEATS" and text in (*SEATS, "1", "2", "3", "4"):
        return Interpretation(status="INTERPRETED", intent="SEARCH_TRIPS",
                              patch={"seatsNeeded": SEATS.get(text) or int(text)})
    time_change = re.fullmatch(rf"đổi giờ đi (?:thành|sang)\s+(?P<time>{TIME})", text)
    if time_change:
        return Interpretation(status="INTERPRETED", intent="SEARCH_TRIPS",
                              patch={"departureText": time_change["time"]})
    if (context.pendingField == "DEPARTURE" or
            (context.pendingField is None and context.draft.departureText)) and re.fullmatch(TIME, text):
        return Interpretation(status="INTERPRETED", intent="SEARCH_TRIPS", patch={"departureText": text})
    return None


def interpret(context: Context, provider: Callable | None) -> Interpretation:
    parsed = parse(context)
    if parsed is not None:
        return parsed
    if provider is not None:
        try:
            return Interpretation.model_validate(provider(context))
        except (ValidationError, ValueError, TypeError, KeyError, IndexError, URLError, TimeoutError):
            pass
    return Interpretation(status="UNAVAILABLE")
