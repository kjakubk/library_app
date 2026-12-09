"""
Wysyła kopię zapasową do Nextclouda (WebDAV) i usuwa najstarsze kopie ponad limit.

Konfiguracja w .env:
  NEXTCLOUD_URL=http://127.0.0.1:8080
  NEXTCLOUD_USER=jakub
  NEXTCLOUD_APP_PASSWORD=xxxxx-xxxxx-xxxxx-xxxxx-xxxxx   (Ustawienia → Bezpieczeństwo → Hasło aplikacji)
  NEXTCLOUD_BACKUP_DIR=Kopie/Gabinet
  NEXTCLOUD_BACKUP_KEEP=14

Użycie:
  python manage.py backup_nextcloud              # wysyłka do Nextclouda
  python manage.py backup_nextcloud --local-dir /sciezka   # zapis do folderu (bez Nextclouda)
"""
import os
import tempfile
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from portfolio.backup import BACKUP_PREFIX, backup_filename, write_backup_zip


class Command(BaseCommand):
    help = 'Tworzy kopię zapasową i wysyła ją do Nextclouda (WebDAV) z rotacją starych kopii.'

    def add_arguments(self, parser):
        parser.add_argument('--local-dir', help='Zapisz kopię w tym folderze zamiast wysyłać do Nextclouda.')
        parser.add_argument('--keep', type=int, default=None, help='Ile ostatnich kopii zostawić (domyślnie NEXTCLOUD_BACKUP_KEEP).')

    def handle(self, *args, **opts):
        from core.notify import send_whatsapp, write_status
        try:
            result = self._run(**opts)
        except Exception as exc:
            write_status('backup', ok=False, error=str(exc)[:500])
            send_whatsapp(f'Kopia zapasowa NIE powiodła się: {exc}'[:500])
            raise
        write_status('backup', ok=True, target=result or '')

    def _run(self, **opts):
        keep = opts['keep'] if opts['keep'] is not None else settings.NEXTCLOUD_BACKUP_KEEP
        name = backup_filename()

        with tempfile.TemporaryFile() as tmp:
            write_backup_zip(tmp, generated_by='automatyczna kopia')
            size = tmp.tell()
            tmp.seek(0)

            if opts['local_dir']:
                os.makedirs(opts['local_dir'], exist_ok=True)
                target = os.path.join(opts['local_dir'], name)
                with open(target, 'wb') as out:
                    while chunk := tmp.read(1024 * 1024):
                        out.write(chunk)
                self.stdout.write(self.style.SUCCESS(f'Zapisano {target} ({size / 1e6:.1f} MB)'))
                self._rotate_local(opts['local_dir'], keep)
                return target

            url, user, password = settings.NEXTCLOUD_URL, settings.NEXTCLOUD_USER, settings.NEXTCLOUD_APP_PASSWORD
            if not (url and user and password):
                raise CommandError('Brak konfiguracji Nextclouda: ustaw NEXTCLOUD_URL, NEXTCLOUD_USER i NEXTCLOUD_APP_PASSWORD w .env')

            session = requests.Session()
            session.auth = (user, password)
            base = f"{url}/remote.php/dav/files/{quote(user)}"
            folder = settings.NEXTCLOUD_BACKUP_DIR.strip('/')

            # Utworzenie folderów po kolei (MKCOL zwraca 405, gdy folder już istnieje)
            path = ''
            for part in folder.split('/'):
                path = f'{path}/{quote(part)}' if path else quote(part)
                r = session.request('MKCOL', f'{base}/{path}', timeout=30)
                if r.status_code not in (201, 405):
                    raise CommandError(f'Nie udało się utworzyć folderu {part} w Nextcloudzie (HTTP {r.status_code}). Sprawdź login i hasło aplikacji.')

            r = session.put(f'{base}/{path}/{quote(name)}', data=tmp, timeout=600,
                            headers={'Content-Type': 'application/zip', 'Content-Length': str(size)})
            if r.status_code not in (200, 201, 204):
                raise CommandError(f'Wysyłka nie powiodła się (HTTP {r.status_code}).')
            self.stdout.write(self.style.SUCCESS(f'Wysłano {name} ({size / 1e6:.1f} MB) do Nextclouda: {folder}/'))

            self._rotate_remote(session, base, path, keep)
            return f'{folder}/{name}'

    def _rotate_local(self, directory, keep):
        files = sorted(f for f in os.listdir(directory) if f.startswith(BACKUP_PREFIX) and f.endswith('.zip'))
        for old in files[:-keep] if keep > 0 else []:
            os.remove(os.path.join(directory, old))
            self.stdout.write(f'Usunięto starą kopię: {old}')

    def _rotate_remote(self, session, base, path, keep):
        r = session.request('PROPFIND', f'{base}/{path}/', headers={'Depth': '1'}, timeout=60)
        if r.status_code != 207:
            self.stdout.write(self.style.WARNING(f'Nie udało się pobrać listy kopii (HTTP {r.status_code}) — pomijam rotację.'))
            return
        names = []
        for href in ET.fromstring(r.content).iter('{DAV:}href'):
            name = unquote(href.text.rstrip('/').rsplit('/', 1)[-1])
            if name.startswith(BACKUP_PREFIX) and name.endswith('.zip'):
                names.append(name)
        for old in sorted(names)[:-keep] if keep > 0 else []:
            d = session.delete(f'{base}/{path}/{quote(old)}', timeout=60)
            if d.status_code in (200, 204):
                self.stdout.write(f'Usunięto starą kopię: {old}')
