"""
Bezpieczeństwo logowania:
- ograniczenie liczby nieudanych prób (blokada na 15 minut po 5 próbach na konto lub adres IP),
- kody jednorazowe TOTP (RFC 6238) zgodne z Google Authenticator, Aegis, Microsoft Authenticator itp.,
- kody zapasowe na wypadek utraty telefonu.
Bez dodatkowych bibliotek — tylko biblioteka standardowa Pythona.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from django.core.cache import cache

MAX_FAILURES = 5
LOCKOUT_SECONDS = 15 * 60
TOTP_PERIOD = 30
TOTP_DIGITS = 6


# ==========================================
# Blokada po nieudanych próbach logowania
# ==========================================

def client_ip(request):
    """Adres klienta (z nagłówków reverse proxy, jeśli są — np. nginx: X-Real-IP / X-Forwarded-For)."""
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('HTTP_X_REAL_IP') or request.META.get('REMOTE_ADDR') or 'unknown'


def _keys(username, ip):
    keys = [f'login-fail:ip:{ip}']
    if username:
        keys.append(f'login-fail:user:{username.strip().lower()}')
    return keys


def lockout_remaining(username, ip):
    """Ile sekund blokady zostało (0 = można próbować)."""
    now = time.time()
    remaining = 0
    for key in _keys(username, ip):
        data = cache.get(key)
        if data and data.get('count', 0) >= MAX_FAILURES:
            remaining = max(remaining, int(data['first'] + LOCKOUT_SECONDS - now))
    return max(0, remaining)


def register_failure(username, ip):
    now = time.time()
    for key in _keys(username, ip):
        data = cache.get(key) or {'count': 0, 'first': now}
        if now - data['first'] > LOCKOUT_SECONDS:
            data = {'count': 0, 'first': now}
        data['count'] += 1
        cache.set(key, data, LOCKOUT_SECONDS)


def reset_failures(username, ip):
    for key in _keys(username, ip):
        cache.delete(key)


# ==========================================
# TOTP (RFC 6238)
# ==========================================

def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode('ascii').rstrip('=')


def _hotp(secret, counter):
    padded = secret + '=' * (-len(secret) % 8)
    key = base64.b32decode(padded.upper())
    digest = hmac.new(key, struct.pack('>Q', counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** TOTP_DIGITS)
    return str(code).zfill(TOTP_DIGITS)


def totp_now(secret, at=None):
    return _hotp(secret, int((at or time.time()) // TOTP_PERIOD))


def verify_totp(secret, code, last_step=None, window=1, at=None):
    """
    Sprawdza kod (z tolerancją ±1 okres na różnicę zegarów). Zwraca numer okresu, który zadziałał,
    albo None. Ten sam kod nie zadziała drugi raz (porównanie z last_step).
    """
    code = ''.join(ch for ch in str(code or '') if ch.isdigit())
    if len(code) != TOTP_DIGITS:
        return None
    current = int((at or time.time()) // TOTP_PERIOD)
    for step in range(current - window, current + window + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(_hotp(secret, step), code):
            return step
    return None


def provisioning_uri(secret, username, issuer='Gabinet'):
    label = quote(f'{issuer}:{username}')
    return f'otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&digits={TOTP_DIGITS}&period={TOTP_PERIOD}'


# ==========================================
# Kody zapasowe
# ==========================================

def new_recovery_codes(count=8):
    """Zwraca (kody do pokazania użytkownikowi, ich skróty do zapisania w bazie)."""
    codes = [f'{secrets.token_hex(3)}-{secrets.token_hex(3)}' for _ in range(count)]
    return codes, [hash_recovery_code(c) for c in codes]


def hash_recovery_code(code):
    normalized = ''.join(ch for ch in str(code).lower() if ch.isalnum())
    return hashlib.sha256(normalized.encode()).hexdigest()
