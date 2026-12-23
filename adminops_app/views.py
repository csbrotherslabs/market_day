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
from core_app.order_tracking import set_order_status
from django.db import transaction
from django.db.models import Q
from core_app.models import AdminActionLog, DeliveryAssignment, Dispute, DriverProfile, Order, QAReport, QAInspectionEvidence, DeliveryEvidence, DeliveryIncident
from core_app.policies import available_drivers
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
    return render(request, "adminops_app/dashboard.html", {
        "metrics":overview(), "recent_orders":order_rows()[:8],
        "recent_cases":case_rows("", "open")[:5],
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
        **page_context(request,order_rows(query,status,queue)), "query":query,
        "status":status, "queue":queue, "statuses":Order.STATUS_CHOICES,
    })


@login_required
@role_required(['ADMIN_STAFF'])
@never_cache
@require_http_methods(["GET","POST"])
@transaction.atomic
def order_detail(request, order_id):
    order = get_object_or_404(Order.objects.select_for_update() if request.method == 'POST' else Order.objects.all(), id=order_id)
    drivers = available_drivers().order_by("username")
    if request.method == 'POST':
        action = request.POST.get('action')
        expected = request.POST.get("expected_status")
        if expected is not None and expected != order.status:
            messages.error(request,"Order status changed. Reload before taking action.")
            return redirect("admin_order_detail",order_id=order.pk)
        if action == 'assign_driver':
            if order.status != 'DRIVER_PENDING_ASSIGNMENT':
                messages.error(request, 'Only orders released after QA packaging can be assigned.')
                return redirect('admin_order_detail', order_id=order.id)
            driver_id = request.POST.get('driver_id', '')
            if not driver_id.isascii() or not driver_id.isdigit() or len(driver_id) > 18:
                messages.error(request, 'Select an active driver.')
                return redirect('admin_order_detail', order_id=order.id)
            profile = DriverProfile.objects.select_for_update().filter(user_id=driver_id, active=True, available=True).first()
            driver = available_drivers().filter(pk=driver_id).first() if profile else None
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
            set_order_status(order, 'DRIVER_ASSIGNED')
            AdminActionLog.objects.create(admin_user=request.user, action_type='Assign Driver', target_type='Order', target_id=order.id, details=f'Driver: {driver.username}')
            record_audit(request.user, 'order.driver.assigned', order)
            messages.success(request, 'Driver assigned successfully.')
        elif action == 'cancel_order':
            if order.status not in ('CREATED','SELLER_CONFIRMED'):
                messages.error(request, 'Only pre-QA orders can be cancelled.')
                return redirect('admin_order_detail', order_id=order.id)
            try:
                with transaction.atomic():
                    cancel_locked_order(order)
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect('admin_order_detail', order_id=order.id)
            AdminActionLog.objects.create(admin_user=request.user, action_type='Cancel Order', target_type='Order', target_id=order.id)
            record_audit(request.user, 'order.cancelled', order)
            messages.success(request, 'Order cancelled.')
        elif action == 'mark_disputed':
            reason=request.POST.get('reason','').strip()
            if not reason or len(reason)>200:
                messages.error(request,'Provide a dispute review reason of up to 200 characters.')
                return redirect('admin_order_detail',order_id=order.pk)
            if order.status in ('CANCELLED', 'DISPUTED'):
                messages.error(request, 'This order cannot be moved to disputed status.')
                return redirect('admin_order_detail', order_id=order.id)
            set_order_status(order, 'DISPUTED')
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
    return render(request, 'adminops_app/order_detail.html', {
        'order': order, 'drivers': list(drivers[:50]) if order.status == "DRIVER_PENDING_ASSIGNMENT" else [], 'driver_q':driver_q, 'items': order.items.select_related("product__catalog","seller__user"),
        'timeline': order.tracking_events.order_by("-created_at","-pk")[:30], 'cases': order.dispute_set.order_by("-created_at","-pk")[:10],
        'qa_report': report, 'qa_photo': bool(report and QAInspectionEvidence.objects.filter(report=report).exists()),
        'delivery': delivery, 'delivery_proof': bool(delivery and DeliveryEvidence.objects.filter(assignment=delivery).exists()),
        'delivery_incidents': DeliveryIncident.objects.filter(assignment__order=order).select_related("driver").order_by("-created_at")[:20],
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def qa_photo(request, order_id):
    # Same authorized operations scope as order_detail.
    return evidence_response(get_object_or_404(Order, pk=order_id))



@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def delivery_proof(request, order_id):
    return proof_response(get_object_or_404(DeliveryAssignment, order_id=order_id, status="COMPLETED"))


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def user_list(request):
    role=request.GET.get("role","")
    status=request.GET.get("status","")
    query=request.GET.get("q","").strip()[:100]
    return render(request,"adminops_app/users.html",{
        **page_context(request,people_rows(role,query,status)), "role":role, "status":status,
        "query":query, "roles":Profile.ROLE_CHOICES,
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def user_detail(request,user_id):
    person=get_object_or_404(people_rows("","",""),pk=user_id)
    seller=getattr(person,"sellerprofile",None)
    context={"person":person,"buyer_orders":order_rows(buyer_id=person.pk)[:8],
             "seller_stores":seller.stores.select_related("market").order_by("name","pk")[:8] if seller else [],
             "deliveries":DeliveryAssignment.objects.filter(driver=person).select_related("order__market").order_by("-pk")[:8],
             "inspections":QAReport.objects.filter(qa_user=person).select_related("order__market").order_by("-created_at")[:8]}
    return render(request,"adminops_app/user_detail.html",context)


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def marketplace(request):
    section=request.GET.get("section","markets")
    if section not in ("markets","stores","offers","catalog"):
        section="markets"
    status=request.GET.get("status","")
    query=request.GET.get("q","").strip()[:100]
    filters={key:numeric_id(request.GET.get(key,"")) for key in ("market","store","catalog")}
    return render(request,"adminops_app/marketplace.html",{
        **page_context(request,directory_rows(section,query,status,**filters)), "section":section,"query":query,"status":status, "directory_filters":filters,
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_http_methods(["GET","POST"])
@transaction.atomic
def catalog_detail(request,catalog_id):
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
        "product":product,"candidate_valid":content is not None,"candidate_error":error,
        "review_token":review_token(product, None if product.image_approved else content),
        "offers":product.offers.select_related("seller__user","store").order_by("pk")[:10],
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def catalog_preview(request,catalog_id):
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
        dispute=get_object_or_404(Dispute.objects.select_for_update(),pk=dispute_id)
        status=request.POST.get("status","")
        notes=request.POST.get("resolution_notes","").strip()
        if (request.POST.get("expected_status")!=dispute.status or status not in CASE_TRANSITIONS.get(dispute.status,())
                or len(notes)>2000 or (status in ("RESOLVED","REJECTED") and not notes)):
            messages.error(request,"Invalid or stale case transition. Terminal decisions require resolution notes (up to 2,000 characters).")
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
        **page_context(request,case_rows(query,status)),"status":status,"query":query,"statuses":Dispute.STATUS_CHOICES,
    })


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def dispute_detail(request,dispute_id):
    dispute=get_object_or_404(Dispute.objects.select_related("order","opened_by"),pk=dispute_id)
    choices=[(key,label) for key,label in Dispute.STATUS_CHOICES if key in CASE_TRANSITIONS.get(dispute.status,())]
    return render(request,"adminops_app/dispute_detail.html",{"dispute":dispute,"choices":choices})


@login_required
@role_required(["ADMIN_STAFF"])
@never_cache
@require_GET
def audit_log(request):
    query=request.GET.get("q","").strip()[:100]
    target=request.GET.get("target","").strip()[:100]
    return render(request,"adminops_app/audit.html",{
        **page_context(request,audit_rows(query,target)), "query":query,"target":target,
    })
