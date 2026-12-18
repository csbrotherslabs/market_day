from django.db import migrations, models
import django.db.models.deletion

def map_ghana(apps, schema_editor):
    Market = apps.get_model("core_app", "Market")
    Market.objects.using(schema_editor.connection.alias).filter(country__iexact="Ghana").update(country_ref_id="GH")
    Market.objects.using(schema_editor.connection.alias).filter(country__iexact="GH").update(country_ref_id="GH")

class Migration(migrations.Migration):
    dependencies = [("core_app", "0008_domain_foundation")]
    operations = [
        migrations.AddField(model_name="market", name="country_ref", field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="core_app.country")),
        migrations.RunPython(map_ghana, migrations.RunPython.noop),
    ]
