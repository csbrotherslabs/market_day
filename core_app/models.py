from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone
from django.core.validators import MinValueValidator, MaxValueValidator
from decimal import Decimal
from uuid import uuid4
from core_app.measurements import offer_measurement, decimal_text
from core_app.utils.uploads import delivery_proof_image_path, profile_image_upload_path, qa_inspection_image_path, review_image_path, seller_product_image_path, seller_profile_image_path, seller_store_image_path

class Profile(models.Model):
    ROLE_CHOICES = [('BUYER','Buyer'),('SELLER','Seller'),('DRIVER','Driver'),('QA','QA Analyst'),('ERRAND','Errand personnel'),('SUPER_USER','Super User'),('ADMIN_STAFF','Admin Staff')]
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='BUYER')
    phone = models.CharField(max_length=30, blank=True)
    profile_image = models.ImageField(upload_to=profile_image_upload_path, blank=True, null=True)
    theme_preference = models.CharField(max_length=10, default='dark')
    is_verified = models.BooleanField(default=False)
    verified_email = models.EmailField(blank=True, default="")
    email_verified_at = models.DateTimeField(null=True, blank=True)
    session_generation = models.PositiveBigIntegerField(default=0)
    current_city = models.CharField(max_length=120, blank=True, null=True)
    current_region = models.CharField(max_length=120, blank=True, null=True)
    current_country = models.CharField(max_length=120, blank=True, null=True)
    current_latitude = models.DecimalField(max_digits=9, decimal_places=6, blank=True, null=True)
    current_longitude = models.DecimalField(max_digits=9, decimal_places=6, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

class Market(models.Model):
    country_ref = models.ForeignKey('Country', on_delete=models.PROTECT, null=True, blank=True)
    name=models.CharField(max_length=255); city=models.CharField(max_length=100); region=models.CharField(max_length=100); country=models.CharField(max_length=120, blank=True, default=''); description=models.TextField(blank=True); latitude=models.DecimalField(max_digits=9, decimal_places=6, blank=True, null=True); longitude=models.DecimalField(max_digits=9, decimal_places=6, blank=True, null=True); active=models.BooleanField(default=True); created_at=models.DateTimeField(auto_now_add=True)

class Category(models.Model):
    name=models.CharField(max_length=100, unique=True); active=models.BooleanField(default=True)

    def __str__(self):
        return self.name

class SellerProfile(models.Model):
    user=models.OneToOneField(User,on_delete=models.CASCADE); market=models.ForeignKey(Market,on_delete=models.SET_NULL,blank=True,null=True); stall_name=models.CharField(max_length=255,blank=True); stall_number=models.CharField(max_length=100,blank=True); description=models.TextField(blank=True); active=models.BooleanField(default=True); rating_avg=models.DecimalField(max_digits=3, decimal_places=2, default=0); seller_photo=models.ImageField(upload_to=seller_profile_image_path, blank=True, null=True); store_image=models.ImageField(upload_to=seller_store_image_path, blank=True, null=True)

class SellerStore(models.Model):
    TEMPLATE_CHOICES = [
        ('fresh_simple', 'Fresh & Simple'),
        ('boutique', 'Boutique'),
        ('story_impact', 'Story & Impact'),
        ('modern_market', 'Modern Market'),
        ('premium_showcase', 'Premium Showcase'),
        ('creative_unique', 'Creative & Unique'),
    ]

    seller=models.ForeignKey(SellerProfile,on_delete=models.CASCADE,related_name='stores')
    market=models.ForeignKey(Market,on_delete=models.SET_NULL,blank=True,null=True,related_name='seller_stores')
    name=models.CharField(max_length=255)
    stall_number=models.CharField(max_length=100,blank=True)
    description=models.TextField(blank=True)
    store_image=models.ImageField(upload_to=seller_store_image_path,blank=True,null=True)
    logo_image=models.ImageField(upload_to=seller_store_image_path,blank=True,null=True)
    template_key=models.CharField(max_length=40,choices=TEMPLATE_CHOICES,default='fresh_simple')
    template_data=models.JSONField(default=dict,blank=True)
    active=models.BooleanField(default=True)
    created_at=models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class DriverProfile(models.Model):
    available = models.BooleanField(default=True)
    user=models.OneToOneField(User,on_delete=models.CASCADE); vehicle_type=models.CharField(max_length=100,blank=True); license_id=models.CharField(max_length=100,blank=True); region=models.CharField(max_length=100,blank=True); active=models.BooleanField(default=True); rating_avg=models.DecimalField(max_digits=3, decimal_places=2, default=0)

class QAProfile(models.Model):
    user=models.OneToOneField(User,on_delete=models.CASCADE); region=models.CharField(max_length=100,blank=True); active=models.BooleanField(default=True)

class ErrandProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.PROTECT)
    active = models.BooleanField(default=True)


class CatalogProduct(models.Model):
    code = models.SlugField(max_length=80, unique=True)
    name = models.CharField(max_length=255)
    category = models.ForeignKey(Category, on_delete=models.PROTECT)
    unit = models.CharField(max_length=50)
    aliases = models.CharField(max_length=255, blank=True)
    image = models.ImageField(upload_to='catalog/', blank=True)
    image_approved = models.BooleanField(default=False)
    active = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(unit__in=("kg", "litre", "piece")), name="catalog_standard_unit"),
            models.CheckConstraint(condition=models.Q(image_approved=False) | ~models.Q(image=""), name="catalog_approved_image_reference"),
        ]

    def __str__(self):
        return self.name

class Product(models.Model):
    catalog = models.ForeignKey(CatalogProduct, null=True, blank=True, on_delete=models.PROTECT, related_name='offers')

    @property
    def approved_image(self):
        if self.catalog_id and self.catalog.image_approved and self.catalog.image:
            return self.catalog.image
        return None

    seller=models.ForeignKey(SellerProfile,on_delete=models.CASCADE,related_name='products'); store=models.ForeignKey(SellerStore,on_delete=models.SET_NULL,blank=True,null=True,related_name='products'); category=models.ForeignKey(Category,on_delete=models.SET_NULL,blank=True,null=True); name=models.CharField(max_length=255); description=models.TextField(blank=True); price=models.DecimalField(max_digits=10, decimal_places=2); unit=models.CharField(max_length=50, default='piece'); available_qty=models.DecimalField(max_digits=13, decimal_places=3, default=0, validators=[MinValueValidator(0), MaxValueValidator(Decimal("2147483647"))]); image=models.ImageField(upload_to=seller_product_image_path, blank=True, null=True); active=models.BooleanField(default=True); created_at=models.DateTimeField(auto_now_add=True)
    discount_price=models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    price_revision = models.PositiveBigIntegerField(default=0, editable=False)
    stock_revision = models.PositiveBigIntegerField(default=0, editable=False)
    featured=models.BooleanField(default=False)
    promoted=models.BooleanField(default=False)
    is_wholesale=models.BooleanField(default=False)
    made_in_ghana=models.BooleanField(default=False)

    @property
    def minimum_purchase(self):
        try:
            return decimal_text(offer_measurement(self).minimum)
        except ValueError:
            return ""

    @property
    def can_purchase(self):
        try:
            return self.price >= 0 and (not self.catalog_id or (self.catalog.active and self.catalog.category_id == self.category_id and self.category.active)) and self.available_qty >= offer_measurement(self).minimum
        except ValueError:
            return False

    @property
    def display_price(self):
        return self.discount_price if self.has_discount else self.price

    @property
    def has_discount(self):
        return self.discount_price is not None and 0 <= self.discount_price < self.price

    @property
    def discount_percentage(self):
        if self.discount_price is not None and self.price and 0 <= self.discount_price < self.price:
            return round(((self.price - self.discount_price) / self.price) * 100)
        return 0

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(available_qty__gte=0), name="product_stock_nonnegative"),
            models.CheckConstraint(condition=models.Q(available_qty__lte=Decimal("2147483647")), name="product_stock_upper_bound"),
            models.CheckConstraint(condition=models.Q(unit__in=("kg", "litre")) | models.Q(available_qty=models.functions.Floor("available_qty")), name="product_counted_stock_whole"),
            models.CheckConstraint(condition=models.Q(price__gte=0, price__lte=Decimal("99999999.99")), name="product_valid_price"),
            models.CheckConstraint(condition=models.Q(discount_price__isnull=True) | models.Q(discount_price__gte=0, discount_price__lt=models.F("price")), name="product_valid_discount"),
        ]


class OfferPriceEvent(models.Model):
    """Observed seller price changes, never reconstructed historical market prices."""
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="price_events")
    revision = models.PositiveBigIntegerField()
    actor_id_snapshot = models.PositiveBigIntegerField()
    seller_id_snapshot = models.PositiveBigIntegerField()
    store_id_snapshot = models.PositiveBigIntegerField(null=True, blank=True)
    market_id_snapshot = models.PositiveBigIntegerField(null=True, blank=True)
    catalog_code = models.CharField(max_length=80, blank=True)
    unit = models.CharField(max_length=50)
    currency = models.CharField(max_length=3, default="GHS")
    before_price = models.DecimalField(max_digits=10, decimal_places=2, null=True)
    before_discount = models.DecimalField(max_digits=10, decimal_places=2, null=True)
    after_price = models.DecimalField(max_digits=10, decimal_places=2)
    after_discount = models.DecimalField(max_digits=10, decimal_places=2, null=True)
    correlation_id = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def before_effective(self):
        return self.before_discount if self.before_discount is not None else self.before_price

    @property
    def after_effective(self):
        return self.after_discount if self.after_discount is not None else self.after_price

    class Meta:
        ordering = ("-revision",)
        constraints = [
            models.UniqueConstraint(fields=("product", "revision"), name="offer_price_event_revision"),
            models.CheckConstraint(condition=models.Q(currency="GHS"), name="offer_price_event_currency"),
            models.CheckConstraint(condition=models.Q(after_price__gte=0, after_price__lte=Decimal("99999999.99")), name="offer_event_after_price"),
            models.CheckConstraint(condition=models.Q(after_discount__isnull=True) | models.Q(after_discount__gte=0, after_discount__lt=models.F("after_price")), name="offer_event_after_discount"),
            models.CheckConstraint(condition=(
                models.Q(revision=0, before_price__isnull=True, before_discount__isnull=True) |
                (models.Q(revision__gt=0, before_price__isnull=False, before_price__gte=0, before_price__lte=Decimal("99999999.99")) &
                 (models.Q(before_discount__isnull=True) | models.Q(before_discount__gte=0, before_discount__lt=models.F("before_price"))) &
                 (~models.Q(before_price=models.F("after_price")) |
                  models.Q(before_discount__isnull=True, after_discount__isnull=False) |
                  models.Q(before_discount__isnull=False, after_discount__isnull=True) |
                  (models.Q(before_discount__isnull=False, after_discount__isnull=False) & ~models.Q(before_discount=models.F("after_discount")))))
            ), name="offer_event_valid_transition"),
        ]
        indexes = [
            models.Index(fields=("catalog_code", "unit", "market_id_snapshot", "-created_at"), name="offer_price_market_obs_idx"),
        ]

