"""All commands serialize on the same gate as access changes."""

import re
import subprocess
from io import BytesIO

from django.conf import settings
from django.db import transaction
from django.db.models import Avg, Count, F, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.timezone import now
from django.views.decorators.http import require_http_methods, require_safe

from . import operations
from . import evidence as images
from .access import current, locked, record, require
from .dashboard import identity, banner
from .models import (
    Assignment,
    Campaign,
    Change,
    Defect,
    Evidence,
    Membership,
    Observation,
    Run,
    Round,
    FounderDecision,
)
from .sandbox import exercise
from .scenarios import SCRIPTS
from .views import local, page

REVIEW = "/uat/review/"
SEVERITIES = ("P0", "P1", "P2", "P3")


def clean(post, key, limit=600, required=True):
    value = post.get(key, "").strip()
    require(
        (value or not required)
        and len(value) <= limit
        and not re.search(
            r"[\x00-\x08\x0b-\x1f]|/uat/(join|founder)/#", value.replace("\r", "")
        )
    )
    return value.replace("\r", "")


def num(value):
    require(value and re.fullmatch("[0-9]{1,18}", value))
    return int(value)


def mine(member, request):
    scope = {"campaign_id": request.field_campaign} if hasattr(request, "field_campaign") else {}
    return (
        Run.objects.filter(
            **scope, team__member=member, team__role=member.role, campaign__archived=False
        )
        .select_related("campaign")
        .prefetch_related("team")
        .order_by("-updated")
    )


def turn(run, member):
    return run.step and any(
        a.member_id == member.pk and a.seat == run.step.seat and a.role == member.role
        for a in run.team.all()
    )


def home(request, member):
    from .market_views import trials
    runs = list(mine(member, request))
    for run in runs:
        run.available = turn(run, member) and run.state in ("ready", "retest")
    runs.sort(key=lambda r: not r.available)
    reports = (
        Observation.objects.filter(
            assignment__member=member,
            assignment__role=member.role,
            result__in=["failed", "blocked"],
        )
        .select_related("run", "image")
        .order_by("-pk")
    )
    if hasattr(request, "field_campaign"):
        reports = reports.filter(run__campaign_id=request.field_campaign)
    return page(
        request, "work", member=member, trials=trials(member, request), runs=runs, banner=banner(), reports=reports
    )


def advance(run):
    run.position += 1
    run.state = "completed" if not run.step else "ready"
    run.draft = ""
    run.simulation.pop("response", None)
    run.simulation.pop("baseline", None)


def device(request):
    agent = request.headers.get("User-Agent", "")
    os = next(
        (
            k
            for k in ("Android", "iPhone", "iPad", "Windows", "Macintosh", "Linux")
            if k in agent
        ),
        "Other",
    )
    browser = next(
        (k for k in ("Edg/", "Firefox", "Chrome", "Safari") if k in agent), "Other"
    )
    return os + " · " + browser


def submit(request, run, member, gate):
    data = request.POST
    require(turn(run, member) and run.state in ("ready", "retest"))
    if str(run.version) != data.get("version"):
        return HttpResponse(
            "This step changed. Reload the page before continuing.", status=409
        )
    action = data.get("action")
    if action == "draft":
        run.draft = clean(data, "note", 1200, False)
        run.version += 1
        run.save()
        return JsonResponse({"version": run.version})
    if action == "exercise":
        if "draft" in data:
            run.draft = clean(data, "draft", 1200, False)
        error = exercise(run, data)
        if error:
            run.version += 1
            run.save()
            return redirect(f"/uat/work/{run.pk}/?invalid=1")
    else:
        require(action in ("passed", "failed", "blocked"))
        failed = action != "passed"
        response = run.simulation.get("response", "")
        require(failed or response)
        note = clean(data, "note", 1200, failed)
        if run.position == 6 and not failed:
            require(data.get("rating") in ("1", "2", "3", "4", "5"))
            run.rating = int(data["rating"])
            run.feedback = clean(data, "feedback", 600, False)
        attachment = images.capture(request)
        task = run.team.get(member=member)
        obs = Observation.objects.create(
            run=run,
            assignment=task,
            position=run.position,
            revision=run.version,
            result=action,
            note=note,
            response=response,
            device=device(request),
        )
        if run.state == "retest":
            defect = run.defects.get(state="retest")
            if failed and data.get("severity") == "P0":
                defect.severity = "P0"
            defect.state = "reopened" if failed else "verified"
            defect.save()
            run.state = "held"
        elif failed:
            require(data.get("severity") in SEVERITIES)
            defect = Defect.objects.create(
                run=run, initial=obs, severity=data["severity"]
            )
            run.state = "held"
        else:
            defect = None
            advance(run)
        if defect:
            Change.objects.create(
                defect=defect,
                actor=member.tester.alias,
                state=defect.state,
                comment=note[:600] or "Retest passed",
            )
        run.draft = ""
        if attachment:
            images.store(obs, attachment)
    run.version += 1
    run.save()
    record(gate, f"{action} #{run.pk}", member, member.tester.alias)
    if action in ("failed", "blocked") and defect.severity == "P0":
        operations.contain("P0", f"defect-{defect.pk}")
        return HttpResponse("Critical issue recorded. Testing stopped. Contact the operator.")
    return redirect(f"/uat/work/{run.pk}/")


