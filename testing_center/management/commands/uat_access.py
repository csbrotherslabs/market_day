from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError

from testing_center.access import ACTIONS, operate


class Command(BaseCommand):
    help = "Local operator control. Use synthetic aliases only."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=(*ACTIONS, "dashboard"))
        parser.add_argument("alias", nargs="?")
        parser.add_argument("role", nargs="?")

    def handle(self, *args, **options):
        if options["action"] == "dashboard":
            from testing_center.dashboard import issue
            self.stdout.write("Private founder link. Use once within 5 minutes. Do not share.")
            self.stdout.write("http://127.0.0.1:8014/uat/founder/#" + issue())
            return
        try:
            value = operate(options["action"], options["alias"], options["role"])
        except PermissionDenied:
            raise CommandError("Check state, alias and assigned test role.") from None
        if options["action"] == "invite":
            self.stdout.write("Private local link, expires in 15 minutes. Do not share or log.")
            self.stdout.write("http://127.0.0.1:8014/uat/join/#" + value)
        elif value:
            self.stdout.write(value)
        else:
            self.stdout.write("Local access state updated.")
