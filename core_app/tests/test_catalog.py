from decimal import Decimal
from django.test import SimpleTestCase
from core_app.models import CatalogProduct, Product

class CatalogTests(SimpleTestCase):
    def test_unapproved_image_hidden(self):
        catalog = CatalogProduct(pk=1, name='Tomatoes', unit='kg', image='catalog/tomatoes.webp')
        offer = Product(catalog=catalog, price=Decimal('18.00'), unit='kg')
        self.assertIsNone(offer.approved_image)
        catalog.image_approved = True
        self.assertEqual(offer.approved_image.name, 'catalog/tomatoes.webp')

    def test_shared_identity_independent_prices(self):
        catalog = CatalogProduct(pk=1, name='Tomatoes', unit='kg', image='catalog/tomatoes.webp', image_approved=True)
        first = Product(catalog=catalog, price=Decimal('18.00'))
        second = Product(catalog=catalog, price=Decimal('21.00'))
        self.assertEqual(first.approved_image.name, second.approved_image.name)
        self.assertNotEqual(first.price, second.price)
        self.assertIsNone(Product(image='legacy.webp').approved_image)

    def test_negative_discount_not_advertised(self):
        offer = Product(price=Decimal('18.00'), discount_price=Decimal('-1.00'))
        self.assertEqual(offer.discount_percentage, 0)
