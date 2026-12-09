"""Wycena AI przedmiotów (domyślnie porcelana i antyki), z limitem kosztów.

    python manage.py wycen                      # przedmioty bez wyceny, limit z AI_VALUATION_BUDGET_USD
    python manage.py wycen --limit 3            # tylko 3 pierwsze (na próbę)
    python manage.py wycen --budzet 2           # limit kosztu tego uruchomienia w USD
    python manage.py wycen --ponownie           # także już wycenione
    python manage.py wycen --starsze-niz 180    # ponowna wycena, jeśli ostatnia starsza niż 180 dni
    python manage.py wycen --przedmiot porcelain:12
    python manage.py wycen --pokaz              # lista i szacunkowy koszt, bez wywołań API
"""
import fcntl
import os
import time

from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError

from core.notify import _status_dir, send_whatsapp, write_status
from library.collections_meta import BY_KEY
from library.valuation import items_to_value, value_item

EST_COST_PER_ITEM = 0.035  # USD, ostrożnie: ~3 wyszukiwania + zdjęcia na Haiku


class Command(BaseCommand):
    help = 'Wycena AI przedmiotów kolekcji (Claude + wyszukiwanie w internecie).'

    def add_arguments(self, parser):
        parser.add_argument('--kolekcja', action='append', help='porcelain, antique… (można podać kilka razy)')
        parser.add_argument('--limit', type=int, default=0)
        parser.add_argument('--budzet', type=float, default=None, help='Limit kosztu w USD')
        parser.add_argument('--ponownie', action='store_true')
        parser.add_argument('--starsze-niz', type=int, default=None, dest='older')
        parser.add_argument('--przedmiot', help='klucz:id, np. porcelain:12')
        parser.add_argument('--pokaz', action='store_true')
        parser.add_argument('--bez-powiadomienia', action='store_true')

    def handle(self, *args, **o):
        if o['przedmiot']:
            key, _, pk = o['przedmiot'].partition(':')
            meta = BY_KEY.get(key)
            if not meta or not pk.isdigit():
                raise CommandError('Podaj --przedmiot w formacie klucz:id, np. porcelain:12')
            obj = meta['model'].objects.filter(pk=int(pk)).first()
            if not obj:
                raise CommandError('Nie ma takiego przedmiotu.')
            items = [(key, obj)]
        else:
            items = items_to_value(o['kolekcja'], include_valued=o['ponownie'] or bool(o['older']), older_than_days=o['older'])
        if o['limit']:
            items = items[:o['limit']]
        budget = o['budzet'] if o['budzet'] is not None else settings.AI_VALUATION_BUDGET_USD

        self.stdout.write(f'Do wyceny: {len(items)} przedmiotów, szacunkowo ~{len(items) * EST_COST_PER_ITEM:.2f} USD (limit {budget:.2f} USD).')
        if o['pokaz'] or not items:
            return
        if not settings.ANTHROPIC_API_KEY:
            raise CommandError('Ustaw ANTHROPIC_API_KEY w .env (klucz z platform.claude.com).')

        lock = open(os.path.join(_status_dir(), 'wycena.lock'), 'w')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise CommandError('Wycena już trwa w innym procesie.')

        spent, done, errors, total_value = 0.0, 0, 0, 0
        write_status('ai_valuation', running=True, done=0, total=len(items), spent=0)
        try:
            for i, (key, obj) in enumerate(items, start=1):
                avg = spent / done if done else EST_COST_PER_ITEM
                if spent + avg > budget:
                    self.stdout.write(self.style.WARNING(f'Zatrzymano: osiągnięto limit {budget:.2f} USD.'))
                    break
                v = value_item(key, obj)
                spent += float(v.cost_usd)
                done += 1
                if v.status == 'error':
                    errors += 1
                    self.stdout.write(self.style.ERROR(f'[{i}/{len(items)}] {obj}: {v.error}'))
                    if 'HTTP 401' in v.error or 'HTTP 403' in v.error or 'credit' in v.error.lower():
                        break  # zły klucz albo brak środków — nie ma sensu próbować dalej
                else:
                    total_value += float(v.estimate or 0)
                    self.stdout.write(f'[{i}/{len(items)}] {obj}: {v.range_text} ({v.get_confidence_display()}) · {v.searches} wysz. · {float(v.cost_usd):.3f} USD')
                write_status('ai_valuation', running=True, done=i, total=len(items), spent=round(spent, 4))
                time.sleep(1)  # łagodnie dla limitów API
        finally:
            write_status('ai_valuation', running=False, done=done, total=len(items), spent=round(spent, 4), errors=errors)
            cache.delete('nav_valuations')
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()

        summary = f'Wycena AI: {done - errors} wycenionych, {errors} błędów, koszt {spent:.2f} USD, łącznie ~{total_value:,.0f} zł do przejrzenia.'.replace(',', ' ')
        self.stdout.write(self.style.SUCCESS(summary))
        if not o['bez_powiadomienia'] and done:
            send_whatsapp(summary)