class CheckoutQuote(models.Model):
    """Versioned, observed quote terms; no payment or inventory reservation."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    buyer = models.ForeignKey(User, on_delete=models.CASCADE)
    fingerprint = models.CharField(max_length=64)
    snapshot = models.JSONField()
    cart_context = models.JSONField(null=True)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField()

    class Meta:
        indexes = [models.Index(fields=["buyer", "fingerprint", "-issued_at"], name="checkout_quote_lookup_idx")]
        constraints = [models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("issued_at")), name="checkout_quote_valid_window")]


class Order(models.Model):
    financial_version = models.PositiveSmallIntegerField(default=0, editable=False)
    destination_snapshot = models.JSONField(null=True, blank=True, editable=False)
    procurement_version = models.PositiveSmallIntegerField(default=0, editable=False)
    fulfillment_version = models.PositiveSmallIntegerField(default=0, editable=False)
    lifecycle_version = models.PositiveSmallIntegerField(default=0, editable=False)
    lifecycle_revision = models.PositiveBigIntegerField(default=0, editable=False)
    seller_decomposition_version = models.PositiveSmallIntegerField(default=0, editable=False)
    checkout_quote = models.OneToOneField(CheckoutQuote, null=True, blank=True, on_delete=models.RESTRICT, related_name="placed_order", editable=False)
    checkout_key = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    STATUS_CHOICES=[('CREATED','Created'),('SELLER_CONFIRMED','Seller Confirmed'),('QA_PENDING','QA Pending'),('QA_APPROVED','QA Approved'),('QA_PARTIAL','QA Partial'),('QA_REJECTED','QA Rejected'),('DRIVER_PENDING_ASSIGNMENT','Driver Pending Assignment'),('DRIVER_ASSIGNED','Driver Assigned'),('OUT_FOR_DELIVERY','Out For Delivery'),('DELIVERED','Delivered'),('CANCELLED','Cancelled'),('DISPUTED','Disputed')]
    buyer=models.ForeignKey(User,on_delete=models.CASCADE,related_name='buyer_orders'); market=models.ForeignKey(Market,on_delete=models.SET_NULL,blank=True,null=True); status=models.CharField(max_length=40,choices=STATUS_CHOICES,default='CREATED'); delivery_address=models.CharField(max_length=255); delivery_landmark=models.CharField(max_length=255,blank=True); delivery_phone=models.CharField(max_length=30); subtotal=models.DecimalField(max_digits=10, decimal_places=2, default=0); delivery_fee=models.DecimalField(max_digits=10, decimal_places=2, default=0); total=models.DecimalField(max_digits=10, decimal_places=2, default=0); created_at=models.DateTimeField(auto_now_add=True); updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(financial_version=0) | models.Q(financial_version=1, checkout_quote__isnull=False, market__isnull=False, lifecycle_version=1), name="md9_order_financial_version"), models.CheckConstraint(condition=models.Q(checkout_quote__isnull=True) | (
            models.Q(checkout_key__isnull=False) & models.Q(checkout_key=models.F("checkout_quote_id"))),
            name="order_checkout_quote_key_match"),
            models.CheckConstraint(condition=models.Q(seller_decomposition_version__in=(0, 1)), name="order_seller_decomposition_version"),
            models.CheckConstraint(condition=models.Q(lifecycle_version__in=(0, 1)), name="order_lifecycle_version"),
            models.CheckConstraint(condition=models.Q(procurement_version=0) | models.Q(procurement_version=1, lifecycle_version=1, seller_decomposition_version=1, market__isnull=False, checkout_quote__isnull=False, status__in=("CREATED", "SELLER_CONFIRMED", "QA_PENDING", "QA_APPROVED", "QA_PARTIAL", "QA_REJECTED", "DRIVER_PENDING_ASSIGNMENT", "DRIVER_ASSIGNED", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED", "DISPUTED")), name="procurement_versioned_order_gate"),
            models.CheckConstraint(condition=models.Q(fulfillment_version=0) | models.Q(fulfillment_version=1, procurement_version=1), name="md6_fulfillment_version_gate")]


class OrderTrackingEvent(models.Model):
    """Customer-safe status history; no fabricated backfill or private actor data."""
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="tracking_events")
    status = models.CharField(max_length=40, choices=Order.STATUS_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["order", "-created_at", "-id"], name="order_tracking_recent_idx")]


class OrderLifecycleEvent(models.Model):
    """Observed internal transition; never infer events for historical orders."""
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lifecycle_events")
    revision = models.PositiveBigIntegerField()
    from_status = models.CharField(max_length=40, blank=True)
    to_status = models.CharField(max_length=40, choices=Order.STATUS_CHOICES)
    action = models.CharField(max_length=32)
    actor_id_snapshot = models.PositiveBigIntegerField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["revision"]
        constraints = [models.UniqueConstraint(fields=["order", "revision"], name="order_lifecycle_event_revision")]


class OrderExceptionReview(models.Model):
    """Acknowledgment of an observed exception, not financial or fulfillment resolution."""
    event = models.OneToOneField(OrderLifecycleEvent, on_delete=models.CASCADE, related_name="review")
    reviewer_id_snapshot = models.PositiveBigIntegerField()
    notes = models.CharField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)


class SellerOrder(models.Model):
    """One seller's observed merchandise within a master checkout; not a settlement."""
    STAGES = [("PENDING", "Awaiting confirmation"), ("CONFIRMED", "Preparing"),
              ("READY", "Ready for QA"), ("CANCELLED", "Cancelled")]
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="seller_orders")
    seller = models.ForeignKey(SellerProfile, on_delete=models.PROTECT, related_name="seller_orders")
    subtotal = models.DecimalField(max_digits=10, decimal_places=2)
    stage = models.CharField(max_length=16, choices=STAGES, default="PENDING")
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["seller_id", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["order", "seller"], name="seller_order_unique_owner"),
            models.CheckConstraint(condition=models.Q(subtotal__gte=0), name="seller_order_nonnegative_total"),
            models.CheckConstraint(condition=(
                models.Q(stage="PENDING", confirmed_at__isnull=True, ready_at__isnull=True, cancelled_at__isnull=True) |
                models.Q(stage="CONFIRMED", confirmed_at__isnull=False, ready_at__isnull=True, cancelled_at__isnull=True) |
                models.Q(stage="READY", confirmed_at__isnull=False, ready_at__isnull=False, cancelled_at__isnull=True) |
                models.Q(stage="CANCELLED", cancelled_at__isnull=False)
            ), name="seller_order_stage_evidence"),
        ]


class OrderItem(models.Model):
    seller_order = models.ForeignKey(SellerOrder, null=True, blank=True, on_delete=models.RESTRICT, related_name="items", editable=False)
    store_id_snapshot = models.PositiveBigIntegerField(null=True, blank=True, editable=False)
    store_name_snapshot = models.CharField(max_length=255, blank=True, default="", editable=False)
    product_name_snapshot = models.CharField(max_length=255, blank=True, default="", editable=False)

    QA_CONDITIONS = [("PASS", "Acceptable"), ("PARTIAL", "Partly acceptable"), ("FAIL", "Unacceptable"), ("MISSING", "Unavailable")]
    qa_condition = models.CharField(max_length=12, choices=QA_CONDITIONS, blank=True, default="")
    unit_snapshot = models.CharField(max_length=50, blank=True, default="")
    reserved_qty = models.DecimalField(max_digits=13, decimal_places=3, default=0, validators=[MinValueValidator(0)])
    seller_stage = models.CharField(max_length=16, default="PENDING", choices=[("PENDING","Pending"),("CONFIRMED","Confirmed"),("READY","Ready")])

    order=models.ForeignKey(Order,on_delete=models.CASCADE,related_name='items'); product=models.ForeignKey(Product,on_delete=models.PROTECT); seller=models.ForeignKey(SellerProfile,on_delete=models.PROTECT); qty_requested=models.DecimalField(max_digits=13, decimal_places=3, default=1, validators=[MinValueValidator(0), MaxValueValidator(Decimal("2147483647"))]); qty_approved=models.DecimalField(max_digits=13, decimal_places=3, blank=True,null=True, validators=[MinValueValidator(0), MaxValueValidator(Decimal("2147483647"))]); unit_price=models.DecimalField(max_digits=10, decimal_places=2); line_total=models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(qty_requested__gte=0), name="order_requested_nonnegative"),
            models.CheckConstraint(condition=models.Q(qty_approved__gte=0) | models.Q(qty_approved__isnull=True), name="order_approved_nonnegative"),
            models.CheckConstraint(condition=models.Q(reserved_qty__gte=0) & models.Q(reserved_qty__lte=models.F("qty_requested")), name="order_valid_reservation"),
        ]


class StockMovement(models.Model):
    """Actual observed changes to available (unreserved) listing quantity."""
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="stock_movements")
    order_item = models.ForeignKey(OrderItem, on_delete=models.PROTECT, null=True, blank=True, related_name="stock_movements")
    revision = models.PositiveBigIntegerField()
    kind = models.CharField(max_length=16, choices=[(x, x) for x in ("OPENING", "ADJUSTMENT", "RESERVE", "RELEASE", "LEGACY_RELEASE")])
    before_qty = models.DecimalField(max_digits=13, decimal_places=3, null=True)
    after_qty = models.DecimalField(max_digits=13, decimal_places=3)
    unit = models.CharField(max_length=50)
    seller_id_snapshot = models.PositiveBigIntegerField()
    store_id_snapshot = models.PositiveBigIntegerField(null=True)
    market_id_snapshot = models.PositiveBigIntegerField(null=True)
    actor_id_snapshot = models.PositiveBigIntegerField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def delta(self):
        return None if self.before_qty is None else self.after_qty - self.before_qty

    class Meta:
        ordering = ("-revision",)
        constraints = [
            models.UniqueConstraint(fields=("product", "revision"), name="stock_movement_revision"),
            models.UniqueConstraint(fields=("order_item",), condition=models.Q(kind="RESERVE"), name="stock_one_reserve_per_item"),
            models.UniqueConstraint(fields=("order_item",), condition=models.Q(kind__in=("RELEASE", "LEGACY_RELEASE")), name="stock_one_release_per_item"),
            models.CheckConstraint(condition=models.Q(after_qty__gte=0, after_qty__lte=Decimal("2147483647")), name="stock_movement_after_bound"),
            models.CheckConstraint(condition=(
                models.Q(kind="OPENING", revision=0, before_qty__isnull=True, order_item__isnull=True) |
                (models.Q(revision__gt=0, before_qty__isnull=False, before_qty__gte=0, before_qty__lte=Decimal("2147483647")) &
                 ((models.Q(kind="ADJUSTMENT", order_item__isnull=True) & ~models.Q(before_qty=models.F("after_qty"))) |
                  models.Q(kind="RESERVE", order_item__isnull=False, before_qty__gt=models.F("after_qty")) |
                  models.Q(kind__in=("RELEASE", "LEGACY_RELEASE"), order_item__isnull=False, before_qty__lt=models.F("after_qty"))))
            ), name="stock_movement_transition"),
            models.CheckConstraint(condition=models.Q(unit__in=("kg", "litre")) |
                (models.Q(after_qty=models.functions.Floor("after_qty")) &
                 (models.Q(before_qty__isnull=True) | models.Q(before_qty=models.functions.Floor("before_qty")))), name="stock_movement_counted_whole"),
        ]


class QAReport(models.Model):
    packed_at = models.DateTimeField(null=True, blank=True)
    packed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="packed_qa_reports")
    RESULT_CHOICES=[('APPROVED','Approved'),('PARTIAL','Partial'),('REJECTED','Rejected')]
    order=models.OneToOneField(Order,on_delete=models.CASCADE); qa_user=models.ForeignKey(User,on_delete=models.CASCADE); result=models.CharField(max_length=20,choices=RESULT_CHOICES); notes=models.TextField(blank=True); inspection_image=models.ImageField(upload_to=qa_inspection_image_path, blank=True, null=True); created_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=(models.Q(packed_at__isnull=True, packed_by__isnull=True) |
                       models.Q(packed_at__isnull=False, packed_by__isnull=False, result="APPROVED")),
            name="qa_packing_requires_approval_and_actor",
        )]


class QAInspectionEvidence(models.Model):
    """Bounded private, sanitized pilot evidence; never served via public MEDIA_URL."""
    report = models.OneToOneField(QAReport, on_delete=models.CASCADE, related_name="private_evidence")
    image_webp = models.BinaryField(max_length=1048576, editable=False)


class DeliveryAssignment(models.Model):
    STATUS_CHOICES=[('ASSIGNED','Assigned'),('ACCEPTED','Accepted'),('DECLINED','Declined'),('COMPLETED','Completed'),('EXCEPTION','Exception')]
    HANDOFF_CHOICES=[("BUYER", "Buyer"), ("AUTHORIZED", "Authorized recipient")]
    dispatch_version = models.PositiveIntegerField(default=1)
    assigned_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    picked_up_at = models.DateTimeField(null=True, blank=True)
    handoff_recipient = models.CharField(max_length=12, choices=HANDOFF_CHOICES, blank=True, default="")
    order=models.OneToOneField(Order,on_delete=models.CASCADE); driver=models.ForeignKey(User,on_delete=models.CASCADE); assigned_by=models.ForeignKey(User,on_delete=models.SET_NULL,blank=True,null=True,related_name='driver_assignments_created'); status=models.CharField(max_length=20,choices=STATUS_CHOICES,default='ASSIGNED'); proof_image=models.ImageField(upload_to=delivery_proof_image_path, blank=True, null=True); delivered_at=models.DateTimeField(blank=True,null=True); created_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(handoff_recipient="") | models.Q(status="COMPLETED", delivered_at__isnull=False, handoff_recipient__in=("BUYER", "AUTHORIZED")),
            name="delivery_handoff_requires_completion",
        )]


class DeliveryEvidence(models.Model):
    """Private bounded proof for newly completed deliveries."""
    assignment = models.OneToOneField(DeliveryAssignment, on_delete=models.CASCADE, related_name="private_proof")
    image_webp = models.BinaryField(max_length=1048576, editable=False)


class DeliveryIncident(models.Model):
    KIND_CHOICES = [("DECLINED", "Declined"), ("EXCEPTION", "Delivery exception")]
    REASONS = [("UNAVAILABLE", "Unavailable"), ("VEHICLE", "Vehicle issue"), ("PACKAGE", "Package issue"),
               ("ADDRESS", "Address issue"), ("RECIPIENT", "Recipient unavailable"), ("OTHER", "Other")]
    assignment = models.ForeignKey(DeliveryAssignment, on_delete=models.CASCADE, related_name="incidents")
    driver = models.ForeignKey(User, on_delete=models.PROTECT, related_name="delivery_incidents")
    dispatch_version = models.PositiveIntegerField()
    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    reason = models.CharField(max_length=16, choices=REASONS)
    notes = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["assignment", "dispatch_version"], name="delivery_one_incident_per_dispatch")]
        indexes = [models.Index(fields=["driver", "-created_at"], name="driver_incident_recent_idx")]


class Dispute(models.Model):
    STATUS_CHOICES=[('OPEN','Open'),('IN_REVIEW','In Review'),('RESOLVED','Resolved'),('REJECTED','Rejected')]
    order=models.ForeignKey(Order,on_delete=models.CASCADE); opened_by=models.ForeignKey(User,on_delete=models.CASCADE); category=models.CharField(max_length=100); details=models.TextField(); status=models.CharField(max_length=20,choices=STATUS_CHOICES,default='OPEN'); resolution_notes=models.TextField(blank=True); created_at=models.DateTimeField(auto_now_add=True)

class AdminActionLog(models.Model):
    admin_user=models.ForeignKey(User,on_delete=models.CASCADE); action_type=models.CharField(max_length=100); target_type=models.CharField(max_length=100); target_id=models.PositiveIntegerField(); details=models.TextField(blank=True); created_at=models.DateTimeField(auto_now_add=True)

class Rating(models.Model):
    order=models.ForeignKey(Order,on_delete=models.CASCADE); buyer=models.ForeignKey(User,on_delete=models.CASCADE); seller=models.ForeignKey(SellerProfile,on_delete=models.SET_NULL,null=True,blank=True); driver=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='driver_ratings'); score=models.PositiveSmallIntegerField(default=5); comment=models.TextField(blank=True); created_at=models.DateTimeField(auto_now_add=True)

