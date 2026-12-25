from django.core.management.base import BaseCommand
from django.conf import settings
from django.db import transaction
from django.utils.text import slugify
from core_app.models import CatalogProduct, Category, Product

GROUPS = {
    'Vegetables': 'Tomatoes|Okra|Red onions|White onions|Carrots|Cabbage|Garden eggs|Chilli pepper|Sweet pepper|Cucumber|Lettuce|Kontomire|Spinach|Ginger|Garlic',
    'Fruit': 'Plantain|Pineapple|Banana|Mango|Orange|Papaya|Watermelon|Avocado|Coconut|Lime|Lemon|Guava|Tangerine',
    'Grains': 'Rice|Dried beans|Groundnuts|Maize|Millet|Sorghum|Cowpeas|Soybeans|Fonio|Wheat|Bambara beans',
    'Roots and tubers': 'White yam|Water yam|Cassava|Cocoyam|Sweet potato|Irish potato',
    'Spices': 'Dried chilli|Black pepper|Cloves|Anise|Turmeric|Dried ginger|Dawadawa|Prekese',
    'Fish and meat': 'Fresh tilapia|Fresh catfish|Fresh mackerel|Dried anchovies|Smoked herring|Beef|Goat meat|Chicken|Pork',
    'Flours and staples': 'Gari|Maize flour|Cassava flour|Wheat flour|Rice flour|Tom brown|Agbelima',
}

class Command(BaseCommand):
    help = 'Seed starter catalog metadata; never overwrite existing catalog or seller prices.'

    @transaction.atomic
    def handle(self, *args, **options):
        for group, names in GROUPS.items():
            category, _ = Category.objects.get_or_create(name=group)
            for name in names.split('|'):
                item, _ = CatalogProduct.objects.get_or_create(code=slugify(name), defaults={
                    'name': name, 'category': category, 'unit': 'kg', 'active': True})
                # The metadata seed must never map real listings or historical order lines.
                if settings.DEBUG and settings.DJANGO_ENV == "development" and item.active and item.category_id == category.pk:
                    Product.objects.filter(catalog__isnull=True, name='[DEMO] '+name, unit=item.unit,
                        category=category, seller__user__username__startswith='md_demo_seller_',
                        seller__user__password__startswith='!', store__name__startswith='[DEMO] ',
                        orderitem__isnull=True).update(catalog=item)
        self.stdout.write(self.style.SUCCESS('Starter catalog seeded; demo offers linked where units match.'))

