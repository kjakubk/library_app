"""
Filtry szablonów dla kolekcji:
- catalog_no: numer katalogowy, np. {{ item.pk|catalog_no:"POR" }} -> POR-0042
- thumb: miniatura zdjęcia generowana przy pierwszym użyciu, np. {{ item.image_1|thumb }} lub {{ item.image|thumb:640 }}
"""
import os

from django import template
from django.conf import settings

register = template.Library()

THUMB_DIR = 'thumbs'


@register.filter
def catalog_no(pk, prefix='KOL'):
    try:
        return f'{prefix}-{int(pk):04d}'
    except (TypeError, ValueError):
        return ''


@register.filter
def thumb(image_field, size=480):
    """
    Zwraca URL miniatury (najdłuższy bok = size px, JPEG). Miniatura powstaje raz i jest zapisywana
    w MEDIA_ROOT/thumbs/<size>/... Gdy coś pójdzie nie tak — zwraca oryginalny URL.
    """
    if not image_field:
        return ''
    try:
        size = int(size)
        original_url = image_field.url
        name = image_field.name
    except Exception:
        return ''
    try:
        src_path = image_field.path
    except Exception:
        return original_url  # magazyn bez ścieżek lokalnych (np. S3)

    base, _ext = os.path.splitext(name)
    thumb_name = f'{THUMB_DIR}/{size}/{base}.jpg'
    thumb_path = os.path.join(settings.MEDIA_ROOT, thumb_name)

    try:
        if not os.path.exists(thumb_path) or os.path.getmtime(thumb_path) < os.path.getmtime(src_path):
            from PIL import Image, ImageOps
            os.makedirs(os.path.dirname(thumb_path), exist_ok=True)
            with Image.open(src_path) as img:
                img = ImageOps.exif_transpose(img)
                if img.width <= size and img.height <= size and name.lower().endswith(('.jpg', '.jpeg')):
                    return original_url
                img.thumbnail((size, size))
                if img.mode not in ('RGB', 'L'):
                    bg = Image.new('RGB', img.size, (255, 255, 255))
                    bg.paste(img, mask=img.convert('RGBA').split()[-1])
                    img = bg
                img.save(thumb_path, 'JPEG', quality=82, optimize=True, progressive=True)
        return settings.MEDIA_URL + thumb_name
    except Exception:
        return original_url


@register.inclusion_tag('library/partials/loan_panel.html', takes_context=True)
def loan_panel(context, obj):
    """Panel „Wypożyczenia” dla przedmiotu z kolekcji (+ zakup i miejsce, jeśli są uzupełnione)."""
    from django.contrib.contenttypes.models import ContentType

    from ..forms import LoanForm
    from ..models import Loan
    from ..views_loans import collection_for_model

    if not obj or not getattr(obj, 'pk', None):
        return {'show': False}
    collection = collection_for_model(type(obj))
    loans = list(Loan.objects.filter(content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk)
                 .order_by('returned_on', '-lent_on')[:10])
    active = next((l for l in loans if l.is_active), None)
    request = context.get('request')
    return {
        'show': collection is not None,
        'obj': obj,
        'collection': collection,
        'active_loan': active,
        'past_loans': [l for l in loans if not l.is_active],
        'form': LoanForm(),
        'request': request,
        'csrf_token': context.get('csrf_token'),
    }


@register.inclusion_tag('library/partials/valuation_panel.html', takes_context=True)
def valuation_panel(context, obj):
    """Ostatnia wycena AI przedmiotu i przycisk „Wyceń” (tylko dla kolekcji objętych wyceną)."""
    from django.conf import settings
    from ..valuation import latest_for
    from ..views_loans import collection_for_model
    meta = collection_for_model(type(obj)) if obj is not None else None
    if not meta or meta['key'] not in settings.AI_VALUATION_COLLECTIONS or not getattr(obj, 'pk', None):
        return {'show': False}
    return {'show': True, 'v': latest_for(obj), 'key': meta['key'], 'obj': obj,
            'configured': bool(settings.ANTHROPIC_API_KEY),
            'request': context.get('request'), 'csrf_token': context.get('csrf_token')}
