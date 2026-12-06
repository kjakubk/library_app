"""
Klient Immich (tylko odczyt): lista albumów, zdjęcia w albumie, miniatury.
Zdjęcia są przekazywane przez aplikację (proxy), więc Immich nie musi być dostępny z internetu,
a klucz API nigdy nie trafia do przeglądarki.
"""
import requests
from django.conf import settings
from django.core.cache import cache

TIMEOUT = 15


class ImmichError(Exception):
    pass


def is_configured():
    return bool(settings.IMMICH_URL and settings.IMMICH_API_KEY)


def _request(method, path, **kwargs):
    if not is_configured():
        raise ImmichError('Immich nie jest skonfigurowany (IMMICH_URL i IMMICH_API_KEY w .env).')
    headers = {'x-api-key': settings.IMMICH_API_KEY, 'Accept': 'application/json'}
    headers.update(kwargs.pop('headers', {}))
    try:
        timeout = kwargs.pop('timeout', TIMEOUT)
        resp = requests.request(method, f'{settings.IMMICH_URL}/api{path}', headers=headers, timeout=timeout, **kwargs)
    except requests.RequestException as exc:
        raise ImmichError(f'Brak połączenia z Immich ({exc.__class__.__name__}). Sprawdź IMMICH_URL.') from exc
    if resp.status_code in (401, 403):
        raise ImmichError('Immich odrzucił klucz API (sprawdź IMMICH_API_KEY i jego uprawnienia).')
    if resp.status_code == 404:
        raise ImmichError('Nie znaleziono (404) — album lub zdjęcie nie istnieje albo zmieniło się API Immicha.')
    if resp.status_code >= 400:
        raise ImmichError(f'Immich zwrócił błąd HTTP {resp.status_code}.')
    return resp


def allowed_album(album_id):
    return not settings.IMMICH_ALBUMS or album_id in settings.IMMICH_ALBUMS


def list_albums():
    data = cache.get('immich:albums')
    if data is None:
        albums = _request('GET', '/albums').json()
        data = [
            {
                'id': a['id'],
                'name': a.get('albumName') or 'Album',
                'count': a.get('assetCount', 0),
                'cover': a.get('albumThumbnailAssetId'),
                'start': (a.get('startDate') or '')[:10],
                'end': (a.get('endDate') or '')[:10],
            }
            for a in albums if allowed_album(a['id'])
        ]
        data.sort(key=lambda a: a['end'] or '', reverse=True)
        cache.set('immich:albums', data, 300)
    return data


def album_assets(album_id):
    """Zdjęcia i filmy albumu. Obsługuje starsze API (assets w odpowiedzi) i nowsze (wyszukiwanie po albumIds)."""
    if not allowed_album(album_id):
        raise ImmichError('Ten album nie jest udostępniony w aplikacji.')
    key = f'immich:album:{album_id}'
    data = cache.get(key)
    if data is None:
        album = _request('GET', f'/albums/{album_id}').json()
        assets = album.get('assets')
        if not assets:
            assets, page = [], 1
            while page and page < 40:
                result = _request('POST', '/search/metadata', json={'albumIds': [album_id], 'size': 250, 'page': page}).json()
                block = (result.get('assets') or {})
                assets += block.get('items') or []
                page = block.get('nextPage')
                page = int(page) if page else None
        data = {
            'id': album_id,
            'name': album.get('albumName') or 'Album',
            'description': album.get('description') or '',
            'assets': [
                {
                    'id': a['id'],
                    'type': a.get('type', 'IMAGE'),
                    'name': a.get('originalFileName', ''),
                    'taken': (a.get('fileCreatedAt') or a.get('localDateTime') or '')[:10],
                }
                for a in assets
            ],
        }
        data['assets'].sort(key=lambda x: x['taken'])
        cache.set(key, data, 300)
        # zapamiętaj, które zdjęcia wolno pokazywać (do sprawdzania przy pobieraniu miniatur)
        allowed = cache.get('immich:allowed-assets') or {}
        allowed.update({a['id']: album_id for a in data['assets']})
        if album.get('albumThumbnailAssetId'):
            allowed[album['albumThumbnailAssetId']] = album_id
        cache.set('immich:allowed-assets', allowed, 3600)
    return data


def asset_allowed(asset_id):
    if not settings.IMMICH_ALBUMS:
        return True
    allowed = cache.get('immich:allowed-assets') or {}
    if asset_id in allowed:
        return True
    for album in list_albums():
        if album['cover'] == asset_id:
            return True
    return False


def fetch_thumbnail(asset_id, size='thumbnail'):
    """Zwraca (bajty, content-type). size: 'thumbnail' (mała) albo 'preview' (duża)."""
    resp = _request('GET', f'/assets/{asset_id}/thumbnail', params={'size': size}, headers={'Accept': 'image/*'})
    return resp.content, resp.headers.get('Content-Type', 'image/jpeg')


def asset_info(asset_id):
    """Szczegóły zdjęcia z Immicha, w tym exifInfo (aparat, obiektyw, GPS, miasto)."""
    return _request('GET', f'/assets/{asset_id}').json()


def download_original(asset_id):
    """Oryginalny plik zdjęcia: (bajty, content-type)."""
    resp = _request('GET', f'/assets/{asset_id}/original', headers={'Accept': '*/*'}, timeout=120)
    return resp.content, resp.headers.get('Content-Type', 'application/octet-stream')

