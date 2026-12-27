"""Internal synthetic personnel PWA adapter. Never pass a review proof to a model."""

import hashlib
import re
from copy import deepcopy
from django.db.models import Sum
from datetime import timedelta
from types import MappingProxyType
from uuid import UUID

from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.contrib.sessions.models import Session
from django.db import connection, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.datastructures import MultiValueDict
from django.urls import reverse

from drivers_app import workspace as drivers, commands
from core_app import (
    procurement,
    procurement_spending as spending,
    procurement_exceptions as exceptions,
    qa_inspection as qa,
    quality_exceptions,
    packaging,
    custody,
    logistics,
    delivery_tracking,
    services,
)
from core_app.catalog_policy import eligible_catalog, eligible_offers
from core_app.intelligence import collection
from core_app.models import (
    ProcurementAssignment,
    ProcurementAuthorization,
    CollectionAssignment,
    Order,
    DriverProfile,
    DeliveryAssignment,
    DispatchJob,
    Market,
)
from core_app.payments import reports
from core_app.geo import Coordinate
from core_app.route_provider import MapboxRouteAdapter
from core_app.utils.private_evidence import sanitize_photo
from core_app.staff_mfa import SESSION
from . import tools, context, execution as engine
from .context import require
from .config import enabled

ACTIONS = MappingProxyType(
    {
        "receipt": ("ERRAND", ("commitment", "reference", "amount", "lines")),
        "discrepancy": (
            "ERRAND",
            (
                "line_id",
                "kind",
                "observed_quantity",
                "observed_unit",
                "observed_amount",
            ),
        ),
        "observe": (
            "ADMIN_STAFF",
            ("count", "unit", "total", "observed_at", "attested"),
        ),
        "offer": ("QA", ("rows",)),
        "receive": ("DRIVER", ("rows",)),
        "package_issue": ("DRIVER", ("reason", "identifier")),
        "incident": ("DRIVER", ("reason",)),
        "out_for_delivery": ("DRIVER", ()),
        "delivered": ("DRIVER", ("recipient", "handoff_confirmed")),
    }
)


def _gate(request, name, stopped):
    require(
        enabled()
        and settings.MD12_SYNTHETIC is True
        and connection.vendor == "postgresql"
        and type(settings.MD12_SUSPEND) is tuple
        and "personnel" not in settings.MD12_SUSPEND
        and "personnel." + name not in settings.MD12_SUSPEND
    )
    actor = request.user
    user, grant = tools.owner(actor, "personnel")
    require(
        request.session.get(SESSION_KEY) == str(user.pk)
        and Session.objects.filter(
            pk=request.session.session_key, expire_date__gt=timezone.now()
        ).exists()
    )
    if grant.role == "DRIVER":
        require(
            stopped is True
            and DriverProfile.objects.filter(user=user, active=True).exists()
        )
    else:
        require(list(actor._staff_mfa) == request.session.get(SESSION))
    return actor, grant


@transaction.atomic
def start(request, market, *, stopped=False):
    actor, grant = _gate(request, "start", stopped)
    require(
        type(market) is int and Market.objects.filter(pk=market, active=True).exists()
    )
    if grant.role == "DRIVER":
        require(
            drivers.active_assignments(actor).filter(order__market_id=market).exists()
        )
    elif grant.role == "ADMIN_STAFF":
        collection.authorize(actor, market, "PRICE_COLLECT")
    return context.start(actor, "personnel", {"market": market})


def _scope(request, conversation, name, stopped, role=None):
    actor, grant = _gate(request, name, stopped)
    row, live, refs = tools._scope(actor, "personnel", conversation, request.session)
    require(
        grant.pk == live.pk
        and (role is None or live.role == role)
        and set(refs) == {"market"}
    )
    return (
        actor,
        live.role,
        refs["market"],
        engine._hash(
            [
                "personnel.v1",
                context.binding(row, live, "personnel"),
                refs,
                request.session.session_key,
            ]
        ),
    )


