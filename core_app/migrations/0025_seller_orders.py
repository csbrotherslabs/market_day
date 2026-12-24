import django.db.models.deletion
from django.db import migrations, models


def protect_group_membership(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("""
        CREATE FUNCTION md4_seller_group_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF (SELECT seller_decomposition_version FROM core_app_order WHERE id=NEW.order_id) IS DISTINCT FROM 1 THEN
                RAISE EXCEPTION 'Seller order requires decomposed master order' USING ERRCODE='23000';
            END IF;
            IF TG_OP='UPDATE' AND (NEW.order_id, NEW.seller_id, NEW.subtotal, NEW.created_at)
                IS DISTINCT FROM (OLD.order_id, OLD.seller_id, OLD.subtotal, OLD.created_at) THEN
                RAISE EXCEPTION 'Seller order commercial identity is immutable' USING ERRCODE='23000';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER md4_seller_group_identity BEFORE INSERT OR UPDATE ON core_app_sellerorder
        FOR EACH ROW EXECUTE FUNCTION md4_seller_group_guard();

        CREATE FUNCTION md4_seller_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE version integer;
        BEGIN
            SELECT seller_decomposition_version INTO version FROM core_app_order WHERE id=NEW.order_id;
            IF version=1 THEN
                IF NEW.seller_order_id IS NULL OR NEW.store_id_snapshot IS NULL OR NEW.store_id_snapshot<=0 OR
                    NOT EXISTS(SELECT 1 FROM core_app_sellerorder WHERE id=NEW.seller_order_id
                        AND order_id=NEW.order_id AND seller_id=NEW.seller_id) THEN
                    RAISE EXCEPTION 'Invalid seller order line membership' USING ERRCODE='23000';
                END IF;
            ELSIF NEW.seller_order_id IS NOT NULL THEN
                RAISE EXCEPTION 'Historical order cannot acquire unobserved seller group' USING ERRCODE='23000';
            END IF;
            IF TG_OP='UPDATE' AND OLD.seller_order_id IS NOT NULL AND
                (NEW.order_id, NEW.seller_id, NEW.seller_order_id, NEW.product_id, NEW.store_id_snapshot,
                 NEW.store_name_snapshot, NEW.product_name_snapshot)
                IS DISTINCT FROM (OLD.order_id, OLD.seller_id, OLD.seller_order_id, OLD.product_id, OLD.store_id_snapshot,
                 OLD.store_name_snapshot, OLD.product_name_snapshot) THEN
                RAISE EXCEPTION 'Seller order line identity is immutable' USING ERRCODE='23000';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER md4_seller_line_membership BEFORE INSERT OR UPDATE ON core_app_orderitem
        FOR EACH ROW EXECUTE FUNCTION md4_seller_line_guard();

        CREATE FUNCTION md4_seller_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.seller_decomposition_version IS DISTINCT FROM OLD.seller_decomposition_version THEN
                RAISE EXCEPTION 'Order decomposition version is immutable' USING ERRCODE='23000';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER md4_seller_order_version BEFORE UPDATE ON core_app_order
        FOR EACH ROW EXECUTE FUNCTION md4_seller_version_guard();
    """)


def unprotect_group_membership(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            DROP TRIGGER IF EXISTS md4_seller_order_version ON core_app_order;
            DROP TRIGGER IF EXISTS md4_seller_line_membership ON core_app_orderitem;
            DROP TRIGGER IF EXISTS md4_seller_group_identity ON core_app_sellerorder;
            DROP FUNCTION IF EXISTS md4_seller_version_guard();
            DROP FUNCTION IF EXISTS md4_seller_line_guard();
            DROP FUNCTION IF EXISTS md4_seller_group_guard();
        """)


def prevent_group_history_loss(apps, schema_editor):
    alias = schema_editor.connection.alias
    if (apps.get_model("core_app", "SellerOrder").objects.using(alias).exists() or
            apps.get_model("core_app", "Order").objects.using(alias).filter(seller_decomposition_version=1).exists()):
        raise RuntimeError("Seller order evidence exists; preserve it before reversing migration 0025.")


class Migration(migrations.Migration):
    dependencies = [("core_app", "0024_checkout_quotes")]
    operations = [
        migrations.AddField(model_name="order", name="seller_decomposition_version",
                            field=models.PositiveSmallIntegerField(default=0, editable=False)),
        migrations.AddConstraint(model_name="order", constraint=models.CheckConstraint(
            condition=models.Q(seller_decomposition_version__in=(0, 1)), name="order_seller_decomposition_version")),
        migrations.CreateModel(
            name="SellerOrder",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("subtotal", models.DecimalField(max_digits=10, decimal_places=2)),
                ("stage", models.CharField(choices=[("PENDING", "Awaiting confirmation"), ("CONFIRMED", "Preparing"),
                    ("READY", "Ready for QA"), ("CANCELLED", "Cancelled")], default="PENDING", max_length=16)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("confirmed_at", models.DateTimeField(blank=True, null=True)),
                ("ready_at", models.DateTimeField(blank=True, null=True)),
                ("cancelled_at", models.DateTimeField(blank=True, null=True)),
                ("order", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="seller_orders", to="core_app.order")),
                ("seller", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="seller_orders", to="core_app.sellerprofile")),
            ],
            options={"ordering": ["seller_id", "pk"], "constraints": [
                models.UniqueConstraint(fields=["order", "seller"], name="seller_order_unique_owner"),
                models.CheckConstraint(condition=models.Q(subtotal__gte=0), name="seller_order_nonnegative_total"),
                models.CheckConstraint(condition=(
                    models.Q(stage="PENDING", confirmed_at__isnull=True, ready_at__isnull=True, cancelled_at__isnull=True) |
                    models.Q(stage="CONFIRMED", confirmed_at__isnull=False, ready_at__isnull=True, cancelled_at__isnull=True) |
                    models.Q(stage="READY", confirmed_at__isnull=False, ready_at__isnull=False, cancelled_at__isnull=True) |
                    models.Q(stage="CANCELLED", cancelled_at__isnull=False)), name="seller_order_stage_evidence"),
            ]},
        ),
        migrations.AddField(model_name="orderitem", name="seller_order", field=models.ForeignKey(
            blank=True, editable=False, null=True, on_delete=django.db.models.deletion.RESTRICT, related_name="items", to="core_app.sellerorder")),
        migrations.AddField(model_name="orderitem", name="store_id_snapshot", field=models.PositiveBigIntegerField(blank=True, editable=False, null=True)),
        migrations.AddField(model_name="orderitem", name="store_name_snapshot", field=models.CharField(blank=True, default="", editable=False, max_length=255)),
        migrations.AddField(model_name="orderitem", name="product_name_snapshot", field=models.CharField(blank=True, default="", editable=False, max_length=255)),
        migrations.RunPython(protect_group_membership, unprotect_group_membership),
        migrations.RunPython(migrations.RunPython.noop, prevent_group_history_loss),
    ]
