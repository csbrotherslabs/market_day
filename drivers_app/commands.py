"""Delivery transitions; caller holds order and assignment row locks."""
from django.utils import timezone
from django.db.models import F, Q
from core_app.models import DeliveryAssignment, DeliveryEvidence, DeliveryIncident, QAReport
from core_app.order_tracking import set_order_status
from core_app.services import record_audit
from core_app.utils.private_evidence import sanitize_photo
from .workspace import available_actions
from core_app.policies import driver_assignments
from django.core.exceptions import PermissionDenied


def transition(assignment, user, data, files):
    if not driver_assignments(user).filter(pk=assignment.pk).exists():
        raise PermissionDenied("Delivery access is not granted")
    action = data.get("action")
    if data.get("dispatch_version") != str(assignment.dispatch_version):
        raise ValueError("Assignment changed. Reload before taking action.")
    if action not in available_actions(assignment):
        raise ValueError("This action is not available for the current delivery state.")
    if set(files) - {"proof_image"} or len(files.getlist("proof_image")) > 1 or (files and action != "delivered"):
        raise ValueError("Proof may only be attached to a delivery confirmation.")
    order = assignment.order
    if action == "accept":
        assignment.status = "ACCEPTED"
        assignment.accepted_at = timezone.now()
        assignment.save(update_fields=["status", "accepted_at"])
    elif action in ("decline", "exception"):
        reason = data.get("reason", "")
        notes = data.get("notes", "").strip()
        if reason not in dict(DeliveryIncident.REASONS) or len(notes) > 500 or (reason == "OTHER" and not notes):
            raise ValueError("Select a reason; explain other issues in up to 500 characters.")
        kind = "DECLINED" if action == "decline" else "EXCEPTION"
        DeliveryIncident.objects.create(assignment=assignment, driver=user, dispatch_version=assignment.dispatch_version,
                                        kind=kind, reason=reason, notes=notes)
        assignment.status = kind
        assignment.save(update_fields=["status"])
        set_order_status(order, "DRIVER_PENDING_ASSIGNMENT" if action == "decline" else "DISPUTED", action="DRIVER_DECLINE" if action == "decline" else "DRIVER_EXCEPTION", actor=user)
    elif action == "pickup":
        if data.get("package_verified") != "yes":
            raise ValueError("Confirm that you collected and verified the sealed order packages.")
        report = QAReport.objects.filter(order=order).first()
        items = order.items.all()
        modern = items.exclude(qa_condition="").exists()
        invalid = items.filter(Q(qty_approved__isnull=True) | ~Q(qty_approved=F("qty_requested")) |
                               Q(qty_requested__lte=0) | ~Q(qa_condition="PASS")).exists() if modern else False
        if (not items.exists() or (order.checkout_key and not report) or
                (report and report.result != "APPROVED") or
                (modern and (not report or not report.packed_at or invalid))):
            raise ValueError("Packaging is not verified. Contact operations.")
        assignment.picked_up_at = timezone.now()
        assignment.save(update_fields=["picked_up_at"])
    elif action == "out_for_delivery":
        set_order_status(order, "OUT_FOR_DELIVERY", action="DRIVER_OUT", actor=user)
    elif action == "delivered":
        recipient = data.get("recipient", "")
        if data.get("handoff_confirmed") != "yes" or recipient not in dict(DeliveryAssignment.HANDOFF_CHOICES):
            raise ValueError("Confirm handoff to the buyer or authorized recipient.")
        proof = sanitize_photo(files.get("proof_image"))
        if proof is None:
            raise ValueError("Attach a delivery proof photo.")
        DeliveryEvidence.objects.create(assignment=assignment, image_webp=proof)
        assignment.handoff_recipient = recipient
        assignment.status = "COMPLETED"
        assignment.delivered_at = timezone.now()
        assignment.save(update_fields=["handoff_recipient", "status", "delivered_at"])
        set_order_status(order, "DELIVERED", action="DRIVER_DELIVER", actor=user)
    record_audit(user, f"delivery.{action}", assignment)