class Review(models.Model):
    reviewer=models.ForeignKey(User,on_delete=models.CASCADE); order=models.ForeignKey(Order,on_delete=models.SET_NULL,null=True,blank=True); seller=models.ForeignKey(SellerProfile,on_delete=models.SET_NULL,null=True,blank=True); driver=models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='driver_reviews'); rating=models.PositiveSmallIntegerField(default=5); comment=models.TextField(blank=True); review_image=models.ImageField(upload_to=review_image_path, blank=True, null=True); created_at=models.DateTimeField(auto_now_add=True)


class Currency(models.Model):
    code = models.CharField(max_length=3, primary_key=True)
    minor_units = models.PositiveSmallIntegerField(default=2)

class Country(models.Model):
    code = models.CharField(max_length=2, primary_key=True)
    name = models.CharField(max_length=120)
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT)
    timezone = models.CharField(max_length=64)
    active = models.BooleanField(default=True)

class AuditEvent(models.Model):
    actor = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=100)
    target_type = models.CharField(max_length=100)
    target_id = models.CharField(max_length=64)
    correlation_id = models.UUIDField()
    reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)





class IdentityKey(models.Model):
    """Database-maintained, globally unique username/email namespace.

    Auth user INSERT/UPDATE/DELETE triggers own this derived index. Application
    code must not create, update or delete claims independently.
    """
    key = models.CharField(max_length=254, primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")


class EmailChallenge(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    purpose = models.CharField(max_length=12, choices=[("verify", "Verify"), ("change", "Change")])
    target_email = models.EmailField()
    digest = models.CharField(max_length=64, unique=True)
    generation = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    consumed_at = models.DateTimeField(null=True, blank=True)


class AuthThrottle(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    window = models.DateTimeField(db_index=True)
    count = models.PositiveIntegerField(default=0)


class RecoveryRequest(models.Model):
    email = models.EmailField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)


class RoleGrant(models.Model):
    """Authoritative access assignment; Profile.role is a legacy display hint only."""
    ROLE_CHOICES = [*Profile.ROLE_CHOICES, ("DJANGO_ADMIN", "Technical administration"), ("PERSONNEL_REVIEWER", "Personnel reviewer"), ("STAFF_GOVERNOR", "Staff access governor")]
    SCOPE_CHOICES = [
        ("SELF", "Own account and orders"), ("OWNED", "Owned seller records"),
        ("ASSIGNED", "Assigned deliveries"), ("MARKET", "Explicit market"), ("COUNTRY", "Explicit country"), ("GLOBAL", "Explicit global capability"),
        ("LEGACY_REGION", "Migrated QA region"), ("LEGACY_OPS", "Existing operations remit"),
        ("PREVIEW", "Store design preview"), ("TECHNICAL", "Existing Django permissions"),
    ]
    STATUS_CHOICES = [("ACTIVE", "Active"), ("SUSPENDED", "Suspended"), ("REVOKED", "Revoked")]
    SOURCE_CHOICES = [("MIGRATED", "Legacy migration"), ("SELF_SERVICE", "Buyer account"),
                      ("DEVELOPMENT", "Development provisioning"), ("APPROVED", "Approved provisioning")]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="role_grants")
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    scope = models.CharField(max_length=20, choices=SCOPE_CHOICES)
    market = models.ForeignKey(Market, on_delete=models.PROTECT, null=True, blank=True)
    country = models.ForeignKey(Country, on_delete=models.PROTECT, null=True, blank=True)
    region = models.CharField(max_length=100, blank=True, default="")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="ACTIVE")
    source = models.CharField(max_length=14, choices=SOURCE_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=(
                models.Q(role="BUYER", scope="SELF") |
                models.Q(role="SELLER", scope="OWNED") |
                models.Q(role="DRIVER", scope="ASSIGNED") |
                models.Q(role="QA", scope__in=("MARKET", "LEGACY_REGION")) |
                models.Q(role="ERRAND", scope="MARKET") |
                models.Q(role="PERSONNEL_REVIEWER", scope="MARKET") |
                models.Q(role="ADMIN_STAFF", scope__in=("LEGACY_OPS", "MARKET", "COUNTRY", "GLOBAL")) |
                models.Q(role="STAFF_GOVERNOR", scope="GLOBAL") |
                models.Q(role="SUPER_USER", scope="PREVIEW") |
                models.Q(role="DJANGO_ADMIN", scope="TECHNICAL")
            ), name="role_grant_valid_role_scope"),
            models.CheckConstraint(condition=(
                models.Q(scope="MARKET", market__isnull=False, country__isnull=True, region="") |
                models.Q(scope="COUNTRY", market__isnull=True, country__isnull=False, region="") |
                (models.Q(scope="LEGACY_REGION", market__isnull=True, country__isnull=True) & ~models.Q(region="")) |
                (~models.Q(scope__in=("MARKET", "LEGACY_REGION", "COUNTRY")) & models.Q(market__isnull=True, country__isnull=True, region=""))
            ), name="role_grant_scope_parameters"),
            models.CheckConstraint(condition=(
                models.Q(status__in=("ACTIVE", "SUSPENDED"), revoked_at__isnull=True) |
                models.Q(status="REVOKED", revoked_at__isnull=False)
            ), name="role_grant_lifecycle"),
            models.CheckConstraint(condition=models.Q(source__in=("MIGRATED", "SELF_SERVICE", "DEVELOPMENT", "APPROVED")),
                                   name="role_grant_valid_source"),
            models.CheckConstraint(condition=~models.Q(source="SELF_SERVICE") | models.Q(role="BUYER"),
                                   name="role_grant_self_service_buyer_only"),
            models.CheckConstraint(condition=~models.Q(scope__in=("LEGACY_REGION","LEGACY_OPS","PREVIEW")) |
                                   models.Q(source__in=("MIGRATED","DEVELOPMENT")),
                                   name="role_grant_legacy_source"),
            models.CheckConstraint(condition=~models.Q(role__in=("PERSONNEL_REVIEWER","STAFF_GOVERNOR","ERRAND")) | models.Q(source__in=("DEVELOPMENT","APPROVED")),
                                   name="role_grant_reviewer_source"),
            models.UniqueConstraint(fields=["user", "role", "scope"], condition=models.Q(market__isnull=True, country__isnull=True, revoked_at__isnull=True),
                                    name="role_grant_unique_unscoped_live"),
            models.UniqueConstraint(fields=["user", "role", "country"], condition=models.Q(country__isnull=False, revoked_at__isnull=True), name="role_grant_unique_country_live"),
            models.UniqueConstraint(fields=["user", "role", "scope", "market"], condition=models.Q(market__isnull=False, revoked_at__isnull=True),
                                    name="role_grant_unique_market_live"),
        ]
        indexes = [models.Index(fields=["user", "role", "status"], name="role_grant_actor_lookup")]


class PersonnelApplication(models.Model):
    ROLES = [("SELLER", "Seller"), ("DRIVER", "Driver"), ("QA", "Quality assurance"), ("ADMIN_STAFF", "Operations staff"), ("ERRAND", "Errand personnel")]
    STATES = [(key, label) for key, label in (
        ("INVITED", "Invited"), ("SUBMITTED", "Awaiting review"), ("APPROVED", "Approved"),
        ("REJECTED", "Declined"), ("WITHDRAWN", "Withdrawn"))]
    REASONS = [("CHECKS_PASSED", "Eligibility checks completed"), ("INELIGIBLE", "Eligibility checks not met"),
               ("POLICY", "Policy review"), ("SAFETY", "Safety review"), ("REQUESTED", "Account holder request"),
               ("RESOLVED", "Review resolved")]
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="personnel_applications")
    market = models.ForeignKey(Market, on_delete=models.PROTECT)
    role = models.CharField(max_length=20, choices=ROLES)
    status = models.CharField(max_length=12, choices=STATES)
    verification_at = models.DateTimeField()
    invited_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    reviewed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reason = models.CharField(max_length=20, choices=REASONS, blank=True)
    grant = models.OneToOneField(RoleGrant, on_delete=models.PROTECT, null=True, blank=True, related_name="personnel_application")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=(
                models.Q(role__in=("SELLER", "DRIVER"), invited_by__isnull=True) |
                models.Q(role__in=("QA", "ADMIN_STAFF", "ERRAND"), invited_by__isnull=False)
            ), name="personnel_invitation_role"),
            models.CheckConstraint(condition=(
                models.Q(status__in=("INVITED", "SUBMITTED", "WITHDRAWN"), reviewed_by__isnull=True, reviewed_at__isnull=True, grant__isnull=True) |
                models.Q(status="REJECTED", reviewed_by__isnull=False, reviewed_at__isnull=False, grant__isnull=True) |
                models.Q(status="APPROVED", reviewed_by__isnull=False, reviewed_at__isnull=False, role="ADMIN_STAFF") |
                models.Q(status="APPROVED", reviewed_by__isnull=False, reviewed_at__isnull=False, role__in=("SELLER", "DRIVER", "QA", "ERRAND"), grant__isnull=False)
            ), name="personnel_decision_state"),
            models.UniqueConstraint(fields=["user", "role"], condition=models.Q(status__in=("INVITED", "SUBMITTED"), role__in=("SELLER", "DRIVER")), name="personnel_pending_commercial"),
            models.UniqueConstraint(fields=["user", "role", "market"], condition=models.Q(status__in=("INVITED", "SUBMITTED"), role__in=("QA", "ADMIN_STAFF", "ERRAND")), name="personnel_pending_market"),
        ]
        indexes = [models.Index(fields=["market", "status", "created_at"], name="personnel_review_queue")]


class OperationalCapability(models.Model):
    CODES = [(key, key.replace("_", " ").title()) for key in (
        "ORDER_READ", "ORDER_DISPATCH", "ORDER_CANCEL", "ORDER_DISPUTE",
        "EVIDENCE_READ", "CASE_READ", "CASE_DECIDE", "MARKET_READ",
        "PEOPLE_READ", "CATALOG_READ", "CATALOG_REVIEW", "AUDIT_READ", "PROCUREMENT_READ", "PROCUREMENT_ASSIGN", "PROCUREMENT_AUTHORIZE", "PROCUREMENT_VERIFY", "PROCUREMENT_EXCEPTION", "PROCUREMENT_RECEIVE", "QA_READ", "QA_ASSIGN", "QA_EXCEPTION_REVIEW", "LOCATION_MANAGE", "FINANCE_READ", "FINANCE_PREPARE", "FINANCE_REVIEW", "FINANCE_AUTHORIZE", "FINANCE_RECONCILE", "PRICE_COLLECT", "PRICE_VERIFY", "PRICE_PUBLISH", "PRICE_ADMIN")]
    grant = models.ForeignKey(RoleGrant, on_delete=models.PROTECT, related_name="capabilities")
    code = models.CharField(max_length=24, choices=CODES)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["grant", "code"], name="unique_operational_capability"),
            models.CheckConstraint(condition=models.Q(code__in=("ORDER_READ","ORDER_DISPATCH","ORDER_CANCEL","ORDER_DISPUTE","EVIDENCE_READ","CASE_READ","CASE_DECIDE","MARKET_READ","PEOPLE_READ","CATALOG_READ","CATALOG_REVIEW","AUDIT_READ","PROCUREMENT_READ","PROCUREMENT_ASSIGN","PROCUREMENT_AUTHORIZE","PROCUREMENT_VERIFY","PROCUREMENT_EXCEPTION","PROCUREMENT_RECEIVE","QA_READ","QA_ASSIGN","QA_EXCEPTION_REVIEW", "LOCATION_MANAGE", "FINANCE_READ", "FINANCE_PREPARE", "FINANCE_REVIEW", "FINANCE_AUTHORIZE", "FINANCE_RECONCILE", "PRICE_COLLECT", "PRICE_VERIFY", "PRICE_PUBLISH", "PRICE_ADMIN")), name="valid_operational_capability"),
        ]


class StaffMFA(models.Model):
    user = models.OneToOneField(User, on_delete=models.PROTECT)
    secret = models.TextField(blank=True, default="")
    pending_until = models.DateTimeField(null=True, blank=True)
    enabled_at = models.DateTimeField(null=True, blank=True)
    last_counter = models.BigIntegerField(default=-1)
    recovery_digests = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=(
            models.Q(secret="", enabled_at__isnull=True, pending_until__isnull=True) |
            (~models.Q(secret="") & models.Q(enabled_at__isnull=True, pending_until__isnull=False)) |
            (~models.Q(secret="") & models.Q(enabled_at__isnull=False, pending_until__isnull=True))
        ), name="staff_mfa_valid_state")]


class StaffAuthorityChange(models.Model):
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    proposed_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, related_name="+")
    proposal = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True)
    grant = models.ForeignKey(RoleGrant, on_delete=models.PROTECT, null=True, related_name="+")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~models.Q(proposed_by=models.F("user")), name="staff_proposal_no_self"),
            models.CheckConstraint(condition=(
                models.Q(approved_by__isnull=True, decided_at__isnull=True, grant__isnull=True) |
                (models.Q(approved_by__isnull=False, decided_at__isnull=False) &
                ~models.Q(approved_by=models.F("user")) & ~models.Q(approved_by=models.F("proposed_by")))
            ), name="staff_independent_decision"),
        ]


class ShoppingCart(models.Model):
    """Ephemeral, authenticated session cart; deleted with the session or owner."""
    session = models.OneToOneField("sessions.Session", on_delete=models.CASCADE, primary_key=True)
    buyer = models.ForeignKey(User, on_delete=models.CASCADE)
    items = models.JSONField(default=dict)
    revision = models.PositiveBigIntegerField(default=0)
    needs_reset = models.BooleanField(default=False)


