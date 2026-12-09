"""
Kopia zapasowa aplikacji: baza SQLite (jeśli jest), zrzut JSON wszystkich aplikacji i folder media/.
Używane przez widok „Pobierz kopię zapasową” i komendę `manage.py backup_nextcloud`.
"""
import io
import os
import zipfile
from datetime import datetime

from django.conf import settings
from django.core.management import call_command

BACKUP_PREFIX = 'kolekcja_backup_'
SKIP_MEDIA_DIRS = {'thumbs', 'renditions'}  # miniatury i warianty WebP da się odtworzyć — nie ma sensu ich archiwizować


def backup_filename(now=None):
    return f"{BACKUP_PREFIX}{(now or datetime.now()).strftime('%Y%m%d_%H%M%S')}.zip"


def write_backup_zip(fileobj, generated_by='system'):
    """Zapisuje archiwum ZIP do podanego obiektu pliku (otwartego do zapisu binarnego)."""
    now = datetime.now()
    with zipfile.ZipFile(fileobj, 'w', zipfile.ZIP_DEFLATED) as zf:
        db = settings.DATABASES['default']
        if 'sqlite' in db['ENGINE'] and os.path.exists(str(db['NAME'])):
            zf.write(str(db['NAME']), arcname='db.sqlite3')

        try:
            buf = io.StringIO()
            call_command('dumpdata', 'library', 'portfolio', 'genealogy', 'auth.User',
                         '--natural-foreign', '--natural-primary', stdout=buf)
            zf.writestr('database_dump.json', buf.getvalue().encode('utf-8'))
        except Exception as exc:
            zf.writestr('dump_error.txt', f'Błąd podczas generowania dumpdata: {exc}')

        media_root = str(settings.MEDIA_ROOT)
        if os.path.exists(media_root):
            for root, dirs, files in os.walk(media_root):
                if os.path.relpath(root, media_root) == '.':
                    dirs[:] = [d for d in dirs if d not in SKIP_MEDIA_DIRS]
                for name in files:
                    path = os.path.join(root, name)
                    # Zawsze „media/…”, niezależnie od tego, gdzie leży MEDIA_ROOT
                    zf.write(path, arcname='media/' + os.path.relpath(path, media_root).replace(os.sep, '/'))

        zf.writestr('MANIFEST_BACKUP.txt', (
            'KOPIA ZAPASOWA APLIKACJI KOLEKCJI\n'
            f'Data utworzenia: {now:%Y-%m-%d %H:%M:%S}\n'
            f'Wygenerowano przez: {generated_by}\n\n'
            'Zawartość:\n'
            '1. db.sqlite3 — plik bazy SQLite (jeśli aplikacja jej używa)\n'
            '2. database_dump.json — zrzut danych: kolekcje, wypożyczenia, portfolio/CV, użytkownicy\n'
            '3. media/ — wszystkie wgrane zdjęcia\n\n'
            'Przywracanie: python manage.py przywroc_kopie <ten_plik.zip>\n'
            '(najpierw z --sprawdz, żeby zobaczyć, co jest w środku).\n'
        ).encode('utf-8'))
    return fileobj
