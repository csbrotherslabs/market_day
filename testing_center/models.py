"""Installed in the isolated UAT profile only. No marketplace identity links."""

from django.db import models


class Gate(models.Model):
    primary = models.CharField(max_length=24, blank=True)
    backup = models.CharField(max_length=24, blank=True)
    field_id = models.UUIDField(null=True)
    field_host = models.CharField(max_length=253, blank=True)
    field_until = models.DateTimeField(null=True)
    field_campaign = models.ForeignKey("Campaign", null=True, on_delete=models.PROTECT)
    operator_version = models.PositiveBigIntegerField(default=0)
    opened = models.BooleanField(default=False)
    generation = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(pk=1), name="testing_gate_singleton"
            )
        ]


class Tester(models.Model):
    alias = models.CharField(max_length=24, unique=True)
    active = models.BooleanField(default=True)
    generation = models.PositiveBigIntegerField(default=1)


class Membership(models.Model):
    class Role(models.TextChoices):
        BUYER = "buyer", "Buyer"
        SELLER = "seller", "Seller"
        ERRAND = "errand", "Errand worker"
        QA = "qa", "Quality inspector"
        DRIVER = "driver", "Driver"
        SUPPORT = "support", "Support"
        FINANCE = "finance", "Finance reviewer"

    tester = models.OneToOneField(Tester, on_delete=models.PROTECT)
    role = models.CharField(max_length=16, choices=Role)
    joined = models.DateTimeField(null=True)


class Ticket(models.Model):
    field_id = models.UUIDField(null=True)
    member = models.ForeignKey(Membership, on_delete=models.PROTECT)
    digest = models.CharField(max_length=64, unique=True)
    generation = models.PositiveBigIntegerField()
    epoch = models.PositiveBigIntegerField()
    expires = models.DateTimeField()
    used = models.DateTimeField(null=True)
    revoked = models.DateTimeField(null=True)


class Event(models.Model):
    at = models.DateTimeField(auto_now_add=True)
    actor = models.CharField(max_length=32)
    action = models.CharField(max_length=32)
    subject = models.CharField(max_length=24)
    role = models.CharField(max_length=16)
    epoch = models.PositiveBigIntegerField()


class Campaign(models.Model):
    name = models.CharField(max_length=72, unique=True)
    created = models.DateTimeField(auto_now_add=True)
    archived = models.BooleanField(default=False)

    def __str__(self):
        return self.name


class Run(models.Model):
    campaign = models.ForeignKey(
        Campaign, on_delete=models.PROTECT, related_name="runs"
    )
    code = models.CharField(max_length=3)
    version = models.PositiveIntegerField(default=1)
    position = models.PositiveSmallIntegerField(default=0)
    state = models.CharField(max_length=16, default="ready")
    started = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    draft = models.CharField(max_length=1200, blank=True)
    simulation = models.JSONField(default=dict)
    feedback = models.CharField(max_length=600, blank=True)
    rating = models.PositiveSmallIntegerField(null=True)
    build = models.CharField(max_length=40)

    @property
    def script(self):
        from .scenarios import SCRIPTS

        return SCRIPTS[self.code]

    @property
    def step(self):
        return (
            self.script.steps[self.position]
            if self.position < len(self.script.steps)
            else None
        )

    @property
    def progress(self):
        return round(self.position * 100 / len(self.script.steps))


class Assignment(models.Model):
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="team")
    member = models.ForeignKey(
        Membership, on_delete=models.PROTECT, related_name="assignments"
    )
    seat = models.CharField(max_length=24)
    role = models.CharField(max_length=16)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "seat"], name="uat_seat"),
            models.UniqueConstraint(fields=["run", "member"], name="uat_one_seat"),
        ]


