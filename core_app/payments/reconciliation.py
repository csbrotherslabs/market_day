"""MD9.F: bounded three-way mock reconciliation, no movement or repair authority."""
from datetime import timedelta
import hashlib
import json
from uuid import UUID
from dataclasses import dataclass, asdict
from re import fullmatch
from django.db import connection, transaction
from django.utils import timezone
from django.core.exceptions import PermissionDenied
from core_app.grants import lock_actor, grants_for
from core_app.models import Market, ReconciliationRun, ReconciliationDecision
from .authorization import require_finance
from .ledger import _mode
from .mock import PaymentDenied
from .money import MAX_PESEWAS

MAX_ROWS=500
MATCHED=("matched","matched_no_cash")


@dataclass(frozen=True)
class StatementRecord:
    """Provider-neutral metadata; no account/contact/raw payload permitted."""
    key: str
    op: str
    amount: int
    currency: str
    reference: str
    status: str

    def __post_init__(self):
        try:
            valid = str(UUID(self.key)) == self.key and UUID(self.key).int
        except (TypeError, ValueError, AttributeError):
            valid=False
        if not valid or self.op not in ("collection","refund","payout","advance","return") or (
                type(self.amount) is not int or not 0<self.amount<=MAX_PESEWAS
                or not isinstance(self.currency,str) or not fullmatch("[A-Z]{3}",self.currency)
                or not isinstance(self.reference,str) or not fullmatch(r"mock-(refund-|transfer-)?[0-9a-f]{32}",self.reference)
                or self.status not in ("succeeded","failed","pending","unknown")):
            raise PaymentDenied("Invalid synthetic statement metadata")


def _json(sql,params):
    with connection.cursor() as cursor:
        cursor.execute(sql,params)
        return json.loads(cursor.fetchone()[0])


def statement_records(market_id,start,end):
    """Durable synthetic provider statement adapter; independent of the ledger."""
    _mode()
    rows=_json("SELECT md9_f_statement_snapshot(%s,%s,%s)::text",[market_id,start,end])
    if len(rows)>MAX_ROWS:
        raise PaymentDenied("Choose a smaller reconciliation window")
    return tuple(StatementRecord(**r) for r in rows)


def _window(start,end):
    if (not hasattr(start,"tzinfo") or not hasattr(end,"tzinfo") or timezone.is_naive(start)
        or timezone.is_naive(end) or not start<end<=timezone.now() or end-start>timedelta(days=31)):
        raise PaymentDenied("Use a bounded timezone-aware observation window")


def _scope(actor,market_id,duty,start,end):
    require_finance(actor,duty,market_id)
    with connection.cursor() as cursor:
        cursor.execute("SELECT md9_f_scope(%s,%s,%s,%s,%s)",[actor.pk,market_id,duty,start,end])
        if not cursor.fetchone()[0]:
            raise PermissionDenied("Independent market reconciliation required")


def fingerprint(run):
    data=[str(run.pk),run.market_id,str(run.key),run.window_start.isoformat(),run.window_end.isoformat(),
        run.captured_by_id,str(run.predecessor_id),run.captured_at.isoformat(),run.internal,run.statement,run.ledger,run.results]
    # Persist datetimes normalized to UTC before hashing (Django reads UTC).
    from datetime import timezone as tz
    data[3]=run.window_start.astimezone(tz.utc).isoformat()
    data[4]=run.window_end.astimezone(tz.utc).isoformat()
    data[7]=run.captured_at.astimezone(tz.utc).isoformat()
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()).hexdigest()


