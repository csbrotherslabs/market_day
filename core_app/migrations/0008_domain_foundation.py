from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

def seed(apps, schema_editor):
    db = schema_editor.connection.alias
    apps.get_model("core_app", "Currency").objects.using(db).get_or_create(code="GHS", defaults={"minor_units": 2})
    apps.get_model("core_app", "Country").objects.using(db).get_or_create(code="GH", defaults={"name": "Ghana", "currency_id": "GHS", "timezone": "Africa/Accra"})

class Migration(migrations.Migration):
    dependencies = [("core_app", "0007_alter_profile_role"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(name="Currency", fields=[
            ("code", models.CharField(max_length=3, primary_key=True, serialize=False)),
            ("minor_units", models.PositiveSmallIntegerField(default=2)),
        ]),
        migrations.CreateModel(name="Country", fields=[
            ("code", models.CharField(max_length=2, primary_key=True, serialize=False)),
            ("name", models.CharField(max_length=120)),
            ("timezone", models.CharField(max_length=64)),
            ("active", models.BooleanField(default=True)),
            ("currency", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="core_app.currency")),
        ]),
        migrations.CreateModel(name="AuditEvent", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("action", models.CharField(max_length=100)),
            ("target_type", models.CharField(max_length=100)),
            ("target_id", models.CharField(max_length=64)),
            ("correlation_id", models.UUIDField()),
            ("reason", models.CharField(blank=True, max_length=200)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("actor", models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
