"""Mock-only internal ledger service. No endpoints, live providers or order mutation."""
import hashlib
import json
from dataclasses import dataclass

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction
from django.db.models import Sum

from core_app.models import LedgerAccount, LedgerJournal, LedgerLine, Market
from .authorization import require_finance
from .contracts import Operation, PaymentRequest, ProviderStatus
from .ledger_types import (ALLOCATION_CODES, DEBIT_CODES, MAX_LINES, MAX_REPORT_MINOR, Code, Entry,
                           Kind, SHARED, Side, normalized, opaque)
from .mock import MockPaymentProvider, PaymentDenied


@dataclass(frozen=True)
class Approvals:
    """Three distinct current staff proofs; trusted internal caller only, not form input."""
    preparer: User
    reviewer: User
    authorizer: User


def _mode():
    config = settings.MD9_PAYMENT
    if (settings.DJANGO_ENV not in ("development", "test") or config.environment != settings.DJANGO_ENV
            or config.mode != "mock" or connection.vendor != "postgresql"):
        raise PaymentDenied("Synthetic PostgreSQL ledger unavailable")


def _lock_scope(market_id, approvals):
    if type(approvals) is not Approvals:
        raise PermissionDenied("Independent financial approvals required")
    actors = (approvals.preparer, approvals.reviewer, approvals.authorizer)
    if any(not isinstance(a, User) or not a.pk for a in actors) or len({a.pk for a in actors}) != 3:
        raise PermissionDenied("Independent financial approvals required")
    ids = [a.pk for a in actors]
    if len(list(User.objects.select_for_update().filter(pk__in=ids).order_by("pk"))) != 3:
        raise PermissionDenied("Financial actor unavailable")
    market = Market.objects.select_for_update().filter(pk=market_id, active=True, country_ref_id="GH").first()
    if market is None:
        raise PermissionDenied("Ledger market unavailable")
    for actor, duty in zip(actors, ("FINANCE_PREPARE", "FINANCE_REVIEW", "FINANCE_AUTHORIZE")):
        require_finance(actor, duty, market.pk)
    return market, ids


def _entries(journal):
    lines = getattr(journal, "_audit_lines", None)
    if lines is None:
        lines = journal.lines.select_related("account").all()
    return tuple(Entry(Code(line.account.code), line.account.subject_ref, Side(line.side), line.amount_minor)
                 for line in lines)


def fingerprint(*, market_id, kind, subject, key, evidence, channel, source, reversal, actor_ids, entries):
    ordered, _ = normalized(entries)
    payload = [market_id, kind.value, subject.hex, key.hex, evidence.hex, channel,
               source.hex if source else None, reversal.hex if reversal else None, actor_ids,
               [[e.code.value, e.subject.hex, e.side.value, e.amount_minor] for e in ordered]]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode("ascii")).hexdigest()


def journal_fingerprint(journal):
    return fingerprint(market_id=journal.market_id, kind=Kind(journal.kind), subject=journal.subject_ref,
        key=journal.idempotency_key, evidence=journal.evidence_ref, channel=journal.collection_channel,
        source=journal.source_id, reversal=journal.reversal_of_id,
        actor_ids=[journal.prepared_by_id, journal.reviewed_by_id, journal.authorized_by_id], entries=_entries(journal))


def _write(market, ids, *, kind, subject, key, evidence, entries, channel="", source=None, reversal=None):
    opaque(subject)
    opaque(key)
    opaque(evidence)
    ordered, total = normalized(entries)
    digest = fingerprint(market_id=market.pk, kind=kind, subject=subject, key=key, evidence=evidence,
                         channel=channel, source=source, reversal=reversal, actor_ids=ids, entries=ordered)
    prior = LedgerJournal.objects.filter(idempotency_key=key).first()
    if prior:
        if prior.market_id != market.pk or not prior.posted or prior.fingerprint != digest:
            raise PaymentDenied("Journal replay conflict")
        return prior
    if LedgerJournal.objects.filter(evidence_ref=evidence).exists():
        raise PaymentDenied("Ledger evidence already posted")
    journal = LedgerJournal.objects.create(market=market, kind=kind, subject_ref=subject, idempotency_key=key,
        evidence_ref=evidence, fingerprint=digest, collection_channel=channel, source_id=source,
        reversal_of_id=reversal, total_minor=total, line_count=len(ordered), prepared_by_id=ids[0],
        reviewed_by_id=ids[1], authorized_by_id=ids[2])
    lines = []
    for entry in ordered:
        account, _ = LedgerAccount.objects.get_or_create(market=market, code=entry.code,
            subject_ref=entry.subject, currency="GHS", defaults={"synthetic": True})
        lines.append(LedgerLine(journal=journal, account=account, side=entry.side, amount_minor=entry.amount_minor))
    LedgerLine.objects.bulk_create(lines)
    # PostgreSQL independently validates balance, shape, scope and duties at seal.
    LedgerJournal.objects.filter(pk=journal.pk).update(posted=True)
    journal.refresh_from_db()
    return journal


