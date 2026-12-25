"""Private MD10 evidence. Only trusted transactional services originate records."""

from uuid import uuid4
from django.db import models
from django.db.models import F, Q
from django.core.exceptions import PermissionDenied


class Evidence(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    actor = models.ForeignKey("auth.User", on_delete=models.PROTECT)
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        default_permissions = ()

    def save(self, *args, **kwargs):
        if not self._state.adding or args or kwargs.get("force_update"):
            raise PermissionDenied
        kwargs["force_insert"] = True
        return super().save(**kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied


class PriceObservation(Evidence):
    class Source(models.TextChoices):
        OFFER = "offer"
        FIELD = "field"
        EXTERNAL = "external"  # reserved, denied by constraint

    source = models.CharField(max_length=12, choices=Source.choices)
    event = models.OneToOneField(
        "core_app.OfferPriceEvent", null=True, on_delete=models.PROTECT
    )
    corrects = models.OneToOneField(
        "self", null=True, on_delete=models.PROTECT, related_name="replacement"
    )
    market = models.ForeignKey("core_app.Market", on_delete=models.PROTECT)
    seller = models.ForeignKey("core_app.SellerProfile", on_delete=models.PROTECT)
    catalog = models.ForeignKey("core_app.CatalogProduct", on_delete=models.PROTECT)
    catalog_code = models.CharField(max_length=80)
    unit = models.CharField(max_length=8)
    currency = models.CharField(max_length=3, default="GHS")
    price = models.DecimalField(max_digits=10, decimal_places=2)
    observed_at = models.DateTimeField()

    class Meta(Evidence.Meta):
        indexes = [
            models.Index(fields=["-recorded_at", "id"], name="md10_recent"),
            models.Index(
                fields=["market", "catalog", "source", "-observed_at"],
                name="md10_cohort_time",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(source="offer", event__isnull=False, corrects__isnull=True)
                | Q(source="field", event__isnull=True),
                name="md10_source",
            ),
            models.CheckConstraint(
                condition=Q(
                    price__gt=0,
                    currency="GHS",
                    unit__in=("kg", "litre", "piece"),
                    observed_at__lte=F("recorded_at"),
                )
                & ~Q(catalog_code="")
                & ~Q(corrects=F("id")),
                name="md10_comparable",
            ),
        ]


class PriceReview(Evidence):
    observation = models.OneToOneField(
        PriceObservation, on_delete=models.PROTECT, related_name="review"
    )
    outcome = models.CharField(max_length=10)

    class Meta(Evidence.Meta):
        constraints = [
            models.CheckConstraint(
                condition=Q(outcome__in=("verified", "rejected", "outlier")),
                name="md10_outcome",
            )
        ]


class CollectionAssignment(Evidence):
    collector = models.ForeignKey(
        "auth.User", on_delete=models.PROTECT, related_name="price_assignments"
    )
    market = models.ForeignKey("core_app.Market", on_delete=models.PROTECT)
    catalog = models.ForeignKey("core_app.CatalogProduct", on_delete=models.PROTECT)
    seller = models.ForeignKey("core_app.SellerProfile", on_delete=models.PROTECT)
    day = models.DateField()
    unit = models.CharField(max_length=8)
    catalog_code = models.CharField(max_length=80)

    class Meta(Evidence.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["market", "day", "seller", "catalog"],
                name="md10_daily_assignment",
            ),
            models.CheckConstraint(
                condition=~Q(actor=F("collector"))
                & Q(unit__in=("kg", "litre", "piece")),
                name="md10_assignment_scope",
            ),
        ]
        indexes = [
            models.Index(
                fields=["collector", "market", "day"], name="md10_collector_queue"
            )
        ]


class CollectionReceipt(Evidence):
    assignment = models.OneToOneField(
        CollectionAssignment, on_delete=models.PROTECT, related_name="receipt"
    )
    observation = models.OneToOneField(
        PriceObservation, on_delete=models.PROTECT, related_name="receipt"
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    quantity = models.PositiveIntegerField()
    unit = models.CharField(max_length=8)
    attestation = models.CharField(max_length=16)

    class Meta(Evidence.Meta):
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    amount__gt=0,
                    quantity__gte=1,
                    quantity__lte=100000,
                    unit__in=("kg", "g", "litre", "ml", "piece"),
                    attestation="public-retail-v1",
                ),
                name="md10_public_quote",
            )
        ]


class QualityDecision(Evidence):
    """Versioned machine finding plus the human disposition in PriceReview."""

    review = models.OneToOneField(
        PriceReview, on_delete=models.PROTECT, related_name="quality"
    )
    rule_version = models.CharField(max_length=12, default="retail-v1")
    finding = models.CharField(max_length=20)
    peer_count = models.PositiveSmallIntegerField()
    reason = models.CharField(max_length=20)

    class Meta(Evidence.Meta):
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    rule_version="retail-v1",
                    peer_count__lte=500,
                    finding__in=(
                        "clear",
                        "limited",
                        "structure",
                        "stale",
                        "provenance",
                        "inconsistent",
                        "duplicate",
                        "anomaly",
                        "capacity",
                        "burst",
                    ),
                    reason__in=(
                        "confirmed",
                        "unconfirmed",
                        "wrong_measure",
                        "wrong_price",
                        "suspected_abuse",
                        "quarantine",
                    ),
                ),
                name="md10_decision_domain",
            )
        ]


class QuoteCorrection(Evidence):
    observation = models.OneToOneField(
        PriceObservation, on_delete=models.PROTECT, related_name="amendment"
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta(Evidence.Meta):
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="md10_amended_total")
        ]
