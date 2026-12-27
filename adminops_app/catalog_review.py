"""Review the exact existing master image, never accept a new seller upload."""
import hashlib
from django.core import signing
from core_app.services import record_audit
from core_app.policies import require_role
from core_app.utils.catalog_images import candidate_bytes

SALT = "md1-ops-catalog-review"



def snapshot(product, content=None):
    return {"pk":product.pk,"name":product.image.name,"approved":product.image_approved,
            "digest":hashlib.sha256(content).hexdigest() if content is not None else None}


def review_token(product, content=None):
    return signing.dumps(snapshot(product,content), salt=SALT)


def apply_review(product, actor, data):
    require_role(actor, {"ADMIN_STAFF"})
    from core_app.operations_policy import require
    require(actor, "CATALOG_REVIEW")
    action=data.get("action")
    if action not in ("approve","revoke") or product.image_approved == (action=="approve"):
        raise ValueError("This image review action is no longer available.")
    reason=data.get("reason","").strip()
    if data.get("reviewed")!="yes" or not reason or len(reason)>200:
        raise ValueError("Confirm your review and provide a reason of up to 200 characters.")
    try:
        expected=signing.loads(data.get("review_token",""),salt=SALT,max_age=900)
    except signing.BadSignature as exc:
        raise ValueError("Review expired. Reload the candidate image.") from exc
    content=candidate_bytes(product) if action=="approve" else None
    if expected!=snapshot(product,content):
        raise ValueError("Candidate or approval state has changed. Reload before reviewing.")
    product.image_approved=action=="approve"
    product.save(update_fields=["image_approved"])
    record_audit(actor, f"catalog.image.{action}", product, reason=reason)
