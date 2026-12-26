"""Strict, default-off configuration for the synthetic MD8 foundation."""
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class CommunicationConfig:
    environment: str
    mode: str = "disabled"
    daily_attempt_limit: int = 0
    alert_percent: int = 80
    timeout_seconds: int = 5

    def __post_init__(self):
        if self.environment not in ("development", "test", "production", "alpha"):
            raise ValueError("Invalid communication environment")
        if self.mode not in ("disabled", "mock"):
            raise ValueError("MD8.A does not support live communication")
        if self.environment == "production" and self.mode != "disabled":
            raise ValueError("MD8.A communication is disabled in production")
        if type(self.daily_attempt_limit) is not int or not 0 <= self.daily_attempt_limit <= 100000:
            raise ValueError("Invalid MD8 daily attempt limit")
        if type(self.alert_percent) is not int or not 1 <= self.alert_percent <= 100:
            raise ValueError("Invalid MD8 alert threshold")
        if type(self.timeout_seconds) is not int or not 1 <= self.timeout_seconds <= 30:
            raise ValueError("Invalid MD8 timeout")
        if self.mode == "mock" and self.daily_attempt_limit == 0:
            raise ValueError("Mock mode requires an explicit positive attempt limit")


def load_config(environment: str, values: Mapping[str, str]) -> CommunicationConfig:
    def integer(name, default):
        raw = values.get(name, str(default))
        if not isinstance(raw, str) or not raw.isascii() or not raw.isdecimal() or len(raw) > 6:
            raise ValueError(f"Invalid {name}")
        return int(raw)

    return CommunicationConfig(
        environment=environment, mode=values.get("MD8_COMMUNICATION_MODE", "disabled"),
        daily_attempt_limit=integer("MD8_DAILY_ATTEMPT_LIMIT", 0),
        alert_percent=integer("MD8_USAGE_ALERT_PERCENT", 80),
        timeout_seconds=integer("MD8_TRANSPORT_TIMEOUT_SECONDS", 5),
    )
