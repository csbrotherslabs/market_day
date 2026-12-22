from time import perf_counter
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

class Command(BaseCommand):
    help = 'Measure anonymous marketplace rendering against the local development database.'
    def add_arguments(self, parser):
        parser.add_argument("--enforce-demo-budget", action="store_true",
            help="Fail if the seeded 48-offer demo exceeds the C.24 SQL or HTML budget.")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError('Development only.')
        client = Client(HTTP_HOST='localhost')
        budgets = ((reverse('home'), 11, 64 * 1024),
                   (reverse('product_collection', args=['all']), 6, 100 * 1024))
        for url, max_queries, max_bytes in budgets:
            for attempt in range(2):
                start = perf_counter()
                with CaptureQueriesContext(connection) as queries:
                    response = client.get(url)
                elapsed = (perf_counter() - start) * 1000
                if response.status_code != 200:
                    raise CommandError(f'{url}: HTTP {response.status_code}')
                self.stdout.write(f'{url} run {attempt+1}: {elapsed:.0f} ms, {len(queries)} SQL queries, {len(response.content)} HTML bytes')
                if options["enforce_demo_budget"] and (len(queries) > max_queries or len(response.content) > max_bytes):
                    raise CommandError(f"{url}: demo budget exceeded (max {max_queries} queries / {max_bytes} HTML bytes)")
        if options["enforce_demo_budget"]:
            self.stdout.write(self.style.SUCCESS("Marketplace demo budgets passed"))