def post_mock_collection(*, market_id, approvals, request, provider, key):
    """Post a successful bound synthetic verification; never marks an order funded."""
    _mode()
    if type(request) is not PaymentRequest or request.operation is not Operation.COLLECT or type(provider) is not MockPaymentProvider:
        raise PaymentDenied("Bound synthetic collection required")
    observation = provider.verify_bound_request(request)
    if (observation.synthetic is not True or observation.status is not ProviderStatus.SUCCEEDED
            or observation.operation is not Operation.COLLECT or observation.request_id != request.request_id
            or observation.amount_minor != request.amount_minor or observation.currency != request.currency
            or observation.provider_reference != f"mock-{request.request_id.hex}"):
        raise PaymentDenied("Collection verification unavailable")
    entries = (Entry(Code.PROVIDER_CLEARING, SHARED, Side.DEBIT, request.amount_minor),
               Entry(Code.BUYER_LIABILITY, request.subject_id, Side.CREDIT, request.amount_minor))
    try:
        with transaction.atomic():
            market, ids = _lock_scope(market_id, approvals)
            return _write(market, ids, kind=Kind.COLLECTION, subject=request.subject_id, key=key,
                          evidence=request.request_id, channel=request.channel.value, entries=entries)
    except IntegrityError as exc:
        raise PaymentDenied("Ledger posting rejected") from exc


def allocate_mock_collection(*, market_id, approvals, collection_id, key, evidence, credits):
    """Split exactly the original verified amount into explicit synthetic obligations.

    Credits are already-approved synthetic snapshot amounts; no pricing or rate inference.
    Actual buyer/seller/order linkage and commercial policy are C–E responsibilities.
    """
    _mode()
    opaque(collection_id)
    if type(credits) not in (tuple, list) or not 1 <= len(credits) < MAX_LINES or any(
        type(e) is not Entry or e.side is not Side.CREDIT or e.code not in ALLOCATION_CODES for e in credits
    ):
        raise PaymentDenied("Invalid synthetic obligations")
    try:
        with transaction.atomic():
            market, ids = _lock_scope(market_id, approvals)
            source = LedgerJournal.objects.filter(pk=collection_id, market=market, posted=True,
                                                  kind=Kind.COLLECTION).first()
            if source is None:
                raise PaymentDenied("Collection unavailable")
            entries = (Entry(Code.BUYER_LIABILITY, source.subject_ref, Side.DEBIT, source.total_minor), *credits)
            # DB seal independently rejects reversed collection or multiple active allocations.
            return _write(market, ids, kind=Kind.ALLOCATION, subject=source.subject_ref, key=key,
                          evidence=evidence, source=source.pk, entries=entries)
    except IntegrityError as exc:
        raise PaymentDenied("Ledger allocation rejected") from exc


def reverse_mock_journal(*, market_id, approvals, journal_id, key, evidence):
    """Exact inverse for synthetic accounting correction, NOT a provider refund/payout."""
    _mode()
    opaque(journal_id)
    try:
        with transaction.atomic():
            market, ids = _lock_scope(market_id, approvals)
            original = LedgerJournal.objects.filter(pk=journal_id, market=market, posted=True).exclude(
                kind=Kind.REVERSAL).first()
            if original is None:
                raise PaymentDenied("Journal unavailable")
            entries = tuple(Entry(e.code, e.subject, Side.CREDIT if e.side is Side.DEBIT else Side.DEBIT,
                                  e.amount_minor) for e in _entries(original))
            return _write(market, ids, kind=Kind.REVERSAL, subject=original.subject_ref, key=key,
                          evidence=evidence, reversal=original.pk, entries=entries)
    except IntegrityError as exc:
        raise PaymentDenied("Ledger reversal rejected") from exc


def account_balance(*, actor, market_id, account_id):
    """Signed normal-side posted balance in pesewas, never a spendable wallet."""
    require_finance(actor, "FINANCE_READ", market_id)
    account = LedgerAccount.objects.filter(pk=account_id, market_id=market_id, synthetic=True).first()
    if account is None:
        raise PermissionDenied("Ledger account unavailable")
    totals = {row["side"]: int(row["total"]) for row in account.lines.filter(journal__posted=True)
              .values("side").annotate(total=Sum("amount_minor"))}
    debit, credit = totals.get("D", 0), totals.get("C", 0)
    if max(debit, credit) > MAX_REPORT_MINOR:
        raise PaymentDenied("Ledger reporting limit reached")
    return debit - credit if Code(account.code) in DEBIT_CODES else credit - debit
