"""Scoped encrypted synthetic support lifecycle; no order/financial authority."""
from datetime import timedelta
from uuid import UUID
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from core_app.auth_security import email_verified
from core_app.grants import actor_role, grants_for, shopper_grants
from core_app.models import Order, SupportCase, SupportCaseEvent
from core_app.staff_mfa import mfa_satisfied
from .gateway import enabled as gateway_enabled
from .phone_crypto import validate_support_key, seal, open_seal

MAX_BODY=1000
MAX_EVENTS=101


def enabled():
    return gateway_enabled() and validate_support_key(settings.MD8_SUPPORT_KEY,settings.MD8_PHONE_INDEX_KEY,
        settings.MD8_PHONE_ENCRYPTION_KEY,settings.MD8_OTP_KEY,settings.MD8_WEBHOOK_KEY)


def buyer(user):
    return user.is_authenticated and user.is_active and actor_role(user)=="BUYER" and shopper_grants(user).exists()


def staff_markets(user, *, write=False):
    rows=grants_for(user,"ADMIN_STAFF").none()
    if enabled() and actor_role(user)=="ADMIN_STAFF" and mfa_satisfied(user) and email_verified(user):
        rows=grants_for(user,"ADMIN_STAFF").filter(scope="MARKET",source="APPROVED",
            market__active=True,capabilities__code="CASE_READ")
        if write:
            rows=rows.filter(capabilities__code="CASE_DECIDE")
    return rows.values("market_id")


def visible(user, *, operations=False):
    if not enabled():
        return SupportCase.objects.none()
    rows=SupportCase.objects.select_related("market")
    if operations:
        return rows.filter(market_id__in=staff_markets(user))
    return rows.filter(owner=user,order__buyer=user) if buyer(user) else rows.none()


def _key(key):
    try:return UUID(str(key))
    except (ValueError,TypeError,AttributeError):raise ValidationError("Invalid request key.") from None


@sensitive_variables()
def _text(text, required=True):
    if not isinstance(text,str) or len(text)>MAX_BODY or any(ord(c)<32 and c not in "\n\t" for c in text):
        raise ValidationError("Use a message of up to 1,000 characters.")
    text=text.strip()
    if bool(text)!=required:
        raise ValidationError("Enter a message." if required else "Unexpected message.")
    return text


def _fresh(actor):
    if not enabled() or not actor.is_authenticated:
        raise PermissionDenied
    fresh=User.objects.select_for_update().get(pk=actor.pk)
    fresh._workspace_context=getattr(actor,"_workspace_context",None)
    fresh._staff_mfa=getattr(actor,"_staff_mfa",None)
    if not fresh.is_active or fresh.profile.session_generation!=actor.profile.session_generation:
        raise PermissionDenied
    return fresh


@sensitive_variables()
def message(event):
    if not enabled():
        raise PermissionDenied
    if not event.ciphertext:
        return ""
    # Bind encrypted content to immutable case and revision to prevent substitution.
    prefix=f"{event.case_id}:{event.revision}:"
    try:
        decrypted=open_seal(event.ciphertext,settings.MD8_SUPPORT_KEY)
    except ValueError:
        raise ValidationError("Support conversation unavailable.") from None
    if not decrypted.startswith(prefix):
        raise ValidationError("Support conversation unavailable.")
    return decrypted[len(prefix):]


@sensitive_variables()
def _event(case,actor,action,key,text,revision,from_state,to_state,assignee):
    return SupportCaseEvent.objects.create(case=case,key=key,revision=revision,actor=actor,
        action=action,from_state=from_state,to_state=to_state,assignee=assignee,
        ciphertext=seal(f"{case.pk}:{revision}:{text}",settings.MD8_SUPPORT_KEY) if text else "",
        created_at=timezone.now())


