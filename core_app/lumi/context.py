"""Private rehearsal context. Only topic codes cross into the A orchestrator."""

import json
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from core_app.communications.languages import LANGUAGES
from core_app.models import (
    LumiMemory,
    LumiRequest,
    Market,
    CatalogProduct,
    SellerStore,
    Order,
    DeliveryAssignment,
    ProcurementAssignment,
    ShoppingCart,
    PhoneIdentity,
)
from core_app.services import record_audit
from .policy import owner
from .orchestration import submit
from .contracts import Request


def require(condition):
    if not condition:
        raise PermissionDenied


def cipher():
    key = settings.MD11_CONTEXT_KEY
    require(
        type(key) is str
        and key
        and key
        not in [
            getattr(settings, k, None)
            for k in (
                "SECRET_KEY",
                "STAFF_MFA_KEY",
                "MD8_PHONE_ENCRYPTION_KEY",
                "MD8_PHONE_INDEX_KEY",
                "MD8_SUPPORT_KEY",
                "MD8_OTP_KEY",
                "MD8_WEBHOOK_KEY",
                "MD9_WEBHOOK_KEY",
            )
        ]
    )
    try:
        return Fernet(key)
    except (ValueError, TypeError):
        raise PermissionDenied from None


def binding(row, grant, channel):
    claim = PhoneIdentity.objects.filter(user_id=row.owner_id, revoked_at=None).first()
    if claim:
        require(claim.method == "MOCK_OTP" and claim.verified_at <= timezone.now())
    else:
        require(not PhoneIdentity.objects.filter(user_id=row.owner_id).exists())
    return [
        str(row.pk),
        row.owner_id,
        row.role,
        row.preference,
        row.archived,
        row.expires_at.isoformat(),
        str(grant.pk),
        grant.market_id,
        grant.user.profile.session_generation,
        channel,
        [str(claim.pk), claim.revision] if claim else None,
    ]


def save(row, grant, channel, data, action):
    row.sealed = (
        cipher()
        .encrypt(json.dumps([binding(row, grant, channel), data]).encode())
        .decode()
    )
    row.save()
    record_audit(grant.user, "lumi." + action, row, correlation_id=row.pk)


def validate(grant, refs, session):
    require(
        type(refs) is dict
        and refs.keys() <= {"market", "product", "store", "cart", "order", "assignment"}
    )
    role = grant.role
    for name, value in refs.items():
        if name == "cart":
            require(
                role == "BUYER"
                and value is True
                and session is not None
                and session.session_key
            )
            continue
        require(type(value) is int and 0 < value < 2**63)
    market = refs.get("market")
    if market:
        require(
            (not grant.market_id or grant.market_id == market)
            and Market.objects.filter(pk=market, active=True).exists()
        )
    if "product" in refs:
        require(
            CatalogProduct.objects.filter(
                pk=refs["product"], active=True, category__active=True
            ).exists()
        )
    if "store" in refs:
        require(
            role == "SELLER"
            and market
            and SellerStore.objects.filter(
                pk=refs["store"],
                seller__user_id=grant.user_id,
                seller__active=True,
                active=True,
                market_id=market,
            ).exists()
        )
    if "order" in refs:
        require(
            role == "BUYER"
            and market
            and Order.objects.filter(
                pk=refs["order"], buyer_id=grant.user_id, market_id=market
            ).exists()
        )
    if "assignment" in refs:
        require(market and role in ("DRIVER", "ERRAND"))
        if role == "DRIVER":
            require(
                DeliveryAssignment.objects.filter(
                    pk=refs["assignment"],
                    driver_id=grant.user_id,
                    status__in=["ASSIGNED", "ACCEPTED"],
                    order__market_id=market,
                    order__status__in=["DRIVER_ASSIGNED", "OUT_FOR_DELIVERY"],
                ).exists()
            )
        else:
            require(
                ProcurementAssignment.objects.filter(
                    pk=refs["assignment"],
                    worker_id=grant.user_id,
                    closed_at=None,
                    status__in=["ASSIGNED", "ACCEPTED"],
                    task__seller_order__order__market_id=market,
                )
                .exclude(task__seller_order__order__status="CANCELLED")
                .exists()
            )
    if "cart" in refs:
        cart = ShoppingCart.objects.filter(
            pk=session.session_key,
            buyer_id=grant.user_id,
            needs_reset=False,
            session__expire_date__gt=timezone.now(),
        ).first()
        require(cart)
        return salted_hmac(
            "lumi.cart", f"{cart.pk}:{cart.revision}", algorithm="sha256"
        ).hexdigest()


