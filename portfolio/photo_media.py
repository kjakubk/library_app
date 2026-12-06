"""Pliki pochodne zdjęć portfolio: wymiary, kolor, GPS i warianty WebP w kilku rozmiarach.

Warianty (renditions) powstają przy pierwszym użyciu i są zapisywane w MEDIA_ROOT/renditions/<szerokość>/.
Zapisujemy je bez metadanych EXIF, więc nie zawierają współrzędnych GPS ani numeru seryjnego aparatu —
tylko one są pokazywane w publicznym portfolio (oryginały nigdy).
"""
import os

from django.conf import settings
from django.urls import reverse

RENDITION_DIR = 'renditions'
RENDITION_WIDTHS = (480, 960, 1600, 2400)
GPS_IFD = 0x8825


def _dms_to_decimal(dms, ref):
    try:
        degrees, minutes, seconds = (float(x) for x in dms)
    except (TypeError, ValueError):
        return None
    value = degrees + minutes / 60 + seconds / 3600
    if str(ref).upper() in ('S', 'W'):
        value = -value
    return round(value, 6)


def read_gps(img):
    try:
        gps = img.getexif().get_ifd(GPS_IFD)
    except Exception:
        return None, None
    if not gps or 2 not in gps or 4 not in gps:
        return None, None
    lat = _dms_to_decimal(gps.get(2), gps.get(1, 'N'))
    lon = _dms_to_decimal(gps.get(4), gps.get(3, 'E'))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None, None
    return lat, lon


def fill_metadata(photo):
    """Uzupełnia wymiary (po obrocie EXIF), dominujący kolor i GPS. Zwraca listę zmienionych pól."""
    if not photo.image:
        return []
    try:
        from PIL import Image, ImageOps
        with Image.open(photo.image.path) as img:
            lat, lon = read_gps(img)
            img = ImageOps.exif_transpose(img)
            width, height = img.size
            small = img.convert('RGB').resize((1, 1), Image.Resampling.BOX)
            r, g, b = small.getpixel((0, 0))
    except Exception:
        return []
    changed = []
    if photo.width != width or photo.height != height:
        photo.width, photo.height = width, height
        changed += ['width', 'height']
    color = f'#{r:02x}{g:02x}{b:02x}'
    if photo.color != color:
        photo.color = color
        changed.append('color')
    if lat is not None and photo.gps_lat is None:
        photo.gps_lat, photo.gps_lon = lat, lon
        changed += ['gps_lat', 'gps_lon']
    return changed


def _rendition_name(photo, width):
    base, _ext = os.path.splitext(photo.image.name)
    return f'{RENDITION_DIR}/{width}/{base}.webp'


def rendition_path(photo, width):
    return os.path.join(settings.MEDIA_ROOT, _rendition_name(photo, width))


def widths_for(photo):
    """Rozmiary sensowne dla danego zdjęcia — bez powiększania małych plików."""
    original = photo.width or RENDITION_WIDTHS[-1]
    widths = [w for w in RENDITION_WIDTHS if w < original]
    if len(widths) < len(RENDITION_WIDTHS):
        widths.append(min(original, RENDITION_WIDTHS[-1]) if original < RENDITION_WIDTHS[-1] else RENDITION_WIDTHS[-1])
    return sorted(set(widths)) or [RENDITION_WIDTHS[0]]


def nearest_width(photo, wanted):
    widths = widths_for(photo)
    for w in widths:
        if w >= wanted:
            return w
    return widths[-1]


def ensure_rendition(photo, width):
    """Tworzy wariant WebP (jeśli brakuje lub oryginał jest nowszy). Zwraca ścieżkę albo None."""
    if not photo.image:
        return None
    try:
        src = photo.image.path
    except Exception:
        return None
    dest = rendition_path(photo, width)
    try:
        if os.path.exists(dest) and os.path.getmtime(dest) >= os.path.getmtime(src):
            return dest
        from PIL import Image, ImageOps
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with Image.open(src) as img:
            icc = img.info.get('icc_profile')
            img = ImageOps.exif_transpose(img)
            if img.mode not in ('RGB', 'RGBA'):
                img = img.convert('RGBA' if 'A' in img.getbands() else 'RGB')
            if img.width > width:
                img = img.resize((width, max(1, round(img.height * width / img.width))), Image.Resampling.LANCZOS)
            tmp = dest + '.tmp'
            params = {'quality': 82 if width <= 960 else 86, 'method': 4}
            if icc:
                params['icc_profile'] = icc
            img.save(tmp, 'WEBP', **params)
            os.replace(tmp, dest)
        return dest
    except Exception:
        return None


def rendition_url(photo, width):
    """Bezpośredni adres pliku, gdy już istnieje; inaczej adres widoku, który go utworzy."""
    width = nearest_width(photo, width)
    if photo.image and os.path.exists(rendition_path(photo, width)):
        return settings.MEDIA_URL + _rendition_name(photo, width)
    return reverse('photo_rendition', args=[photo.pk, width])


def srcset(photo):
    return ', '.join(f'{rendition_url(photo, w)} {w}w' for w in widths_for(photo))
