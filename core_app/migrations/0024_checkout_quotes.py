import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


def protect_quote_terms(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            CREATE FUNCTION md4_checkout_quote_no_update() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'Checkout quote terms are immutable' USING ERRCODE = '23000';
            END;
            $$;
            CREATE TRIGGER md4_checkout_quote_immutable BEFORE UPDATE ON core_app_checkoutquote
            FOR EACH ROW EXECUTE FUNCTION md4_checkout_quote_no_update();
        """)


def unprotect_quote_terms(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            DROP TRIGGER IF EXISTS md4_checkout_quote_immutable ON core_app_checkoutquote;
            DROP FUNCTION IF EXISTS md4_checkout_quote_no_update();
        """)


def prevent_quote_history_loss(apps, schema_editor):
    if apps.get_model("core_app", "CheckoutQuote").objects.using(schema_editor.connection.alias).exists():
        raise RuntimeError("Checkout quote history exists; preserve evidence before reversing migration 0024.")


class Migration(migrations.Migration):
    dependencies = [
        ("core_app", "0023_shopping_cart"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="CheckoutQuote",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("fingerprint", models.CharField(max_length=64)),
                ("snapshot", models.JSONField()),
                ("cart_context", models.JSONField(null=True)),
                ("issued_at", models.DateTimeField()),
                ("expires_at", models.DateTimeField()),
                ("buyer", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "indexes": [models.Index(fields=["buyer", "fingerprint", "-issued_at"], name="checkout_quote_lookup_idx")],
                "constraints": [models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("issued_at")), name="checkout_quote_valid_window")],
            },
        ),
        migrations.AddField(
            model_name="order", name="checkout_quote",
            field=models.OneToOneField(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.RESTRICT, related_name="placed_order", to="core_app.checkoutquote"),
        ),
        migrations.AddConstraint(
            model_name="order",
            constraint=models.CheckConstraint(condition=models.Q(checkout_quote__isnull=True) | (
                models.Q(checkout_key__isnull=False) & models.Q(checkout_key=models.F("checkout_quote_id"))), name="order_checkout_quote_key_match"),
        ),
        migrations.RunPython(protect_quote_terms, unprotect_quote_terms),
        migrations.RunPython(migrations.RunPython.noop, prevent_quote_history_loss),
    ]
