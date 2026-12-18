from time import perf_counter
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

class Command(BaseCommand):
    help = 'Measure anonymous marketplace rendering against the local development database.'
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError('Development only.')
        client = Client(HTTP_HOST='localhost')
        for url in (reverse('home'), reverse('product_collection', args=['all'])):
            for attempt in range(2):
                start = perf_counter()
                with CaptureQueriesContext(connection) as queries:
                    response = client.get(url)
                elapsed = (perf_counter() - start) * 1000
                if response.status_code != 200:
                    raise CommandError(f'{url}: HTTP {response.status_code}')
                self.stdout.write(f'{url} run {attempt+1}: {elapsed:.0f} ms, {len(queries)} SQL queries, {len(response.content)} HTML bytes')
