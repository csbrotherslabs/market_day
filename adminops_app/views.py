from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import HttpResponse, Http404
from django.views.decorators.http import require_http_methods
from core_app.models import CatalogProduct, Product, SellerStore, Profile, AuditEvent
from .workspace import overview, order_rows, page_context, QUEUES, directory_rows, people_rows, case_rows, audit_rows, numeric_id
from .catalog_review import candidate_bytes, review_token, apply_review
from django.shortcuts import get_object_or_404, redirect, render
from core_app.decorators import role_required
from core_app.services import record_audit
from core_app.ordering import cancel_locked_order
from core_app.order_tracking import set_order_status, acknowledge_exception, EXCEPTION_STATES, lifecycle_feedback
from django.db import transaction
from django.db.models import Q
from core_app.models import AdminActionLog, DeliveryAssignment, Dispute, DriverProfile, Order, QAReport, QAInspectionEvidence, DeliveryEvidence, DeliveryIncident
from core_app.policies import available_drivers
from core_app import operations_policy as ops
from django.utils import timezone
from drivers_app.views import proof_response
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from qa_app.views import evidence_response


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def dashboard(request):
    from core_app import custody, qa_inspection
    return render(request, "adminops_app/dashboard.html", {
        "can_fulfillment_qa":qa_inspection._enabled() and qa_inspection.ops_markets(request.user).exists(),
        "can_fulfillment_custody":custody.ops_grants(request.user).exists(),
        "metrics":overview(request.user), "recent_orders":ops.scoped(order_rows(), request.user, "ORDER_READ")[:8] if ops.has(request.user, "ORDER_READ") else [],
        "recent_cases":ops.scoped(case_rows("", "open"), request.user, "CASE_READ", "order__market_id")[:5] if ops.has(request.user, "CASE_READ") else [],
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def order_list(request):
    status = request.GET.get("status", "")
    queue = request.GET.get("queue", "")
    query = request.GET.get("q", "").strip()[:100]
    if status not in dict(Order.STATUS_CHOICES):
        status = ""
    if queue not in QUEUES:
        queue = ""
    return render(request, "adminops_app/orders.html", {
        **page_context(request,ops.scoped(order_rows(query,status,queue), request.user, "ORDER_READ")), "query":query,
        "status":status, "queue":queue, "statuses":Order.STATUS_CHOICES,
    })


@login_required
@role_required(['ADMIN_STAFF'])
@never_cache
@require_http_methods(["GET","POST"])
@lifecycle_feedback("admin_order_detail")
@transaction.atomic
def order_detail(request, order_id):
    if request.method == "POST":
        from core_app.grants import lock_actor
        lock_actor(request.user)
    order = get_object_or_404(ops.scoped(Order.objects.select_for_update() if request.method == "POST" else Order.objects.all(), request.user, "ORDER_READ"), id=order_id)
    drivers = ops.drivers(available_drivers(), request.user, order).order_by("username") if not order.fulfillment_version and ops.at_market(request.user, "ORDER_DISPATCH", order.market_id) else User.objects.none()
    if request.method == 'POST':
        action = request.POST.get('action')
        permission = {"assign_driver": "ORDER_DISPATCH", "cancel_order": "ORDER_CANCEL", "mark_disputed": "ORDER_DISPUTE", "review_exception": "ORDER_DISPUTE"}.get(action)
        if permission:
            get_object_or_404(ops.scoped(Order.objects.all(), request.user, permission), pk=order.pk)
        expected = request.POST.get("expected_status")
        revision = request.POST.get("expected_revision")
        if (expected is not None and expected != order.status) or (revision is not None and revision != str(order.lifecycle_revision)):
            messages.error(request,"Order status changed. Reload before taking action.")
            return redirect("admin_order_detail",order_id=order.pk)
        if action == 'assign_driver':
            if order.fulfillment_version:
                messages.error(request,"Versioned orders await driver custody integration.")
                return redirect("admin_order_detail",order_id=order.pk)
            if order.status != 'DRIVER_PENDING_ASSIGNMENT':
                messages.error(request, 'Only orders released after QA packaging can be assigned.')
                return redirect('admin_order_detail', order_id=order.id)
            driver_id = request.POST.get('driver_id', '')
            if not driver_id.isascii() or not driver_id.isdigit() or len(driver_id) > 18:
                messages.error(request, 'Select an active driver.')
                return redirect('admin_order_detail', order_id=order.id)
            profile = DriverProfile.objects.select_for_update().filter(user_id=driver_id, active=True, available=True).first()
            driver = drivers.filter(pk=driver_id).first() if profile else None
            if not driver:
                messages.error(request, "Select an active, available driver.")
                return redirect("admin_order_detail", order_id=order.id)
            assignment = DeliveryAssignment.objects.select_for_update().filter(order=order).first()
            if assignment and (assignment.status != "DECLINED" or DeliveryEvidence.objects.filter(assignment=assignment).exists()):
                messages.error(request, "Existing delivery requires operations review before reassignment.")
                return redirect("admin_order_detail", order_id=order.id)
            if assignment is None:
                assignment = DeliveryAssignment(order=order)
            else:
                assignment.dispatch_version += 1
            assignment.driver = driver
            assignment.assigned_by = request.user
            assignment.status = "ASSIGNED"
            assignment.assigned_at = timezone.now()
            assignment.accepted_at = None
            assignment.picked_up_at = None
            assignment.delivered_at = None
            assignment.handoff_recipient = ""
            assignment.save()
            set_order_status(order, 'DRIVER_ASSIGNED', action='DISPATCH', actor=request.user)
            AdminActionLog.objects.create(admin_user=request.user, action_type='Assign Driver', target_type='Order', target_id=order.id, details=f'Driver: {driver.username}')
            record_audit(request.user, 'order.driver.assigned', order)
            messages.success(request, 'Driver assigned successfully.')
        elif action == 'cancel_order':
            if order.status not in ('CREATED','SELLER_CONFIRMED'):
                messages.error(request, 'Only pre-QA orders can be cancelled.')
                return redirect('admin_order_detail', order_id=order.id)
            try:
                with transaction.atomic():
                    cancel_locked_order(order, actor=request.user)
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect('admin_order_detail', order_id=order.id)
            AdminActionLog.objects.create(admin_user=request.user, action_type='Cancel Order', target_type='Order', target_id=order.id)
            record_audit(request.user, 'order.cancelled', order)
            messages.success(request, 'Order cancelled.')
        elif action == "review_exception":
            event_id = numeric_id(request.POST.get("event_id", ""))
            try:
                review, created = acknowledge_exception(order, event_id, request.user, request.POST.get("notes", "").strip())
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                if created:
                    record_audit(request.user, "order.exception.reviewed", review)
                messages.success(request, "Exception acknowledged; order, stock and financial status unchanged.")
        elif action == 'mark_disputed':
            reason=request.POST.get('reason','').strip()
            if not reason or len(reason)>200:
                messages.error(request,'Provide a dispute review reason of up to 200 characters.')
                return redirect('admin_order_detail',order_id=order.pk)
            if order.status in ('CANCELLED', 'DISPUTED'):
                messages.error(request, 'This order cannot be moved to disputed status.')
                return redirect('admin_order_detail', order_id=order.id)
            set_order_status(order, 'DISPUTED', action='OPS_DISPUTE', actor=request.user)
            AdminActionLog.objects.create(admin_user=request.user, action_type='Mark Disputed', target_type='Order', target_id=order.id)
            record_audit(request.user, 'order.disputed', order, reason=reason)
            messages.success(request, 'Order marked as disputed.')
        else:
            messages.error(request, 'Unknown order action.')
        return redirect('admin_order_detail', order_id=order.id)
    driver_q=request.GET.get("driver_q","").strip()[:100]
    if driver_q:
        drivers=drivers.filter(Q(username__icontains=driver_q)|Q(first_name__icontains=driver_q)|Q(last_name__icontains=driver_q)|Q(driverprofile__region__icontains=driver_q))
    report = QAReport.objects.filter(order=order).first()
    delivery = DeliveryAssignment.objects.filter(order=order).select_related("driver").first()
    from core_app import procurement, procurement_workspace
    from core_app.procurement_handoff import cancellation_actor, no_spend_cancellation
    procurement_tasks=[]
    can_cancel=ops.at_market(request.user,'ORDER_CANCEL',order.market_id)
    if order.procurement_version:
        if procurement.dispatcher_markets(request.user).filter(market_id=order.market_id).exists():
            procurement_tasks=list(procurement_workspace.project(procurement.visible_tasks(request.user,operations=True)
                .filter(seller_order__order=order)).order_by("pk").values("pk","seller_order_id","work_stage"))
            for task in procurement_tasks:
                task["stage_label"]=procurement_workspace.STAGES[task["work_stage"]][0]
        can_cancel=can_cancel and cancellation_actor(request.user,order) and no_spend_cancellation(order)
    from core_app.custody import ops_grants
    return render(request, 'adminops_app/order_detail.html', {
        'can_custody_dispatch': bool(order.fulfillment_version and ops_grants(request.user).filter(market_id=order.market_id).exists()),
        'procurement_tasks':procurement_tasks,
        'can_dispatch':not order.fulfillment_version and ops.at_market(request.user,'ORDER_DISPATCH',order.market_id), 'can_cancel':can_cancel, 'can_dispute':ops.at_market(request.user,'ORDER_DISPUTE',order.market_id), 'can_cases':ops.at_market(request.user,'CASE_READ',order.market_id), 'order': order, 'drivers': list(drivers[:50]) if order.status == "DRIVER_PENDING_ASSIGNMENT" and not order.fulfillment_version else [], 'driver_q':driver_q, 'items': order.items.select_related("product__catalog","seller__user"), 'seller_groups': order.seller_orders.all(),
        'lifecycle_exception': order.lifecycle_events.filter(revision=order.lifecycle_revision, to_status__in=EXCEPTION_STATES).select_related('review').first() if order.status in EXCEPTION_STATES and ops.at_market(request.user,'ORDER_DISPUTE',order.market_id) else None,
        'timeline': order.tracking_events.order_by("-created_at","-pk")[:30], 'cases': order.dispute_set.order_by("-created_at","-pk")[:10] if ops.at_market(request.user,'CASE_READ',order.market_id) else [],
        'qa_report': report, 'qa_photo': bool(report and ops.has(request.user, 'EVIDENCE_READ') and (ops.legacy(request.user) or ops.markets(request.user,'EVIDENCE_READ').filter(pk=order.market_id).exists()) and QAInspectionEvidence.objects.filter(report=report).exists()),
        'delivery': delivery, 'delivery_proof': bool(delivery and ops.has(request.user,'EVIDENCE_READ') and (ops.legacy(request.user) or ops.markets(request.user,'EVIDENCE_READ').filter(pk=order.market_id).exists()) and DeliveryEvidence.objects.filter(assignment=delivery).exists()),
        'delivery_incidents': DeliveryIncident.objects.filter(assignment__order=order).select_related("driver").order_by("-created_at")[:20],
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def qa_photo(request, order_id):
    # Same authorized operations scope as order_detail.
    return evidence_response(get_object_or_404(ops.scoped(Order.objects.all(), request.user, "EVIDENCE_READ"), pk=order_id))



@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def delivery_proof(request, order_id):
    return proof_response(get_object_or_404(ops.scoped(DeliveryAssignment.objects.all(), request.user, "EVIDENCE_READ", "order__market_id"), order_id=order_id, status="COMPLETED"))


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def user_list(request):
    role=request.GET.get("role","")
    status=request.GET.get("status","")
    query=request.GET.get("q","").strip()[:100]
    return render(request,"adminops_app/users.html",{
        **page_context(request,ops.people(people_rows(role,query,status), request.user)), "role":role, "status":status,
        "query":query, "roles":Profile.ROLE_CHOICES,
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def user_detail(request,user_id):
    person=get_object_or_404(ops.people(people_rows("","",""), request.user),pk=user_id)
    seller=getattr(person,"sellerprofile",None)
    context={"person":person,"buyer_orders":ops.scoped(ops.scoped(order_rows(buyer_id=person.pk),request.user,"PEOPLE_READ"), request.user,"ORDER_READ")[:8] if ops.has(request.user,"ORDER_READ") else [],
             "seller_stores":ops.scoped(seller.stores.select_related("market"),request.user,"PEOPLE_READ").order_by("name","pk")[:8] if seller else [],
             "deliveries":ops.scoped(DeliveryAssignment.objects.filter(driver=person).select_related("order__market"),request.user,"PEOPLE_READ","order__market_id").order_by("-pk")[:8],
             "inspections":ops.scoped(QAReport.objects.filter(qa_user=person).select_related("order__market"),request.user,"PEOPLE_READ","order__market_id").order_by("-created_at")[:8]}
    return render(request,"adminops_app/user_detail.html",context)


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def marketplace(request):
    section=request.GET.get("section", "markets" if ops.has(request.user,"MARKET_READ") else "catalog")
    if section not in ("markets","stores","offers","catalog"):
        section="markets"
    status=request.GET.get("status","")
    query=request.GET.get("q","").strip()[:100]
    filters={key:numeric_id(request.GET.get(key,"")) for key in ("market","store","catalog")}
    rows = directory_rows(section,query,status,**filters)
    if section == "catalog":
        ops.require(request.user, "CATALOG_READ")
    else:
        rows = ops.scoped(rows, request.user, "MARKET_READ", {"markets":"pk", "stores":"market_id", "offers":"store__market_id"}[section])
    return render(request,"adminops_app/marketplace.html",{
        **page_context(request,rows), "section":section,"query":query,"status":status, "directory_filters":filters,
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_http_methods(["GET","POST"])
@transaction.atomic
def catalog_detail(request,catalog_id):
    ops.require(request.user, "CATALOG_READ")
    if request.method == "POST":
        ops.require(request.user, "CATALOG_REVIEW")
    rows=CatalogProduct.objects.select_related("category")
    if request.method=="POST":
        rows=rows.select_for_update(of=("self",))
    product=get_object_or_404(rows,pk=catalog_id)
    if request.method=="POST":
        try:
            if request.FILES:
                raise ValueError("Catalog review cannot upload images.")
            apply_review(product,request.user,request.POST)
        except ValueError as exc:
            messages.error(request,str(exc))
        else:
            messages.success(request,"Catalog image review recorded.")
        return redirect("admin_catalog_detail",catalog_id=product.pk)
    try:
        content=candidate_bytes(product)
        error=""
    except ValueError as exc:
        content=None
        error=str(exc)
    return render(request,"adminops_app/catalog_detail.html",{
        "product":product,"can_review":ops.has(request.user,"CATALOG_REVIEW"),"candidate_valid":content is not None,"candidate_error":error,
        "review_token":review_token(product, None if product.image_approved else content),
        "offers":ops.scoped(product.offers.select_related("seller__user","store"),request.user,"MARKET_READ","store__market_id").order_by("pk")[:10] if ops.has(request.user,"MARKET_READ") else [],
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def catalog_preview(request,catalog_id):
    ops.require(request.user, "CATALOG_READ")
    product=get_object_or_404(CatalogProduct,pk=catalog_id)
    try:
        content=candidate_bytes(product)
    except ValueError as exc:
        raise Http404 from exc
    response=HttpResponse(content,content_type="image/webp")
    response["X-Content-Type-Options"]="nosniff"
    return response


CASE_TRANSITIONS={"OPEN":("IN_REVIEW","RESOLVED","REJECTED"),"IN_REVIEW":("RESOLVED","REJECTED")}


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_http_methods(["GET","POST"])
@transaction.atomic
def dispute_list(request):
    if request.method=="POST":
        dispute_id=numeric_id(request.POST.get("dispute_id",""))
        from core_app.grants import lock_actor
        from buyers_app.purchases import CANCELLATION
        lock_actor(request.user)
        scoped_cases = ops.scoped(Dispute.objects.all(), request.user, "CASE_DECIDE", "order__market_id")
        initial = get_object_or_404(scoped_cases, pk=dispute_id)
        order = get_object_or_404(Order.objects.select_for_update(), pk=initial.order_id)
        dispute = get_object_or_404(scoped_cases.select_for_update(), pk=dispute_id, order_id=order.pk)
        status=request.POST.get("status","")
        notes=request.POST.get("resolution_notes","").strip()
        if (request.POST.get("expected_status")!=dispute.status or status not in CASE_TRANSITIONS.get(dispute.status,())
                or len(notes)>2000 or (status in ("RESOLVED","REJECTED") and not notes)):
            messages.error(request,"Invalid or stale case transition. Terminal decisions require resolution notes (up to 2,000 characters).")
        elif dispute.category == CANCELLATION and status == "RESOLVED" and order.status != "CANCELLED":
            messages.error(request, "Resolve cancellation requests only after authorized order cancellation; no stock or financial changes were made.")
        else:
            dispute.status=status
            dispute.resolution_notes=notes
            dispute.save(update_fields=["status","resolution_notes"])
            AdminActionLog.objects.create(admin_user=request.user,action_type="Resolve Dispute",target_type="Dispute",target_id=dispute.pk,details=status)
            record_audit(request.user,"dispute.updated",dispute)
            messages.success(request,"Case updated; order and financial status unchanged.")
        return redirect("admin_dispute_detail",dispute_id=dispute.pk)
    status=request.GET.get("status","open")
    query=request.GET.get("q","").strip()[:100]
    return render(request,"adminops_app/disputes.html",{
        **page_context(request,ops.scoped(case_rows(query,status),request.user,"CASE_READ","order__market_id")),"status":status,"query":query,"statuses":Dispute.STATUS_CHOICES,
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def dispute_detail(request,dispute_id):
    dispute=get_object_or_404(ops.scoped(Dispute.objects.select_related("order","opened_by"),request.user,"CASE_READ","order__market_id"),pk=dispute_id)
    choices=[(key,label) for key,label in Dispute.STATUS_CHOICES if key in CASE_TRANSITIONS.get(dispute.status,())] if ops.at_market(request.user,"CASE_DECIDE",dispute.order.market_id) else []
    from buyers_app.purchases import CANCELLATION
    if dispute.category == CANCELLATION and dispute.order.status != "CANCELLED":
        choices = [(key, label) for key, label in choices if key != "RESOLVED"]
    return render(request,"adminops_app/dispute_detail.html",{"dispute":dispute,"choices":choices})


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def audit_log(request):
    ops.require(request.user, "AUDIT_READ")
    query=request.GET.get("q","").strip()[:100]
    target=request.GET.get("target","").strip()[:100]
    return render(request,"adminops_app/audit.html",{
        **page_context(request,audit_rows(query,target)), "query":query,"target":target,
    })
