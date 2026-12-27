"""MD9.C synthetic durable checkout. No real PSP, charges or control from client amounts."""
from datetime import timedelta
from uuid import UUID

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.utils import timezone

from core_app.grants import lock_actor, shopper_grants
from core_app.models import Order, PaymentIntent, MockCollection, PaymentCallback
from .money import to_minor_units
from .mock import PaymentDenied
from .ledger import Approvals, _mode, _lock_scope, _write
from .ledger_types import Code, Entry, Kind, SHARED, Side
from .lifecycle import PaymentState, require_transition

NETWORKS = ("MTN", "TELECEL", "AT")
ACTIVE = ("initiated", "pending", "uncertain", "verified")
TERMINAL = ("failed", "expired", "cancelled")
MAX_ORDER_ATTEMPTS = 3


def enabled():
    return settings.DJANGO_ENV in ("development", "test") and settings.MD9_PAYMENT.mode == "mock" and settings.MD9_PAYMENT.environment == settings.DJANGO_ENV


def funded(order):
    return PaymentIntent.objects.filter(order=order, state="verified", journal__posted=True,
        journal__reversal__isnull=True, journal__kind="collection", journal__market_id=order.market_id,
        journal__subject_ref=order.checkout_quote_id).exists()


def require_funding(order):
    if order.financial_version and (not enabled() or not funded(order)):
        raise ValueError("Payment must be verified and posted before fulfillment.")
    if order.financial_version:
        from .adjustments import cancellation_hold
        if cancellation_hold(order):
            raise ValueError("A cancellation refund is under financial review.")


def require_cancellable(order):
    if order.financial_version and order.payment_intents.filter(state__in=ACTIVE).exists():
        from .adjustments import cancellation_resolved
        if not enabled() or not cancellation_resolved(order):
            raise ValueError("Resolve the payment before cancelling this order. Funded orders require financial exception review.")


def create_intent_locked(order):
    """Caller holds order lock or owns newly created order in checkout transaction."""
    _mode()
    if order.financial_version != 1 or order.status != "CREATED":
        raise PaymentDenied("Payment order unavailable")
    active = order.payment_intents.filter(state__in=ACTIVE).first()
    if active:
        return active
    if order.payment_intents.count() >= MAX_ORDER_ATTEMPTS:
        raise PaymentDenied("Payment attempt limit reached; contact support")
    now = timezone.now()
    return PaymentIntent.objects.create(order=order, amount_minor=to_minor_units(order.total),
        created_at=now, expires_at=now+timedelta(minutes=15))


def _owned(actor, order_id):
    lock_actor(actor)
    if not shopper_grants(actor).exists():
        raise PermissionDenied("Shopping access is not granted")
    order = Order.objects.select_for_update().filter(pk=order_id, buyer=actor, financial_version=1).first()
    if order is None or order.status != "CREATED":
        raise PermissionDenied("Payment order unavailable")
    return order


def _intent(order, intent_id):
    result = order.payment_intents.select_for_update().filter(pk=intent_id).first()
    if result is None:
        raise PermissionDenied("Payment attempt unavailable")
    return result


def _transition(intent, state):
    if intent.state != state:
        require_transition(PaymentState(intent.state), PaymentState(state))
        intent.state = state
        intent.save(update_fields=["state"])
    return intent


@transaction.atomic
def retry(actor, order_id):
    _mode()
    return create_intent_locked(_owned(actor, order_id))


@transaction.atomic
def abandon(actor, order_id, intent_id):
    _mode()
    intent = _intent(_owned(actor, order_id), intent_id)
    if intent.state == "initiated":
        return _transition(intent, "expired" if intent.expires_at <= timezone.now() else "cancelled")
    if intent.state in TERMINAL:
        return intent
    raise PaymentDenied("Submitted or verified payments cannot be cancelled here")


@transaction.atomic
def submit(actor, order_id, intent_id, network, *, scenario="succeeded"):
    """Caller never passes scenario from HTTP; default success is synthetic only."""
    _mode()
    if network not in NETWORKS or scenario not in ("pending", "unknown", "succeeded", "failed"):
        raise PaymentDenied("Invalid synthetic provider choice")
    intent = _intent(_owned(actor, order_id), intent_id)
    if intent.state in ("pending", "uncertain", "verified", "failed"):
        existing = MockCollection.objects.filter(intent=intent).first()
        if existing and existing.network == network:
            return intent
        raise PaymentDenied("Payment submission conflict")
    if intent.state != "initiated":
        raise PaymentDenied("Payment attempt is closed")
    if intent.expires_at <= timezone.now():
        return _transition(intent, "expired")
    # Shared synthetic retained-attempt ceiling, not a provider billing budget.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(9030047)")
    from core_app.models import MockRefund
    from core_app.models import MockDisbursement
    if MockCollection.objects.count()+MockRefund.objects.count()+MockDisbursement.objects.count() >= settings.MD9_PAYMENT.attempt_limit:
        raise PaymentDenied("Synthetic provider attempt ceiling reached")
    MockCollection.objects.create(intent=intent, reference=f"mock-{intent.pk.hex}", network=network,
        amount_minor=intent.amount_minor, currency=intent.currency, status=scenario)
    return _transition(intent, "uncertain" if scenario == "unknown" else "pending")