@local
@require_http_methods(["GET", "POST"])
@transaction.atomic
def workspace(request, pk=None):
    gate = locked()
    member = current(request)
    if not member:
        raise Http404
    if not pk:
        require(request.method == "GET")
        if "pulse" in request.GET:
            return JsonResponse(
                {
                    "version": list(
                        mine(member, request).order_by("pk").values_list("pk", "version")
                    )
                }
            )
        return home(request, member)
    run = get_object_or_404(mine(member, request), pk=pk)
    if request.method == "POST":
        if hasattr(run.campaign, "round"):
            require(run.build == build())
        return submit(request, run, member, gate)
    active = turn(run, member) and run.state in ("ready", "retest")
    history = (
        run.results.filter(assignment__member=member)
        .select_related("image")
        .order_by("-pk")
    )
    return page(
        request,
        "work",
        member=member,
        run=run,
        active=active,
        history=history,
        invalid="invalid" in request.GET,
        issue=run.defects.exclude(state="closed").first(),
        pin=run.simulation.get("pin") if active else None,
    )


@local(operator=True, tester_file=True)
@require_safe
@transaction.atomic
def evidence(request, pk):
    gate = locked()
    query = Evidence.objects.filter(removed=None)
    if request.session.get("founder") != identity(gate):
        member = current(request)
        if not member:
            raise Http404
        query = query.filter(
            Q(observation__assignment__member=member, observation__assignment__role=member.role)
            | Q(market_action__member=member, market_action__seat__in=[
                s for s in SEATS if s.split("-")[0] == member.role])
        )
    if hasattr(request, "field_campaign"):
        query = query.filter(Q(observation__run__campaign_id=request.field_campaign) |
                             Q(market_action__trial__round__campaign_id=request.field_campaign))
    item = get_object_or_404(query, pk=pk)
    try:
        response = FileResponse(
            images.path(item.filename).open("rb"), content_type="image/png"
        )
    except FileNotFoundError:
        raise Http404
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


def build():
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=settings.BASE_DIR, text=True
    ).strip()


def assign(post, campaign):
    code = post.get("code")
    require(code in SCRIPTS and not campaign.archived)
    run = Run.objects.create(code=code, campaign=campaign, build=build())
    seen = set()
    for seat in run.script.seats:
        role = seat.split("-")[0]
        member = get_object_or_404(
            Membership, pk=num(post.get(seat)), role=role, tester__active=True
        )
        require(member.pk not in seen)
        seen.add(member.pk)
        Assignment.objects.create(run=run, seat=seat, role=role, member=member)
    return run


# T10's driver also takes the first T11 shift. Never collapse T11 or T13 duties.
SEATS = tuple(dict.fromkeys(
    seat for script in SCRIPTS.values() for seat in script.seats if seat != "driver"
))


def launch(post, campaign):
    require(not campaign.archived and not campaign.runs.exists())
    roster = {}
    for seat in SEATS:
        member = get_object_or_404(
            Membership, pk=num(post.get(seat)), tester__active=True,
            joined__isnull=False, role=seat.split("-")[0],
        )
        require(member.pk not in roster.values())
        roster[seat] = member.pk
    roster["driver"] = roster["driver-first"]
    session = Round.objects.create(campaign=campaign, roster=roster, build=build())
    next_run(session, "T01")


def next_run(session, code):
    fields = {seat: str(pk) for seat, pk in session.roster.items()}
    run = assign(dict(fields, code=code), session.campaign)
    require(run.build == session.build)


