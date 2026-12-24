from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import User
from core_app.account_forms import IdentityAdminCreationForm, IdentityAdminChangeForm
from .models import (
    AdminActionLog, Category, DeliveryAssignment, Dispute, DriverProfile,
    Market, Order, OrderItem, Product, Profile, QAProfile, QAReport,
    Rating, SellerProfile,
)

@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    readonly_fields = ("role", "verified_email", "email_verified_at", "session_generation")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        return (*self.readonly_fields, "user") if obj else self.readonly_fields

    def save_model(self, request, obj, form, change):
        if not change:
            return super().save_model(request, obj, form, change)
        # Avoid writing stale verification state or moving trust to another user.
        fields = {field.name for field in obj._meta.concrete_fields}
        changed = fields.intersection(form.changed_data) - set(self.readonly_fields) - {"user", "id"}
        if changed:
            obj.save(update_fields=changed)

admin.site.register(Market)
admin.site.register(Category)
class OwnedPersonnelProfileAdmin(admin.ModelAdmin):
    def get_readonly_fields(self, request, obj=None):
        return ("user",) if obj else ()

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(SellerProfile, OwnedPersonnelProfileAdmin)
admin.site.register(DriverProfile, OwnedPersonnelProfileAdmin)
admin.site.register(QAProfile, OwnedPersonnelProfileAdmin)
@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    exclude = ('image',)
    readonly_fields = ('catalog', 'name', 'unit', 'category', 'price', 'discount_price', 'price_revision', 'stock_revision', 'available_qty', 'seller', 'store')

    def save_model(self, request, obj, form, change):
        # Never write stale readonly price, stock, identity or ownership fields.
        fields = set(form.changed_data) & {'description', 'active', 'featured', 'promoted', 'is_wholesale', 'made_in_ghana'}
        if change and fields:
            obj.save(update_fields=fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    readonly_fields = ("status", "buyer", "market", "subtotal", "delivery_fee", "total", "checkout_key", "checkout_quote", "lifecycle_version", "lifecycle_revision")
    def save_model(self, request, obj, form, change):
        # Preserve the existing contact-edit path without rewriting stale status or quote terms.
        fields = set(form.changed_data) & {"delivery_address", "delivery_landmark", "delivery_phone"}
        if change and fields:
            obj.save(update_fields=[*fields, "updated_at"])

    def has_add_permission(self, request):
        return False
    def has_delete_permission(self, request, obj=None):
        return False

@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    readonly_fields = tuple(field.name for field in OrderItem._meta.fields)
    def has_add_permission(self, request):
        return False
    def has_delete_permission(self, request, obj=None):
        return False
@admin.register(QAReport)
class QAReportAdmin(admin.ModelAdmin):
    exclude = ("inspection_image",)
    readonly_fields = tuple(field.name for field in QAReport._meta.fields if field.name != "inspection_image")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

@admin.register(DeliveryAssignment)
class DeliveryAssignmentAdmin(admin.ModelAdmin):
    exclude = ("proof_image",)
    readonly_fields = tuple(field.name for field in DeliveryAssignment._meta.fields if field.name != "proof_image")
    def has_add_permission(self, request):
        return False
    def has_delete_permission(self, request, obj=None):
        return False

@admin.register(Dispute)
class DisputeAdmin(admin.ModelAdmin):
    readonly_fields = tuple(field.name for field in Dispute._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False



admin.site.register(AdminActionLog)
admin.site.register(Rating)

from .models import CatalogProduct
from django import forms
from PIL import Image
from core_app.utils.catalog_images import candidate_bytes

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
        from .measurements import RULES
        if data.get('unit') not in RULES:
            self.add_error('unit', 'Use kg, litre or piece.')
        if self.instance.pk:
            if 'code' in self.changed_data:
                self.add_error('code', 'Catalog codes are permanent identities.')
            if self.instance.offers.exists():
                for field in ('unit', 'category'):
                    if field in self.changed_data:
                        self.add_error(field, 'Cannot change measurement or category of an existing offer.')
        if 'image' in self.changed_data:
            data['image_approved'] = False
        if data.get('image_approved'):
            if not data.get('image'):
                self.add_error('image_approved', 'An image is required for approval.')
            elif 'image_approved' in self.changed_data:
                try:
                    candidate_bytes(self.instance)
                except ValueError as exc:
                    self.add_error('image_approved', str(exc))
        return data

@admin.register(CatalogProduct)
class CatalogProductAdmin(admin.ModelAdmin):
    form = CatalogProductForm
    list_display = ('code', 'name', 'unit', 'active', 'image_approved')
    search_fields = ('code', 'name', 'aliases')
    list_filter = ('active', 'image_approved', 'category')

    def has_delete_permission(self, request, obj=None):
        # Retire catalog identities instead of recycling codes.
        return False

    def get_object(self, request, object_id, from_field=None):
        if request.method == "POST":
            # Django's changeform transaction serializes identity edits against listing creation.
            queryset = self.get_queryset(request).select_for_update(of=("self",))
            field = queryset.model._meta.pk if from_field is None else queryset.model._meta.get_field(from_field)
            try:
                return queryset.get(**{field.name: field.to_python(object_id)})
            except (queryset.model.DoesNotExist, forms.ValidationError, ValueError):
                return None
        return super().get_object(request, object_id, from_field)



# Keep the standard Django user admin experience, with identity collision validation.
admin.site.unregister(User)


@admin.register(User)
class IdentityUserAdmin(UserAdmin):
    add_form = IdentityAdminCreationForm
    form = IdentityAdminChangeForm

    def has_add_permission(self, request):
        return request.user.is_superuser and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        # Account deletion would cascade into order and grant history.
        return False