def _runs(actor, market):
    return ProcurementAssignment.objects.filter(
        worker=actor,
        closed_at=None,
        status__in=["ASSIGNED", "ACCEPTED"],
        task__in=procurement.visible_tasks(actor),
        task__seller_order__order__market_id=market,
        task__seller_order__order__status__in=[
            "CREATED",
            "SELLER_CONFIRMED",
            "DISPUTED",
        ],
    )


def _plans(actor, market):
    return (
        qa.visible_plans(actor)
        .filter(order__market_id=market)
        .exclude(order__status__in=["CANCELLED", "DELIVERED"])
    )


def _jobs(actor, market):
    return drivers.active_assignments(actor).filter(order__market_id=market)


def _observations(actor, market):
    collection.authorize(actor, market, "PRICE_COLLECT")
    return CollectionAssignment.objects.filter(
        collector=actor, market_id=market, day=collection.today()
    )


@transaction.atomic
def queue(request, conversation, *, stopped=False):
    actor, role, market, _ = _scope(request, conversation, "queue", stopped)
    if role == "ERRAND":
        return list(
            _runs(actor, market)
            .order_by("assigned_at", "pk")
            .values("id", "task_id", "status")
        )
    if role == "QA":
        return list(
            _plans(actor, market)
            .order_by("pk")
            .values("id", "latest_action", "order__status")
        )
    if role == "DRIVER":
        return dict(
            available=actor.driverprofile.available,
            assignments=list(
                _jobs(actor, market)
                .order_by("assigned_at")
                .values("id", "dispatch_version", "status")
            ),
        )
    return list(
        _observations(actor, market).values("id", "catalog_code", "unit", "day")
    )


def _run(actor, market, pk):
    require(type(pk) is int)
    run = _runs(actor, market).filter(pk=pk).first()
    require(run)
    return run


def _budget(run):
    auth = ProcurementAuthorization.objects.filter(
        assignment=run, revocation__isnull=True, expires_at__gt=timezone.now()
    ).first()
    if not auth:
        return None
    return dict(
        id=auth.pk,
        currency=auth.currency,
        ceiling=auth.ceiling,
        expires=auth.expires_at,
        commitments=list(
            auth.commitments.filter(worker=run.worker, receipt__isnull=True).values(
                "id", "amount"
            )
        ),
        **spending.budget(auth)
    )


@transaction.atomic
def purchases(request, conversation, pk):
    actor, _, market, _ = _scope(request, conversation, "purchases", False, "ERRAND")
    run = _run(actor, market, pk)
    return dict(
        market=market,
        status=run.status,
        budget=_budget(run),
        receipt_requires="Reference, exact line totals and receipt photo",
        lines=list(
            run.task.lines.order_by("pk").values(
                "id",
                "order_item__store_name_snapshot",
                "order_item__product_name_snapshot",
                "order_item__qty_requested",
                "order_item__unit_snapshot",
            )
        ),
    )


@transaction.atomic
def alternatives(request, conversation, pk, case_id):
    actor, _, market, _ = _scope(request, conversation, "alternatives", False, "ERRAND")
    run = _run(actor, market, pk)
    _, task, current = spending._locked(actor, run.task_id, allow_disputed=True)
    require(
        current.pk == run.pk
        and not task.assignments.filter(
            authorization__commitments__isnull=False
        ).exists()
    )
    case = task.exceptions.filter(
        pk=case_id,
        assignment=run,
        kind__in=exceptions.PROPOSABLE,
        decision__isnull=True,
        proposal__isnull=True,
        line__isnull=False,
    ).first()
    require(case)
    item = case.line.order_item
    options = (
        eligible_offers()
        .filter(
            store_id=item.store_id_snapshot,
            seller_id=item.seller_id,
            unit=item.unit_snapshot,
            catalog__isnull=False,
            available_qty__gte=item.qty_requested,
        )
        .exclude(catalog_id=item.product.catalog_id)
    )
    from core_app.ordering import priced_line

    candidates = []
    for p in options:
        try:
            line = priced_line(p, item.qty_requested)
        except ValueError:
            continue
        if line["line_total"] <= item.line_total:
            candidates.append(
                dict(
                    offer=p.pk,
                    product=p.catalog.name,
                    quantity=item.qty_requested,
                    unit=p.unit,
                    total=line["line_total"],
                )
            )
    return dict(
        case=case.pk,
        options=candidates,
        requires="Independent operations proposal and party review",
        binding=False,
    )


