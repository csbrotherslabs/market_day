"""MD9.A: explicit synthetic-only financial configuration; no credential inputs."""
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class PaymentConfig:
    environment: str
    mode: str = "disabled"
    attempt_limit: int = 0
    timeout_seconds: int = 5

    def __post_init__(self):
        if self.environment not in ("development", "test", "production", "alpha"):
            raise ValueError("Invalid payment environment")
        if self.mode not in ("disabled", "mock"):
            raise ValueError("Live payments are unavailable")
        if self.environment == "production" and self.mode != "disabled":
            raise ValueError("Mock payments are unavailable in production")
        if type(self.attempt_limit) is not int or not 0 <= self.attempt_limit <= 10000:
            raise ValueError("Invalid synthetic payment attempt limit")
        if type(self.timeout_seconds) is not int or not 1 <= self.timeout_seconds <= 30:
            raise ValueError("Invalid payment timeout")
        if self.mode == "mock" and not self.attempt_limit:
            raise ValueError("Mock payments require an explicit positive attempt limit")


def load_config(environment: str, values: Mapping[str, str]) -> PaymentConfig:
    def number(key, default):
        value = values.get(key, str(default))
        if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 5:
            raise ValueError(f"Invalid {key}")
        return int(value)

    return PaymentConfig(environment, values.get("MD9_PAYMENT_MODE", "disabled"),
                         number("MD9_MOCK_ATTEMPT_LIMIT", 0),
                         number("MD9_TRANSPORT_TIMEOUT_SECONDS", 5))
