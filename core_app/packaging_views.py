"""Private native packaging forms and opaque printable labels."""
from uuid import uuid4
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError, PermissionDenied
from django.shortcuts import get_object_or_404, render, redirect
from django.core.paginator import Paginator
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods
from core_app import packaging
from core_app.models import FulfillmentPackage
from core_app.qa_inspection_views import access


@login_required
@never_cache
@require_GET
def queue(request,operations=False):
    denied=access(request,operations)
    if denied:
        return denied
    rows=packaging.visible_plans(request.user,operations=operations).select_related("order__market","submission").order_by("-pk")
    from core_app.fulfillment_workspace import page_for, INSPECTION_STAGES
    context=page_for(rows,request,[x for x in INSPECTION_STAGES if x[0]!="inspect"],order_path="order_id",market_path="order__market__name")
    from core_app import custody, quality_exceptions
    return render(request,"core_app/package_queue.html",{**context,"operations":operations,"can_review":operations and quality_exceptions.review_markets(request.user).exists(),"can_custody":operations and custody.ops_grants(request.user).exists()})


def _packages(post,lines):
    count=int(post.get("count",""))
    if not 1<=count<=packaging.MAX_PACKAGES:
        raise ValidationError("Choose one to ten packages.")
    units={line.pk:line.unit for line in lines}
    result=[]
    for position in range(1,count+1):
        inputs=post.get(f"lines_{position}","")
        if len(inputs)>6000:
            raise ValidationError("Package allocations too long.")
        rows=[]
        for raw in inputs.splitlines():
            if raw.strip():
                line,value=raw.split(",")
                pk=int(line.strip())
                if pk not in units:
                    raise ValidationError("Unknown original line.")
                rows.append((pk,units[pk],value.strip()))
        result.append((post.get(f"kind_{position}"),rows))
    return result


@login_required
@never_cache
@require_http_methods(["GET","POST"])
def detail(request,plan_id,operations=False):
    denied=access(request,operations)
    if denied:
        return denied
    plan=get_object_or_404(packaging.visible_plans(request.user,operations=operations).select_related("order__market","submission"),pk=plan_id)
    lines=list(plan.lines.select_related("order_item__product__catalog").order_by("pk"))
    if request.method=="POST":
        if operations or request.FILES:
            raise PermissionDenied("Packaging mutation unavailable.")
        action=request.POST.get("action")
        try:
            revision=int(request.POST.get("revision",""))
            key=request.POST.get("key")
            if action=="DRAFT":
                packaging.draft(request.user,plan.pk,revision=revision,packages=_packages(request.POST,lines),key=key)
            elif action=="SEAL":
                packaging.seal(request.user,plan.pk,revision=revision,package_id=int(request.POST.get("package","")),
                    seal_code=request.POST.get("seal",""),contents_verified=request.POST.get("contents")=="yes",
                    condition_verified=request.POST.get("condition")=="yes",sealed=request.POST.get("sealed")=="yes",key=key)
            elif action=="RELEASE":
                packaging.release(request.user,plan.pk,revision=revision,confirmed=request.POST.get("confirmed")=="yes",key=key)
            else:
                raise ValidationError("Unknown packaging action.")
            messages.success(request,"Packaging evidence recorded.")
        except (ValidationError,ValueError) as exc:
            messages.error(request,str(exc))
        return redirect("qa_package_detail",plan_id=plan.pk)
    manifest=packaging.latest(plan.submission)
    packages=list(manifest.packages.select_related("seal").prefetch_related("allocations__observation__line__order_item").order_by("position")) if manifest else []
    for package in packages:
        package.request_key=uuid4()
    editable=not operations and plan.order.status=="QA_APPROVED" and not packaging.exceptions.holding(plan.order)
    try:
        count=max(1,min(packaging.MAX_PACKAGES,int(request.GET.get("count",len(packages) or 1))))
    except (ValueError,TypeError):
        count=1
    drafts=[]
    for position in range(1,count+1):
        package=next((p for p in packages if p.position==position),None)
        content="\n".join(f"{a.observation.line_id},{a.quantity}" for a in package.allocations.all()) if package else ""
        if not packages and count==1:
            content="\n".join(f"{l.pk},{l.requested}" for l in lines)
        drafts.append({"position":position,"kind":package.kind if package else "BAG","content":content})
    return render(request,"core_app/package_detail.html",{"plan":plan,"lines":lines,"operations":operations,
        "manifest":manifest,"packages":packages,"key":uuid4(),"release_key":uuid4(),"editable":editable,
        "can_draft":editable and not any(hasattr(p,"seal") for p in packages),
        "can_release":editable and packages and all(hasattr(p,"seal") for p in packages),
        "drafts":drafts,"count":count,"kinds":FulfillmentPackage.KINDS,
        "sealed_count":sum(hasattr(p,"seal") for p in packages),"release_record":getattr(plan.submission,"package_release",None)})


@login_required
@never_cache
@require_GET
def label(request,plan_id,package_id,operations=False):
    denied=access(request,operations)
    if denied:
        return denied
    plan=get_object_or_404(packaging.visible_plans(request.user,operations=operations),pk=plan_id)
    manifest=packaging.latest(plan.submission)
    if not manifest:
        from django.http import Http404
        raise Http404("No current manifest.")
    package=get_object_or_404(manifest.packages.select_related("seal"),pk=package_id)
    return render(request,"core_app/package_label.html",{"package":package,"manifest":manifest,
        "count":manifest.packages.count()})