class ProcurementTask(models.Model):
    """One planned collection per observed seller order; B has no spend authority."""
    STATES = [(x, x.title()) for x in ("PENDING", "ASSIGNED", "ACCEPTED")]
    seller_order = models.OneToOneField(SellerOrder, on_delete=models.PROTECT, related_name="procurement_task")
    status = models.CharField(max_length=16, choices=STATES, default="PENDING")
    revision = models.PositiveBigIntegerField(default=0, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(status__in=("PENDING", "ASSIGNED", "ACCEPTED")), name="procurement_b_task_status")]
        indexes = [models.Index(fields=["status", "id"], name="procurement_task_queue_idx")]


class ProcurementLine(models.Model):
    """Identity links to immutable MD4 line snapshots, never a second price/stock record."""
    task = models.ForeignKey(ProcurementTask, on_delete=models.PROTECT, related_name="lines")
    order_item = models.OneToOneField(OrderItem, on_delete=models.PROTECT, related_name="procurement_line")


class ProcurementAssignment(models.Model):
    """Retain attempts rather than overwriting personnel or assignment history."""
    STATES = [(x, x.title()) for x in ("ASSIGNED", "ACCEPTED", "DECLINED", "WITHDRAWN")]
    task = models.ForeignKey(ProcurementTask, on_delete=models.PROTECT, related_name="assignments")
    worker = models.ForeignKey(User, on_delete=models.PROTECT, related_name="procurement_assignments")
    assigned_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=16, choices=STATES, default="ASSIGNED")
    assigned_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["task"], condition=models.Q(closed_at__isnull=True), name="procurement_one_live_assignment"),
            models.CheckConstraint(condition=~models.Q(worker=models.F("assigned_by")), name="procurement_no_self_assignment"),
            models.CheckConstraint(condition=(
                models.Q(status="ASSIGNED", accepted_at__isnull=True, closed_at__isnull=True) |
                models.Q(status="ACCEPTED", accepted_at__isnull=False, closed_at__isnull=True) |
                models.Q(status="DECLINED", accepted_at__isnull=True, closed_at__isnull=False) |
                models.Q(status="WITHDRAWN", closed_at__isnull=False)
            ), name="procurement_assignment_state"),
        ]
        indexes = [models.Index(fields=["worker", "closed_at", "task"], name="procurement_worker_queue_idx")]


class ProcurementEvent(models.Model):
    """Append-only command evidence; idempotency key is scoped to the task."""
    ACTIONS = [(x, x.title()) for x in ("ASSIGN", "ACCEPT", "DECLINE", "WITHDRAW", "REASSIGN")]
    task = models.ForeignKey(ProcurementTask, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    assignment = models.ForeignKey(ProcurementAssignment, on_delete=models.PROTECT, related_name="events")
    key = models.UUIDField(editable=False)
    revision = models.PositiveBigIntegerField()
    action = models.CharField(max_length=16, choices=ACTIONS)
    from_status = models.CharField(max_length=16, choices=ProcurementTask.STATES)
    to_status = models.CharField(max_length=16, choices=ProcurementTask.STATES)
    payload_hash = models.CharField(max_length=64, editable=False)
    reason = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["task", "key"], name="procurement_command_key"),
            models.UniqueConstraint(fields=["task", "revision"], name="procurement_event_revision"),
            models.CheckConstraint(condition=models.Q(revision__gt=0), name="procurement_event_positive_revision"),
            models.CheckConstraint(condition=(
                models.Q(action="ASSIGN", from_status="PENDING", to_status="ASSIGNED") |
                models.Q(action="ACCEPT", from_status="ASSIGNED", to_status="ACCEPTED") |
                models.Q(action="DECLINE", from_status="ASSIGNED", to_status="PENDING") |
                models.Q(action="WITHDRAW", from_status__in=("ASSIGNED", "ACCEPTED"), to_status="PENDING") |
                models.Q(action="REASSIGN", from_status__in=("ASSIGNED", "ACCEPTED"), to_status="ASSIGNED")
            ), name="procurement_event_graph"),
        ]


class ProcurementAuthorization(models.Model):
    """Explicit synthetic purchase ceiling for one accepted assignment; never a payment."""
    assignment = models.OneToOneField(ProcurementAssignment, on_delete=models.PROTECT, related_name="authorization")
    approved_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    ceiling = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default="GHS")
    expires_at = models.DateTimeField()
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(ceiling__gt=0, currency="GHS"), name="procurement_authorization_terms"),
            models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("created_at")), name="procurement_authorization_expiry"),
        ]


class ProcurementAuthorizationRevocation(models.Model):
    authorization = models.OneToOneField(ProcurementAuthorization, on_delete=models.PROTECT, related_name="revocation")
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)


class ProcurementCommitment(models.Model):
    """Reserved synthetic expenditure ceiling before a receipt observation."""
    authorization = models.ForeignKey(ProcurementAuthorization, on_delete=models.PROTECT, related_name="commitments")
    worker = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="procurement_commitment_positive")]


class ProcurementReceipt(models.Model):
    commitment = models.OneToOneField(ProcurementCommitment, on_delete=models.PROTECT, related_name="receipt")
    task = models.ForeignKey(ProcurementTask, on_delete=models.PROTECT, related_name="receipts")
    submitted_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=80)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default="GHS")
    image_webp = models.BinaryField(editable=False)
    image_sha256 = models.CharField(max_length=64, unique=True, editable=False)
    payload_hash = models.CharField(max_length=64, editable=False)
    line_count = models.PositiveSmallIntegerField()
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["task", "reference"], name="procurement_task_receipt_reference"),
            models.CheckConstraint(condition=models.Q(amount__gt=0, currency="GHS", line_count__gte=1, line_count__lte=100), name="procurement_receipt_terms"),
        ]


class ProcurementReceiptLine(models.Model):
    receipt = models.ForeignKey(ProcurementReceipt, on_delete=models.PROTECT, related_name="lines")
    planned_line = models.ForeignKey(ProcurementLine, on_delete=models.PROTECT, related_name="receipt_lines")
    quantity = models.DecimalField(max_digits=13, decimal_places=3)
    unit = models.CharField(max_length=50)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["receipt", "planned_line"], name="procurement_receipt_line_unique"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0, unit_price__gte=0, amount__gte=0), name="procurement_receipt_line_values"),
        ]


class ProcurementReceiptReview(models.Model):
    receipt = models.OneToOneField(ProcurementReceipt, on_delete=models.PROTECT, related_name="review")
    reviewer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    decision = models.CharField(max_length=10, choices=[("VERIFIED", "Verified"), ("REJECTED", "Rejected")])
    reason = models.CharField(max_length=24, choices=[(v, v.title()) for v in ("MATCHED", "UNREADABLE", "MISMATCH", "DUPLICATE", "OTHER")])
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=(
            models.Q(decision="VERIFIED", reason="MATCHED") |
            models.Q(decision="REJECTED", reason__in=("UNREADABLE", "MISMATCH", "DUPLICATE", "OTHER"))
        ), name="procurement_receipt_review_decision")]


class ProcurementException(models.Model):
    """Reported discrepancy, not a purchase, adjustment or finding of physical fact."""
    KINDS = [(x, x.replace("_", " ").title()) for x in (
        "UNAVAILABLE", "SHORTAGE", "EXCESS", "DAMAGED", "WRONG_UNIT", "WRONG_ITEM",
        "PRICE_VARIANCE", "OVER_BUDGET", "MISSING_RECEIPT", "REJECTED_RECEIPT")]
    task = models.ForeignKey(ProcurementTask, on_delete=models.PROTECT, related_name="exceptions")
    assignment = models.ForeignKey(ProcurementAssignment, on_delete=models.PROTECT, related_name="exceptions")
    reported_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=20, choices=KINDS)
    line = models.ForeignKey(ProcurementLine, null=True, blank=True, on_delete=models.PROTECT)
    commitment = models.ForeignKey(ProcurementCommitment, null=True, blank=True, on_delete=models.PROTECT)
    observed_quantity = models.DecimalField(max_digits=13, decimal_places=3, null=True, blank=True)
    observed_unit = models.CharField(max_length=50, blank=True)
    observed_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(kind__in=[x for x in (
                "UNAVAILABLE", "SHORTAGE", "EXCESS", "DAMAGED", "WRONG_UNIT", "WRONG_ITEM",
                "PRICE_VARIANCE", "OVER_BUDGET", "MISSING_RECEIPT", "REJECTED_RECEIPT")]), name="procurement_exception_kind"),
            models.CheckConstraint(condition=models.Q(observed_quantity__isnull=True) | models.Q(observed_quantity__gte=0), name="procurement_exception_qty"),
            models.CheckConstraint(condition=models.Q(observed_amount__isnull=True) | models.Q(observed_amount__gte=0), name="procurement_exception_money"),
        ]


class ProcurementExceptionDecision(models.Model):
    case = models.OneToOneField(ProcurementException, on_delete=models.PROTECT, related_name="decision")
    reviewer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    outcome = models.CharField(max_length=20, choices=[("RESUME_ORIGINAL", "Resume original plan"), ("ESCALATE", "Escalate and retain hold")])
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(outcome__in=("RESUME_ORIGINAL", "ESCALATE")), name="procurement_exception_outcome")]


class ProcurementSubstitutionProposal(models.Model):
    """Nonbinding alternative terms. Consent never transfers stock or changes the quote."""
    case = models.OneToOneField(ProcurementException, on_delete=models.PROTECT, related_name="proposal")
    proposed_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    offer = models.ForeignKey(Product, on_delete=models.PROTECT)
    catalog = models.ForeignKey(CatalogProduct, on_delete=models.PROTECT)
    product_name = models.CharField(max_length=255)
    unit = models.CharField(max_length=50)
    quantity = models.DecimalField(max_digits=13, decimal_places=3)
    indicative_unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    indicative_total = models.DecimalField(max_digits=10, decimal_places=2)
    expires_at = models.DateTimeField()
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0, indicative_unit_price__gte=0, indicative_total__gte=0), name="procurement_proposal_terms"),
            models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("created_at")), name="procurement_proposal_expiry"),
        ]


class ProcurementSubstitutionResponse(models.Model):
    proposal = models.ForeignKey(ProcurementSubstitutionProposal, on_delete=models.PROTECT, related_name="responses")
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    party = models.CharField(max_length=6, choices=[("SELLER", "Seller"), ("BUYER", "Buyer")])
    accepted = models.BooleanField()
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["proposal", "party"], name="procurement_proposal_party"),
            models.CheckConstraint(condition=models.Q(party__in=("SELLER", "BUYER")), name="procurement_proposal_response_party"),
        ]


class ProcurementHandoff(models.Model):
    """Immutable exact original-line synthetic custody offer; receipt is not custody."""
    task = models.OneToOneField(ProcurementTask, on_delete=models.PROTECT, related_name="handoff")
    assignment = models.OneToOneField(ProcurementAssignment, on_delete=models.PROTECT, related_name="handoff")
    giver = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    line_count = models.PositiveSmallIntegerField()
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(line_count__gte=1, line_count__lte=100), name="procurement_handoff_line_count")]


class ProcurementHandoffLine(models.Model):
    handoff = models.ForeignKey(ProcurementHandoff, on_delete=models.PROTECT, related_name="lines")
    planned_line = models.OneToOneField(ProcurementLine, on_delete=models.PROTECT, related_name="handoff_line")
    quantity = models.DecimalField(max_digits=13, decimal_places=3)
    unit = models.CharField(max_length=50)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0, unit__in=("kg", "litre", "piece")), name="procurement_handoff_line_values")]


class ProcurementHandoffAcceptance(models.Model):
    handoff = models.OneToOneField(ProcurementHandoff, on_delete=models.PROTECT, related_name="acceptance")
    receiver = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)


class InspectionPlan(models.Model):
    """MD6 immutable checkout-time checklist snapshot; not a physical inspection."""
    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name="inspection_plan")
    policy_version = models.CharField(max_length=24, default="SYNTHETIC_V1")
    created_at = models.DateTimeField(auto_now_add=True)


class InspectionPlanLine(models.Model):
    plan = models.ForeignKey(InspectionPlan, on_delete=models.PROTECT, related_name="lines")
    order_item = models.OneToOneField(OrderItem, on_delete=models.PROTECT)
    catalog_code = models.CharField(max_length=100)
    unit = models.CharField(max_length=50)
    requested = models.DecimalField(max_digits=13, decimal_places=3)
    criteria = models.JSONField()
    policy_hash = models.CharField(max_length=64)


class InspectionAssignmentEvent(models.Model):
    """Append-only assignment, acceptance and withdrawal; latest event is projection."""
    plan = models.ForeignKey(InspectionPlan, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    worker = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    revision = models.PositiveBigIntegerField()
    action = models.CharField(max_length=12, choices=[(v,v.title()) for v in ("ASSIGN","ACCEPT","WITHDRAW")])
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("plan","revision"), name="md6_assignment_revision"),
            models.CheckConstraint(condition=models.Q(revision__gt=0, action__in=("ASSIGN","ACCEPT","WITHDRAW")), name="md6_assignment_event_valid"),
        ]


class InspectionSubmission(models.Model):
    plan = models.OneToOneField(InspectionPlan, on_delete=models.PROTECT, related_name="submission")
    assignment = models.OneToOneField(InspectionAssignmentEvent, on_delete=models.PROTECT)
    inspector = models.ForeignKey(User, on_delete=models.PROTECT)
    result = models.CharField(max_length=12, choices=QAReport.RESULT_CHOICES)
    notes = models.CharField(max_length=2000, blank=True)
    key = models.UUIDField(unique=True)
    payload_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)