def decide_round(post, session):
    run = get_object_or_404(Run, campaign=session.campaign, pk=num(post.get("run")))
    verdict = post.get("verdict")
    require(
        not session.campaign.archived and run.state == "completed"
        and run.version == num(post.get("version"))
        and run.build == session.build == build()
        and not hasattr(run, "founderdecision")
        and not run.defects.exclude(state="closed").exists()
        and verdict in ("accept", "hold")
    )
    positions = run.results.filter(result="passed").values_list("position", flat=True)
    require(set(positions) == set(range(len(run.script.steps))))
    FounderDecision.objects.create(run=run, verdict=verdict, reason=clean(post, "reason"))
    codes = list(SCRIPTS)
    index = codes.index(run.code) + 1
    if verdict == "accept" and index < len(codes):
        next_run(session, codes[index])
    return run


def triage(post, campaign, action):
    issue = get_object_or_404(Defect, pk=num(post.get("issue")), run__campaign=campaign)
    run = issue.run
    previous_severity = issue.severity
    if hasattr(campaign, "round"):
        require(run.build == build())
    require(
        not campaign.archived
        and str(run.version) == post.get("version")
        and run.state == "held"
    )
    comment = clean(post, "comment")
    if action == "triage":
        require(
            issue.state in ("reported", "reopened", "assigned")
            and post.get("severity") in SEVERITIES
        )
        issue.owner = clean(post, "owner", 32)
        issue.severity = post["severity"]
        issue.state = "assigned"
        comment = f"{issue.severity} · {issue.owner} · {comment[:550]}"
    elif action == "retest":
        require(issue.state in ("assigned", "verified"))
        issue.state = run.state = "retest"
        run.simulation = run.simulation.get("baseline", run.simulation)
    elif action == "close":
        require(issue.state == "verified")
        issue.state = "closed"
        advance(run)
    else:
        raise Http404
    Change.objects.create(
        defect=issue, actor="Founder", state=issue.state, comment=comment
    )
    issue.save()
    if action == "triage" and previous_severity != "P0" and issue.severity == "P0":
        operations.contain("P0", f"defect-{issue.pk}")
    run.version += 1
    run.save()
    return run


def workbook(campaign, runs, issues):
    try:
        from openpyxl import Workbook
    except ImportError:
        return HttpResponse(
            "Install requirements-uat.txt and restart the local web process.",
            status=503,
        )
    book = Workbook(write_only=True)

    def sheet(title, headers, rows):
        tab = book.create_sheet(title)
        tab.freeze_panes = "A2"
        tab.append(headers)
        for row in rows:
            tab.append(
                [
                    (
                        "'" + v
                        if isinstance(v, str)
                        and v.lstrip().startswith(("=", "+", "-", "@"))
                        else v
                    )
                    for v in row
                ]
            )

    sheet(
        "Runs",
        [
            "Campaign",
            "Run",
            "Scenario",
            "State",
            "Progress %",
            "Rating",
            "Feedback",
            "Build",
            "Started UTC",
            "Updated UTC",
        ],
        (
            (
                campaign.name,
                r.pk,
                r.code,
                r.state,
                r.progress,
                r.rating,
                r.feedback,
                r.build,
                r.started.isoformat(),
                r.updated.isoformat(),
            )
            for r in runs
        ),
    )
    if hasattr(campaign, "round"):
        sheet(
            "Founder decisions", ["Scenario", "Build", "Decision", "Reason", "UTC"],
            ((d.run.code, d.run.build, d.verdict, d.reason, d.created.isoformat())
             for d in FounderDecision.objects.filter(run__campaign=campaign)
             .select_related("run").order_by("run__code")),
        )
    sheet(
        "Results",
        [
            "Run",
            "Step",
            "Tester",
            "Role",
            "Device",
            "Action",
            "Expected",
            "Mock response",
            "Outcome",
            "Observation",
            "UTC",
        ],
        (
            (
                o.run_id,
                o.position + 1,
                o.assignment.member.tester.alias,
                o.assignment.role,
                o.device,
                o.step.instruction,
                o.step.expected,
                o.response,
                o.result,
                o.note,
                o.created.isoformat(),
            )
            for o in Observation.objects.filter(run__campaign=campaign)
            .select_related("assignment__member__tester", "run")
            .order_by("pk")
        ),
    )
    sheet(
        "Defects",
        ["ID", "Run", "Severity", "Status", "Owner", "Observed"],
        (
            (d.pk, d.run_id, d.severity, d.state, d.owner, d.initial.note)
            for d in issues
        ),
    )
    buffer = BytesIO()
    book.save(buffer)
    buffer.seek(0)
    return FileResponse(
        buffer, as_attachment=True, filename=f"campaign-{campaign.pk}.xlsx"
    )


