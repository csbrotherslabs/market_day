from typing import Protocol
from .contracts import TOPICS


class Provider(Protocol):
    def reply(self, topic: str) -> str: ...


class MockProvider:
    def reply(self, topic: str) -> str:
        if topic not in TOPICS:
            raise ValueError("Unsupported fixture")
        return topic
