"""Przywracanie kopii zapasowej (ZIP z „Pobierz kopię” albo z Nextclouda).

    python manage.py przywroc_kopie kopia.zip --sprawdz   # tylko sprawdza archiwum, niczego nie zmienia
    python manage.py przywroc_kopie kopia.zip             # przywraca (pyta o potwierdzenie)
    python manage.py przywroc_kopie kopia.zip --tak       # bez pytania (np. w skrypcie)
    python manage.py przywroc_kopie kopia.zip --bez-zdjec # tylko dane, bez folderu media/

Przed przywróceniem bieżący stan jest zapisywany do backups/przed_przywroceniem_<data>.zip,
więc pomyłkę da się cofnąć tą samą komendą.
"""
import json
import os
import shutil
import tempfile
import zipfile
from collections import Counter
from datetime import datetime

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from portfolio.backup import write_backup_zip

DUMP_NAME = 'database_dump.json'


def _safe_media_target(member_name):
    rel = member_name[len('media/'):]
    target = os.path.realpath(os.path.join(settings.MEDIA_ROOT, rel))
    root = os.path.realpath(settings.MEDIA_ROOT)
    if not (target == root or target.startswith(root + os.sep)):
        raise CommandError(f'Niebezpieczna ścieżka w archiwum: {member_name}')
    return target


def inspect_archive(path):
    """Zwraca opis archiwum: liczby obiektów per model, liczba i rozmiar zdjęć, manifest."""
    if not zipfile.is_zipfile(path):
        raise CommandError(f'{path} nie jest archiwum ZIP.')
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        if DUMP_NAME not in names:
            raise CommandError(f'W archiwum brakuje {DUMP_NAME} — to nie jest kopia tej aplikacji albo zrzut się nie udał.')
        try:
            objects = json.loads(zf.read(DUMP_NAME).decode('utf-8'))
        except ValueError as exc:
            raise CommandError(f'{DUMP_NAME} jest uszkodzony: {exc}')
        bad = zf.testzip()
        if bad:
            raise CommandError(f'Uszkodzony plik w archiwum: {bad}')
        media = [i for i in zf.infolist() if i.filename.startswith('media/') and not i.is_dir()]
        for member in media:  # cała walidacja przed jakąkolwiek zmianą
            _safe_media_target(member.filename)
        manifest = zf.read('MANIFEST_BACKUP.txt').decode('utf-8', 'replace') if 'MANIFEST_BACKUP.txt' in names else ''
    if not objects:
        raise CommandError('Kopia nie zawiera żadnych danych — przerywam, żeby nie wyczyścić bazy.')
    return {
        'models': Counter(o.get('model', '?') for o in objects),
        'objects': len(objects),
        'media_files': len(media),
        'media_bytes': sum(i.file_size for i in media),
        'manifest': manifest,
    }


class Command(BaseCommand):
    help = 'Przywraca kopię zapasową aplikacji z pliku ZIP.'

    def add_arguments(self, parser):
        parser.add_argument('archiwum', help='Plik ZIP z kopią')
        parser.add_argument('--sprawdz', action='store_true', help='Tylko sprawdź archiwum')
        parser.add_argument('--tak', action='store_true', help='Nie pytaj o potwierdzenie')
        parser.add_argument('--bez-zdjec', action='store_true', help='Nie przywracaj folderu media/')
        parser.add_argument('--bez-kopii-biezacej', action='store_true', help='Nie zapisuj bieżącego stanu przed przywróceniem')

    def handle(self, *args, **opts):
        path = opts['archiwum']
        if not os.path.exists(path):
            raise CommandError(f'Nie ma pliku {path}')
        info = inspect_archive(path)

        self.stdout.write(f"Archiwum: {os.path.basename(path)}")
        first_line = next((l for l in info['manifest'].splitlines() if l.startswith('Data utworzenia')), '')
        if first_line:
            self.stdout.write(f'  {first_line}')
        self.stdout.write(f"  Obiekty w bazie: {info['objects']}")
        for model, count in sorted(info['models'].items()):
            self.stdout.write(f'    {model}: {count}')
        self.stdout.write(f"  Zdjęcia: {info['media_files']} plików, {info['media_bytes'] / 1e6:.1f} MB")

        if opts['sprawdz']:
            self.stdout.write(self.style.SUCCESS('Archiwum jest poprawne. Niczego nie zmieniono (--sprawdz).'))
            return

        if not opts['tak']:
            answer = input('\nTo ZASTĄPI wszystkie obecne dane danymi z kopii. Wpisz „tak”, żeby kontynuować: ')
            if answer.strip().lower() != 'tak':
                raise CommandError('Przerwano — niczego nie zmieniono.')

        if not opts['bez_kopii_biezacej']:
            os.makedirs(os.path.join(settings.BASE_DIR, 'backups'), exist_ok=True)
            safety = os.path.join(settings.BASE_DIR, 'backups', f"przed_przywroceniem_{datetime.now():%Y%m%d_%H%M%S}.zip")
            with open(safety, 'wb') as fh:
                write_backup_zip(fh, generated_by='przywroc_kopie (stan sprzed przywrócenia)')
            self.stdout.write(f'Zapisano bieżący stan: {safety}')

        with zipfile.ZipFile(path) as zf, tempfile.TemporaryDirectory() as tmpdir:
            dump_path = os.path.join(tmpdir, DUMP_NAME)
            with open(dump_path, 'wb') as fh:
                fh.write(zf.read(DUMP_NAME))

            with transaction.atomic():
                # flush czyści wszystkie tabele i odtwarza typy zawartości; loaddata wczytuje kopię
                call_command('flush', interactive=False, verbosity=0)
                call_command('loaddata', dump_path, verbosity=0)
            self.stdout.write(self.style.SUCCESS(f"Przywrócono dane: {info['objects']} obiektów."))

            if not opts['bez_zdjec']:
                restored = 0
                for member in zf.infolist():
                    if not member.filename.startswith('media/') or member.is_dir():
                        continue
                    target = _safe_media_target(member.filename)
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with zf.open(member) as src, open(target, 'wb') as dst:
                        shutil.copyfileobj(src, dst)
                    restored += 1
                self.stdout.write(self.style.SUCCESS(f'Przywrócono zdjęcia: {restored} plików.'))

        self.stdout.write('Gotowe. Zaloguj się ponownie (sesje zostały wyczyszczone) i uruchom: sudo systemctl restart libraryapp')
