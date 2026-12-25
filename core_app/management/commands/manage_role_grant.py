"""Deliberate development-only provisioning while production approval awaits MD2.D/E."""
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from core_app.grants import provision_development_grant, change_grant
from core_app.models import Market, RoleGrant


class Command(BaseCommand):
    help = "Review or explicitly provision/change a development role grant by numeric IDs."

    def add_arguments(self, parser):
        parser.add_argument("--confirm-development", action="store_true")
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--list-user", type=int)
        group.add_argument("--grant-user", type=int)
        group.add_argument("--change-grant", type=int)
        parser.add_argument("--role", choices=[role for role, _ in RoleGrant.ROLE_CHOICES])
        parser.add_argument("--market", type=int)
        parser.add_argument("--status", choices=["ACTIVE", "SUSPENDED", "REVOKED"])

    def handle(self, *args, **opts):
        if settings.DJANGO_ENV != "development" or not settings.DEBUG or not opts["confirm_development"]:
            raise CommandError("Development DEBUG and --confirm-development are required.")
        try:
            if opts["list_user"] is not None:
                rows = RoleGrant.objects.filter(user_id=opts["list_user"]).order_by("pk")
                for row in rows:
                    self.stdout.write(f"Grant {row.pk}: {row.role} / {row.scope} / {row.status}" + (f" / market {row.market_id}" if row.market_id else ""))
                if not rows:
                    self.stdout.write("No grants recorded.")
                return
            if opts["grant_user"] is not None:
                if not opts["role"] or opts["status"]:
                    raise CommandError("Grant creation requires --role; QA and personnel reviewers require --market.")
                user = User.objects.get(pk=opts["grant_user"])
                market = Market.objects.get(pk=opts["market"]) if opts["market"] else None
                row = provision_development_grant(user, opts["role"], market=market)
            else:
                if not opts["status"] or opts["role"] or opts["market"]:
                    raise CommandError("Lifecycle changes require --status only.")
                row = change_grant(opts["change_grant"], opts["status"], development=True)
            self.stdout.write(self.style.SUCCESS(f"Grant {row.pk}: {row.role} / {row.scope} / {row.status}" + (f" / market {row.market_id}" if row.market_id else "")))
        except (ValidationError, User.DoesNotExist, Market.DoesNotExist, RoleGrant.DoesNotExist) as exc:
            raise CommandError("Grant action rejected. Check the IDs, scope and current state.") from exc
