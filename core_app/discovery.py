"""Bounded marketplace discovery; eligibility is supplied by the caller."""
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Case, Count, F, Q, Value, When, IntegerField
from django.http import QueryDict
from core_app.measurements import RULES
from core_app.services import validate_price

PAGE_SIZE = 24
SORTS = ("recommended", "newest", "price-low", "price-high", "rating")
IDS = {"market": "store__market_id", "category": "category_id", "store": "store_id", "catalog": "catalog_id"}
FLAGS = ("deals", "ghana", "wholesale", "verified")


def bounded_id(value):
    return int(value) if value and value.isascii() and value.isdigit() and len(value) <= 18 and int(value) > 0 else None


def effective_price_expression():
    return Case(When(discount_price__gte=0, discount_price__lt=F("price"), then=F("discount_price")), default=F("price"))


def normalize_query(raw):
    return " ".join(raw[:120].replace("\x00", " ").split())


def search_offers(products, query):
    """Match every token, prioritize exact catalog identity then name/prefix and other fields."""
    fields = ("catalog__name", "catalog__code", "catalog__aliases", "name", "description",
              "store__name", "store__market__name", "store__market__city", "category__name", "seller__stall_name")
    for token in query.split()[:6]:
        condition = Q()
        for field in fields:
            condition |= Q(**{f"{field}__icontains": token})
        products = products.filter(condition)
    if query:
        products = products.annotate(search_rank=Case(
            When(Q(catalog__name__iexact=query) | Q(catalog__code__iexact=query), then=Value(0)),
            When(Q(name__iexact=query) | Q(catalog__aliases__iexact=query), then=Value(1)),
            When(Q(catalog__name__istartswith=query) | Q(name__istartswith=query), then=Value(2)),
            When(Q(catalog__name__icontains=query) | Q(catalog__aliases__icontains=query) | Q(catalog__code__icontains=query), then=Value(3)),
            default=Value(4), output_field=IntegerField()))
    return products


def filters(request, products, *, daily=False, comparison=False):
    raw = request.GET
    query = normalize_query(raw.get("q", ""))
    sort = raw.get("sort", "price-low" if comparison else "recommended")
    sort = sort if sort in SORTS else "recommended"
    values = {"q": query, "sort": sort}
    errors = []
    if len(raw.get("q", "")) > 120 or len(query.split()) > 6:
        errors.append("Search using at most six words and 120 characters.")
    products = search_offers(products, query)
    for key, field in IDS.items():
        value = raw.get(key, "")
        if value:
            parsed = bounded_id(value)
            if parsed is None:
                errors.append("Select a valid market, category, store or catalog identity.")
            else:
                products = products.filter(**{field: parsed})
                values[key] = str(parsed)
    unit = raw.get("unit", "")
    if unit:
        if unit not in RULES:
            errors.append("Select a standardized measurement.")
        else:
            products = products.filter(unit=unit)
            values["unit"] = unit
    flag_conditions = {"deals": Q(discount_price__gte=0, discount_price__lt=F("price")),
        "ghana": Q(made_in_ghana=True), "wholesale": Q(is_wholesale=True),
        "verified": Q(seller__user__profile__is_verified=True)}
    for key, condition in flag_conditions.items():
        if raw.get(key) == "1":
            values[key] = "1"
            products = products.filter(condition)
    rating = raw.get("rating", "")
    if rating:
        if rating not in ("1", "2", "3", "4", "5"):
            errors.append("Choose a valid minimum seller rating.")
        else:
            values["rating"] = rating
            products = products.filter(seller__rating_avg__gte=Decimal(rating))
    if sort in ("price-low", "price-high") or raw.get("min_price") or raw.get("max_price"):
        products = products.annotate(effective_offer_price=effective_price_expression())
    limits = {}
    for key, op in (("min_price", "gte"), ("max_price", "lte")):
        value = raw.get(key, "")
        if value:
            try:
                amount = validate_price(value)
            except ValidationError:
                errors.append("Enter valid GHS prices with up to two decimal places.")
            else:
                limits[key] = amount
                values[key] = str(amount)
                products = products.filter(**{f"effective_offer_price__{op}": amount})
    if limits.get("min_price", Decimal("0")) > limits.get("max_price", Decimal("99999999.99")):
        errors.append("Minimum price must not exceed maximum price.")
    if errors:
        products = products.none()
    rank = ("search_rank",) if query else ()
    if sort == "price-low":
        products = products.order_by("effective_offer_price", "-created_at", "pk")
    elif sort == "price-high":
        products = products.order_by("-effective_offer_price", "-created_at", "pk")
    elif sort == "newest":
        products = products.order_by("-created_at", "pk")
    elif sort == "rating":
        products = products.order_by("-seller__rating_avg", "-created_at", "pk")
    elif daily and not query:
        from core_app.merchandising import daily_selection
        products = daily_selection(products)
    else:
        products = products.order_by(*rank, "-featured", "-promoted", "-available_qty", "-created_at", "pk")
    return products, values, errors


def category_options(products):
    return (products.filter(category__isnull=False).order_by("category__name", "category_id")
            .values("category_id", "category__name").distinct()[:100])


def store_options(products):
    return (products.order_by("store__name", "store_id").values("store_id", "store__name").distinct()[:100])


def summary(products):
    return products.aggregate(total=Count("pk"), markets=Count("store__market_id", distinct=True), stores=Count("store_id", distinct=True))


def paginate(request, products, values, *, total=None):
    paginator = Paginator(products, PAGE_SIZE)
    if total is not None:
        paginator.count = total
    raw_page = request.GET.get("page", "1")
    page_number = bounded_id(raw_page) or 1
    page = paginator.get_page(page_number)
    # Only validated filters are propagated; no arbitrary or duplicated parameters.
    params = QueryDict(mutable=True)
    params.update(values)
    return {"products": page.object_list, "page": page, "result_count": paginator.count,
            "page_query": params.urlencode()}


def filter_context(values, errors):
    return {"query": values.get("q", ""), "sort": values.get("sort", "recommended"),
            "filters": values, "filter_errors": list(dict.fromkeys(errors)),
            "selected_category": values.get("category", ""), "selected_store": values.get("store", ""),
            **{flag: values.get(flag) == "1" for flag in FLAGS}}
