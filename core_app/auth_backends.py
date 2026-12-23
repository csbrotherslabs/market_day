from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q
from django.db.models.functions import Lower, Trim

from core_app.identity import MAX_IDENTIFIER, MAX_PASSWORD, identity_key
from core_app.models import IdentityKey


User = get_user_model()


class UsernameOrEmailBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        login_value = (username or kwargs.get("email") or "").strip(" ")
        if not login_value or "\x00" in login_value or len(login_value) > MAX_IDENTIFIER or not password or len(password) > MAX_PASSWORD:
            return None

        claim = IdentityKey.objects.select_related("user").filter(
            Q(key=Lower(Trim("user__username"))) | Q(key=Lower(Trim("user__email"))),
            key=identity_key(login_value),
        ).first()
        if claim is None:
            # Match Django's dummy password hashing for an unknown identifier.
            User().set_password(password)
            return None
        user = claim.user
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
