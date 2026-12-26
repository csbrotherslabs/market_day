from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [('core_app', '0009_market_country_ref')]
    operations = [
        migrations.CreateModel(name='CatalogProduct', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('code', models.SlugField(max_length=80, unique=True)),
            ('name', models.CharField(max_length=255)),
            ('category', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='core_app.category')),
            ('unit', models.CharField(max_length=50)),
            ('aliases', models.CharField(blank=True, max_length=255)),
            ('image', models.ImageField(blank=True, upload_to='catalog/')),
            ('image_approved', models.BooleanField(default=False)),
            ('active', models.BooleanField(default=False)),
        ]),
        migrations.AddField(model_name='product', name='catalog', field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='offers', to='core_app.catalogproduct')),
    ]
