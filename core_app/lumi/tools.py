"""Private PostgreSQL rehearsal. No provider, generic query or mutation path."""

from dataclasses import dataclass
from types import MappingProxyType
from uuid import UUID
import json

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction, DatabaseError
from django.utils.crypto import salted_hmac, constant_time_compare

from core_app.models import (
    Order,
    SellerStore,
    SellerProfile,
    Market,
    DeliveryAssignment,
    ProcurementAssignment,
    AuditEvent,
    RoleGrant,
)
from core_app.services import record_audit
from .context import current, require
from .policy import owner


@dataclass(frozen=True)
class Capability:
    role: str
    ref: str
    mode: str


_REGISTRY = MappingProxyType(
    {
        f"{resource}.{mode}": Capability(role, ref, mode)
        for resource, role, ref in (
            ("order", "BUYER", "order"),
            ("store", "SELLER", "store"),
            ("delivery", "DRIVER", "assignment"),
            ("collection", "ERRAND", "assignment"),
        )
        for mode in ("read", "preview")
    }
)


@dataclass(frozen=True)
class Receipt:
    key: UUID
    capability: str
    state: str
    version: str
    nonbinding: bool

    @property
    def preview_text(self):
        if not self.nonbinding:
            return ""
        resource = self.capability.split(".")[0]
        return f"Review {resource} in your workspace. Current state: {self.state}. No changes will be submitted."


def resolve(name, *, role=None):
    require(type(name) is str and name in _REGISTRY and _REGISTRY[name].role == role)
    return _REGISTRY[name]


def _scope(actor, channel, identifier, session):
    row, grant, data = current(actor, channel, identifier, session)
    require(not row.archived)
    return row, grant, data["refs"]


@transaction.atomic
def discover(actor, channel, identifier, *, session=None):
    _, grant, refs = _scope(actor, channel, identifier, session)
    return tuple(
        name
        for name, spec in _REGISTRY.items()
        if spec.role == grant.role and spec.ref in refs
    )


def _lock(model, pk):
    row = model.objects.select_for_update().filter(pk=pk).first()
    require(row is not None)
    return row


def _snapshot(spec, refs, grant):
    pk = refs[spec.ref]
    _lock(RoleGrant, grant.pk)
    _lock(Market, refs["market"])
    if spec.role == "BUYER":
        obj = _lock(Order, pk)
        return obj.status, [obj.lifecycle_revision, obj.updated_at]
    if spec.role == "SELLER":
        obj = _lock(SellerStore, pk)
        _lock(SellerProfile, obj.seller_id)
        return "ACTIVE", [obj.seller_id, obj.active]
    if spec.role == "DRIVER":
        obj = _lock(DeliveryAssignment, pk)
        order = _lock(Order, obj.order_id)
        return obj.status, [
            obj.dispatch_version,
            order.pk,
            order.lifecycle_revision,
            order.status,
        ]
    require(spec.role == "ERRAND")
    from core_app.models import ProcurementTask, SellerOrder

    obj = _lock(ProcurementAssignment, pk)
    task = _lock(ProcurementTask, obj.task_id)
    seller_order = _lock(SellerOrder, task.seller_order_id)
    order = _lock(Order, seller_order.order_id)
    require(task.status == obj.status and seller_order.stage != "CANCELLED")
    return obj.status, [task.pk, task.revision, order.pk, order.lifecycle_revision]


def _digest(parts):
    return salted_hmac(
        "md11.tools.v1", json.dumps(parts, default=str), algorithm="sha256"
    ).hexdigest()


def _event(user, target, key, stage, label, reason=""):
    record_audit(
        user, f"lumi.tool.{label}.{stage}", target, correlation_id=key, reason=reason
    )


def _receipt(key, name, state, version, preview):
    return Receipt(key, name, state, version, preview)


