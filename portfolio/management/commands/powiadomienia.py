"""Codzienny przegląd: czy kopia zapasowa jest świeża, czy coś jest po terminie zwrotu, czy nie kończy się miejsce.

    python manage.py powiadomienia            # wysyła WhatsApp tylko, gdy jest coś do zgłoszenia
    python manage.py powiadomienia --test     # wiadomość testowa (sprawdzenie CallMeBota)
    python manage.py powiadomienia --pokaz    # tylko wypisuje raport, niczego nie wysyła

Uruchamiane codziennie przez deploy/gabinet-powiadomienia.timer.
"""
import shutil
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.notify import is_configured, read_status, send_whatsapp

BACKUP_MAX_AGE_H = 36
DISK_MIN_FREE_GB = 3


def collect_problems():
    problems = []

    status = read_status('backup')
    if not status:
        problems.append('Brak informacji o kopii zapasowej — czy timer gabinet-backup działa?')
    elif not status.get('ok'):
        problems.append(f"Ostatnia kopia zapasowa się nie udała: {status.get('error', 'nieznany błąd')}")
    else:
        age_h = (time.time() - float(status.get('at', 0))) / 3600
        if age_h > BACKUP_MAX_AGE_H:
            problems.append(f'Ostatnia udana kopia zapasowa jest sprzed {age_h / 24:.1f} dni.')

    from library.models import Loan
    from library.views_loans import describe_loan
    today = timezone.localdate()
    overdue = Loan.objects.filter(returned_on__isnull=True, due_on__lt=today).select_related('content_type')
    if overdue:
        lines = [f"• {d['title']} — {d['loan'].borrower} (termin {d['loan'].due_on:%d.%m})" for d in map(describe_loan, overdue[:10])]
        problems.append('Po terminie zwrotu:\n' + '\n'.join(lines))

    births = family_birthdays(today)
    if births:
        problems.append('Urodziny w rodzinie 🎂\n' + '\n'.join(f'• {line}' for line in births))

    try:
        free_gb = shutil.disk_usage(settings.MEDIA_ROOT).free / 1e9
        if free_gb < DISK_MIN_FREE_GB:
            problems.append(f'Na dysku zostało tylko {free_gb:.1f} GB wolnego miejsca.')
    except OSError:
        pass
    return problems


def family_birthdays(today):
    """Urodziny żyjących krewnych (dziś i jutro) z drzewa genealogicznego — gdy włączone w ustawieniach drzewa."""
    try:
        from genealogy.analysis import anniversaries
        from genealogy.models import TreeSettings
        if not TreeSettings.get().notify_birthdays:
            return []
        return [(a['text'] + (' — jutro' if a['offset'] else ' — dziś')) for a in anniversaries(today, days_ahead=1)
                if a['kind'] == 'birthday']
    except Exception:
        return []


class Command(BaseCommand):
    help = 'Codzienny przegląd stanu aplikacji z powiadomieniem na WhatsAppa.'

    def add_arguments(self, parser):
        parser.add_argument('--test', action='store_true', help='Wyślij wiadomość testową.')
        parser.add_argument('--pokaz', action='store_true', help='Tylko wypisz raport.')

    def handle(self, *args, **opts):
        if opts['test']:
            if not is_configured():
                raise CommandError('Ustaw CALLMEBOT_PHONE i CALLMEBOT_APIKEY w .env.')
            ok = send_whatsapp('Test powiadomień — działa ✅')
            if not ok:
                raise CommandError('CallMeBot nie przyjął wiadomości — sprawdź numer i klucz.')
            self.stdout.write(self.style.SUCCESS('Wysłano wiadomość testową.'))
            return

        problems = collect_problems()
        if not problems:
            self.stdout.write(self.style.SUCCESS('Wszystko w porządku — nic do zgłoszenia.'))
            return
        report = '\n\n'.join(problems)
        self.stdout.write(report)
        if not opts['pokaz']:
            send_whatsapp('Codzienny przegląd:\n\n' + report)
