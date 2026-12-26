"""Read-only MD8 cross-record reconciliation. No provider, worker or write calls."""
from datetime import timedelta
from itertools import groupby
import re

from django.conf import settings
from django.db import connection
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from core_app.models import (PhoneIdentity, PhoneOTPChallenge,
    CommunicationConsent, CommunicationOutbox, CommunicationAttempt, CommunicationEvent,
    SupportCase, LumiInboundIntent)
from .phone_crypto import open_seal
from .budget import current_usage

# Table, trigger, function, row-level event bit mask, initially deferred.
_GUARD_SPECS = (
    ("phoneidentityrequest","md8_phone_request_guard","md8_phone_request_guard",31,False),
    ("phoneidentity","md8_phone_claim_guard","md8_phone_claim_guard",31,False),
    ("phoneotpchallenge","md8_otp_guard","md8_otp_guard",31,False),
    ("phoneidentity","md8_otp_claim_proof","md8_otp_claim_proof",7,False),
    ("phoneidentityrequest","md8_otp_request_guard","md8_otp_request_guard",19,False),
    ("communicationtemplate","md8_template_guard","md8_template_guard",27,False),
    ("communicationconsent","md8_consent_guard","md8_consent_guard",31,False),
    ("communicationoutbox","md8_outbox_guard","md8_outbox_guard",31,False),
    ("communicationattempt","md8_attempt_guard","md8_attempt_guard",31,False),
    ("communicationevent","md8_event_guard","md8_event_guard",31,False),
    ("businessnotification","md8_business_notice_guard","md8_business_notice_guard_fn",31,False),
    ("marketpricebriefing","md8_briefing_guard","md8_briefing_guard_fn",31,False),
    ("supportcase","md8_support_case_guard","md8_support_case_guard_fn",31,False),
    ("supportcaseevent","md8_support_event_guard","md8_support_event_guard_fn",31,False),
    ("supportcase","md8_support_case_projection","md8_support_projection_guard_fn",21,True),
    ("supportcaseevent","md8_support_event_projection","md8_support_projection_guard_fn",5,True),
    ("notificationread","md8_inbox_read_guard","md8_inbox_read_guard_fn",31,False),
    ("lumiinboundintent","md8_lumi_intent_guard","md8_lumi_intent_guard_fn",31,False),
)
GUARDS = frozenset(("core_app_"+t,n,f,k,d) for t,n,f,k,d in _GUARD_SPECS)

def enabled_guards():
    if connection.vendor!="postgresql":
        return set()
    with connection.cursor() as cursor:
        cursor.execute("""
          SELECT c.relname,t.tgname,p.proname,t.tgtype,t.tgdeferrable AND t.tginitdeferred
          FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
          JOIN pg_proc p ON p.oid=t.tgfoid
          JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE NOT t.tgisinternal AND t.tgenabled IN ('O','A')
          AND n.nspname=ANY(current_schemas(false)) AND t.tgname LIKE 'md8%%'
        """)
        return set(cursor.fetchall())

def _hex(value):
    return isinstance(value,str) and bool(re.fullmatch(r"[0-9a-f]{64}",value))

def _groups(query, key):
    return groupby(query.iterator(chunk_size=500),key)

def claim_errors():
    errors=0
    rows=PhoneIdentity.objects.select_related("request").order_by("user_id","revision")
    for _,claims in _groups(rows,lambda c:c.user_id):
        previous=None
        for i,c in enumerate(claims,1):
            r=c.request
            valid=(c.revision==i and _hex(c.phone_key) and
                r.created_at<=c.verified_at<r.expires_at and
                ((not previous and r.purpose in ("REGISTER","LINK") and not r.expected_claim_id) or
                (previous is not None and r.purpose=="CHANGE" and r.expected_claim_id==previous.pk
                 and previous.revoked_at==c.verified_at and previous.verified_at<=c.verified_at)))
            errors+=not valid
            previous=c
    return errors

def otp_errors():
    errors=0
    rows=PhoneOTPChallenge.objects.select_related("request","login_claim").order_by("request_id","sequence")
    for _,challenges in _groups(rows,lambda c:c.request_id):
        previous=None
        failures=0
        for i,c in enumerate(challenges,1):
            failures+=c.failures
            r=c.request
            valid=(c.sequence==i and failures<=5 and _hex(c.code_tag) and
                r.created_at<=c.created_at<c.expires_at<=min(r.expires_at,c.created_at+timedelta(minutes=5)) and
                (c.state!="OPEN" or _hex(c.digest)) and
                (c.closed_at is None or c.closed_at>=c.created_at) and
                (c.state!="CONSUMED" or c.closed_at<c.expires_at) and
                (not c.login_claim_id or (r.purpose=="LOGIN" and c.login_claim.phone_key==r.phone_key)) and
                (not previous or (previous.state not in ("OPEN","CONSUMED","UNKNOWN") and
                  c.created_at>=previous.created_at+timedelta(seconds=60) and
                  c.login_claim_id==previous.login_claim_id and c.login_generation==previous.login_generation)) and
                ((c.channel=="whatsapp" and (not previous or previous.channel=="whatsapp")) or
                 (c.channel=="sms" and previous is not None and
                  (previous.outcome in ("retryable_rejection","permanent_rejection") or previous.channel=="sms"))))
            errors+=not valid
            previous=c
    return errors

def consent_errors():
    errors=0
    rows=CommunicationConsent.objects.select_related("claim").order_by("claim_id","channel","purpose","revision")
    for _,items in _groups(rows,lambda c:(c.claim_id,c.channel,c.purpose)):
        previous=None
        for i,c in enumerate(items,1):
            valid=(c.revision==i and c.recorded_at>=c.claim.verified_at and
                (not previous or c.recorded_at>=previous.recorded_at) and
                (c.decision!="opt_in" or (c.claim.method=="MOCK_OTP" and
                   (not c.claim.revoked_at or c.recorded_at<=c.claim.revoked_at))))
            errors+=not valid
            previous=c
    return errors

