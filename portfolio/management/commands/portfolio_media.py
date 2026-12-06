"""Uzupełnia wymiary/kolor/GPS zdjęć portfolio i tworzy warianty WebP z góry.

    python manage.py portfolio_media            # brakujące metadane + warianty
    python manage.py portfolio_media --tylko-dane
"""
from django.core.management.base import BaseCommand

from portfolio import photo_media
from portfolio.models import Photo


class Command(BaseCommand):
    help = 'Uzupełnia metadane zdjęć portfolio i tworzy warianty WebP.'

    def add_arguments(self, parser):
        parser.add_argument('--tylko-dane', action='store_true', help='Bez tworzenia wariantów WebP.')

    def handle(self, *args, **options):
        updated = renditions = 0
        photos = Photo.objects.all()
        total = photos.count()
        for index, photo in enumerate(photos.iterator(), start=1):
            changed = photo_media.fill_metadata(photo)
            if changed:
                Photo.objects.filter(pk=photo.pk).update(**{f: getattr(photo, f) for f in changed})
                updated += 1
            if not options['tylko_dane']:
                for width in photo_media.widths_for(photo):
                    if photo_media.ensure_rendition(photo, width):
                        renditions += 1
            if index % 25 == 0:
                self.stdout.write(f'  {index}/{total}…')
        self.stdout.write(self.style.SUCCESS(
            f'Gotowe: zdjęć {total}, uzupełnione dane: {updated}, warianty WebP: {renditions}.'))
