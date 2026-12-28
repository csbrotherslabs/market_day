"""Installed in the isolated UAT profile only. No marketplace identity links."""
from django.db import models


class Gate(models.Model):
    operator_version = models.PositiveBigIntegerField(default=0)
    opened = models.BooleanField(default=False)
    generation = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(pk=1), name="testing_gate_singleton")]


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