def delivery_errors():
    """Reconstruct observed attempt/receipt projection; accepted is not delivery."""
    errors=0
    allowed={"unknown":{"accepted","delivered","read","failed"},
             "accepted":{"delivered","read","failed"},"delivered":{"read"}}
    for m in CommunicationOutbox.objects.select_related("claim","consent").iterator(chunk_size=500):
        attempts=list(m.delivery_attempts.order_by("number"))
        valid=(m.consent.recorded_at<=m.created_at and m.claim.verified_at<=m.created_at and
            (not m.claim.revoked_at or m.created_at<=m.claim.revoked_at) and
            m.expires_at<=m.created_at+timedelta(hours=24) and m.attempts==len(attempts))
        if attempts:
            for i,a in enumerate(attempts,1):
                valid &= (a.number==i and a.reserved_at>=m.created_at and a.reserved_at<m.expires_at and
                          (i==1 or (attempts[i-2].outcome=="retryable_rejection" and
                                    a.reserved_at>=attempts[i-2].finished_at)))
                events=CommunicationEvent.objects.filter(attempt=a).order_by("received_at","pk")
                state=a.outcome
                for e in events:
                    expected=(i==len(attempts) and e.state in allowed.get(state,set()))
                    valid &= (_hex(e.payload_digest) and e.signed_at<=e.received_at+timedelta(seconds=300) and
                              e.received_at>=a.reserved_at and e.applied==expected)
                    if e.applied:state=e.state
                if i==len(attempts):
                    projected={"reserved":{"submitting"},"retryable_rejection":{"queued","failed","expired","cancelled"},
                               "permanent_rejection":{"failed"},"cancelled":{"expired","cancelled"}}.get(state,{state})
                    valid &= m.state in projected
        else:
            valid &= m.state in ("queued","expired","cancelled")
        errors+=not valid
    return errors

@sensitive_variables()
def support_errors():
    key=settings.MD8_SUPPORT_KEY
    errors=0
    for c in SupportCase.objects.iterator(chunk_size=500):
        last_state=""; actor=None; previous_time=c.created_at; escalation_actor=None
        events=list(c.events.order_by("revision"))
        valid=(len(events)==c.revision+1)
        for i,e in enumerate(events):
            valid &= (e.revision==i and e.from_state==last_state and e.created_at>=previous_time)
            expected=False
            if e.action=="OPEN":
                expected=i==0 and e.actor_id==c.owner_id and e.to_state=="OPEN" and e.assignee_id is None
            elif e.action=="CUSTOMER_MESSAGE":
                expected=e.actor_id==c.owner_id and last_state in ("OPEN","IN_REVIEW","ESCALATED") and e.to_state==last_state and e.assignee_id==actor
            elif e.action=="REOPEN":
                expected=e.actor_id==c.owner_id and last_state=="RESOLVED" and e.to_state=="OPEN" and e.assignee_id is None
            elif e.action=="TAKE":
                expected=(e.actor_id!=c.owner_id and last_state in ("OPEN","ESCALATED") and e.to_state=="IN_REVIEW" and
                    e.assignee_id==e.actor_id and (last_state!="ESCALATED" or e.actor_id!=escalation_actor))
            elif e.action=="ESCALATE":
                expected=e.actor_id!=c.owner_id and last_state=="IN_REVIEW" and e.to_state=="ESCALATED" and e.assignee_id is None
                escalation_actor=e.actor_id
            elif e.action in ("STAFF_REPLY","RESOLVE"):
                expected=(last_state=="IN_REVIEW" and actor==e.actor_id==e.assignee_id and e.actor_id!=c.owner_id and
                    e.to_state==("RESOLVED" if e.action=="RESOLVE" else "IN_REVIEW"))
            valid &= expected
            if e.action!="TAKE":
                try:
                    prefix=f"{c.pk}:{e.revision}:"
                    raw=open_seal(e.ciphertext,key)
                    valid &= raw.startswith(prefix) and 0<len(raw[len(prefix):])<=1000
                except (ValueError,TypeError,AttributeError):
                    valid=False
            else:
                valid &= not e.ciphertext
            last_state,actor,previous_time=e.to_state,e.assignee_id,e.created_at
        valid &= last_state==c.status and actor==c.assignee_id
        errors+=not valid
    return errors

def lumi_errors():
    return sum(not (_hex(e.payload_digest) and e.claim.method=="MOCK_OTP" and
        e.claim.verified_at<=e.received_at and (not e.claim.revoked_at or e.received_at<=e.claim.revoked_at) and
        abs((e.received_at-e.signed_at).total_seconds())<=301 and e.disposition=="PWA_REQUIRED")
        for e in LumiInboundIntent.objects.select_related("claim").iterator(chunk_size=500))

def budget_findings():
    start,used,cap,alert=current_usage()
    observed=(PhoneOTPChallenge.objects.filter(created_at__gte=start).count()+
              CommunicationAttempt.objects.filter(reserved_at__gte=start).count())
    # Only qualify current synthetic budget, never compare older evidence to a reset counter.
    mock=settings.MD8_COMMUNICATION.mode=="mock"
    return used,observed,cap,alert,bool(mock and (used<observed or used>cap))

def mock_configured():
    from .support import enabled
    try:
        return enabled() and settings.DJANGO_ENV in ("development","test") and not settings.DEBUG
    except (ValueError,TypeError):
        return False
