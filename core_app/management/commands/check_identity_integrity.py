"""Safe to run before migration 0015; aggregate counts by default, optional local account IDs."""
from django.core.management.base import BaseCommand, CommandError
from core_app.identity import identity_preflight, identity_conflict_accounts


class Command(BaseCommand):
    help = "Check username/email namespace conflicts without exposing identifiers."

    def add_arguments(self, parser):
        parser.add_argument("--show-account-ids", action="store_true",
                            help="Local operator only: output conflicting numeric account IDs.")

    def handle(self, *args, **options):
        conflicts, affected, blanks = identity_preflight()
        self.stdout.write(f"Conflicting identity keys: {conflicts}; affected accounts: {affected}; blank usernames: {blanks}.")
        if conflicts or blanks:
            if options["show_account_ids"]:
                groups, blank_ids = identity_conflict_accounts()
                for index, ids in enumerate(groups, 1):
                    self.stdout.write(f"Conflict {index}: account IDs {', '.join(map(str, ids))}")
                if blank_ids:
                    self.stdout.write(f"Blank username account IDs: {', '.join(map(str, blank_ids))}")
            raise CommandError("Resolve identity conflicts locally before migration; no accounts were modified.")
        self.stdout.write(self.style.SUCCESS("Identity preflight passed."))
