from uuid import uuid4
from django.db import models
from django.contrib.auth.models import User


class LumiMemory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    owner = models.ForeignKey(User, on_delete=models.CASCADE)
    role = models.CharField(max_length=20)
    preference = models.BooleanField(default=False)
    archived = models.BooleanField(default=False)
    sealed = models.TextField()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "role"],
                condition=models.Q(preference=True),
                name="lumi_private_preferences",
            ),
        ]
        indexes = [
            models.Index(
                fields=["owner", "role", "expires_at"], name="lumi_owner_expiry"
            )
        ]