class InspectionObservation(models.Model):
    submission = models.ForeignKey(InspectionSubmission, on_delete=models.PROTECT, related_name="observations")
    line = models.OneToOneField(InspectionPlanLine, on_delete=models.PROTECT)
    observed = models.DecimalField(max_digits=13, decimal_places=3)
    accepted = models.DecimalField(max_digits=13, decimal_places=3)
    condition = models.CharField(max_length=12, choices=OrderItem.QA_CONDITIONS)
    identity_ok = models.BooleanField()
    packaging_ok = models.BooleanField()

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(observed__gte=0, accepted__gte=0, accepted__lte=models.F("observed"), condition__in=("PASS","PARTIAL","MISSING","FAIL")), name="md6_observation_values")]


class QualityException(models.Model):
    """Retained hold on one non-passing original observation; never a release authorization."""
    REASONS = [(v, label) for v, label in (
        ("UNSPECIFIED", "No additional defect classification"),
        ("DAMAGE", "Observed product damage"),
        ("SUSPECTED_CONTAMINATION", "Suspected contamination"),
        ("OTHER", "Other observed condition"),
    )]
    observation = models.OneToOneField(InspectionObservation, on_delete=models.PROTECT, related_name="quality_exception")
    codes = models.JSONField()
    reason = models.CharField(max_length=32, choices=REASONS, default="UNSPECIFIED")
    created_at = models.DateTimeField(auto_now_add=True)


class QualityExceptionPhoto(models.Model):
    exception = models.OneToOneField(QualityException, on_delete=models.PROTECT, related_name="photo")
    image_webp = models.BinaryField(max_length=1048576, editable=False)
    sha256 = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)


class QualityExceptionReview(models.Model):
    DECISIONS = [("HOLD", "Continue hold"), ("REINSPECT", "Authorize independent reinspection")]
    exception = models.OneToOneField(QualityException, on_delete=models.PROTECT, related_name="review")
    reviewer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    inspector = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    decision = models.CharField(max_length=12, choices=DECISIONS)
    notes = models.CharField(max_length=2000)
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=(
            models.Q(decision="HOLD", inspector__isnull=True) |
            (models.Q(decision="REINSPECT", inspector__isnull=False) & ~models.Q(inspector=models.F("reviewer")))
        ), name="md6_review_decision_valid")]


class QualityReinspection(models.Model):
    """A later independent observation, not a replacement QA report or resolution."""
    review = models.OneToOneField(QualityExceptionReview, on_delete=models.PROTECT, related_name="reinspection")
    inspector = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    observed = models.DecimalField(max_digits=13, decimal_places=3)
    accepted = models.DecimalField(max_digits=13, decimal_places=3)
    condition = models.CharField(max_length=12, choices=OrderItem.QA_CONDITIONS)
    identity_ok = models.BooleanField()
    packaging_ok = models.BooleanField()
    reason = models.CharField(max_length=32, choices=QualityException.REASONS, default="UNSPECIFIED")
    codes = models.JSONField()
    notes = models.CharField(max_length=2000)
    key = models.UUIDField(unique=True)
    payload_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(
            observed__gte=0, accepted__gte=0, accepted__lte=models.F("observed"),
            condition__in=("PASS","PARTIAL","MISSING","FAIL")), name="md6_reinspection_values")]


class PackageManifest(models.Model):
    """An immutable, complete allocation draft; new revisions allowed only before sealing."""
    submission = models.ForeignKey(InspectionSubmission, on_delete=models.PROTECT, related_name="manifests")
    revision = models.PositiveIntegerField()
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    policy = models.CharField(max_length=32, default="SYNTHETIC_PACK_V1")
    key = models.UUIDField(unique=True)
    payload_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("submission","revision"),name="md6_manifest_revision"),
                       models.CheckConstraint(condition=models.Q(revision__gte=1,policy="SYNTHETIC_PACK_V1"),name="md6_manifest_policy")]


class FulfillmentPackage(models.Model):
    KINDS = [("BAG","Bag"),("BOX","Box"),("CONTAINER","Container")]
    manifest = models.ForeignKey(PackageManifest,on_delete=models.PROTECT,related_name="packages")
    position = models.PositiveSmallIntegerField()
    identifier = models.UUIDField(default=uuid4,unique=True,editable=False)
    kind = models.CharField(max_length=12,choices=KINDS)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("manifest","position"),name="md6_package_position"),
                       models.CheckConstraint(condition=models.Q(position__gte=1,position__lte=10,kind__in=("BAG","BOX","CONTAINER")),name="md6_package_kind")]


class PackageAllocation(models.Model):
    package = models.ForeignKey(FulfillmentPackage,on_delete=models.PROTECT,related_name="allocations")
    observation = models.ForeignKey(InspectionObservation,on_delete=models.PROTECT,related_name="package_allocations")
    unit = models.CharField(max_length=50)
    quantity = models.DecimalField(max_digits=13,decimal_places=3)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("package","observation"),name="md6_package_original_line"),
                       models.CheckConstraint(condition=models.Q(quantity__gt=0,unit__in=("kg","litre","piece")),name="md6_package_quantity")]


class PackageSeal(models.Model):
    package = models.OneToOneField(FulfillmentPackage,on_delete=models.PROTECT,related_name="seal")
    actor = models.ForeignKey(User,on_delete=models.PROTECT,related_name="+")
    seal_code = models.CharField(max_length=64,unique=True)
    contents_verified = models.BooleanField()
    condition_verified = models.BooleanField()
    sealed = models.BooleanField()
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints=[models.CheckConstraint(condition=models.Q(contents_verified=True,condition_verified=True,sealed=True),name="md6_seal_checks")]


class PackageRelease(models.Model):
    submission = models.OneToOneField(InspectionSubmission,on_delete=models.PROTECT,related_name="package_release")
    manifest = models.OneToOneField(PackageManifest,on_delete=models.PROTECT,related_name="release")
    actor = models.ForeignKey(User,on_delete=models.PROTECT,related_name="+")
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)


class CustodyDispatch(models.Model):
    """Retained assignment identity; never overwritten when a driver declines."""
    assignment = models.ForeignKey(DeliveryAssignment, on_delete=models.PROTECT, related_name="custody_dispatches")
    release = models.ForeignKey(PackageRelease, on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    driver = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    dispatcher = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    assigned_at = models.DateTimeField()
    key = models.UUIDField(unique=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["assignment", "version"], name="custody_dispatch_version")]


class CustodyDecision(models.Model):
    dispatch = models.OneToOneField(CustodyDispatch, on_delete=models.PROTECT, related_name="decision")
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    accepted = models.BooleanField()
    reason = models.CharField(max_length=16, blank=True)
    notes = models.CharField(max_length=500, blank=True)
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)


class CustodyOffer(models.Model):
    dispatch = models.OneToOneField(CustodyDispatch, on_delete=models.PROTECT, related_name="offer")
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    observations = models.JSONField()
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)


class CustodyReceipt(models.Model):
    dispatch = models.OneToOneField(CustodyDispatch, on_delete=models.PROTECT, related_name="receipt")
    offer = models.OneToOneField(CustodyOffer, on_delete=models.PROTECT)
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    observations = models.JSONField()
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)


class CustodyIssue(models.Model):
    REASONS = [(v, v.title()) for v in ("MISSING", "DAMAGED", "MISMATCH", "SEAL", "OTHER")]
    dispatch = models.OneToOneField(CustodyDispatch, on_delete=models.PROTECT, related_name="issue")
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    reason = models.CharField(max_length=16, choices=REASONS)
    package_identifier = models.UUIDField(null=True, blank=True)
    notes = models.CharField(max_length=500, blank=True)
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)


class GeoLocation(models.Model):
    """MD7 confirmed-location foundation; not a route, order address or GPS observation."""
    class Kind(models.TextChoices):
        BUYER = "BUYER", "Buyer address"
        STORE = "STORE", "Seller store"
        MARKET = "MARKET", "Market"
        COLLECTION = "COLLECTION", "Collection point"
        QA = "QA", "QA center"
        HUB = "HUB", "Distribution hub"

    class Source(models.TextChoices):
        PIN = "PIN", "Manually selected pin"
        GPS = "GPS", "Device location selected by user"
        SEARCH = "SEARCH", "Search result selected by user"

    kind = models.CharField(max_length=12, choices=Kind.choices)
    owner = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name="geo_locations")
    store = models.ForeignKey(SellerStore, on_delete=models.CASCADE, null=True, blank=True, related_name="geo_locations")
    market = models.ForeignKey(Market, on_delete=models.PROTECT, null=True, blank=True, related_name="geo_locations")
    country = models.ForeignKey(Country, on_delete=models.PROTECT)
    region = models.CharField(max_length=120, blank=True)
    district = models.CharField(max_length=120, blank=True)
    city = models.CharField(max_length=120, blank=True)
    community = models.CharField(max_length=120, blank=True)
    label = models.CharField(max_length=100)
    address = models.CharField(max_length=255, blank=True)
    landmark = models.CharField(max_length=255, blank=True)
    digital_address = models.CharField(max_length=40, blank=True)
    instructions = models.CharField(max_length=500, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    source = models.CharField(max_length=8, choices=Source.choices)
    # Accuracy is user/device reported, never proof of physical presence.
    accuracy_m = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    is_default = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=1)
    confirmed_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(is_default=False) | models.Q(kind="BUYER"), name="md7_default_buyer_only"),
            models.CheckConstraint(condition=models.Q(revision__gte=1), name="md7_location_revision_positive"),
            models.UniqueConstraint(fields=["owner"], condition=models.Q(kind="BUYER", is_default=True), name="md7_one_default_address"),
            models.CheckConstraint(condition=(
                models.Q(kind="BUYER", owner__isnull=False, store__isnull=True, market__isnull=True) |
                models.Q(kind="STORE", owner__isnull=True, store__isnull=False, market__isnull=True) |
                models.Q(kind__in=("MARKET", "COLLECTION", "QA", "HUB"), owner__isnull=True, store__isnull=True, market__isnull=False)
            ), name="md7_location_exact_scope"),
            models.CheckConstraint(condition=models.Q(latitude__gte=-90, latitude__lte=90, longitude__gte=-180, longitude__lte=180),
                                   name="md7_location_coordinate_bounds"),
            models.CheckConstraint(condition=models.Q(source__in=("PIN", "GPS", "SEARCH")) & (
                models.Q(accuracy_m__isnull=True) | models.Q(source="GPS", accuracy_m__gte=0, accuracy_m__lte=99999999)),
                name="md7_location_source_accuracy"),
            models.CheckConstraint(condition=~models.Q(label=""), name="md7_location_label_required"),
            models.UniqueConstraint(fields=["store"], condition=models.Q(kind="STORE"), name="md7_one_store_location"),
            models.UniqueConstraint(fields=["market"], condition=models.Q(kind="MARKET"), name="md7_one_market_location"),
        ]
        indexes = [
            models.Index(fields=["country", "kind", "latitude", "longitude"], name="md7_location_bbox_idx"),
            models.Index(fields=["owner", "kind"], name="md7_location_owner_idx"),
        ]


class DeliveryZone(models.Model):
    """Governed circular coverage area; versioned terms copied into checkout."""
    market = models.ForeignKey(Market, on_delete=models.PROTECT, related_name="delivery_zones")
    label = models.CharField(max_length=100)
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    radius_m = models.PositiveIntegerField()
    max_accuracy_m = models.PositiveIntegerField(default=100)
    active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(latitude__gte=-90, latitude__lte=90,
                longitude__gte=-180, longitude__lte=180), name="md7_zone_coordinate_bounds"),
            models.CheckConstraint(condition=models.Q(radius_m__gte=100, radius_m__lte=100000,
                max_accuracy_m__gte=1, max_accuracy_m__lte=1000, revision__gte=1), name="md7_zone_valid_limits"),
            models.CheckConstraint(condition=~models.Q(label=""), name="md7_zone_label_required"),
        ]
        indexes = [models.Index(fields=["market", "active"], name="md7_zone_market_active_idx")]


class MapUsageDay(models.Model):
    """Provider-attempt counters, never location, token or user information."""
    day = models.DateField()
    endpoint = models.CharField(max_length=24)
    attempts = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["day", "endpoint"], name="md7_usage_day_endpoint")]


class DriverDispatchCapacity(models.Model):
    """Driver-declared operating limits, not physical vehicle certification."""
    driver = models.OneToOneField(User, on_delete=models.PROTECT)
    max_orders = models.PositiveSmallIntegerField()
    max_packages = models.PositiveSmallIntegerField()
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(max_orders__gte=1, max_orders__lte=8,
            max_packages__gte=1, max_packages__lte=80, revision__gte=1), name="md7_driver_capacity_bounds")]


class DispatchRun(models.Model):
    """Immutable common-pickup dispatch batch; custody stays per order."""
    market = models.ForeignKey(Market, on_delete=models.PROTECT)
    driver = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    dispatcher = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    pickup = models.ForeignKey(GeoLocation, on_delete=models.PROTECT)
    pickup_revision = models.PositiveIntegerField()
    pickup_latitude = models.DecimalField(max_digits=9, decimal_places=6)
    pickup_longitude = models.DecimalField(max_digits=9, decimal_places=6)
    key = models.UUIDField(unique=True)
    request_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(pickup_revision__gte=1,
            pickup_latitude__gte=-90, pickup_latitude__lte=90, pickup_longitude__gte=-180,
            pickup_longitude__lte=180), name="md7_run_pickup_bounds")]


class DispatchJob(models.Model):
    """Exact immutable assignment-version membership, not a second assignment lifecycle."""
    run = models.ForeignKey(DispatchRun, on_delete=models.PROTECT, related_name="jobs")
    dispatch = models.OneToOneField(CustodyDispatch, on_delete=models.PROTECT, related_name="route_job")
    package_count = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(package_count__gte=1, package_count__lte=80),
            name="md7_job_package_bounds")]