def execute(actor, channel, identifier, name, args, *, key, session=None):
    """Single-use proposal IDs. Retry by reading again with a new ID."""
    require(
        connection.vendor == "postgresql" and type(key) is UUID and key.version == 4
    )
    label = name if type(name) is str and name in _REGISTRY else "unknown"
    with transaction.atomic():
        user, grant = owner(actor, channel)
        events = AuditEvent.objects.filter(
            actor=user, correlation_id=key, action__startswith="lumi.tool."
        )
        if events.exists():
            _event(user, grant, key, "replay", label)
            result = None
        else:
            _event(user, grant, key, "proposed", label)
            try:
                with transaction.atomic():
                    spec = resolve(name, role=grant.role)
                    preview = spec.mode == "preview"
                    require(
                        type(args) is dict
                        and set(args) == ({"read", "version"} if preview else set())
                    )
                    row, live, refs = _scope(actor, channel, identifier, session)
                    require(live.pk == grant.pk and spec.ref in refs)
                    state, revision = _snapshot(spec, refs, grant)
                    allowed = {
                        "BUYER": dict(Order.STATUS_CHOICES),
                        "SELLER": {"ACTIVE"},
                        "DRIVER": {"ASSIGNED", "ACCEPTED"},
                        "ERRAND": {"ASSIGNED", "ACCEPTED"},
                    }
                    require(type(state) is str and state in allowed[grant.role])
                    base = name.split(".")[0]
                    version = _digest(
                        [
                            user.pk,
                            grant.pk,
                            row.pk,
                            channel,
                            base,
                            refs[spec.ref],
                            refs["market"],
                            state,
                            revision,
                        ]
                    )
                    if preview:
                        require(
                            type(args["read"]) is UUID
                            and type(args["version"]) is str
                            and len(args["version"]) == 64
                            and constant_time_compare(args["version"], version)
                        )
                        require(
                            AuditEvent.objects.filter(
                                actor=user,
                                correlation_id=args["read"],
                                action=f"lumi.tool.{base}.read.success",
                                target_type="LumiMemory",
                                target_id=str(row.pk),
                                reason=version,
                            ).exists()
                        )
                    _, fresh, _ = _scope(actor, channel, identifier, session)
                    require(fresh.pk == grant.pk)
                    _event(user, row, key, "allowed", label)
                    result = _receipt(key, name, state, version, preview)
                    require(
                        type(result) is Receipt
                        and result == Receipt(key, name, state, version, preview)
                        and result.nonbinding is preview
                    )
                    _event(user, row, key, "success", label, version)
            except PermissionDenied:
                result = None
                _event(user, grant, key, "denied", label)
            except (RuntimeError, ValueError, TypeError, DatabaseError):
                result = None
                _event(user, grant, key, "failed", label)
    require(result is not None)
    return result


@dataclass(frozen=True)
class TaskCapability:
    resource: Capability
    tier: int
    inputs: tuple
    requires: tuple
    output: str = "receipt"
    version: int = 1
    limit: int = 1

    @property
    def confirmation(self):
        return self.tier in (3, 4)


# Each registered intent has exactly one linear plan. No user-supplied edges.
_STEPS = ("guide", "inspect", "draft", "mark", "attest")
TASKS = MappingProxyType(
    {
        f"{root}.{step}": TaskCapability(
            spec,
            tier,
            () if tier < 2 else ("quantity", "unit", "currency", "amount"),
            () if tier == 0 else (f"{root}.{_STEPS[tier-1]}",),
        )
        for name, spec in _REGISTRY.items()
        if spec.mode == "read"
        for root in [name.split(".")[0]]
        for tier, step in enumerate(_STEPS)
    }
)


def task_plan(action):
    from django.conf import settings
    from .config import enabled

    require(
        enabled()
        and getattr(settings, "MD12_SYNTHETIC", False) is True
        and connection.vendor == "postgresql"
    )
    stopped = getattr(settings, "MD12_SUSPEND", ())
    require(type(stopped) is tuple and type(action) is str and action in TASKS)
    plan = []
    for _ in range(5):
        require(action not in stopped)
        spec = TASKS[action]
        require(spec.tier in range(5))
        plan.append((action, spec))
        if not spec.requires:
            return tuple(reversed(plan))
        (action,) = spec.requires
    raise PermissionDenied
