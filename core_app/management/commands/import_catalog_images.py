from pathlib import Path
from PIL import Image
from django.conf import settings
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.text import slugify
from core_app.models import CatalogProduct
from .seed_product_catalog import GROUPS

class Command(BaseCommand):
    help = 'Validate the complete catalog library and import images for review.'
    def add_arguments(self, parser):
        parser.add_argument('--approve-reviewed', action='store_true',
                            help='Explicitly approve images after human product accuracy review.')
        parser.add_argument('--check-only', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        root = Path(settings.BASE_DIR) / 'static/images/catalog'
        assets = []
        for group, names in GROUPS.items():
            folder = 'fruits' if group == 'Fruit' else slugify(group)
            for name in names.split('|'):
                code = slugify(name)
                path = root / folder / (code + '.webp')
                try:
                    if path.stat().st_size > 40000:
                        raise ValueError('exceeds 40 KB')
                    with Image.open(path) as im:
                        if im.format != 'WEBP' or im.size != (320, 320) or getattr(im, 'is_animated', False):
                            raise ValueError('expected static 320 x 320 WebP')
                        im.load()
                    item = CatalogProduct.objects.get(code=code)
                except (OSError, ValueError, CatalogProduct.DoesNotExist) as exc:
                    raise CommandError(f'{code}: {exc}') from exc
                assets.append((item, path))
        if not options['check_only']:
            for item, path in assets:
                if not item.image:
                    with path.open('rb') as source:
                        item.image.save(path.name, File(source), save=False)
                    item.image_approved = False
                if options['approve_reviewed'] and item.image.name:
                    with item.image.open('rb') as stored:
                        if stored.read() != path.read_bytes():
                            raise CommandError(f'{item.code}: stored image differs from reviewed asset')
                    item.image_approved = True
                item.save(update_fields=['image', 'image_approved'])
        self.stdout.write(self.style.SUCCESS(f'{len(assets)} catalog assets validated.'))