class DispatchRouteRevision(models.Model):
    run = models.ForeignKey(DispatchRun, on_delete=models.PROTECT, related_name="routes")
    revision = models.PositiveIntegerField()
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    key = models.UUIDField(unique=True)
    # Job IDs only; destination points remain in immutable order snapshots.
    job_sequence = models.JSONField()
    distance_m = models.PositiveBigIntegerField()
    reason = models.CharField(max_length=16, choices=[("INITIAL","Initial"),("RECALCULATE","Recalculate"),("RECOVERY","Recovery")])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run","revision"], name="md7_route_revision_unique"),
            models.CheckConstraint(condition=models.Q(revision__gte=1, reason__in=("INITIAL","RECALCULATE","RECOVERY")),
                name="md7_route_revision_bounds")]


class DeliveryCommunication(models.Model):
    """Fixed, non-sensitive delivery coordination; exact custody version."""
    BUYER_CODES = (("READY", "I am ready to receive the order"), ("CONTACT_SUPPORT", "I need help with delivery"))
    DRIVER_CODES = (("ON_WAY", "I am on my way"), ("NEAR_LANDMARK", "I am near the delivery landmark"),
                    ("RECIPIENT_CHECK", "Please be ready to receive the order"), ("CONTACT_SUPPORT", "I need help with delivery"))
    dispatch = models.ForeignKey(CustodyDispatch, on_delete=models.PROTECT, related_name="communications")
    sender = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    role = models.CharField(max_length=6, choices=(("BUYER","Buyer"),("DRIVER","Driver")))
    code = models.CharField(max_length=20, choices=tuple(dict(BUYER_CODES + DRIVER_CODES).items()))
    key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=(
            models.Q(role="BUYER", code__in=("READY","CONTACT_SUPPORT")) |
            models.Q(role="DRIVER", code__in=("ON_WAY","NEAR_LANDMARK","RECIPIENT_CHECK","CONTACT_SUPPORT"))
        ), name="md7_communication_role_code")]
        indexes = [models.Index(fields=["dispatch","-created_at"], name="md7_communication_recent")]


class PhoneIdentityRequest(models.Model):
    """Staged, session-bound request; never itself evidence of phone ownership."""
    PURPOSES = [(v, v.title()) for v in ("REGISTER", "LINK", "CHANGE", "RECOVER", "LOGIN")]
    STATES = [(v, v.title()) for v in ("PENDING", "COMPLETED", "CANCELLED")]
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="+")
    purpose = models.CharField(max_length=8, choices=PURPOSES)
    state = models.CharField(max_length=9, choices=STATES, default="PENDING")
    phone_key = models.CharField(max_length=64, editable=False)
    payload = models.TextField(editable=False)
    session_key = models.CharField(max_length=64, editable=False)
    generation = models.PositiveBigIntegerField(null=True)
    expected_claim = models.ForeignKey("PhoneIdentity", null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    closed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=(
                models.Q(purpose__in=("REGISTER", "RECOVER", "LOGIN"), user__isnull=True, generation__isnull=True, expected_claim__isnull=True) |
                models.Q(purpose="LINK", user__isnull=False, generation__isnull=False, expected_claim__isnull=True) |
                models.Q(purpose="CHANGE", user__isnull=False, generation__isnull=False, expected_claim__isnull=False)
            ), name="md8_phone_request_scope"),
            models.CheckConstraint(condition=(
                (models.Q(state="PENDING", closed_at__isnull=True) & ~models.Q(payload="")) |
                models.Q(state__in=("COMPLETED", "CANCELLED"), closed_at__isnull=False, payload="")
            ), name="md8_phone_request_state"),
            models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("created_at")), name="md8_phone_request_expiry"),
            models.UniqueConstraint(fields=["session_key"], condition=models.Q(state="PENDING"), name="md8_phone_pending_session"),
        ]
        indexes = [models.Index(fields=["user", "state"], name="md8_phone_request_owner")]


class PhoneIdentity(models.Model):
    """Retained verified claim, independent of mutable Profile.phone."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="phone_identities")
    # Retired numbers are held until a separately governed recycling policy exists.
    phone_key = models.CharField(max_length=64, unique=True, editable=False)
    encrypted_phone = models.TextField(editable=False)
    request = models.OneToOneField(PhoneIdentityRequest, on_delete=models.PROTECT, related_name="claim")
    method = models.CharField(max_length=12, choices=[("SYNTHETIC", "Synthetic test"), ("MOCK_OTP", "Mock OTP")])
    revision = models.PositiveIntegerField()
    verified_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user"], condition=models.Q(revoked_at__isnull=True), name="md8_phone_one_current"),
            models.UniqueConstraint(fields=["user", "revision"], name="md8_phone_revision_unique"),
            models.CheckConstraint(condition=models.Q(revision__gte=1, method__in=("SYNTHETIC", "MOCK_OTP")) & ~models.Q(encrypted_phone=""), name="md8_phone_claim_valid"),
            models.CheckConstraint(condition=models.Q(revoked_at__isnull=True) | models.Q(revoked_at__gte=models.F("verified_at")), name="md8_phone_revoke_time"),
        ]


class PhoneOTPChallenge(models.Model):
    """Bounded mock proof, never a message body or plaintext credential."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    request = models.ForeignKey(PhoneIdentityRequest, on_delete=models.PROTECT, related_name="otp_challenges")
    sequence = models.PositiveSmallIntegerField()
    channel = models.CharField(max_length=8, choices=[("whatsapp", "WhatsApp"), ("sms", "SMS")])
    outcome = models.CharField(max_length=24, choices=[(v, v) for v in (
        "accepted", "retryable_rejection", "permanent_rejection", "unknown")])
    state = models.CharField(max_length=12, choices=[(v, v) for v in (
        "OPEN", "FAILED", "UNKNOWN", "CONSUMED", "SUPERSEDED", "LOCKED", "EXPIRED")])
    digest = models.CharField(max_length=64, editable=False)
    code_tag = models.CharField(max_length=64, editable=False)
    login_claim = models.ForeignKey(PhoneIdentity, null=True, on_delete=models.PROTECT, related_name="+")
    login_generation = models.PositiveBigIntegerField(null=True)
    failures = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(db_index=True)
    closed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["request", "sequence"], name="md8_otp_sequence"),
            models.UniqueConstraint(fields=["request", "code_tag"], name="md8_otp_no_reissue"),
            models.UniqueConstraint(fields=["request"], condition=models.Q(state="OPEN"), name="md8_otp_one_open"),
            models.CheckConstraint(condition=models.Q(sequence__gte=1, sequence__lte=3, failures__lte=5, channel__in=("whatsapp", "sms")), name="md8_otp_bounds"),
            models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("created_at")), name="md8_otp_expiry"),
            models.CheckConstraint(condition=(models.Q(login_claim__isnull=True, login_generation__isnull=True) |
                models.Q(login_claim__isnull=False, login_generation__isnull=False)), name="md8_otp_login_binding"),
            models.CheckConstraint(condition=(
                (models.Q(outcome="accepted", state="OPEN", closed_at__isnull=True, failures__lt=5) & ~models.Q(digest="")) |
                models.Q(outcome="accepted", state__in=("CONSUMED", "SUPERSEDED", "LOCKED", "EXPIRED"), closed_at__isnull=False, digest="") |
                models.Q(outcome__in=("retryable_rejection", "permanent_rejection"), state="FAILED", closed_at__isnull=False, digest="") |
                models.Q(outcome="unknown", state="UNKNOWN", closed_at__isnull=False, digest="")
            ), name="md8_otp_state"),
        ]


COMMUNICATION_CHANNELS = [("whatsapp", "WhatsApp"), ("sms", "SMS")]
COMMUNICATION_PURPOSES = [(v, v) for v in ("transactional", "support", "market_briefing", "marketing")]


class CommunicationTemplate(models.Model):
    """Immutable static copy and explicit synthetic approval, never customer input."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    code = models.CharField(max_length=40)
    version = models.PositiveIntegerField()
    channel = models.CharField(max_length=8, choices=COMMUNICATION_CHANNELS)
    purpose = models.CharField(max_length=20, choices=COMMUNICATION_PURPOSES)
    locale = models.CharField(max_length=12)
    body = models.CharField(max_length=320)
    state = models.CharField(max_length=10, choices=[("synthetic", "Synthetic approved"), ("paused", "Paused")])
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["code", "channel", "locale", "version"], name="md8_template_version"),
            models.CheckConstraint(condition=models.Q(version__gte=1, channel__in=("whatsapp", "sms"),
                purpose__in=("transactional", "support", "market_briefing", "marketing"),
                state__in=("synthetic", "paused")) & ~models.Q(body=""), name="md8_template_valid"),
        ]


class CommunicationConsent(models.Model):
    """Append-only, purpose/channel/claim-specific decision by account owner."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    claim = models.ForeignKey(PhoneIdentity, on_delete=models.PROTECT, related_name="+")
    channel = models.CharField(max_length=8, choices=COMMUNICATION_CHANNELS)
    purpose = models.CharField(max_length=20, choices=COMMUNICATION_PURPOSES)
    decision = models.CharField(max_length=7, choices=[("opt_in", "Opt in"), ("opt_out", "Opt out")])
    revision = models.PositiveIntegerField()
    policy_version = models.PositiveIntegerField()
    recorded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["claim", "channel", "purpose", "revision"], name="md8_consent_revision"),
            models.CheckConstraint(condition=models.Q(revision__gte=1, policy_version__gte=1,
                channel__in=("whatsapp", "sms"), purpose__in=("transactional", "support", "market_briefing", "marketing"),
                decision__in=("opt_in", "opt_out")), name="md8_consent_valid"),
        ]


class CommunicationOutbox(models.Model):
    """One logical message per committed event/claim/channel/purpose. No PII payload."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    event_key = models.UUIDField()
    claim = models.ForeignKey(PhoneIdentity, on_delete=models.PROTECT, related_name="+")
    template = models.ForeignKey(CommunicationTemplate, on_delete=models.PROTECT, related_name="+")
    consent = models.ForeignKey(CommunicationConsent, on_delete=models.PROTECT, related_name="+")
    channel = models.CharField(max_length=8, choices=COMMUNICATION_CHANNELS)
    purpose = models.CharField(max_length=20, choices=COMMUNICATION_PURPOSES)
    state = models.CharField(max_length=12, default="queued")
    attempts = models.PositiveSmallIntegerField(default=0)
    reason = models.CharField(max_length=24, default="")
    created_at = models.DateTimeField(default=timezone.now)
    next_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["event_key", "claim", "channel", "purpose"], name="md8_outbox_idempotency"),
            models.CheckConstraint(condition=models.Q(attempts__lte=3, channel__in=("whatsapp", "sms"),
                purpose__in=("transactional", "support", "market_briefing", "marketing"),
                state__in=("queued", "submitting", "accepted", "delivered", "read", "failed", "unknown", "expired", "cancelled"),
                expires_at__gt=models.F("created_at"), next_at__gte=models.F("created_at"),
                updated_at__gte=models.F("created_at"), reason__in=("", "policy", "expiry", "budget", "retryable",
                    "rejected", "retry_exhausted", "ambiguous", "delivery_failed")), name="md8_outbox_valid"),
        ]
        indexes = [models.Index(fields=["state", "next_at"], name="md8_outbox_due")]


class CommunicationAttempt(models.Model):
    """A durable reservation preceding submission; immutable terminal outcome."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    message = models.ForeignKey(CommunicationOutbox, on_delete=models.PROTECT, related_name="delivery_attempts")
    number = models.PositiveSmallIntegerField()
    provider = models.CharField(max_length=12, choices=[("mock_meta", "Mock Meta"), ("mock_sms", "Mock SMS")])
    reference = models.CharField(max_length=64, unique=True)
    outcome = models.CharField(max_length=24, default="reserved")
    reserved_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["message", "number"], name="md8_attempt_sequence"),
            models.UniqueConstraint(fields=["message"], condition=models.Q(outcome="reserved"), name="md8_attempt_one_reserved"),
            models.CheckConstraint(condition=models.Q(number__gte=1, number__lte=3, provider__in=("mock_meta", "mock_sms")) & (
                models.Q(outcome="reserved", finished_at__isnull=True) |
                models.Q(outcome__in=("accepted", "retryable_rejection", "permanent_rejection", "unknown", "cancelled"),
                         finished_at__isnull=False, finished_at__gte=models.F("reserved_at"))), name="md8_attempt_valid"),
        ]
        indexes = [models.Index(fields=["outcome", "reserved_at"], name="md8_attempt_stale")]


class CommunicationEvent(models.Model):
    """Verified mock provider observation. Raw request and signature never stored."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    provider = models.CharField(max_length=12)
    event_key = models.UUIDField()
    attempt = models.ForeignKey(CommunicationAttempt, on_delete=models.PROTECT, related_name="+")
    state = models.CharField(max_length=10)
    applied = models.BooleanField()
    signed_at = models.DateTimeField()
    payload_digest = models.CharField(max_length=64, editable=False)
    received_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "event_key"], name="md8_event_unique"),
            models.CheckConstraint(condition=models.Q(provider__in=("mock_meta", "mock_sms"),
                state__in=("accepted", "delivered", "read", "failed")), name="md8_event_valid"),
        ]


class MarketBriefingPreference(models.Model):
    """One explicitly selected Ghana market. Null is an opt-out, never inferred from GPS."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="briefing_preference")
    market = models.ForeignKey(Market, null=True, on_delete=models.PROTECT)
    updated_at = models.DateTimeField(default=timezone.now)


class MarketPriceBriefing(models.Model):
    """Immutable sampled range of actually observed, currently eligible seller offers."""
    market = models.ForeignKey(Market, on_delete=models.PROTECT)
    day = models.DateField()
    observed_from = models.DateTimeField()
    observed_until = models.DateTimeField()
    rows = models.JSONField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["market", "day"], name="md8_market_briefing_day"),
            models.CheckConstraint(condition=models.Q(observed_from__lt=models.F("observed_until"),
                observed_until__lte=models.F("created_at")), name="md8_briefing_window"),
        ]