def _observation(actor, market, pk):
    require(type(pk) is UUID)
    task = _observations(actor, market).select_for_update().filter(pk=pk).first()
    require(
        task
        and eligible_catalog()
        .filter(pk=task.catalog_id, code=task.catalog_code, unit=task.unit)
        .exists()
    )
    return task


@transaction.atomic
def observation(request, conversation, pk, count, unit, total):
    actor, _, market, _ = _scope(
        request, conversation, "observation", False, "ADMIN_STAFF"
    )
    task = _observation(actor, market, pk)
    return dict(
        product=task.catalog.name,
        market=market,
        unit=task.unit,
        duplicate=hasattr(task, "receipt"),
        unit_price=collection.normalize(task.catalog, count, unit, total),
        requires="Time and public-origin attestation, then independent MD10 review",
    )


def _plan(actor, market, pk):
    require(type(pk) is int)
    plan = _plans(actor, market).filter(pk=pk).first()
    require(plan and qa.worker_eligible(actor, plan.order))
    return plan


@transaction.atomic
def inspection(request, conversation, pk, rows=None, *, reasons=None, photos=None):
    actor, _, market, _ = _scope(request, conversation, "inspection", False, "QA")
    plan = _plan(actor, market, pk)
    result = dict(
        stage=plan.latest_action,
        checklist=list(
            plan.lines.order_by("pk").values(
                "id", "catalog_code", "unit", "requested", "criteria"
            )
        ),
    )
    if rows is not None:
        require(
            plan.latest_action == "ACCEPT"
            and plan.order.status == "QA_PENDING"
            and not hasattr(plan, "submission")
        )
        measured = qa._observations(plan, rows)
        meta = quality_exceptions.metadata(measured, reasons, photos)
        result.update(
            missing=[line.pk for line, a, *rest in measured if not a],
            exceptions=[
                dict(line=k, codes=v[0], reason=v[1], photo=bool(v[3]))
                for k, v in meta.items()
            ],
            preview=(
                "APPROVED"
                if not meta
                else "REJECTED" if all(m[2] == 0 for m in measured) else "PARTIAL"
            ),
            requires="Independent human inspection submission in QA workspace",
        )
    return result


@transaction.atomic
def packing(request, conversation, pk, packages=None, *, observed=None):
    actor, _, market, _ = _scope(request, conversation, "packing", False, "QA")
    plan = _plan(actor, market, pk)
    require(packaging.visible_plans(actor).filter(pk=pk).exists())
    _, order, submission = packaging._lock(actor, pk)
    manifest = packaging.latest(submission)
    items = packaging._observations(submission)
    result = dict(
        checklist=[
            dict(
                line=i,
                unit=o.line.unit,
                quantity=o.accepted,
                product=o.line.catalog_code,
            )
            for i, o in items.items()
        ],
        released=packaging.released(order),
        packages=[],
        requires="Verify contents, condition, seal and independent handoff",
    )
    if manifest:
        result["packages"] = [
            dict(identifier=p.identifier, sealed=hasattr(p, "seal"))
            for p in manifest.packages.all()
        ]
        result["consistent"] = packaging.consistent(manifest)
    if observed is not None:
        from core_app.measurements import quantity, measurement

        require(
            type(observed) is dict
            and all(type(i) is int and i in items for i in observed)
        )
        shortages = []
        for i, o in items.items():
            count = quantity(
                observed.get(i, "0"), measurement(o.line.unit), inventory=True
            )
            if count != o.accepted:
                shortages.append(
                    dict(
                        line=i,
                        unit=o.line.unit,
                        expected=o.accepted,
                        observed=count,
                        issue=(
                            "missing"
                            if not count
                            else "short" if count < o.accepted else "excess"
                        ),
                    )
                )
        result.update(discrepancies=shortages, physical_review_required=bool(shortages))
    if packages is not None:
        packaging._normalize(submission, packages)
        result["allocation_valid"] = True
    return result


