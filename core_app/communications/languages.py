"""Explicit locale selection. English synthetic copy only until human/provider approval."""
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from core_app.models import CommunicationLanguage
from .phone_identity import eligible

LANGUAGES = (("en","English"),("tw","Twi"),("ee","Ewe"),("gaa","Ga"),("dag","Dagbani"))


def selected_locale(user):
    row = CommunicationLanguage.objects.filter(user=user).first()
    if not row or row.locale=="en":
        return "en"
    return "en" if row.english_fallback else None


@transaction.atomic
def choose(user_id, locale, fallback):
    from .gateway import enabled
    if not enabled():
        raise PermissionDenied
    user = User.objects.select_for_update().get(pk=user_id)
    if not eligible(user):
        raise PermissionDenied
    if locale not in dict(LANGUAGES) or type(fallback) is not bool:
        raise ValidationError("Unsupported language preference.")
    row, _ = CommunicationLanguage.objects.update_or_create(user=user,
        defaults={"locale":locale,"english_fallback":fallback if locale!="en" else False,"updated_at":timezone.now()})
    return row


def template_plan():
    from .gateway import CATALOG
    return [{"locale":code,"language":label,
        "status":"Synthetic English copy available" if code=="en" else "Translation and approval pending",
        "template_count":len(CATALOG) if code=="en" else 0} for code,label in LANGUAGES]