@sensitive_variables()
@transaction.atomic
def open_case(actor, order_id, category, body, key):
    fresh=_fresh(actor)
    if not buyer(fresh):
        raise PermissionDenied
    text=_text(body); key=_key(key)
    if category not in dict(SupportCase.CATEGORIES):
        raise ValidationError("Select a support category.")
    order=Order.objects.filter(pk=order_id,buyer=fresh,market__isnull=False).first()
    if not order:
        raise PermissionDenied
    prior=SupportCaseEvent.objects.filter(key=key).select_related("case").first()
    if prior:
        if prior.action!="OPEN" or prior.actor_id!=fresh.pk or prior.case.order_id!=order.pk or prior.case.category!=category or message(prior)!=text:
            raise ValidationError("Request key already used.")
        return prior.case,False
    if SupportCase.objects.filter(order=order).exclude(status="RESOLVED").exists():
        raise ValidationError("This order already has an active support case.")
    if SupportCase.objects.filter(owner=fresh,created_at__gte=timezone.now()-timedelta(days=1)).count()>=5:
        raise ValidationError("Daily case limit reached.")
    now=timezone.now()
    case=SupportCase.objects.create(order=order,owner=fresh,market_id=order.market_id,category=category,created_at=now,updated_at=now)
    _event(case,fresh,"OPEN",key,text,0,"","OPEN",None)
    return case,True


@sensitive_variables()
@transaction.atomic
def change(actor, case_id, action, *, revision, key, body=""):
    fresh=_fresh(actor); key=_key(key)
    if type(revision) is not int or revision<0:
        raise ValidationError("Invalid revision.")
    customer=buyer(fresh)
    staff=actor_role(fresh)=="ADMIN_STAFF"
    if not (customer or staff):
        raise PermissionDenied
    case=SupportCase.objects.select_for_update().filter(pk=case_id).first()
    if not case or (customer and (case.owner_id!=fresh.pk or case.order.buyer_id!=fresh.pk)) or (
            staff and (case.owner_id==fresh.pk or not staff_markets(fresh,write=True).filter(market_id=case.market_id).exists())):
        raise PermissionDenied
    if action not in (("CUSTOMER_MESSAGE","REOPEN") if customer else ("TAKE","STAFF_REPLY","ESCALATE","RESOLVE")):
        raise PermissionDenied
    text=_text(body,required=action!="TAKE")
    prior=SupportCaseEvent.objects.filter(key=key).first()
    if prior:
        if prior.case_id!=case.pk or prior.actor_id!=fresh.pk or prior.action!=action or prior.revision!=revision+1 or message(prior)!=text:
            raise ValidationError("Request key already used.")
        return prior,False
    if case.revision!=revision or revision>=MAX_EVENTS-1 or (revision>=96 and action not in ("TAKE","RESOLVE")):
        raise ValidationError("Case changed or conversation limit reached. Reload before continuing.")
    state=case.status; assignee=case.assignee
    if action=="CUSTOMER_MESSAGE" and state in ("OPEN","IN_REVIEW","ESCALATED"):
        target=state
    elif action=="REOPEN" and state=="RESOLVED":
        if SupportCase.objects.filter(order_id=case.order_id).exclude(status="RESOLVED").exists():
            raise ValidationError("Another support case is active for this order.")
        target,assignee="OPEN",None
    elif action=="TAKE" and state in ("OPEN","ESCALATED"):
        escalation=case.events.filter(action="ESCALATE").order_by("-revision").first()
        if state=="ESCALATED" and (not escalation or escalation.actor_id==fresh.pk):
            raise PermissionDenied("Independent reviewer required.")
        target,assignee="IN_REVIEW",fresh
    elif action=="ESCALATE" and state=="IN_REVIEW" and staff:
        target,assignee="ESCALATED",None
    elif state=="IN_REVIEW" and case.assignee_id==fresh.pk:
        if action=="STAFF_REPLY":target=state
        elif action=="RESOLVE":target="RESOLVED"
        else:raise ValidationError("Invalid support action.")
    else:
        raise ValidationError("Invalid support action.")
    event=_event(case,fresh,action,key,text,revision+1,state,target,assignee)
    case.status,case.assignee,case.revision,case.updated_at=target,assignee,revision+1,event.created_at
    case.save(update_fields=["status","assignee","revision","updated_at"])
    if staff:
        from .notifications import _capture
        _capture("support_update",event.pk,case.owner_id,event.created_at)
    return event,True
