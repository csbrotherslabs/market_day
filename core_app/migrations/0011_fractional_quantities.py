from django.db.migrations.exceptions import IrreversibleError
from decimal import Decimal
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import migrations, models


def preserve_on_reverse(apps, schema_editor):
    # Reverting Decimal columns to integers would truncate real orders and inventory.
    raise IrreversibleError("Restore a verified pre-C16 backup instead of downgrading quantities.")


def quantity_field(**kwargs):
    return models.DecimalField(max_digits=13, decimal_places=3,
        validators=[MinValueValidator(0), MaxValueValidator(Decimal("2147483647"))], **kwargs)


class Migration(migrations.Migration):
    dependencies = [("core_app", "0010_catalog_product")]
    operations = [
        migrations.AlterField(model_name="product", name="available_qty", field=quantity_field(default=0)),
        migrations.AlterField(model_name="orderitem", name="qty_requested", field=quantity_field(default=1)),
        migrations.AlterField(model_name="orderitem", name="qty_approved", field=quantity_field(blank=True, null=True)),
        migrations.AddField(model_name="order", name="checkout_key", field=models.UUIDField(blank=True, editable=False, null=True, unique=True)),
        migrations.AddField(model_name="orderitem", name="unit_snapshot", field=models.CharField(blank=True, default="", max_length=50)),
        migrations.AddField(model_name="orderitem", name="reserved_qty", field=models.DecimalField(max_digits=13, decimal_places=3, default=0, validators=[MinValueValidator(0)])),
        migrations.AddField(model_name="orderitem", name="seller_stage", field=models.CharField(max_length=16, default="PENDING", choices=[("PENDING","Pending"),("CONFIRMED","Confirmed"),("READY","Ready")])),
        migrations.AddConstraint(model_name="product", constraint=models.CheckConstraint(condition=models.Q(available_qty__gte=0), name="product_stock_nonnegative")),
        migrations.AddConstraint(model_name="orderitem", constraint=models.CheckConstraint(condition=models.Q(qty_requested__gte=0), name="order_requested_nonnegative")),
        migrations.AddConstraint(model_name="orderitem", constraint=models.CheckConstraint(condition=models.Q(qty_approved__gte=0) | models.Q(qty_approved__isnull=True), name="order_approved_nonnegative")),
        migrations.AddConstraint(model_name="orderitem", constraint=models.CheckConstraint(condition=models.Q(reserved_qty__gte=0) & models.Q(reserved_qty__lte=models.F("qty_requested")), name="order_valid_reservation")),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=preserve_on_reverse),
    ]