def _verify_locked(intent):
    provider = MockCollection.objects.filter(intent=intent).first()
    if (not provider or provider.reference != f"mock-{intent.pk.hex}" or
            provider.amount_minor != intent.amount_minor or provider.currency != intent.currency or
            intent.amount_minor != to_minor_units(intent.order.total)):
        raise PaymentDenied("Independent verification unavailable")
    state = {"succeeded":"verified","failed":"failed","unknown":"uncertain","pending":"pending"}[provider.status]
    return _transition(intent, state)


@transaction.atomic
def verify(actor, order_id, intent_id):
    _mode()
    return _verify_locked(_intent(_owned(actor, order_id), intent_id))


@transaction.atomic
def resolve_mock_provider(intent_id, status):
    """Trusted synthetic harness only; simulates delayed independent provider result."""
    _mode()
    if status not in ("succeeded","failed"):
        raise PaymentDenied("Invalid synthetic result")
    row = MockCollection.objects.select_for_update().get(intent_id=intent_id)
    if row.status == status:
        return
    if row.status not in ("pending","unknown"):
        raise PaymentDenied("Provider result is final")
    row.status = status
    row.save(update_fields=["status"])


@transaction.atomic
def apply_callback(*, event_key, intent_id, reference, status, amount_minor, currency, digest, signed_at):
    _mode()
    order_id = PaymentIntent.objects.filter(pk=intent_id).values_list("order_id",flat=True).first()
    order = Order.objects.select_for_update().filter(pk=order_id, financial_version=1).first()
    if not order:
        raise PaymentDenied("Unknown payment")
    intent = _intent(order, intent_id)
    previous = PaymentCallback.objects.filter(pk=event_key).first()
    if previous:
        if previous.intent_id != intent.pk or previous.digest != digest:
            raise PaymentDenied("Callback replay conflict")
        return intent
    provider = MockCollection.objects.filter(intent=intent).first()
    if (not provider or (reference,status,amount_minor,currency) !=
            (provider.reference,provider.status,provider.amount_minor,provider.currency)):
        raise PaymentDenied("Callback does not match independent provider evidence")
    result = _verify_locked(intent)
    PaymentCallback.objects.create(event_key=event_key,intent=intent,digest=digest,status=status,signed_at=signed_at)
    return result


@transaction.atomic
def post_verified(intent_id, approvals):
    """Internal independent finance posting; no buyer or operator shortcut."""
    _mode()
    if type(approvals) is not Approvals:
        raise PermissionDenied("Independent finance approvals required")
    source = PaymentIntent.objects.select_related("order").get(pk=intent_id)
    actors = [approvals.preparer, approvals.reviewer, approvals.authorizer]
    if any(not isinstance(a, User) or not a.pk for a in actors):
        raise PermissionDenied("Independent finance approvals required")
    ids = [a.pk for a in actors]
    # Lock all actors, including buyer, before order/market. No self-benefit.
    if source.order.buyer_id in ids or len(set(ids)) != 3:
        raise PermissionDenied("Independent finance approvals required")
    list(User.objects.select_for_update().filter(pk__in=[*ids,source.order.buyer_id]).order_by("pk"))
    order = Order.objects.select_for_update().get(pk=source.order_id)
    if order.status != "CREATED" or order.financial_version != 1:
        raise PaymentDenied("Payment order unavailable")
    if order.items.filter(seller__user_id__in=ids).exists():
        raise PermissionDenied("Finance actor is a beneficiary")
    intent = _intent(order, intent_id)
    market, ids = _lock_scope(order.market_id, approvals)
    if intent.state != "verified" or _verify_locked(intent).state != "verified":
        raise PaymentDenied("Verified collection required")
    entries = (Entry(Code.PROVIDER_CLEARING, SHARED, Side.DEBIT,intent.amount_minor),
               Entry(Code.BUYER_LIABILITY,order.checkout_quote_id,Side.CREDIT,intent.amount_minor))
    journal = _write(market,ids,kind=Kind.COLLECTION,subject=order.checkout_quote_id,
        key=intent.pk,evidence=intent.pk,channel="mobile_money",entries=entries)
    if intent.journal_id is None:
        intent.journal = journal
        intent.save(update_fields=["journal"])
        from core_app.communications.notifications import capture_created_sellers
        capture_created_sellers(order)
        from .financial_notices import capture
        capture(journal,order.buyer_id)
    elif intent.journal_id != journal.pk:
        raise PaymentDenied("Funding journal conflict")
    return journal
