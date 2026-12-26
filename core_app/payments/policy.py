"""Versioned commercial policy *drafts*. No live rates or automatic approval."""
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from .money import from_minor_units


class PolicyStatus(StrEnum):
    DRAFT = "draft"
    SYNTHETIC = "synthetic"


class Cadence(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MANUAL = "manual"


@dataclass(frozen=True)
class CommercialPolicy:
    policy_id: UUID
    revision: int
    status: PolicyStatus = PolicyStatus.DRAFT
    commission_bps: int | None = None
    service_fee_minor: int | None = None
    packaging_fee_minor: int | None = None
    delivery_policy_id: UUID | None = None
    tax_policy_id: UUID | None = None
    refund_policy_id: UUID | None = None
    compensation_policy_id: UUID | None = None
    procurement_policy_id: UUID | None = None
    processing_fee_policy_id: UUID | None = None
    settlement_cadence: Cadence | None = None

    def __post_init__(self):
        if not isinstance(self.policy_id, UUID) or type(self.revision) is not int or self.revision < 1:
            raise ValueError("Invalid policy identity")
        if not isinstance(self.status, PolicyStatus):
            raise ValueError("Unapproved commercial policy state")
        if self.commission_bps is not None and (
            type(self.commission_bps) is not int or not 0 <= self.commission_bps <= 10000
        ):
            raise ValueError("Invalid commission basis points")
        for amount in (self.service_fee_minor, self.packaging_fee_minor):
            if amount is not None:
                from_minor_units(amount)
        for reference in (self.delivery_policy_id, self.tax_policy_id, self.refund_policy_id,
                          self.compensation_policy_id, self.procurement_policy_id, self.processing_fee_policy_id):
            if reference is not None and not isinstance(reference, UUID):
                raise ValueError("Invalid policy reference")
        if self.settlement_cadence is not None and not isinstance(self.settlement_cadence, Cadence):
            raise ValueError("Invalid settlement cadence")

    def require_synthetic(self):
        if self.status is not PolicyStatus.SYNTHETIC:
            raise ValueError("Draft policy cannot be used for calculations")
        # Missing commercial decisions are not implicitly zero or free.
        if any(getattr(self, field) is None for field in (
            "commission_bps", "service_fee_minor", "packaging_fee_minor", "delivery_policy_id",
            "tax_policy_id", "refund_policy_id", "compensation_policy_id", "procurement_policy_id",
            "processing_fee_policy_id", "settlement_cadence",
        )):
            raise ValueError("Incomplete synthetic commercial policy")
        return self


@dataclass(frozen=True)
class PolicyRegistry:
    """Immutable in-memory versions, no persistence or live approval API in A."""

    versions: tuple[CommercialPolicy, ...] = ()

    def __post_init__(self):
        if type(self.versions) is not tuple or any(type(p) is not CommercialPolicy for p in self.versions):
            raise ValueError("Invalid policy registry")
        revisions = {}
        for policy in self.versions:
            previous = revisions.get(policy.policy_id, 0)
            if policy.revision != previous + 1:
                raise ValueError("Non-contiguous policy revision")
            revisions[policy.policy_id] = policy.revision

    def append(self, policy):
        return PolicyRegistry(self.versions + (policy,))

    def get(self, policy_id, revision):
        for policy in self.versions:
            if policy.policy_id == policy_id and policy.revision == revision:
                return policy
        raise ValueError("Unknown policy version")
