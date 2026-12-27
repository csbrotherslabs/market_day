"""Trusted-host bootstrap and authenticated, independent staff authorization."""
from getpass import getpass
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from core_app import staff_authority, staff_mfa
from core_app.auth_security import allowed


class Command(BaseCommand):
    help = "Bootstrap two governors once, or propose/approve scoped staff access using password and TOTP."

    def add_arguments(self, parser):
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument("--bootstrap", nargs=2, type=int)
        action.add_argument("--propose-user", type=int)
        action.add_argument("--approve", type=int)
        parser.add_argument("--confirm-trusted-host", action="store_true")
        parser.add_argument("--governor", type=int)
        parser.add_argument("--action", choices=["issue","suspend","reactivate","revoke","reset_mfa"],default="issue")
        parser.add_argument("--role", choices=["QA","ADMIN_STAFF","DJANGO_ADMIN","PERSONNEL_REVIEWER","STAFF_GOVERNOR"])
        parser.add_argument("--scope", choices=["MARKET","COUNTRY","GLOBAL","TECHNICAL"])
        parser.add_argument("--market", type=int)
        parser.add_argument("--country")
        parser.add_argument("--permission", action="append", default=[])
        parser.add_argument("--application", type=int)
        parser.add_argument("--grant", type=int)

    def handle(self, *args, **o):
        try:
            if o["bootstrap"]:
                if not o["confirm_trusted_host"]:
                    raise ValidationError("Explicit trusted host confirmation required")
                staff_authority.bootstrap(*o["bootstrap"])
                self.stdout.write("Initial governor grants issued. Enroll each authenticator before use.")
                return
            actor = User.objects.get(pk=o["governor"],is_active=True)
            if not allowed(None,"staff-mfa",actor.pk):
                raise ValidationError("Too many attempts")
            actor._staff_mfa = staff_mfa.verify(actor.pk,getpass("Governor password: "),getpass("Authenticator code: "))
            if o["approve"] is not None:
                change = staff_authority.approve(actor,o["approve"])
            else:
                proposal = {"action":o["action"],"role":o["role"],"scope":o["scope"],"market":o["market"],
                            "country":o["country"],"codes":o["permission"],"application":o["application"],"grant":o["grant"]}
                change = staff_authority.propose(actor,o["propose_user"],proposal)
            self.stdout.write(f"Authority change #{change.pk}: {'approved' if change.decided_at else 'pending independent approval'}")
        except (PermissionDenied,ValidationError,User.DoesNotExist) as exc:
            raise CommandError("Authority operation rejected. Check credentials, scope and current state.") from exc