class BusinessNotification(models.Model):
    """Opaque scoped notification intent created with original domain evidence."""
    KINDS = ("buyer_order", "buyer_delivery", "seller_order", "errand_assignment",
        "qa_assignment", "package_release", "driver_dispatch", "buyer_coordination",
        "driver_coordination", "seller_price", "market_briefing", "support_update", "finance_update", "price_digest")
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    recipient = models.ForeignKey(User, on_delete=models.PROTECT, related_name="business_notifications")
    kind = models.CharField(max_length=24, choices=[(v, v) for v in KINDS])
    source_id = models.PositiveBigIntegerField()
    observed_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now)
    processed_at = models.DateTimeField(null=True)
    outcome = models.CharField(max_length=12, default="pending")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["recipient", "kind", "source_id"], name="md8_business_notice_unique"),
            models.CheckConstraint(condition=models.Q(kind__in=("buyer_order", "buyer_delivery",
                "seller_order", "errand_assignment", "qa_assignment", "package_release",
                "driver_dispatch", "buyer_coordination", "driver_coordination", "seller_price",
                "market_briefing", "support_update", "finance_update", "price_digest"), source_id__gt=0, expires_at__gt=models.F("observed_at"),
                created_at__gte=models.F("observed_at")) & (
                models.Q(outcome="pending", processed_at__isnull=True) |
                models.Q(outcome__in=("in_app", "queued", "suppressed"), processed_at__isnull=False, processed_at__gte=models.F("created_at"))),
                name="md8_business_notice_state"),
        ]
        indexes = [models.Index(fields=["outcome", "created_at"], name="md8_business_notice_due"),
            models.Index(fields=["recipient", "-created_at"], name="md8_business_notice_inbox")]


class NotificationRead(models.Model):
    """Owner-only acknowledgement, never a provider delivery/read receipt."""
    notice = models.OneToOneField(BusinessNotification,on_delete=models.PROTECT,related_name="read_receipt")
    read_at = models.DateTimeField(default=timezone.now)


class CommunicationLanguage(models.Model):
    """Preference is not translation approval; English fallback is explicit."""
    user = models.OneToOneField(User,on_delete=models.CASCADE)
    locale = models.CharField(max_length=12,default="en")
    english_fallback = models.BooleanField(default=False)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(locale__in=("en","tw","ee","gaa","dag")),
            name="md8_language_choice")]


class SupportCase(models.Model):
    """Order-linked communication only, not a dispute, payment or refund decision."""
    CATEGORIES = [(v,label) for v,label in (("ORDER","Order question"),("QUALITY","Product quality"),
        ("DELIVERY","Delivery question"),("OTHER","Other order concern"))]
    STATES = [(v,label) for v,label in (("OPEN","Open"),("IN_REVIEW","In review"),
        ("ESCALATED","Escalated"),("RESOLVED","Resolved"))]
    id = models.UUIDField(primary_key=True,default=uuid4,editable=False)
    order = models.ForeignKey(Order,on_delete=models.PROTECT,related_name="support_cases")
    owner = models.ForeignKey(User,on_delete=models.PROTECT,related_name="support_cases")
    market = models.ForeignKey(Market,on_delete=models.PROTECT)
    category = models.CharField(max_length=12,choices=CATEGORIES)
    status = models.CharField(max_length=12,choices=STATES,default="OPEN")
    assignee = models.ForeignKey(User,null=True,on_delete=models.PROTECT,related_name="assigned_support_cases")
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["order"],condition=~models.Q(status="RESOLVED"),name="md8_one_active_support_case"),
            models.CheckConstraint(condition=models.Q(category__in=("ORDER","QUALITY","DELIVERY","OTHER"),
                revision__lte=100,updated_at__gte=models.F("created_at")) & (
                models.Q(status__in=("OPEN","ESCALATED"),assignee__isnull=True) |
                models.Q(status__in=("IN_REVIEW","RESOLVED"),assignee__isnull=False)),name="md8_support_case_state"),
        ]
        indexes = [models.Index(fields=["market","status","-updated_at"],name="md8_support_case_queue"),
                   models.Index(fields=["owner","-updated_at"],name="md8_support_case_owner")]


class SupportCaseEvent(models.Model):
    """Encrypted customer-visible conversation and immutable state transition evidence."""
    case = models.ForeignKey(SupportCase,on_delete=models.PROTECT,related_name="events")
    key = models.UUIDField(unique=True,editable=False)
    revision = models.PositiveIntegerField()
    actor = models.ForeignKey(User,on_delete=models.PROTECT,related_name="+")
    action = models.CharField(max_length=16)
    from_state = models.CharField(max_length=12)
    to_state = models.CharField(max_length=12)
    assignee = models.ForeignKey(User,null=True,on_delete=models.PROTECT,related_name="+")
    ciphertext = models.TextField(editable=False,blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["case","revision"],name="md8_support_event_revision"),
            models.CheckConstraint(condition=models.Q(revision__lte=100,action__in=("OPEN","CUSTOMER_MESSAGE",
                "TAKE","STAFF_REPLY","ESCALATE","RESOLVE","REOPEN"),to_state__in=("OPEN","IN_REVIEW","ESCALATED","RESOLVED"),
                from_state__in=("","OPEN","IN_REVIEW","ESCALATED","RESOLVED")) &
                (models.Q(action="TAKE",ciphertext="") | (~models.Q(action="TAKE") & ~models.Q(ciphertext=""))),
                name="md8_support_event_valid"),
        ]


class LumiInboundIntent(models.Model):
    """Signed synthetic intent metadata; not authentication or permission to act."""
    event_key = models.UUIDField(primary_key=True,editable=False)
    claim = models.ForeignKey(PhoneIdentity,on_delete=models.PROTECT,related_name="+")
    intent = models.CharField(max_length=16)
    payload_digest = models.CharField(max_length=64,editable=False)
    signed_at = models.DateTimeField()
    received_at = models.DateTimeField(default=timezone.now)
    disposition = models.CharField(max_length=16,default="PWA_REQUIRED")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(intent__in=("ORDER_STATUS","MARKET_PRICES","SUPPORT","OTHER"),
            disposition="PWA_REQUIRED"),name="md8_lumi_intent_valid")]


# MD9.B: synthetic accounting only. No live funds, historical backfill or wallet.
from core_app.payments.ledger_types import Code, Kind, Side, SHARED, SHARED_CODES, MAX_LINES
from core_app.payments.money import MAX_PESEWAS


class LedgerAccount(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    market = models.ForeignKey(Market, on_delete=models.PROTECT)
    code = models.CharField(max_length=32, choices=[(c.value, c.value) for c in Code])
    subject_ref = models.UUIDField(editable=False)
    currency = models.CharField(max_length=3, default="GHS", editable=False)
    synthetic = models.BooleanField(default=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["market", "code", "subject_ref", "currency"],
                                    name="md9_chart_account_unique"),
            models.CheckConstraint(condition=models.Q(currency="GHS", synthetic=True,
                code__in=tuple(c.value for c in Code)) & (
                    models.Q(code__in=tuple(sorted(c.value for c in SHARED_CODES)), subject_ref=SHARED) |
                    (~models.Q(code__in=tuple(sorted(c.value for c in SHARED_CODES))) &
                     ~models.Q(subject_ref=SHARED))), name="md9_chart_account_valid"),
        ]


class LedgerJournal(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    market = models.ForeignKey(Market, on_delete=models.PROTECT)
    kind = models.CharField(max_length=16, choices=[(k.value, k.value) for k in Kind])
    subject_ref = models.UUIDField(editable=False)
    idempotency_key = models.UUIDField(unique=True, editable=False)
    evidence_ref = models.UUIDField(unique=True, editable=False)
    fingerprint = models.CharField(max_length=64, editable=False)
    collection_channel = models.CharField(max_length=16, blank=True, default="", editable=False)
    currency = models.CharField(max_length=3, default="GHS", editable=False)
    synthetic = models.BooleanField(default=True, editable=False)
    total_minor = models.PositiveBigIntegerField(editable=False)
    line_count = models.PositiveSmallIntegerField(editable=False)
    source = models.ForeignKey("self", null=True, on_delete=models.PROTECT, related_name="allocations")
    reversal_of = models.OneToOneField("self", null=True, on_delete=models.PROTECT, related_name="reversal")
    prepared_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    reviewed_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    authorized_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    posted = models.BooleanField(default=False, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(currency="GHS", synthetic=True,
                total_minor__gte=1, total_minor__lte=MAX_PESEWAS, line_count__gte=2, line_count__lte=MAX_LINES) &
                ~models.Q(subject_ref=SHARED) & ~models.Q(idempotency_key=SHARED) &
                ~models.Q(evidence_ref=SHARED), name="md9_journal_amount_valid"),
            models.CheckConstraint(condition=~models.Q(prepared_by=models.F("reviewed_by")) &
                ~models.Q(prepared_by=models.F("authorized_by")) &
                ~models.Q(reviewed_by=models.F("authorized_by")), name="md9_journal_distinct_actors"),
            models.CheckConstraint(condition=(
                models.Q(kind="collection", source__isnull=True, reversal_of__isnull=True, collection_channel__in=("mobile_money","card","bank")) |
                models.Q(kind__in=("allocation", "refund", "settlement", "payout", "advance", "return"), source__isnull=False, reversal_of__isnull=True, collection_channel="") |
                models.Q(kind="reversal", source__isnull=True, reversal_of__isnull=False, collection_channel="")) &
                ~models.Q(source=models.F("id")) & ~models.Q(reversal_of=models.F("id")),
                name="md9_journal_kind_valid"),
        ]
        indexes = [models.Index(fields=["market", "posted", "created_at"], name="md9_journal_market_idx")]


class LedgerLine(models.Model):
    journal = models.ForeignKey(LedgerJournal, on_delete=models.PROTECT, related_name="lines")
    account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name="lines")
    side = models.CharField(max_length=1, choices=[(s.value, s.value) for s in Side])
    amount_minor = models.PositiveBigIntegerField(editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["journal", "account"], name="md9_line_account_once"),
            models.CheckConstraint(condition=models.Q(side__in=("D", "C"), amount_minor__gte=1,
                amount_minor__lte=MAX_PESEWAS), name="md9_line_valid"),
        ]


