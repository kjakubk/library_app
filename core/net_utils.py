"""
Bezpieczne narzędzia sieciowe i pomocnicze używane w całej aplikacji.

- safe_download_image(): pobiera obraz z zewnętrznego URL z ochroną przed SSRF
  (blokada adresów prywatnych / loopback), limitem rozmiaru i weryfikacją, że to obraz.
- safe_next_url(): bezpieczne przekierowanie po parametrze "next" (ochrona przed open redirect).
- safe_int(): parsowanie liczb z GET/POST bez wywracania widoku błędem 500.
"""
import io
import ipaddress
import socket
from urllib.parse import urlparse

import requests
from django.utils.http import url_has_allowed_host_and_scheme

MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB
MIN_IMAGE_BYTES = 500

DEFAULT_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
    'Accept': 'image/avif,image/webp,image/apng,image/*,*/*;q=0.8',
}


def _is_public_host(hostname):
    """Zwraca True tylko wtedy, gdy wszystkie adresy IP hosta są publiczne."""
    if not hostname:
        return False
    try:
        infos = socket.getaddrinfo(hostname, None)
    except (socket.gaierror, UnicodeError):
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified):
            return False
    return True


def is_safe_external_url(url):
    """Sprawdza, czy URL jest http(s) i wskazuje na publiczny adres w internecie."""
    if not url or not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    if parsed.scheme not in ('http', 'https'):
        return False
    return _is_public_host(parsed.hostname)


def safe_download_image(url, timeout=10, headers=None, max_bytes=MAX_IMAGE_BYTES):
    """
    Pobiera obraz z publicznego URL. Zwraca bajty obrazu albo None.
    Każde przekierowanie jest ponownie weryfikowane (żeby nie dało się przeskoczyć do sieci lokalnej).
    """
    if not is_safe_external_url(url):
        return None

    req_headers = dict(DEFAULT_HEADERS)
    if headers:
        req_headers.update(headers)

    current_url = url.strip()
    try:
        for _ in range(5):  # max 5 przekierowań
            resp = requests.get(current_url, headers=req_headers, timeout=timeout,
                                stream=True, allow_redirects=False)
            if resp.is_redirect or resp.is_permanent_redirect:
                location = resp.headers.get('Location', '')
                resp.close()
                next_url = requests.compat.urljoin(current_url, location)
                if not is_safe_external_url(next_url):
                    return None
                current_url = next_url
                continue

            if resp.status_code != 200:
                resp.close()
                return None

            declared = resp.headers.get('Content-Length')
            if declared and declared.isdigit() and int(declared) > max_bytes:
                resp.close()
                return None

            chunks = []
            total = 0
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    resp.close()
                    return None
                chunks.append(chunk)
            data = b''.join(chunks)
            break
        else:
            return None
    except requests.RequestException:
        return None

    if len(data) < MIN_IMAGE_BYTES:
        return None

    # Weryfikacja, że to faktycznie obraz
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
    except Exception:
        return None

    return data


def guess_image_extension(data, default='jpg'):
    """Zwraca rozszerzenie pliku na podstawie zawartości obrazu."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as img:
            fmt = (img.format or '').lower()
    except Exception:
        return default
    return {'jpeg': 'jpg', 'png': 'png', 'webp': 'webp', 'gif': 'gif'}.get(fmt, default)


def safe_next_url(request, default):
    """Zwraca bezpieczny adres z parametru 'next' (POST lub GET) albo wartość domyślną."""
    candidate = request.POST.get('next') or request.GET.get('next')
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return default


def safe_int(value, default, min_value=None, max_value=None):
    """Bezpieczna konwersja na int z opcjonalnym zakresem."""
    try:
        result = int(value)
    except (TypeError, ValueError):
        return default
    if min_value is not None and result < min_value:
        return default
    if max_value is not None and result > max_value:
        return default
    return result
