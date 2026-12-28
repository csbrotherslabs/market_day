"""Aggregate evidence only. A checklist cannot open access or authorize a release."""

import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core_app.utils.catalog_images import candidate_bytes
from testing_center.access import locked
from testing_center.commercial import report
from testing_center.models import Defect, Membership, Round
from testing_center.operations import active
from testing_center.scenarios import SCRIPTS
from testing_center.workspace import SEATS, build


class Command(BaseCommand):
    help = "Inspect one controlled round without printing tester identities, keys or report text."

    def add_arguments(self, parser):
        parser.add_argument("campaign", type=int)

    @transaction.atomic
    def handle(self, campaign, **options):
        profile = report(settings)
        if not profile["mock_configuration"]:
            raise CommandError(
                "Mock checks failed for " + ", ".join(k for k, v in profile["checks"].items() if not v)
            )
        gate = locked()
        session = Round.objects.filter(campaign_id=campaign).first()
        if not session:
            raise CommandError("Choose a controlled campaign.")
        candidate = build()
        same = session.build == candidate
        runs = session.campaign.runs.all()
        accepted = (
            set(
                runs.filter(
                    build=candidate, state="completed", founderdecision__verdict="accept"
                ).values_list("code", flat=True)
            )
            & set(SCRIPTS)
            if same
            else set()
        )
        roster = session.roster
        enrolled = {
            roster.get(seat)
            for seat in SEATS
            if Membership.objects.filter(
                pk=roster.get(seat), role=seat.split("-")[0], joined__isnull=False, tester__active=True
            ).exists()
        }
        trial = getattr(session, "markettrial", None)
        catalog = {}
        if trial:
            from testing_center.market import offers

            for item in offers(trial):
                product = item.catalog
                if not product or product.pk in catalog:
                    continue
                catalog[product.pk] = False
                if product.image_approved:
                    try:
                        candidate_bytes(product)
                    except ValueError:
                        continue
                    catalog[product.pk] = True
        result = {
            "campaign": campaign,
            "candidate": candidate,
            "round_build": session.build,
            "same_build": same,
            "archived": session.campaign.archived,
            "held": runs.filter(founderdecision__verdict="hold").exists(),
            "local_gate_open": gate.opened,
            "field_window_configured": bool(gate.field_id),
            "incident_open": bool(active()),
            "mock_configuration": True,
            "active_seats": len(enrolled),
            "required_seats": len(SEATS),
            "guided_accepted_on_candidate": len(accepted),
            "guided_pending_on_candidate": sorted(set(SCRIPTS) - accepted),
            "unresolved_guided_defects": Defect.objects.filter(run__campaign_id=campaign)
            .exclude(state="closed")
            .count(),
            "market_phase": trial.phase if trial else "not prepared",
            "market_feedback_count": trial.events.exclude(note="").count() if trial else 0,
            "market_order_status": trial.order.status if trial and trial.order_id else None,
            "outside_reimbursement_ghs": trial.data.get("residual") if trial else None,
            "visible_catalog_count": len(catalog),
            "approved_valid_images": sum(catalog.values()),
            "mandatory_release_gates": profile["release_gates"],
            "external_admission_authorized": False,
            "live_authorized": False,
            "release": "blocked",
        }
        return json.dumps(result, indent=2)