@transaction.atomic
def capture(actor,market_id,start,end,*,key,predecessor_id=None,records=None):
    """Trusted harness may provide a synthetic statement fixture; HTTP never can."""
    _mode()
    _window(start,end)
    if not isinstance(key,UUID) or not key.int:
        raise PaymentDenied("Opaque reconciliation key required")
    lock_actor(actor)
    _scope(actor,market_id,"FINANCE_RECONCILE",start,end)
    Market.objects.select_for_update().get(pk=market_id)
    old=ReconciliationRun.objects.filter(key=key).first()
    if old:
        if (old.market_id,old.captured_by_id,old.window_start,old.window_end,old.predecessor_id)!=(market_id,actor.pk,start,end,predecessor_id):
            raise PaymentDenied("Reconciliation replay conflict")
        if records is not None and _serialize(records)!=old.statement:
            raise PaymentDenied("Statement replay conflict")
        return old
    if predecessor_id:
        prior=ReconciliationRun.objects.filter(pk=predecessor_id,market_id=market_id,
            window_start=start,window_end=end,decision__decision="investigate").first()
        if not prior or ReconciliationRun.objects.filter(predecessor=prior).exists():
            raise PaymentDenied("Follow-up requires an escalated snapshot without a successor")
    statement=_serialize(statement_records(market_id,start,end) if records is None else records)
    internal=_json("SELECT md9_f_internal_snapshot(%s,%s,%s)::text",[market_id,start,end])
    ledger=_json("SELECT md9_f_ledger_snapshot(%s,%s,%s)::text",[market_id,start,end])
    if len(internal)>MAX_ROWS or len(ledger)>MAX_ROWS:
        raise PaymentDenied("Choose a smaller reconciliation window")
    if len({r["key"] for r in internal})!=len(internal) or len({r["key"] for r in ledger})!=len(ledger):
        raise PaymentDenied("Ambiguous domain evidence; investigate")
    results=_json("SELECT md9_f_match(%s::jsonb,%s::jsonb,%s::jsonb)::text",
        [json.dumps(internal),json.dumps(statement),json.dumps(ledger)])
    run=ReconciliationRun(market_id=market_id,window_start=start,window_end=end,key=key,captured_by=actor,
        predecessor_id=predecessor_id,internal=internal,statement=statement,ledger=ledger,results=results)
    run.digest=fingerprint(run)
    run.save(force_insert=True)
    return run


def _serialize(records):
    if not isinstance(records,(tuple,list)) or len(records)>MAX_ROWS or any(type(r) is not StatementRecord for r in records):
        raise PaymentDenied("Bounded typed synthetic statement required")
    if len({r.key for r in records})!=len(records):
        raise PaymentDenied("Duplicate statement identifiers")
    return [asdict(r) for r in sorted(records,key=lambda r:r.key)]


@transaction.atomic
def decide(actor,run_id,*,close):
    _mode()
    if type(close) is not bool:
        raise PaymentDenied("Explicit review decision required")
    lock_actor(actor)
    run=ReconciliationRun.objects.select_for_update().get(pk=run_id)
    _scope(actor,run.market_id,"FINANCE_REVIEW",run.window_start,run.window_end)
    if actor.pk==run.captured_by_id:
        raise PermissionDenied("Independent reviewer required")
    prior=ReconciliationDecision.objects.filter(run=run).first()
    if prior:
        if prior.reviewer_id==actor.pk and (prior.decision=="closed")==close:
            return prior
        raise PaymentDenied("Retained review decision cannot be replaced")
    unresolved={r["key"] for r in run.results if r["result"] not in MATCHED}
    if close:
        if not run.results or unresolved:
            raise PaymentDenied("Nonempty exact reconciliation required")
        params=[run.market_id,run.window_start,run.window_end]
        if any(_json("SELECT "+fn+"(%s,%s,%s)::text",params)!=expected for fn,expected in (
                ("md9_f_internal_snapshot",run.internal),("md9_f_statement_snapshot",run.statement),("md9_f_ledger_snapshot",run.ledger))):
            raise PaymentDenied("Current provider and ledger evidence differs; capture a follow-up")
        if run.predecessor_id:
            before={r["key"] for r in run.predecessor.results if r["result"] not in MATCHED}
            if not before.issubset({r["key"] for r in run.results}):
                raise PaymentDenied("Prior discrepancy needs retained matched evidence")
    return ReconciliationDecision.objects.create(run=run,reviewer=actor,
        decision="closed" if close else "investigate",reason="exact_match" if close else "discrepancy" if unresolved else "manual_review")


def allowed_markets(actor):
    """Only existing approved Ghana finance grants; verify fresh MFA per requested market."""
    return Market.objects.filter(active=True,country_ref_id="GH",pk__in=grants_for(actor,"ADMIN_STAFF").filter(
        scope="MARKET",source="APPROVED",capabilities__code="FINANCE_READ").values("market_id")).order_by("name","pk")
