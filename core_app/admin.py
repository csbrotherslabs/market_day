from django.contrib import admin
from .models import (
    AdminActionLog, Category, DeliveryAssignment, Dispute, DriverProfile,
    Market, Order, OrderItem, Product, Profile, QAProfile, QAReport,
    Rating, SellerProfile,
)

admin.site.register(Profile)
admin.site.register(Market)
admin.site.register(Category)
admin.site.register(SellerProfile)
admin.site.register(DriverProfile)
admin.site.register(QAProfile)
@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    exclude = ('image',)
    readonly_fields = ('catalog', 'name', 'unit', 'category')
admin.site.register(Order)
admin.site.register(OrderItem)
admin.site.register(QAReport)
admin.site.register(DeliveryAssignment)
admin.site.register(Dispute)
admin.site.register(AdminActionLog)
admin.site.register(Rating)

from .models import CatalogProduct
from django import forms
from PIL import Image

class CatalogProductForm(forms.ModelForm):
    class Meta:
        model = CatalogProduct
        fields = '__all__'

    def clean_image(self):
        image = self.cleaned_data.get('image')
        if 'image' in self.changed_data and image:
            try:
                if image.size > 40000:
                    raise ValueError('size')
                with Image.open(image) as decoded:
                    if decoded.format != 'WEBP' or decoded.size != (320, 320) or getattr(decoded, 'is_animated', False):
                        raise ValueError('format')
                    decoded.load()
            except (OSError, ValueError) as exc:
                raise forms.ValidationError('Use a static 320 × 320 WebP image under 40 KB.') from exc
            finally:
                image.seek(0)
        return image

    def clean(self):
        data = super().clean()
        if 'image' in self.changed_data:
            data['image_approved'] = False
        if data.get('image_approved') and not data.get('image'):
            self.add_error('image_approved', 'An image is required for approval.')
        return data

@admin.register(CatalogProduct)
class CatalogProductAdmin(admin.ModelAdmin):
    form = CatalogProductForm
    list_display = ('code', 'name', 'unit', 'active', 'image_approved')
    search_fields = ('code', 'name', 'aliases')
    list_filter = ('active', 'image_approved', 'category')