def _job(actor, market, pk):
    require(type(pk) is int)
    hint = _jobs(actor, market).filter(pk=pk).first()
    require(hint)
    order = Order.objects.select_for_update().get(pk=hint.order_id)
    require(
        DriverProfile.objects.select_for_update()
        .filter(user=actor, active=True)
        .exists()
    )
    job = (
        _jobs(actor, market)
        .select_for_update(of=("self",))
        .filter(pk=pk, order=order)
        .first()
    )
    require(job)
    job.order = order
    return job


@transaction.atomic
def delivery(request, conversation, pk, *, stopped=False, code=None):
    actor, _, market, _ = _scope(request, conversation, "delivery", stopped, "DRIVER")
    job = _job(actor, market, pk)
    order = job.order
    panel = logistics.communication_panel(actor, order, "DRIVER")
    route = (
        DispatchJob.objects.filter(
            dispatch__assignment=job,
            dispatch__version=job.dispatch_version,
            run__driver=actor,
            run__market_id=market,
        )
        .select_related("run__pickup")
        .first()
    )
    result = dict(
        market=order.market.name,
        pickup=(
            route.run.pickup.label
            if route and route.run.pickup.revision == route.run.pickup_revision
            else None
        ),
        version=job.dispatch_version,
        status=job.status,
        actions=drivers.available_actions(job),
        workspace=reverse("driver_assignment_detail", args=[pk]),
        proof_requires="Physical handoff, recipient type and photograph",
        notification=None,
    )
    if drivers.visible_contact(job):
        result.update(
            address=order.delivery_address,
            landmark=order.delivery_landmark,
            instructions=(order.destination_snapshot or {}).get("instructions", ""),
        )
    if code is not None:
        require(panel and code in dict(panel["choices"]))
        result["notification"] = dict(panel["choices"])[code]
    return result


@transaction.atomic
def directions(request, conversation, pk, *, stopped=False):
    actor, _, market, _ = _scope(request, conversation, "directions", stopped, "DRIVER")
    job = _job(actor, market, pk)
    require(drivers.visible_contact(job))
    order, _ = delivery_tracking.driver_context(actor, job.order_id)
    route = (
        DispatchJob.objects.filter(
            dispatch__assignment=job,
            dispatch__version=job.dispatch_version,
            run__driver=actor,
            run__market_id=market,
        )
        .select_related("run")
        .first()
    )
    require(route)
    origin = Coordinate(route.run.pickup_latitude, route.run.pickup_longitude)
    destination = delivery_tracking.destination(order)
    path, parameters = MapboxRouteAdapter.directions_request((origin, destination))
    return dict(provider="Mapbox", mode="mock", path=path, parameters=parameters)


@transaction.atomic
def earnings(request, conversation, *, stopped=False):
    actor, _, market, _ = _scope(request, conversation, "earnings", stopped, "DRIVER")
    lines = reports.participant_statement(actor, "driver").filter(
        delivery__order__market_id=market
    )
    rows = [
        dict(
            amount=reports.major(line.amount_minor),
            status=reports.line_status(line),
            date=line.batch.created_at,
        )
        for line in lines[:100]
    ]
    return dict(
        currency="GHS",
        statements=rows,
        recorded=sum(r["amount"] for r in rows if r["status"] == "Recorded transfer"),
    )


