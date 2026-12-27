import os
from decimal import Decimal
from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from core_app.models import Market, Category, Product, SellerProfile, SellerStore
from core_app.grants import provision_development_grant

class Command(BaseCommand):
    help = 'Create clearly labeled demonstration inventory in an explicitly opted-in development database.'

    def add_arguments(self, parser):
        parser.add_argument('--confirm-demo-database', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        if os.environ.get('DJANGO_ENV') != 'development' or not settings.DEBUG or not options['confirm_demo_database']:
            raise CommandError('Development DEBUG and --confirm-demo-database are required.')
        if Market.objects.exclude(name__startswith='[DEMO] ').exists() or Product.objects.exclude(name__startswith='[DEMO] ').exists():
            raise CommandError('Refusing to seed a database containing non-demo inventory.')
        _inventory()
        self.stdout.write(self.style.SUCCESS('Demo inventory ready: 3 markets, 6 stores, 48 products.'))




@transaction.atomic
def _inventory():
    if not ((settings.DJANGO_ENV == "development" and settings.DEBUG) or
            (settings.DJANGO_ENV == "test" and getattr(settings, "MD13_REHEARSAL", False))):
        raise CommandError("Synthetic inventory only")
    items = [('Tomatoes','Vegetables','18','kg'),('Okra','Vegetables','15','kg'),('Plantain','Fruit','12','kg'),('Pineapple','Fruit','9','kg'),('Red onions','Vegetables','22','kg'),('Rice','Grains','28','kg'),('Dried beans','Grains','24','kg'),('Groundnuts','Grains','32','kg')]
    markets = [('Accra','Greater Accra','Makola'),('Kumasi','Ashanti','Kejetia'),('Tema','Greater Accra','Community One')]
    if settings.DJANGO_ENV == "test":
        markets = [('Accra', 'Greater Accra', name) for name in ('Makola', 'Madina', 'Kaneshie')]
    for index, (city, region, market_name) in enumerate(markets):
        market, _ = Market.objects.get_or_create(name='[DEMO] '+market_name, city=city, defaults={'region':region,'country':'Ghana','country_ref_id':'GH'})
        for stall in range(2):
            username = f'md_demo_seller_{index}_{stall}'
            user, created = User.objects.get_or_create(username=username, defaults={'first_name':'Demo seller'})
            if created:
                user.set_unusable_password()
                user.save(update_fields=['password'])
                provision_development_grant(user, 'SELLER')
            elif user.has_usable_password():
                raise CommandError('Demo account collision.')
            seller, _ = SellerProfile.objects.get_or_create(user=user, defaults={'market':market,'stall_name':'Demo seller'})
            store, _ = SellerStore.objects.get_or_create(seller=seller, market=market, name=f'[DEMO] {city} produce {stall+1}')
            for n,(name,category,price,unit) in enumerate(items):
                cat,_ = Category.objects.get_or_create(name=category)
                Product.objects.get_or_create(seller=seller,store=store,name='[DEMO] '+name,defaults={'category':cat,'price':Decimal(price),'unit':unit,'available_qty':20+n,'featured':n%3==0,'discount_price':Decimal(price)-2 if n%3==1 else None,'made_in_ghana':True,'is_wholesale':n%4==0,'description':'Illustrative development inventory; not a real offer.'})
