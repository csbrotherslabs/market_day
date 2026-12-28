"""Read-only MD14 desk review. Never import this module in pricing or payment code."""
from decimal import Decimal

from core_app.payments.money import money, round_calculation

REVIEWED = "2026-12-28"
GATES = (
    ("Paystack Ghana", "Finance", "Confirm email-optional checkout, submerchants and settlement."),
    ("Hubtel", "Finance", "Obtain an actual Ghana price schedule and reconciliation sample."),
    ("Flutterwave", "Finance", "Resolve conflicting Ghana fee schedules in writing."),
    ("WhatsApp", "Communications", "Approve templates, consent, delivery categories and Ghana rates."),
    ("SMS fallback", "Communications", "Confirm sender ID, routes, billable parts and fallback limits."),
    ("Mapbox", "Logistics", "Verify Ghana landmarks, storage rights and monthly usage caps."),
    ("Privacy", "Compliance", "Review registration, vendor terms, transfers, retention and withdrawal."),
    ("Funds and tax", "Accounting", "Confirm funds flow, invoicing, tax treatment and three-way reconciliation."),
    ("Commercial policy", "Founder", "Approve costs, fee bearer, refunds, exposure limits and spend separately."),
)


def compare(orders, basket, transfers):
    """One successful MoMo payment per order. All payouts use one selected rail."""
    if (type(orders) is not int or not 1 <= orders <= 10000 or
            type(transfers) is not int or not 1 <= transfers <= 10000):
        raise ValueError("Expected positive bounded counts")
    amount = money(basket)
    if not amount:
        raise ValueError("Positive basket required")
    gross = money(amount * orders)
    collection = round_calculation(amount * Decimal("0.0195")) * orders
    return {
        "orders": orders, "basket": str(amount), "gross": str(gross),
        "transfers": transfers, "collection": str(collection),
        "wallet": str(collection + money(1) * transfers),
        "bank": str(collection + money(8) * transfers),
    }


def report(config):
    checks = {
        "uat": config.SETTINGS_MODULE == "marketflow_project.settings_uat"
               and config.MD14_UAT and config.MD12_SYNTHETIC,
        "payments": config.MD9_PAYMENT.mode == "mock"
                    and 0 < config.MD9_PAYMENT.attempt_limit <= 100,
        "messaging": config.MD8_COMMUNICATION.mode == "mock"
                     and 0 < config.MD8_COMMUNICATION.daily_attempt_limit <= 100,
        "maps": not any((config.MD7_MAPBOX_LIVE, config.MD7_MAPBOX_SERVER_TOKEN,
                         config.MD7_MAPBOX_PUBLIC_TOKEN, config.MD7_TRACKING_REDIS_URL,
                         config.MD7_MAPBOX_DAILY_LIMIT)),
        "lumi": config.MD11_LUMI_MODE == "mock",
        "email": config.EMAIL_BACKEND == "django.core.mail.backends.locmem.EmailBackend",
    }
    return {
        "reviewed": REVIEWED, "market": "GH", "currency": "GHS",
        "checks": checks, "mock_configuration": all(checks.values()),
        "release": "blocked", "live_authorized": False, "spend_authorized": False,
        "release_gates": ["Pillow", "target PostGIS"],
        "reviews": [dict(area=area, owner=owner, required=required, status="pending")
                    for area, owner, required in GATES],
        "illustration": "Paystack public Ghana fees only, synthetic volumes, no contract",
        "scenarios": [compare(100, "100.00", n) for n in (100, 20)],
        "unpriced": ["WhatsApp", "SMS", "maps", "FX", "tax", "refunds and disputes",
                     "fulfillment", "support", "hosting"],
        "all_in_cost": None, "contribution_margin": None,
    }