def unlock(row, grant, channel, session=None):
    require(row.expires_at > timezone.now())
    try:
        scope, data = json.loads(cipher().decrypt(row.sealed.encode()))
    except (InvalidToken, ValueError):
        raise PermissionDenied from None
    require(scope == binding(row, grant, channel))
    require(validate(grant, data["refs"], session) == data["cart"])
    return data


@transaction.atomic
def start(actor, channel, refs=None, *, session=None):
    user, grant = owner(actor, channel)
    refs = {} if refs is None else refs
    now = timezone.now()
    require(
        LumiMemory.objects.filter(
            owner=user, preference=False, expires_at__gt=now
        ).count()
        < 10
    )
    row = LumiMemory(
        owner=user, role=grant.role, expires_at=now + timedelta(minutes=30)
    )
    save(
        row,
        grant,
        channel,
        dict(refs=refs, cart=validate(grant, refs, session), turns=[]),
        "start",
    )
    return row.pk


def current(actor, channel, identifier, session):
    user, grant = owner(actor, channel)
    require(type(identifier) is UUID)
    row = (
        LumiMemory.objects.select_for_update()
        .filter(pk=identifier, owner=user, role=grant.role, preference=False)
        .first()
    )
    require(row)
    return row, grant, unlock(row, grant, channel, session)


@transaction.atomic
def retrieve(actor, channel, identifier, *, session=None):
    row, _, data = current(actor, channel, identifier, session)
    return dict(
        archived=row.archived,
        refs=data["refs"],
        turns=data["turns"],
        expires=row.expires_at,
    )


@transaction.atomic
def resume(actor, channel, identifier, *, session=None):
    view = retrieve(actor, channel, identifier, session=session)
    require(not view["archived"])
    return view


@transaction.atomic
def append(actor, identifier, envelope, *, session=None):
    req = Request.parse(envelope)
    row, grant, data = current(actor, req.channel, identifier, session)
    require(not row.archived)
    prior = LumiRequest.objects.filter(owner=actor, replay_key=req.key).first()
    if prior:
        require(any(turn["id"] == str(prior.pk) for turn in data["turns"]))
    reply = submit(actor, envelope)
    if not prior:
        data["turns"] = data["turns"][-5:] + [
            dict(id=str(reply.request_id), topic=req.topic, status=reply.status)
        ]
        require(row.expires_at > timezone.now())
        save(row, grant, req.channel, data, "turn")
    return replace(reply, conversation_id=row.pk)


@transaction.atomic
def archive(actor, channel, identifier, *, session=None):
    row, grant, data = current(actor, channel, identifier, session)
    if not row.archived:
        row.archived = True
        save(row, grant, channel, data, "archive")


def remove(row, reason):
    record_audit(row.owner, "lumi." + reason, row, correlation_id=row.pk)
    row.delete()


@transaction.atomic
def forget(actor, channel, identifier):
    # Allow deletion after context or key loss without returning private data.
    user, grant = owner(actor, channel)
    require(type(identifier) is UUID)
    row = (
        LumiMemory.objects.select_for_update()
        .filter(pk=identifier, owner=user, role=grant.role, preference=False)
        .first()
    )
    if row:
        remove(row, "forget")


@transaction.atomic
def preferences(actor, channel, *, opt_in=None, values=None):
    user, grant = owner(actor, channel)
    row = (
        LumiMemory.objects.select_for_update()
        .filter(owner=user, role=grant.role, preference=True)
        .first()
    )
    if opt_in is None:
        require(values is None)
        if not row or row.expires_at <= timezone.now():
            return {}
        return unlock(row, grant, channel)["values"]
    require(type(opt_in) is bool)
    if not opt_in:
        if row:
            remove(row, "withdraw")
        return {}
    require(
        type(values) is dict
        and values
        and values.keys() <= {"language", "market", "product", "interaction"}
    )
    if "language" in values:
        require(
            type(values["language"]) is str and values["language"] in dict(LANGUAGES)
        )
    if "interaction" in values:
        require(values["interaction"] in ("brief", "detailed"))
    refs = {k: v for k, v in values.items() if k in ("market", "product")}
    validate(grant, refs, None)
    row = row or LumiMemory(owner=user, role=grant.role, preference=True)
    row.expires_at = timezone.now() + timedelta(days=30)
    save(row, grant, channel, dict(values=values, refs=refs, cart=None), "opt_in")
    return values
