"""Powiadomienia na WhatsAppa przez CallMeBot (ten sam, którego używa koparka punktów Twitcha).

Konfiguracja w .env:
    CALLMEBOT_PHONE=48600100200      # numer z kierunkowym, bez plusa i spacji
    CALLMEBOT_APIKEY=1234567         # klucz od CallMeBota (przychodzi w wiadomości po aktywacji)

Bez tych zmiennych powiadomienia są po prostu pomijane (zapis w logu).
"""
import json
import logging
import os
import threading
import time
from pathlib import Path

import requests
from django.conf import settings

logger = logging.getLogger(__name__)
API_URL = 'https://api.callmebot.com/whatsapp.php'
STATUS_DIR_NAME = '.status'


def is_configured():
    return bool(getattr(settings, 'CALLMEBOT_PHONE', '') and getattr(settings, 'CALLMEBOT_APIKEY', ''))


def _status_dir():
    path = Path(getattr(settings, 'STATUS_DIR', '') or Path(settings.BASE_DIR) / STATUS_DIR_NAME)
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_status(name):
    try:
        return json.loads((_status_dir() / f'{name}.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def write_status(name, **data):
    """Mały plik stanu (np. ostatnia udana kopia) — działa niezależnie od bazy i pamięci podręcznej."""
    data.setdefault('at', time.time())
    target = _status_dir() / f'{name}.json'
    tmp = target.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, target)


def _throttled(key, min_interval):
    """True, jeśli takie samo powiadomienie poszło niedawno (limit wspólny dla procesów gunicorna)."""
    if not min_interval:
        return False
    state = read_status('notify_throttle')
    last = state.get(key, 0)
    now = time.time()
    if now - last < min_interval:
        return True
    state[key] = now
    state.pop('at', None)
    write_status('notify_throttle', **state)
    return False


def send_whatsapp(text, *, key=None, min_interval=0, timeout=20):
    """Wysyła wiadomość. Zwraca True, gdy CallMeBot ją przyjął. Nigdy nie rzuca wyjątku."""
    if not is_configured():
        logger.info('Powiadomienie pominięte (brak CALLMEBOT_PHONE/CALLMEBOT_APIKEY): %s', text[:120])
        return False
    try:
        if key and _throttled(key, min_interval):
            return False
    except OSError:
        pass
    prefix = getattr(settings, 'NOTIFY_PREFIX', '') or 'Gabinet'
    try:
        r = requests.get(API_URL, params={
            'phone': settings.CALLMEBOT_PHONE,
            'apikey': settings.CALLMEBOT_APIKEY,
            'text': f'[{prefix}] {text}'[:1500],
        }, timeout=timeout)
        ok = r.status_code == 200 and 'error' not in r.text.lower()[:300]
        if not ok:
            logger.warning('CallMeBot odrzucił wiadomość (HTTP %s): %s', r.status_code, r.text[:200])
        return ok
    except requests.RequestException as exc:
        logger.warning('Nie udało się wysłać powiadomienia: %s', exc)
        return False


def send_async(text, **kwargs):
    """Wysyłka w tle — żeby błąd strony nie czekał na odpowiedź CallMeBota."""
    threading.Thread(target=send_whatsapp, args=(text,), kwargs=kwargs, daemon=True).start()


class WhatsAppErrorHandler(logging.Handler):
    """Handler logowania: błędy 500 aplikacji → WhatsApp, najwyżej raz na 30 minut dla tego samego błędu."""

    def __init__(self, min_interval=1800):
        super().__init__(level=logging.ERROR)
        self.min_interval = min_interval

    def emit(self, record):
        try:
            request = getattr(record, 'request', None)
            path = getattr(request, 'path', '') if request is not None else ''
            exc = record.exc_info[1] if record.exc_info else None
            what = f'{type(exc).__name__}: {exc}' if exc else record.getMessage()
            key = f'error:{type(exc).__name__ if exc else record.getMessage()[:60]}:{path}'
            send_async(f'Błąd strony {path or ""}\n{what}'[:600], key=key, min_interval=self.min_interval)
        except Exception:  # logowanie nie może wywrócić aplikacji
            pass