def _preview(actor, market, action, pk, args, upload):
    require(type(args) is dict and set(args) == set(ACTIONS[action][1]))
    digest = None
    if action in ("receipt", "delivered"):
        image = sanitize_photo(upload)
        require(image)
        digest = hashlib.sha256(image).hexdigest()
        upload.seek(0)
    else:
        require(upload is None)
    if action in ("receipt", "discrepancy"):
        run = _run(actor, market, pk)
        _, task, current = spending._locked(actor, run.task_id, allow_disputed=True)
        require(run.pk == current.pk)
        view = dict(task=task.pk, revision=task.revision)
        if action == "receipt":
            budget = _budget(run)
            require(
                budget
                and type(args["commitment"]) is int
                and type(args["reference"]) is str
                and re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9 ./_-]{0,79}", args["reference"]
                )
            )
            amount = spending._money(args["amount"])
            lines = spending._line_values(task, args["lines"])
            require(
                sum(line[-1] for line in lines) == amount
                and any(
                    c["id"] == args["commitment"] and amount <= c["amount"]
                    for c in budget["commitments"]
                )
            )
            planned = task.lines.select_related("order_item").annotate(
                already=Sum("receipt_lines__quantity")
            )
            remaining = {
                line.pk: line.order_item.qty_requested - (line.already or 0)
                for line in planned
            }
            require(all(qty <= remaining[line] for line, _, qty, _, _ in lines))
            view.update(
                budget=budget,
                amount=amount,
                lines=lines,
                photo=digest,
                remaining_quantities=remaining,
            )
        else:
            require(
                args["kind"]
                in (
                    "UNAVAILABLE",
                    "SHORTAGE",
                    "DAMAGED",
                    "WRONG_ITEM",
                    "PRICE_VARIANCE",
                )
                and type(args["line_id"]) is int
                and task.lines.filter(pk=args["line_id"]).exists()
            )
        return view
    if action == "observe":
        task = _observation(actor, market, pk)
        require(not hasattr(task, "receipt") and args["attested"] is True)
        return dict(
            product=task.catalog_code,
            unit=task.unit,
            unit_price=collection.normalize(
                task.catalog, args["count"], args["unit"], args["total"]
            ),
        )
    if action in ("offer", "receive"):
        if action == "offer":
            plan = _plan(actor, market, pk)
            require(
                hasattr(plan, "submission") and plan.submission.inspector_id == actor.pk
            )
            order = Order.objects.select_for_update().get(pk=plan.order_id)
        else:
            order = _job(actor, market, pk).order
        dispatch = custody.current(order)
        require(
            dispatch
            and not hasattr(dispatch, "issue")
            and not hasattr(dispatch, "receipt")
            and dispatch.assignment.status == "ACCEPTED"
            and hasattr(dispatch, "offer") == (action == "receive")
        )
        custody.normalize(dispatch.release, args["rows"])
        return dict(
            dispatch=dispatch.pk,
            version=dispatch.version,
            revision=order.lifecycle_revision,
        )
    job = _job(actor, market, pk)
    if action == "package_issue":
        dispatch = custody.current(job.order)
        require(
            dispatch
            and dispatch.driver_id == actor.pk
            and dispatch.assignment.status == "ACCEPTED"
            and not hasattr(dispatch, "issue")
            and args["reason"] in ("MISSING", "DAMAGED", "MISMATCH", "SEAL")
            and dispatch.release.manifest.packages.filter(
                identifier=args["identifier"]
            ).exists()
        )
        return dict(
            dispatch=dispatch.pk,
            version=dispatch.version,
            revision=job.order.lifecycle_revision,
            consequence="Report package exception and place delivery in dispute",
        )
    if action == "incident":
        require(
            args["reason"]
            in ("delay", "recipient_unavailable", "address", "package", "vehicle")
        )
    else:
        require(action in drivers.available_actions(job))
        if action == "delivered":
            require(
                args["handoff_confirmed"] is True
                and args["recipient"] in dict(DeliveryAssignment.HANDOFF_CHOICES)
            )
    return dict(
        assignment=pk,
        version=job.dispatch_version,
        revision=job.order.lifecycle_revision,
        photo=digest,
    )


