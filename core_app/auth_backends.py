from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q
from django.db.models.functions import Lower, Trim

from core_app.identity import MAX_IDENTIFIER, MAX_PASSWORD, identity_key
from core_app.models import IdentityKey, AuditEvent
from core_app.auth_security import allowed
from core_app.services import record_audit
from uuid import uuid4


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
        bucket = f"user:{claim.user_id}" if claim else login_value
        if not allowed(request, "login", bucket):
            return None
        if claim is None:
            # Match Django's dummy password hashing for an unknown identifier.
            User().set_password(password)
            AuditEvent.objects.create(action="auth.login.failed", target_type="Authentication", target_id="", correlation_id=uuid4())
            return None
        user = claim.user
        if user.check_password(password) and self.user_can_authenticate(user):
            record_audit(user, "auth.login.succeeded", user)
            return user
        record_audit(user, "auth.login.failed", user)
        return None

    def get_user(self, user_id):
        user = User.objects.select_related("profile").filter(pk=user_id).first()
        return user if user and self.user_can_authenticate(user) else None
