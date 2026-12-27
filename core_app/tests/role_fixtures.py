"""Synthetic role provisioning for historical workspace regression tests."""
from core_app.grants import provision_development_grant


def fixture_role(user, role, *, region="Greater Accra"):
    if role != "BUYER":
        return provision_development_grant(user, role, region=region if role == "QA" else "", audit=False)