class Observation(models.Model):
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="results")
    assignment = models.ForeignKey(Assignment, on_delete=models.PROTECT)
    position = models.PositiveSmallIntegerField()
    revision = models.PositiveIntegerField()
    result = models.CharField(max_length=12)
    note = models.CharField(max_length=1200, blank=True)
    response = models.CharField(max_length=500, blank=True)
    device = models.CharField(max_length=50)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "revision"], name="uat_submit_once")
        ]

    @property
    def step(self):
        return self.run.script.steps[self.position]


class Defect(models.Model):
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="defects")
    initial = models.OneToOneField(Observation, on_delete=models.PROTECT)
    severity = models.CharField(max_length=2)
    state = models.CharField(max_length=16, default="reported")
    owner = models.CharField(max_length=32, blank=True)
    updated = models.DateTimeField(auto_now=True)


class Change(models.Model):
    defect = models.ForeignKey(Defect, on_delete=models.PROTECT, related_name="history")
    state = models.CharField(max_length=16)
    comment = models.CharField(max_length=600)
    actor = models.CharField(max_length=32)
    created = models.DateTimeField(auto_now_add=True)


class Evidence(models.Model):
    digest = models.CharField(max_length=64, blank=True)
    market_action = models.OneToOneField("MarketAction", null=True, on_delete=models.PROTECT, related_name="image")
    observation = models.OneToOneField(
        Observation, null=True, on_delete=models.PROTECT, related_name="image"
    )
    filename = models.CharField(max_length=64, unique=True)
    size = models.PositiveIntegerField()
    removed = models.DateTimeField(null=True)


    class Meta:
        constraints = [models.CheckConstraint(
            condition=(models.Q(observation__isnull=True, market_action__isnull=False)
                       | models.Q(observation__isnull=False, market_action__isnull=True)),
            name="uat_evidence_single_source",
        )]


class Round(models.Model):
    campaign = models.OneToOneField(Campaign, on_delete=models.PROTECT)
    roster = models.JSONField()
    build = models.CharField(max_length=40)


class FounderDecision(models.Model):
    run = models.OneToOneField(Run, on_delete=models.PROTECT)
    verdict = models.CharField(max_length=8, choices=[("accept", "Accept"), ("hold", "Hold")])
    reason = models.CharField(max_length=600)
    created = models.DateTimeField(auto_now_add=True)


class IncidentEntry(models.Model):
    incident = models.UUIDField(db_index=True)
    at = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=16)
    priority = models.CharField(max_length=2)
    primary = models.CharField(max_length=24)
    backup = models.CharField(max_length=24)
    actor = models.CharField(max_length=24)
    reference = models.CharField(max_length=48)


class Custody(models.Model):
    at = models.DateTimeField(auto_now_add=True)
    archive = models.UUIDField(db_index=True)
    action = models.CharField(max_length=16)
    actor = models.CharField(max_length=24)
    digest = models.CharField(max_length=64)
    images = models.PositiveIntegerField()
    elapsed_ms = models.PositiveIntegerField()


class MarketTrial(models.Model):
    round = models.OneToOneField(Round, on_delete=models.PROTECT)
    market = models.OneToOneField("core_app.Market", on_delete=models.PROTECT)
    order = models.OneToOneField("core_app.Order", null=True, on_delete=models.PROTECT)
    buyer = models.OneToOneField("auth.User", null=True, on_delete=models.PROTECT)
    created = models.DateTimeField(auto_now_add=True)
    revision = models.PositiveIntegerField(default=1)
    phase = models.CharField(max_length=24, default="register")
    actors = models.JSONField(default=dict)
    data = models.JSONField(default=dict)


class MarketAction(models.Model):
    trial = models.ForeignKey(MarketTrial, on_delete=models.PROTECT, related_name="events")
    member = models.ForeignKey(Membership, on_delete=models.PROTECT)
    at = models.DateTimeField(auto_now_add=True)
    revision = models.PositiveIntegerField()
    seat = models.CharField(max_length=24)
    action = models.CharField(max_length=32)
    note = models.CharField(max_length=600, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["trial", "revision"], name="uat_market_once")]
