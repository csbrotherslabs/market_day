"""Operator-only provisioning. No public account, password or staff session issuance."""

import secrets
import time

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils.timezone import now

from core_app import models as m
from core_app import staff_mfa
from core_app.grants import provision_development_grant
from core_app.procurement_handoff import RECEIVE
from core_app.services import create_seller_offer

from .access import locked, record, require
from .models import MarketTrial, Membership, Round
from .workspace import SEATS, build

PRODUCE = (
    ("tomatoes", "Tomatoes", "16.00"),
    ("okra", "Okra", "12.00"),
    ("red-onions", "Red onions", "18.00"),
    ("garden-eggs", "Garden eggs", "10.00"),
    ("chilli-pepper", "Chilli pepper", "24.00"),
    ("ginger", "Ginger", "26.00"),
)
DUTIES = {
    "dispatch": ("ORDER_READ", "ORDER_DISPATCH", "ORDER_CANCEL", "PROCUREMENT_ASSIGN"),
    "authorize": ("PROCUREMENT_AUTHORIZE",),
    "verify": ("PROCUREMENT_VERIFY",),
    "receive": (RECEIVE,),
    "quality": ("QA_READ", "QA_ASSIGN"),
    "support": ("CASE_READ", "CASE_DECIDE"),
    "exception": ("PROCUREMENT_EXCEPTION",),
}
FINANCE = {
    "finance-" + seat: ("FINANCE_READ", "FINANCE_" + code)
    for seat, code in (
        ("maker", "PREPARE"),
        ("checker", "REVIEW"),
        ("reviewer", "AUTHORIZE"),
        ("reconcile", "RECONCILE"),
    )
}


def boundary():
    require(
        settings.MD14_UAT
        and settings.DJANGO_ENV == "test"
        and settings.MD12_SYNTHETIC
        and settings.MD9_PAYMENT.mode == settings.MD8_COMMUNICATION.mode == "mock"
        and settings.MD11_LUMI_MODE == "mock"
        and not settings.MD7_MAPBOX_LIVE
        and not settings.MD13_EMERGENCY_STOP
    )


def persona(trial, seat, codes=()):
    name = f"md14-{trial.pk}-{seat}-{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(40)
    user = m.User.objects.create_user(name, email=name + "@example.test", password=password)
    m.Profile.objects.filter(user=user).update(verified_email=user.email, email_verified_at=now())
    role = "ADMIN_STAFF" if codes else seat.split("-")[0].upper()
    fields = {"user": user, "role": role, "source": "APPROVED"}
    grant = (
        m.RoleGrant.objects.create(**fields, scope="ASSIGNED")
        if role == "DRIVER"
        else (m.RoleGrant.objects.create(**fields, scope="MARKET", market=trial.market))
    )
    if any(code.startswith("PROCUREMENT_") for code in codes):
        codes = ("PROCUREMENT_READ", *codes)
    for code in codes:
        m.OperationalCapability.objects.create(grant=grant, code=code)
    if role == "DRIVER":
        m.DriverProfile.objects.create(user=user)
        m.PersonnelApplication.objects.create(
            user=user,
            market=trial.market,
            role="DRIVER",
            status="APPROVED",
            grant=grant,
            verification_at=now(),
            reviewed_at=now(),
            reason="CHECKS_PASSED",
            reviewed_by_id=trial.actors["dispatch"][0],
        )
        proof = None
    else:
        if role == "QA":
            m.QAProfile.objects.create(user=user)
        elif role == "ERRAND":
            m.ErrandProfile.objects.create(user=user)
        secret = staff_mfa.enroll(user.pk, password)
        proof, _ = staff_mfa.confirm(user.pk, password, staff_mfa.otp(secret, int(time.time()) // 30))
    # The random credential is discarded. A password change would revoke this MFA proof.
    trial.actors[seat] = [user.pk, signing.dumps(proof, salt=f"trial-{trial.pk}-{seat}")]


def actor(trial, seat):
    pk, signed = trial.actors[seat]
    user = m.User.objects.get(pk=pk, is_active=True, is_staff=False, is_superuser=False)
    user._staff_mfa = signing.loads(signed, salt=f"trial-{trial.pk}-{seat}")
    return user


@transaction.atomic
def prepare(campaign_id):
    boundary()
    gate = locked()
    session = Round.objects.get(campaign_id=campaign_id, campaign__archived=False)
    require(
        session.build == build()
        and not hasattr(session, "markettrial")
        and not session.campaign.runs.filter(founderdecision__verdict="hold").exists()
    )

    require(gate.opened and len({session.roster.get(s) for s in SEATS}) == len(SEATS))
    for seat in SEATS:
        require(
            Membership.objects.filter(
                pk=session.roster.get(seat),
                tester__active=True,
                joined__isnull=False,
                role=seat.split("-")[0],
            ).exists()
        )
    market = m.Market.objects.create(
        name=f"Makola · Trial {campaign_id}", city="Accra", region="Greater Accra", country_ref_id="GH"
    )
    trial = MarketTrial.objects.create(round=session, market=market)
    seller = m.User.objects.create_user(f"md14-seller-{trial.pk}")
    provision_development_grant(seller, "SELLER")
    vendor = m.SellerProfile.objects.create(user=seller, market=market)
    store = m.SellerStore.objects.create(market=market, seller=vendor, name="Ama’s fresh produce")
    category, _ = m.Category.objects.get_or_create(name="Vegetables")
    for slug, name, price in PRODUCE:
        catalog, _ = m.CatalogProduct.objects.get_or_create(
            code=slug, defaults={"name": name, "category": category, "unit": "kg", "active": True}
        )
        require(catalog.active and catalog.category == category and catalog.unit == "kg")
        create_seller_offer(
            seller,
            m.Product(
                seller=vendor,
                store=store,
                name=name,
                category=category,
                catalog=catalog,
                unit="kg",
                price=price,
                available_qty=8,
            ),
        )
    for seat, codes in {**DUTIES, **FINANCE}.items():
        persona(trial, seat, codes)
    for seat in ("errand", "qa", "driver-first", "driver-second"):
        persona(trial, seat)
    trial.save()
    record(gate, f"market #{trial.pk}")
    return trial


@transaction.atomic
def finance(campaign_id):
    boundary()
    gate = locked()
    trial = MarketTrial.objects.get(round__campaign_id=campaign_id, round__campaign__archived=False)
    require(
        gate.opened
        and trial.phase in ("fund", "settle", "refund", "reconcile")
        and trial.round.build == build()
        and not trial.round.campaign.runs.filter(founderdecision__verdict="hold").exists()
    )
    for seat, codes in FINANCE.items():
        if seat in trial.actors:
            m.User.objects.filter(pk=trial.actors[seat][0]).update(is_active=False)
        persona(trial, seat, codes)
    trial.revision += 1
    trial.save()
    record(gate, f"finance #{trial.pk}")
