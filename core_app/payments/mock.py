"""Bounded process-local simulator. Never touches networks, accounts, orders or money."""
from threading import RLock
from uuid import UUID

from .config import PaymentConfig
from .contracts import (Operation, PaymentRequest, ProviderObservation, ProviderStatus,
                        StatementPage, Submission, SubmissionReceipt)


class PaymentDenied(Exception):
    """Redacted failure, never includes contact, provider payload or account data."""


class MockPaymentProvider:
    """Synthetic fixed scenario, replay-safe within one instance, no durable guarantees."""

    def __init__(self, config: PaymentConfig, *, submission=Submission.ACCEPTED,
                 observation=ProviderStatus.PENDING):
        if type(config) is not PaymentConfig or config.mode != "mock":
            raise PaymentDenied("Synthetic payment provider disabled")
        if not isinstance(submission, Submission) or not isinstance(observation, ProviderStatus):
            raise PaymentDenied("Invalid synthetic scenario")
        if submission is Submission.REJECTED and observation is not ProviderStatus.FAILED:
            raise PaymentDenied("Rejected submission cannot produce successful observation")
        if submission is Submission.UNKNOWN and observation not in (ProviderStatus.UNKNOWN, ProviderStatus.PENDING):
            raise PaymentDenied("Uncertain scenario requires separate reconciliation")
        self._config = config
        self._submission = submission
        self._observation = observation
        self._lock = RLock()
        self._records = {}
        self._attempts = 0

    def submit(self, request):
        if type(request) is not PaymentRequest:
            raise PaymentDenied("Invalid synthetic payment request")
        with self._lock:
            prior = self._records.get(request.request_id)
            if prior:
                if prior[0] != request:
                    raise PaymentDenied("Synthetic request conflict")
                return prior[1]
            if self._attempts >= self._config.attempt_limit:
                raise PaymentDenied("Synthetic attempt ceiling reached")
            if request.operation is Operation.REFUND:
                original = self._records.get(request.original_collection)
                if (not original or original[0].operation is not Operation.COLLECT
                        or original[2].status is not ProviderStatus.SUCCEEDED
                        or original[0].subject_id != request.subject_id
                        or original[0].channel is not request.channel):
                    raise PaymentDenied("Unverified synthetic refund target")
                reserved = sum(record[0].amount_minor for record in self._records.values()
                               if record[0].operation is Operation.REFUND
                               and record[0].original_collection == request.original_collection
                               and record[2].status is not ProviderStatus.FAILED)
                if reserved + request.amount_minor > original[0].amount_minor:
                    raise PaymentDenied("Synthetic refund ceiling exceeded")
            self._attempts += 1
            reference = f"mock-{request.request_id.hex}"
            receipt = SubmissionReceipt(request.request_id, self._submission,
                                        reference if self._submission is Submission.ACCEPTED else None)
            observed = ProviderObservation(request.request_id, request.operation, reference,
                                           self._observation, request.amount_minor, request.currency)
            self._records[request.request_id] = (request, receipt, observed)
            return receipt

    def verify(self, request_id):
        if not isinstance(request_id, UUID):
            raise PaymentDenied("Invalid synthetic reference")
        with self._lock:
            record = self._records.get(request_id)
            if not record:
                raise PaymentDenied("Synthetic reference unavailable")
            return record[2]

    def verify_bound_request(self, request):
        """Verify immutable simulator request; no subject/channel substitution."""
        if type(request) is not PaymentRequest:
            raise PaymentDenied("Invalid synthetic request")
        with self._lock:
            record = self._records.get(request.request_id)
            if not record or record[0] != request:
                raise PaymentDenied("Synthetic request binding mismatch")
            return record[2]

    def statement(self, *, offset=0, limit=100):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise PaymentDenied("Invalid synthetic statement page")
        with self._lock:
            records = tuple(self._records.values())
            page = tuple(record[2] for record in records[offset:offset + limit])
            return StatementPage(page, offset + limit if offset + limit < len(records) else None)

    def usage(self):
        with self._lock:
            return {"attempts": self._attempts, "limit": self._config.attempt_limit}


def configured_provider(**scenario):
    from django.conf import settings
    config = settings.MD9_PAYMENT
    if config.environment != settings.DJANGO_ENV:
        raise PaymentDenied("Synthetic environment mismatch")
    return MockPaymentProvider(config, **scenario)
