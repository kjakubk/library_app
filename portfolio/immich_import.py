"""Import zdjęć z Immicha do portfolio — Immich trzyma oryginały, portfolio dostaje kopię z opisem.

Zdjęcie już zaimportowane (to samo ID w Immichu) jest pomijane, więc synchronizacja albumu
dociąga tylko nowe zdjęcia.
"""
import io
import os
from datetime import datetime
from fractions import Fraction

from django.core.files.base import ContentFile

from . import immich
from .models import Photo

PIL_FRIENDLY = ('image/jpeg', 'image/png', 'image/webp', 'image/tiff')
MAX_PER_REQUEST = 20


def _fmt_number(value, suffix=''):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ''
    text = f'{number:.1f}'.rstrip('0').rstrip('.')
    return f'{text}{suffix}'


def _fmt_exposure(value):
    if value in (None, ''):
        return ''
    text = str(value)
    if '/' in text:
        return text if text.endswith('s') else f'{text}s'
    try:
        seconds = float(text)
    except ValueError:
        return text
    if 0 < seconds < 1:
        return f'1/{Fraction(seconds).limit_denominator(10000).denominator}s'
    return _fmt_number(seconds, 's')


def _taken_date(info, exif):
    for raw in (exif.get('dateTimeOriginal'), info.get('localDateTime'), info.get('fileCreatedAt')):
        if raw:
            try:
                return datetime.fromisoformat(str(raw).replace('Z', '+00:00')).date()
            except ValueError:
                continue
    return None


def _metadata(info):
    exif = info.get('exifInfo') or {}
    make, model = (exif.get('make') or '').strip(), (exif.get('model') or '').strip()
    camera = model if (not make or make.lower() in model.lower()) else f'{make} {model}'
    place = ', '.join(p for p in (exif.get('city'), exif.get('country')) if p)
    lat, lon = exif.get('latitude'), exif.get('longitude')
    return {
        'camera': camera[:100] or None,
        'lens': (exif.get('lensModel') or '')[:150] or None,
        'focal_length': _fmt_number(exif.get('focalLength'), 'mm') or None,
        'aperture': ('f/' + _fmt_number(exif.get('fNumber'))) if exif.get('fNumber') else None,
        'shutter_speed': _fmt_exposure(exif.get('exposureTime')) or None,
        'iso': str(exif['iso']) if exif.get('iso') else None,
        'taken_at': _taken_date(info, exif),
        'location': place[:200] or None,
        'description': (exif.get('description') or '').strip() or None,
        'gps_lat': float(lat) if lat not in (None, '') else None,
        'gps_lon': float(lon) if lon not in (None, '') else None,
    }


def _image_bytes(asset_id, original_name):
    """Oryginał, jeśli Pillow go otworzy (JPEG/PNG/WebP/TIFF); inaczej (np. HEIC, RAW) duży podgląd JPEG."""
    content, ctype = immich.download_original(asset_id)
    ctype = (ctype or '').split(';')[0].strip().lower()
    stem = os.path.splitext(os.path.basename(original_name or asset_id))[0] or asset_id
    if ctype in PIL_FRIENDLY:
        try:
            from PIL import Image
            with Image.open(io.BytesIO(content)) as img:
                img.verify()
            ext = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp', 'image/tiff': '.tif'}[ctype]
            return content, stem + ext
        except Exception:
            pass
    preview, _ = immich.fetch_thumbnail(asset_id, 'preview')
    return preview, stem + '.jpg'


def import_asset(asset_id, album=None):
    """Zwraca (Photo, 'imported') albo (None, powód: 'exists' | 'not_image')."""
    if Photo.objects.filter(immich_asset_id=asset_id).exists():
        return None, 'exists'
    info = immich.asset_info(asset_id)
    if (info.get('type') or 'IMAGE') != 'IMAGE':
        return None, 'not_image'
    content, filename = _image_bytes(asset_id, info.get('originalFileName'))
    meta = _metadata(info)
    photo = Photo(album=album, immich_asset_id=asset_id, **meta)
    if album is not None:
        last = Photo.objects.filter(album=album).order_by('-sort_order').values_list('sort_order', flat=True).first() or 0
        photo.sort_order = last + 1
    photo.image.save(filename, ContentFile(content), save=False)
    photo.save()
    return photo, 'imported'


def import_assets(asset_ids, album=None, limit=MAX_PER_REQUEST):
    """Importuje do `limit` nowych zdjęć. Zwraca słownik z licznikami i liczbą pozostałych."""
    result = {'imported': 0, 'exists': 0, 'skipped': 0, 'errors': 0, 'remaining': 0, 'last_error': ''}
    pending = [a for a in asset_ids if not Photo.objects.filter(immich_asset_id=a).exists()]
    result['exists'] = len(asset_ids) - len(pending)
    for asset_id in pending[:limit]:
        try:
            _photo, status = import_asset(asset_id, album)
        except immich.ImmichError as exc:
            result['errors'] += 1
            result['last_error'] = str(exc)
            continue
        if status == 'imported':
            result['imported'] += 1
        elif status == 'exists':
            result['exists'] += 1
        else:
            result['skipped'] += 1
    result['remaining'] = max(0, len(pending) - limit)
    return result


def summary(result):
    parts = [f"Zaimportowano: {result['imported']}"]
    if result['exists']:
        parts.append(f"już były w portfolio: {result['exists']}")
    if result['skipped']:
        parts.append(f"pominięto filmy: {result['skipped']}")
    if result['errors']:
        parts.append(f"błędy: {result['errors']} ({result['last_error']})")
    text = ', '.join(parts) + '.'
    if result['remaining']:
        text += f" Zostało jeszcze {result['remaining']} — kliknij ponownie, żeby dociągnąć kolejne."
    return text
