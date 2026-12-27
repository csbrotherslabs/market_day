"""Opt-in watch preferences and append-only mock briefing evidence."""

from django.db import models
from django.db.models import Q, F
from django.utils import timezone
from .evidence import Evidence, ReferenceSnapshot


class PriceWatch(models.Model):
    user = models.ForeignKey("auth.User", on_delete=models.CASCADE)
    market = models.ForeignKey("core_app.Market", on_delete=models.PROTECT)
    catalog = models.ForeignKey("core_app.CatalogProduct", on_delete=models.PROTECT)
    source = models.CharField(max_length=8)
    threshold = models.PositiveSmallIntegerField(default=5)
    alerts_only = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["user", "market", "catalog"], name="md10_watch_unique"
            ),
            models.CheckConstraint(
                condition=Q(
                    source__in=("field", "offer"), threshold__gte=1, threshold__lte=100
                ),
                name="md10_watch_range",
            ),
        ]
        indexes = [
            models.Index(fields=["market", "active", "user"], name="md10_watch_scan")
        ]


class MorningEdition(Evidence):
    market = models.ForeignKey("core_app.Market", on_delete=models.PROTECT)
    day = models.DateField()
    scheduled_at = models.DateTimeField()
    closes_at = models.DateTimeField()

    class Meta(Evidence.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["market", "day"], name="md10_daily_edition"
            ),
            models.CheckConstraint(
                condition=Q(closes_at__gt=F("scheduled_at")), name="md10_morning_window"
            ),
        ]


class EditionItem(Evidence):
    edition = models.ForeignKey(
        MorningEdition, on_delete=models.PROTECT, related_name="items"
    )
    snapshot = models.OneToOneField(ReferenceSnapshot, on_delete=models.PROTECT)
    previous = models.ForeignKey(
        ReferenceSnapshot, on_delete=models.PROTECT, null=True, related_name="+"
    )


class BriefingPage(Evidence):
    edition = models.ForeignKey(
        MorningEdition, on_delete=models.PROTECT, related_name="pages"
    )
    through = models.PositiveBigIntegerField()
    complete = models.BooleanField()

    class Meta(Evidence.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["edition", "through"], name="md10_page_once"
            )
        ]


class MorningDigest(models.Model):
    edition = models.ForeignKey(MorningEdition, on_delete=models.PROTECT)
    recipient = models.ForeignKey("auth.User", on_delete=models.PROTECT)
    day = models.DateField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["recipient", "day"], name="md10_digest_once"
            )
        ]


class DigestItem(Evidence):
    digest = models.ForeignKey(
        MorningDigest, on_delete=models.PROTECT, related_name="lines"
    )
    watch = models.ForeignKey(PriceWatch, on_delete=models.PROTECT)
    item = models.ForeignKey(EditionItem, on_delete=models.PROTECT)
    watch_time = models.DateTimeField()
    threshold = models.PositiveSmallIntegerField()
    alerts_only = models.BooleanField()

    class Meta(Evidence.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["digest", "watch"], name="md10_digest_watch_once"
            )
        ]