@transaction.atomic
def prepare(
    request, conversation, action, pk, args, key, *, upload=None, stopped=False
):
    require(
        type(action) is str
        and action in ACTIONS
        and type(key) is UUID
        and key.version == 4
    )
    actor, _, market, binding = _scope(
        request, conversation, action, stopped, ACTIONS[action][0]
    )
    now = timezone.now()
    require(
        not engine._last(key)
        and engine.Event.objects.filter(
            actor=actor, sequence=1, created_at__gt=now - timedelta(minutes=1)
        ).count()
        < 10
    )
    preview = _preview(actor, market, action, pk, args, upload)
    event = engine.Event(
        task=key,
        sequence=0,
        actor=actor,
        conversation=conversation,
        action="staff." + action,
        version=binding,
        payload_hash=engine._hash([pk, args, preview]),
        expires_at=now + timedelta(minutes=5),
    )
    for state in ("proposed", "drafted", "awaiting_confirmation"):
        engine._append(event, state)
    return dict(
        task=key,
        action=action,
        resource=pk,
        proposed=deepcopy(args),
        preview=preview,
        approval=engine._authorization(event),
        expires=event.expires_at,
    )


@transaction.atomic
def confirm(
    request, conversation, key, pk, args, approval, *, upload=None, stopped=False
):
    require(type(key) is UUID)
    first = engine._last(key)
    require(first and first.action.startswith("staff."))
    action = first.action.split(".")[1]
    require(action in ACTIONS)
    actor, _, market, binding = _scope(
        request, conversation, action, stopped, ACTIONS[action][0]
    )
    event = engine._last(key)
    require(
        event.actor_id == actor.pk
        and event.conversation == conversation
        and event.version == binding
        and event.state == "awaiting_confirmation"
        and event.expires_at > timezone.now()
        and type(approval) is str
        and approval.isascii()
        and constant_time_compare(approval, engine._authorization(event))
    )
    view = _preview(actor, market, action, pk, args, upload)
    require(
        engine._hash([pk, args, view]) == event.payload_hash
        and event.expires_at > timezone.now()
    )
    engine._append(event, "authorized")
    engine._append(event, "executing")
    if action == "receipt":
        spending.submit_receipt(
            actor,
            view["task"],
            args["commitment"],
            reference=args["reference"],
            amount=args["amount"],
            lines=args["lines"],
            upload=upload,
            key=key,
        )
    elif action == "discrepancy":
        exceptions.report(actor, view["task"], key=key, **args)
    elif action == "package_issue":
        custody.issue(actor, view["dispatch"], version=view["version"], key=key, **args)
    elif action == "observe":
        collection.submit(actor, market, pk, **args)
    elif action in ("offer", "receive"):
        custody.handoff(
            actor,
            view["dispatch"],
            version=view["version"],
            rows=args["rows"],
            key=key,
            receive=action == "receive",
        )
    else:
        job = _job(actor, market, pk)
        if action == "incident":
            services.record_audit(
                actor,
                "lumi.driver.incident",
                job,
                reason=args["reason"],
                correlation_id=key,
            )
        else:
            data = dict(action=action, dispatch_version=str(job.dispatch_version))
            files = MultiValueDict()
            if action == "delivered":
                data.update(recipient=args["recipient"], handoff_confirmed="yes")
                files["proof_image"] = upload
            commands.transition(job, actor, data, files)
    return engine._append(event, "completed").state


@transaction.atomic
def discard(request, conversation, key, *, stopped=False):
    require(type(key) is UUID)
    actor, _, _, binding = _scope(request, conversation, "discard", stopped)
    event = engine._last(key)
    require(
        event
        and event.actor_id == actor.pk
        and event.version == binding
        and event.conversation == conversation
        and event.action.startswith("staff.")
        and event.state == "awaiting_confirmation"
    )
    return engine._append(
        event, "expired" if event.expires_at <= timezone.now() else "cancelled"
    ).state
