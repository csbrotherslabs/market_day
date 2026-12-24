"""Provider-shaped synthetic adapters, no network client, URL, token or contact."""
from dataclasses import dataclass
from django.conf import settings
from .contracts import Channel, SubmissionOutcome, SubmissionReceipt
from .mock import MockGateway, MockTransport, CommunicationDenied


@dataclass(frozen=True)
class MockMetaAdapter:
    provider: str = "mock_meta"
    channel: Channel = Channel.WHATSAPP

    def submit(self, intent, *, now, outcome=SubmissionOutcome.ACCEPTED):
        return _submit(self, intent, now, outcome)


@dataclass(frozen=True)
class MockSMSAdapter:
    provider: str = "mock_sms"
    channel: Channel = Channel.SMS

    def submit(self, intent, *, now, outcome=SubmissionOutcome.ACCEPTED):
        return _submit(self, intent, now, outcome)


def reference(provider, identifier):
    return f"{provider}-{identifier.hex}"


def adapter_for(channel):
    if channel == Channel.WHATSAPP:
        return MockMetaAdapter()
    if channel == Channel.SMS:
        return MockSMSAdapter()
    raise CommunicationDenied("Unsupported synthetic channel")


def _submit(adapter, intent, now, outcome):
    if (settings.DEBUG or settings.DJANGO_ENV not in ("development", "test")
            or settings.MD8_COMMUNICATION.mode != "mock" or intent.template.channel != adapter.channel):
        raise CommunicationDenied("Synthetic transport unavailable")
    result = MockGateway(settings.MD8_COMMUNICATION, (MockTransport(adapter.channel, outcome),)).submit(intent, now=now)
    return SubmissionReceipt(result.request_id, result.outcome,
        reference(adapter.provider, intent.request_id) if result.outcome == SubmissionOutcome.ACCEPTED else None)
