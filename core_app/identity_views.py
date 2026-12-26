"""Read-only identity presentation. Never substitutes for a grant or MFA check."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import render, redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from core_app.grants import grants_for, live_grants
from core_app.models import AuditEvent, RoleGrant, StaffAuthorityChange
from core_app.staff_mfa import STAFF_ROLES, approved_staff, mfa_satisfied


def _page(request, rows):
    return Paginator(rows, 20).get_page(request.GET.get("page"))


def _governor(user):
    return grants_for(user, "STAFF_GOVERNOR").filter(source="APPROVED", scope="GLOBAL").exists()


def _grants(rows):
    return rows.select_related("market","country").prefetch_related("capabilities").annotate(
        currently_live=Exists(live_grants().filter(pk=OuterRef("pk")))).order_by("-created_at","-pk")


@login_required
@require_safe
@never_cache
def account_access(request):
    rows = _grants(RoleGrant.objects.filter(user=request.user)).annotate(
        staff_ready=Exists(approved_staff(request.user,None).filter(pk=OuterRef("pk"))))
    page = _page(request, rows)
    for grant in page:
        grant.requires_staff_verification = grant.role in STAFF_ROLES and grant.currently_live and not grant.staff_ready
    return render(request,"core_app/account_access.html",{
        "page":page,"can_govern":_governor(request.user)})


@login_required
@require_safe
@never_cache
def staff_governance(request):
    if not _governor(request.user):
        raise PermissionDenied("Staff access governance not assigned")
    if not mfa_satisfied(request.user):
        return redirect("staff_mfa")
    section = request.GET.get("section","grants")
    if section not in ("grants","proposals","audit"):
        section = "grants"
    context = {"section":section}
    if section == "grants":
        rows = _grants(RoleGrant.objects.filter(role__in=STAFF_ROLES)).select_related("user").defer("user__password","user__email")
        status = request.GET.get("status","all")
        if status in dict(RoleGrant.STATUS_CHOICES):
            rows = rows.filter(status=status)
        else:
            status = "all"
        role = request.GET.get("role","")
        if role in STAFF_ROLES:
            rows = rows.filter(role=role)
        else:
            role = ""
        query = request.GET.get("q","").strip()[:100]
        if query:
            rows = rows.filter(user__username__icontains=query)
        context.update(state=status, role=role, query=query, states=RoleGrant.STATUS_CHOICES,
                       roles=[(key,label) for key,label in RoleGrant.ROLE_CHOICES if key in STAFF_ROLES])
    elif section == "proposals":
        rows = StaffAuthorityChange.objects.select_related("user","proposed_by","approved_by","grant").defer(
            "user__password","user__email","proposed_by__password","proposed_by__email","approved_by__password","approved_by__email"
        ).order_by("-created_at","-pk")
    else:
        # Governance authority is NOT a global operational audit permission.
        rows = AuditEvent.objects.filter(
            Q(target_type="StaffAuthorityChange",action__in=("staff.authority.proposed","staff.authority.approved")) |
            Q(target_type="RoleGrant",action="staff.governor.bootstrapped")
        ).select_related("actor").defer("actor__password","actor__email").order_by("-created_at","-pk")
    page = _page(request,rows)
    if section == "proposals":
        from datetime import timedelta
        now = timezone.now()
        actions = {"issue":"Issue grant","suspend":"Suspend","reactivate":"Reactivate",
                   "revoke":"Revoke","reset_mfa":"Reset authenticator"}
        for row in page:
            row.display_action = actions.get(row.proposal.get("action"),"Authority change")
            row.display_state = "APPROVED" if row.decided_at else "EXPIRED" if row.created_at < now-timedelta(hours=24) else "PENDING"
            row.display_role = dict(RoleGrant.ROLE_CHOICES).get(row.proposal.get("role"),"")
            row.display_scope = dict(RoleGrant.SCOPE_CHOICES).get(row.proposal.get("scope"),"")
            from core_app.models import OperationalCapability
            labels = dict(OperationalCapability.CODES)
            row.display_permissions = [labels[code] for code in row.proposal.get("codes",[]) if code in labels]
    context["page"] = page
    return render(request,"core_app/staff_governance.html",context)
