"""Version one permits two synthetic fixtures only. No prompts or business IDs."""

from dataclasses import dataclass
from uuid import UUID

TOPICS = ("guide", "limits")
CHANNELS = ("pwa", "personnel")
RESULTS = ("guide", "limits", "expired", "denied", "failed")


@dataclass(frozen=True, slots=True)
class Request:
    key: UUID
    channel: str
    topic: str

    def __post_init__(self):
        if (
            type(self.key) is not UUID
            or self.key.version != 4
            or type(self.channel) is not str
            or self.channel not in CHANNELS
            or type(self.topic) is not str
            or self.topic not in TOPICS
        ):
            raise ValueError("Invalid rehearsal request")

    @classmethod
    def parse(cls, data):
        if (
            type(data) is not dict
            or set(data) != {"key", "channel", "topic"}
            or type(data["key"]) is not str
            or len(data["key"]) != 36
        ):
            raise ValueError("Invalid rehearsal envelope")
        key = UUID(data["key"])
        if str(key) != data["key"]:
            raise ValueError("Noncanonical key")
        return cls(key, data["channel"], data["topic"])


@dataclass(frozen=True, slots=True)
class Response:
    request_id: UUID
    conversation_id: UUID
    message_id: UUID
    response_id: UUID | None
    status: str
    text: str
