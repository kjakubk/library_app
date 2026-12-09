"""Import pliku GEDCOM (np. eksport z MyHeritage). Można uruchomić ręcznie albo ze strony „Import”.

    python manage.py import_gedcom ~/drzewo.ged --zdjecia
"""
import fcntl
import os

from django.core.management.base import BaseCommand, CommandError

from core.notify import _status_dir, write_status
from genealogy.gedcom import decode, import_gedcom

STATUS = 'genealogy_import'


class Command(BaseCommand):
    help = 'Importuje drzewo z pliku GEDCOM (ponowny import aktualizuje te same osoby).'

    def add_arguments(self, parser):
        parser.add_argument('path')
        parser.add_argument('--zdjecia', action='store_true', help='Pobierz zdjęcia z linków w pliku (MyHeritage).')

    def handle(self, path, zdjecia=False, **opts):
        if not os.path.exists(path):
            raise CommandError(f'Nie ma pliku {path}')
        lock = open(os.path.join(_status_dir(), 'gedcom.lock'), 'w')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise CommandError('Import już trwa w innym procesie.')
        try:
            write_status(STATUS, running=True, done=0, total=0, message='Wczytywanie osób i rodzin…')
            with open(path, 'rb') as f:
                text = decode(f.read())

            def progress(done, total):
                write_status(STATUS, running=True, done=done, total=total, message=f'Pobieranie zdjęć {done}/{total}…')

            try:
                result = import_gedcom(text, download_photos=zdjecia, progress=progress)
            except Exception as exc:  # pokaż błąd na stronie importu
                write_status(STATUS, running=False, ok=False, message=f'Błąd importu: {exc}')
                raise
            write_status(STATUS, running=False, ok=True, message=result.summary(), warnings=result.warnings)
            self.stdout.write(self.style.SUCCESS(result.summary()))
            for w in result.warnings:
                self.stdout.write(self.style.WARNING(w))
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()
