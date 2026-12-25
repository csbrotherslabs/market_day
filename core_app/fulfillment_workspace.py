"""Read-only MD6.F projections. Never use these UI summaries as mutation authority."""
from urllib.parse import urlencode
from django.core.paginator import Paginator
from django.db.models import Case, Count, Exists, F, OuterRef, Q, Value, When, CharField
from core_app import custody, qa_inspection
from core_app.grants import actor_role
from core_app.models import CustodyDispatch, FulfillmentPackage, Order, PackageRelease
from core_app.policies import driver_assignments

INSPECTION_STAGES = (
    ("inspect", "Inspection", "clipboard-check", Q(order__status="QA_PENDING")),
    ("pack", "Packaging", "box", Q(order__status="QA_APPROVED")),
    ("handoff", "Handoff", "truck", Q(order__status__in=("DRIVER_PENDING_ASSIGNMENT","DRIVER_ASSIGNED","OUT_FOR_DELIVERY"))),
    ("hold", "On hold", "triangle-exclamation", Q(order__status__in=("QA_PARTIAL","QA_REJECTED","DISPUTED"))),
    ("done", "Delivered", "circle-check", Q(order__status="DELIVERED")),
)
CUSTODY_STAGES = (
    ("assign","Awaiting driver","user-plus"), ("decision","Awaiting acceptance","clipboard-check"),
    ("offer","Awaiting QA offer","box"), ("receipt","Awaiting driver receipt","handshake"),
    ("verified","Pickup verified","truck"), ("hold","On hold","triangle-exclamation"),
    ("done","Delivered","circle-check"),
)


def search(rows, raw, *, order_path, market_path):
    query=raw.strip()[:100]
    if query:
        number=query.removeprefix("#")
        if number.isascii() and number.isdigit() and len(number)<=18:
            rows=rows.filter(**{order_path:int(number)})
        else:
            rows=rows.filter(**{market_path+"__icontains":query})
    return rows,query


def page_for(rows, request, stages, *, order_path, market_path):
    rows,query=search(rows,request.GET.get("q",""),order_path=order_path,market_path=market_path)
    stage=request.GET.get("stage","all")
    if stage not in ["all",*(entry[0] for entry in stages)]:
        stage="all"
    totals=rows.aggregate(all=Count("pk"),**{"stage_"+k:Count("pk",filter=condition) for k,_,_,condition in stages})
    metrics=[{"key":"all","label":"All records","icon":"layer-group","count":totals["all"]}]
    metrics.extend({"key":k,"label":label,"icon":icon,"count":totals["stage_"+k]} for k,label,icon,_ in stages)
    if stage!="all":
        rows=rows.filter(next(condition for k,_,_,condition in stages if k==stage))
    return {"page":Paginator(rows.order_by("-pk"),20).get_page(request.GET.get("page")),
            "metrics":metrics,"query":query,"stage":stage,"page_query":urlencode({"q":query,"stage":stage})}


def inspection_queue(user,request,operations):
    rows=qa_inspection.visible_plans(user,operations=operations).select_related("order__market","submission")
    return page_for(rows,request,INSPECTION_STAGES,order_path="order_id",market_path="order__market__name")


def custody_orders(user,role):
    rows=Order.objects.filter(fulfillment_version=1,inspection_plan__submission__package_release__isnull=False)
    if not custody.enabled():
        return rows.none()
    if role=="OPS":
        rows=rows.filter(market_id__in=custody.ops_grants(user).values("market_id"))
    elif role=="QA" and actor_role(user)=="QA":
        rows=rows.filter(pk__in=qa_inspection.visible_plans(user).values("order_id"),
                         inspection_plan__submission__package_release__actor=user,deliveryassignment__isnull=False)
    elif role=="DRIVER" and actor_role(user)=="DRIVER":
        rows=rows.filter(pk__in=driver_assignments(user).values("order_id"))
    else:
        return rows.none()
    # Current dispatch only. Earlier versions are retained but cannot satisfy a new handoff.
    current=CustodyDispatch.objects.filter(assignment__order_id=OuterRef("pk"),version=F("assignment__dispatch_version"))
    return rows.annotate(
        has_dispatch=Exists(current),
        has_offer=Exists(current.filter(offer__isnull=False)),
        has_receipt=Exists(current.filter(receipt__isnull=False)),
        custody_stage=Case(
            When(status="DISPUTED",then=Value("hold")),When(status="DELIVERED",then=Value("done")),
            When(status="DRIVER_PENDING_ASSIGNMENT",then=Value("assign")),
            When(deliveryassignment__status="ASSIGNED",then=Value("decision")),
            When(has_receipt=True,then=Value("verified")),
            When(has_offer=True,then=Value("receipt")),default=Value("offer"),output_field=CharField()
        )
    ).select_related("market","deliveryassignment").defer("delivery_address","delivery_landmark","delivery_phone","deliveryassignment__proof_image")


def custody_queue(user,request,role):
    rows=custody_orders(user,role)
    stages=[(k,label,icon,Q(custody_stage=k)) for k,label,icon in CUSTODY_STAGES]
    result=page_for(rows,request,stages,order_path="pk",market_path="market__name")
    labels={k:label for k,label,_ in CUSTODY_STAGES}
    for order in result["page"]:
        order.custody_label=labels[order.custody_stage]
    return result


def party_progress(order,*,buyer=False):
    """Only called after existing buyer/seller order scope has been enforced.
    No actor, package identifiers, seal, manifest contents, private notes or evidence.
    """
    if order.fulfillment_version!=1:
        return None
    release=PackageRelease.objects.filter(submission__plan__order=order).values_list("manifest_id",flat=True).first()
    current=CustodyDispatch.objects.filter(assignment__order=order,version=F("assignment__dispatch_version"))
    receipt=current.filter(receipt__isnull=False).exists() if release else False
    if order.status in ("QA_PARTIAL","QA_REJECTED","DISPUTED"):
        label="Fulfillment on hold"; detail="Operations review is required before further fulfillment."
    elif order.status=="CANCELLED":
        label="Cancelled";detail="No further fulfillment is scheduled."
    elif order.status=="DELIVERED":
        label="Delivered";detail="Delivery recorded."
    elif order.status=="OUT_FOR_DELIVERY":
        label="Out for delivery";detail="Driver transport has been recorded."
    elif receipt:
        label="Pickup verified";detail="The assigned driver recorded an independent package receipt."
    elif order.status=="DRIVER_ASSIGNED":
        label="Preparing driver handoff";detail="Driver pickup is not yet verified."
    elif release:
        label="Packages released";detail="Quality assurance recorded verified packaging."
    elif order.status=="QA_APPROVED":
        label="Preparing packages";detail="Inspection approved; package release has not been recorded."
    elif order.status=="QA_PENDING":
        label="Quality inspection";detail="Inspection is awaiting a recorded outcome."
    else:
        label="Preparing for quality inspection";detail="Fulfillment has not reached inspection yet."
    return {"label":label,"detail":detail,"hold":order.status in ("QA_PARTIAL","QA_REJECTED","DISPUTED"),
            "package_count":FulfillmentPackage.objects.filter(manifest_id=release).count() if release and buyer else None}