@local(operator=True)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def review(request):
    gate = locked()
    if request.session.get("founder") != identity(gate):
        raise Http404
    post = request.POST
    campaigns = Campaign.objects.order_by("-pk")
    if request.method == "POST" and post.get("action") == "create":
        require(not operations.active())
        name = clean(post, "name", 72)
        require(not Campaign.objects.filter(name__iexact=name).exists())
        campaign = Campaign.objects.create(name=name)
        record(gate, f"campaign #{campaign.pk}")
        return redirect(f"{REVIEW}?c={campaign.pk}")
    selected = post.get("campaign") or request.GET.get("c")
    campaign = (
        get_object_or_404(campaigns, pk=num(selected))
        if selected
        else campaigns.first()
    )
    session = getattr(campaign, "round", None)
    if request.method == "POST":
        require(campaign and selected and not operations.active())
        if gate.field_id and campaign.pk == gate.field_campaign_id:
            require(post.get("action") != "assign")
        if session:
            require(post.get("action") not in ("assign", "launch"))
            if post.get("action") == "archive":
                require(session.campaign.runs.filter(founderdecision__verdict="accept").count() == len(SCRIPTS))
        action = post.get("action")
        if action == "launch":
            require(gate.opened)
            launch(post, campaign)
            record(gate, f"start round #{campaign.pk}")
        elif action == "decision":
            require(session and gate.opened)
            decided = decide_round(post, session)
            if decided.founderdecision.verdict == "hold" and gate.field_campaign_id == campaign.pk:
                from .field import stop
                stop()
            record(gate, f"{decided.founderdecision.verdict} run #{decided.pk}")
        elif action == "purge":
            item = get_object_or_404(
                Evidence.objects.filter(Q(observation__run__campaign=campaign) |
                                        Q(market_action__trial__round__campaign=campaign)),
                pk=num(post.get("image")),
                removed=None,
            )
            item.removed = now()
            item.save()
            transaction.on_commit(
                lambda: images.path(item.filename).unlink(missing_ok=True)
            )
            record(gate, f"purge image #{item.pk}")
        elif action == "archive":
            require(
                not campaign.archived
                and not campaign.runs.exclude(state="completed").exists()
            )
            campaign.archived = True
            campaign.save()
            record(gate, f"archive #{campaign.pk}")
        else:
            run = (
                assign(post, campaign)
                if action == "assign"
                else triage(post, campaign, action)
            )
            record(gate, f"{action} run #{run.pk}")
        return redirect(f"{REVIEW}?c={campaign.pk}")
    runs = (
        Run.objects.filter(campaign=campaign)
        .select_related("founderdecision")
        .prefetch_related("team__member__tester")
        .order_by("-pk")
    )
    issues = (
        Defect.objects.filter(run__campaign=campaign)
        .select_related("initial", "run")
        .prefetch_related("history")
        .order_by("-updated")
    )
    if campaign and "xlsx" in request.GET:
        return workbook(campaign, runs, issues)
    code = request.GET.get("code", "T01")
    require(code in SCRIPTS)
    choices = [
        (
            seat,
            Membership.objects.filter(
                role=seat.split("-")[0], tester__active=True
            ).select_related("tester"),
        )
        for seat in SCRIPTS[code].seats
    ]
    observations = (
        Observation.objects.filter(run__campaign=campaign)
        .select_related("assignment__member__tester", "image", "run")
        .order_by("-pk")
    )
    by_tester = (
        observations.values(
            "assignment__member__tester__alias", "assignment__role", "device"
        )
        .annotate(
            total=Count("pk"),
            passed=Count("pk", filter=Q(result="passed")),
            failed=Count("pk", filter=Q(result="failed")),
            blocked=Count("pk", filter=Q(result="blocked")),
        )
        .order_by("assignment__member__tester__alias", "assignment__role", "device")
    )
    completed = runs.filter(state="completed")
    duration = completed.aggregate(elapsed=Avg(F("updated") - F("started")))["elapsed"]
    return page(
        request,
        "review",
        by_tester=by_tester,
        controlled=session,
        accepted=runs.filter(founderdecision__verdict="accept").count(),
        roster=[(seat, Membership.objects.filter(
            tester__active=True, joined__isnull=False, role=seat.split("-")[0]
        ).select_related("tester").order_by("tester__alias")) for seat in SEATS]
        if campaign and not session and not campaign.archived and not runs.exists() else [],
        duration=round(duration.total_seconds() / 60, 1) if duration else None,
        campaigns=campaigns,
        campaign=campaign,
        runs=runs,
        issues=issues,
        choices=choices,
        code=code,
        scripts=SCRIPTS,
        complete=runs.filter(state="completed").count(),
        average=completed.aggregate(n=Avg("rating"))["n"],
        unresolved=issues.exclude(state="closed").count(),
        observations=observations,
    )