class PaymentIntent(models.Model):
    """Synthetic order-bound collection attempt; no payment credentials."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="payment_intents")
    amount_minor = models.PositiveBigIntegerField(editable=False)
    currency = models.CharField(max_length=3, default="GHS", editable=False)
    state = models.CharField(max_length=12, default="initiated", editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField(editable=False)
    journal = models.OneToOneField(LedgerJournal, null=True, on_delete=models.PROTECT, related_name="payment_intent")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(currency="GHS", amount_minor__gte=1,
                amount_minor__lte=MAX_PESEWAS, expires_at__gt=models.F("created_at"),
                state__in=("initiated","pending","uncertain","verified","failed","expired","cancelled")) &
                (models.Q(journal__isnull=True) | models.Q(state="verified")), name="md9_payment_intent_valid"),
            models.UniqueConstraint(fields=["order"], condition=models.Q(state__in=("initiated","pending","uncertain","verified")),
                                    name="md9_one_active_payment"),
        ]


class MockCollection(models.Model):
    """Durable independent synthetic provider book; not a live PSP transaction."""
    intent = models.OneToOneField(PaymentIntent, primary_key=True, on_delete=models.PROTECT, related_name="mock_collection")
    reference = models.CharField(max_length=40, unique=True, editable=False)
    network = models.CharField(max_length=10, editable=False)
    amount_minor = models.PositiveBigIntegerField(editable=False)
    currency = models.CharField(max_length=3, default="GHS", editable=False)
    status = models.CharField(max_length=12, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(currency="GHS", amount_minor__gte=1,
            amount_minor__lte=MAX_PESEWAS, network__in=("MTN","TELECEL","AT"),
            status__in=("pending","unknown","succeeded","failed")), name="md9_mock_collection_valid")]


class PaymentCallback(models.Model):
    """Authenticated callback evidence, no raw body, secret or contact details."""
    event_key = models.UUIDField(primary_key=True, editable=False)
    intent = models.ForeignKey(PaymentIntent, on_delete=models.PROTECT, related_name="callbacks")
    digest = models.CharField(max_length=64, editable=False)
    status = models.CharField(max_length=12, editable=False)
    signed_at = models.DateTimeField(editable=False)
    received_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(status__in=("pending","unknown","succeeded","failed")),
                                              name="md9_callback_status")]


class FinancialAdjustment(models.Model):
    """Retained order exception, evidence and separate financial approval projection."""
    KINDS = ("cancellation", "qa", "dispute", "price_variance", "substitution")
    STATES = ("requested", "prepared", "reviewed", "approved", "submitted", "uncertain",
              "confirmed", "failed", "rejected", "closed")
    ACTIVE = ("requested", "prepared", "reviewed", "approved", "submitted", "uncertain", "failed")
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    key = models.UUIDField(unique=True, editable=False)
    intent = models.ForeignKey(PaymentIntent, on_delete=models.PROTECT, related_name="adjustments")
    kind = models.CharField(max_length=20, choices=[(x,x) for x in KINDS], editable=False)
    state = models.CharField(max_length=12, choices=[(x,x) for x in STATES], default="requested", editable=False)
    requester = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    observation = models.ForeignKey(InspectionObservation, null=True, on_delete=models.PROTECT, related_name="+")
    procurement_case = models.ForeignKey(ProcurementException, null=True, on_delete=models.PROTECT, related_name="+")
    proposal = models.ForeignKey(ProcurementSubstitutionProposal, null=True, on_delete=models.PROTECT, related_name="+")
    amount_minor = models.PositiveBigIntegerField(editable=False)
    indicative_delta_minor = models.BigIntegerField(default=0, editable=False)
    prepared_by = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="+")
    reviewed_by = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="+")
    authorized_by = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="+")
    prepared_at = models.DateTimeField(null=True, editable=False)
    reviewed_at = models.DateTimeField(null=True, editable=False)
    authorized_at = models.DateTimeField(null=True, editable=False)
    journal = models.OneToOneField(LedgerJournal, null=True, on_delete=models.PROTECT, related_name="refund_adjustment")
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(kind__in=("cancellation","qa","dispute","price_variance","substitution"), state__in=("requested","prepared","reviewed","approved","submitted","uncertain","confirmed","failed","rejected","closed"),
                amount_minor__lte=MAX_PESEWAS, indicative_delta_minor__gte=-MAX_PESEWAS,
                indicative_delta_minor__lte=MAX_PESEWAS) & ~models.Q(key=SHARED), name="md9_adjustment_values"),
            models.CheckConstraint(condition=(
                models.Q(kind="cancellation", observation__isnull=True, procurement_case__isnull=True, proposal__isnull=True, amount_minor__gt=0, indicative_delta_minor=0) |
                models.Q(kind="qa", observation__isnull=False, procurement_case__isnull=True, proposal__isnull=True, amount_minor__gt=0, indicative_delta_minor=0) |
                models.Q(kind="dispute", observation__isnull=True, procurement_case__isnull=True, proposal__isnull=True, amount_minor=0, indicative_delta_minor=0) |
                models.Q(kind="price_variance", observation__isnull=True, procurement_case__isnull=False, proposal__isnull=True, amount_minor=0) |
                models.Q(kind="substitution", observation__isnull=True, procurement_case__isnull=True, proposal__isnull=False, amount_minor=0)
            ), name="md9_adjustment_evidence_shape"),
            models.CheckConstraint(condition=(models.Q(state="confirmed", journal__isnull=False) |
                (~models.Q(state="confirmed") & models.Q(journal__isnull=True))), name="md9_refund_journal_state"),
            models.UniqueConstraint(fields=["intent"], condition=models.Q(state__in=("requested","prepared","reviewed","approved","submitted","uncertain","failed")), name="md9_one_active_adjustment"),
            models.UniqueConstraint(fields=["observation"], condition=models.Q(kind="qa", state__in=("requested","prepared","reviewed","approved","submitted","uncertain","failed","confirmed")), name="md9_one_qa_refund"),
        ]


class MockRefund(models.Model):
    """Durable synthetic provider book, strictly linked to the original collection."""
    adjustment = models.OneToOneField(FinancialAdjustment, primary_key=True, on_delete=models.PROTECT, related_name="mock_refund")
    reference = models.CharField(max_length=44, unique=True, editable=False)
    collection_reference = models.CharField(max_length=40, editable=False)
    amount_minor = models.PositiveBigIntegerField(editable=False)
    currency = models.CharField(max_length=3, default="GHS", editable=False)
    status = models.CharField(max_length=12, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(currency="GHS", amount_minor__gte=1,
            amount_minor__lte=MAX_PESEWAS, status__in=("pending","unknown","succeeded","failed")), name="md9_mock_refund_values")]


class SettlementPolicy(models.Model):
    """Explicit synthetic policy only; never an activated commercial rate."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    market = models.ForeignKey(Market, on_delete=models.PROTECT)
    revision = models.PositiveIntegerField()
    commission_bps = models.PositiveSmallIntegerField()
    errand_minor = models.PositiveBigIntegerField()
    driver_minor = models.PositiveBigIntegerField()
    prepared_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    reviewed_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    authorized_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["market","revision"],name="md9_policy_revision"),
            models.CheckConstraint(condition=models.Q(revision__gt=0, commission_bps__lte=10000,
                errand_minor__lte=MAX_PESEWAS,driver_minor__lte=MAX_PESEWAS) &
                ~models.Q(prepared_by=models.F("reviewed_by")) & ~models.Q(prepared_by=models.F("authorized_by")) &
                ~models.Q(reviewed_by=models.F("authorized_by")),name="md9_policy_terms"),
        ]


class PayoutDestination(models.Model):
    """Opaque mock-only destination; no phone, account number, credential or live PSP token."""
    id = models.UUIDField(primary_key=True,default=uuid4,editable=False)
    market = models.ForeignKey(Market,on_delete=models.PROTECT)
    beneficiary = models.ForeignKey(User,on_delete=models.PROTECT,related_name="+")
    role = models.CharField(max_length=8)
    verified_by = models.ForeignKey(User,on_delete=models.PROTECT,related_name="+")
    created_at = models.DateTimeField(default=timezone.now,editable=False)
    revoked_at = models.DateTimeField(null=True)
    revoked_by = models.ForeignKey(User,null=True,on_delete=models.PROTECT,related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["market","beneficiary","role"],condition=models.Q(revoked_at__isnull=True),name="md9_active_mock_destination"),
            models.CheckConstraint(condition=models.Q(role__in=("seller","errand","driver")) &
                ~models.Q(beneficiary=models.F("verified_by")) &
                (models.Q(revoked_at__isnull=True,revoked_by__isnull=True)|models.Q(revoked_at__isnull=False,revoked_by__isnull=False)),name="md9_destination_terms"),
        ]


class SettlementBatch(models.Model):
    """One immutable original-order allocation or procurement advance/return instruction."""
    id = models.UUIDField(primary_key=True,default=uuid4,editable=False)
    key = models.UUIDField(unique=True,editable=False)
    intent = models.ForeignKey(PaymentIntent,on_delete=models.PROTECT,related_name="settlement_batches")
    policy = models.ForeignKey(SettlementPolicy,on_delete=models.PROTECT)
    purpose = models.CharField(max_length=12)
    authorization = models.ForeignKey(ProcurementAuthorization,null=True,on_delete=models.PROTECT)
    state = models.CharField(max_length=12,default="prepared")
    total_minor = models.PositiveBigIntegerField()
    line_count = models.PositiveSmallIntegerField()
    prepared_by = models.ForeignKey(User,on_delete=models.PROTECT,related_name="+")
    reviewed_by = models.ForeignKey(User,null=True,on_delete=models.PROTECT,related_name="+")
    authorized_by = models.ForeignKey(User,null=True,on_delete=models.PROTECT,related_name="+")
    created_at = models.DateTimeField(default=timezone.now,editable=False)
    reviewed_at = models.DateTimeField(null=True)
    authorized_at = models.DateTimeField(null=True)
    journal = models.OneToOneField(LedgerJournal,null=True,on_delete=models.PROTECT,related_name="settlement_batch")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["intent"],condition=models.Q(purpose="settlement"),name="md9_one_order_settlement"),
            models.UniqueConstraint(fields=["authorization","purpose"],condition=models.Q(authorization__isnull=False),name="md9_one_procurement_transfer"),
            models.CheckConstraint(condition=models.Q(state__in=("prepared","reviewed","approved","posted","rejected"),
                total_minor__gte=1,total_minor__lte=MAX_PESEWAS,line_count__gte=1,line_count__lte=100) &
                (models.Q(purpose="settlement",authorization__isnull=True)|models.Q(purpose__in=("advance","return"),authorization__isnull=False)) &
                (models.Q(state="posted",purpose="settlement",journal__isnull=False)|models.Q(journal__isnull=True)&~models.Q(state="posted")),name="md9_batch_terms"),
        ]


class SettlementLine(models.Model):
    """Exact immutable obligation or non-disbursable accounting offset."""
    id = models.UUIDField(primary_key=True,default=uuid4,editable=False)
    batch = models.ForeignKey(SettlementBatch,on_delete=models.PROTECT,related_name="lines")
    kind = models.CharField(max_length=16)
    beneficiary = models.ForeignKey(User,null=True,on_delete=models.PROTECT,related_name="+")
    destination = models.ForeignKey(PayoutDestination,null=True,on_delete=models.PROTECT)
    seller_order = models.ForeignKey(SellerOrder,null=True,on_delete=models.PROTECT)
    authorization = models.ForeignKey(ProcurementAuthorization,null=True,on_delete=models.PROTECT)
    delivery = models.ForeignKey(DeliveryAssignment,null=True,on_delete=models.PROTECT)
    amount_minor = models.PositiveBigIntegerField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(kind__in=("seller","reimbursement","errand","driver","fee","offset","advance","return"),
                amount_minor__gte=1,amount_minor__lte=MAX_PESEWAS) &
                (models.Q(kind__in=("fee","offset"),destination__isnull=True,beneficiary__isnull=True)|
                 ~models.Q(kind__in=("fee","offset"))&models.Q(destination__isnull=False,beneficiary__isnull=False)),name="md9_settlement_line_terms"),
            models.UniqueConstraint(fields=["batch","kind","seller_order"],condition=models.Q(seller_order__isnull=False),name="md9_settlement_seller_once"),
            models.UniqueConstraint(fields=["batch","kind","authorization"],condition=models.Q(authorization__isnull=False),name="md9_settlement_auth_once"),
            models.UniqueConstraint(fields=["batch","kind","delivery"],condition=models.Q(delivery__isnull=False),name="md9_settlement_delivery_once"),
        ]


class MockDisbursement(models.Model):
    line = models.OneToOneField(SettlementLine,primary_key=True,on_delete=models.PROTECT,related_name="transfer")
    reference = models.CharField(max_length=48,unique=True)
    destination_ref = models.UUIDField()
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3,default="GHS")
    status = models.CharField(max_length=12)
    created_at = models.DateTimeField(default=timezone.now,editable=False)
    journal = models.OneToOneField(LedgerJournal,null=True,on_delete=models.PROTECT,related_name="mock_disbursement")

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(currency="GHS",status__in=("pending","unknown","succeeded","failed"),
            amount_minor__gte=1,amount_minor__lte=MAX_PESEWAS) & (models.Q(journal__isnull=True)|models.Q(status="succeeded")),name="md9_mock_disbursement_terms")]


class ReconciliationRun(models.Model):
    """Immutable bounded synthetic statement, operational and ledger snapshot."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    market = models.ForeignKey(Market, on_delete=models.PROTECT)
    key = models.UUIDField(unique=True, editable=False)
    window_start = models.DateTimeField()
    window_end = models.DateTimeField()
    captured_at = models.DateTimeField(default=timezone.now, editable=False)
    captured_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    predecessor = models.OneToOneField("self", null=True, on_delete=models.PROTECT, related_name="successor")
    internal = models.JSONField(default=list, editable=False)
    statement = models.JSONField(default=list, editable=False)
    ledger = models.JSONField(default=list, editable=False)
    results = models.JSONField(default=list, editable=False)
    digest = models.CharField(max_length=64, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(window_end__gt=models.F("window_start"),
                captured_at__gte=models.F("window_end")) & ~models.Q(key=SHARED), name="md9_recon_window"),
        ]
        indexes = [models.Index(fields=["market", "-captured_at"], name="md9_recon_market_idx")]


class ReconciliationDecision(models.Model):
    """Independent snapshot acceptance or escalation; never movement authority."""
    run = models.OneToOneField(ReconciliationRun, primary_key=True, on_delete=models.PROTECT, related_name="decision")
    reviewer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    decision = models.CharField(max_length=12, choices=[("closed","Matched snapshot"),("investigate","Investigate")])
    reason = models.CharField(max_length=24, choices=[("exact_match","Exact match"),("discrepancy","Discrepancy"),
        ("manual_review","Manual review")])
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(decision="closed",reason="exact_match") |
            models.Q(decision="investigate",reason__in=("discrepancy","manual_review")), name="md9_recon_decision")]

from core_app.intelligence.evidence import PriceObservation, PriceReview  # noqa: E402,F401
from core_app.intelligence.evidence import CollectionAssignment, CollectionReceipt  # noqa: E402,F401
from core_app.intelligence.evidence import QualityDecision, QuoteCorrection  # noqa: E402,F401
from core_app.intelligence.evidence import ReferenceSnapshot, ReferenceMember, ReferenceDisposition  # noqa: E402,F401
from core_app.intelligence.briefing_models import PriceWatch, MorningEdition, EditionItem, BriefingPage, MorningDigest, DigestItem  # noqa: E402,F401
from core_app.lumi.evidence import LumiRequest, LumiExecution  # noqa: E402,F401
from core_app.lumi.memory import LumiMemory  # noqa: E402,F401


class LumiTaskEvent(models.Model):
    """Append-only task stream. No dependency on erasable conversation rows."""
    task = models.UUIDField()
    sequence = models.PositiveSmallIntegerField()
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    conversation = models.UUIDField()
    action = models.CharField(max_length=40)
    version = models.CharField(max_length=64)
    payload_hash = models.CharField(max_length=64)
    state = models.CharField(max_length=24)
    completed = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(default=timezone.now)
    seal = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["task", "sequence"], name="md12_stream_position"),
            models.CheckConstraint(condition=models.Q(sequence__lte=20, completed__lte=5),
                                   name="md12_plan_bounds"),
        ]


class RehearsalEvent(models.Model):
    """Synthetic MD13 operator record. No free text, bearer values or real invitations."""
    run = models.UUIDField(db_index=True)
    kind = models.CharField(max_length=20)
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    market = models.ForeignKey(Market, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True)
    digest = models.CharField(max_length=64, blank=True)
    phone_key = models.CharField(max_length=64, blank=True)
    binding = models.CharField(max_length=64, blank=True)
    scenario = models.CharField(max_length=3, blank=True)
    severity = models.CharField(max_length=2, blank=True)
    reference = models.CharField(max_length=40, blank=True)
