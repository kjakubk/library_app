from django import template
from django.urls import reverse

from portfolio import photo_media

register = template.Library()


@register.filter
def rendition(photo, width=960):
    """Adres wariantu WebP o danej szerokości: {{ photo|rendition:480 }}."""
    if not photo or not getattr(photo, 'image', None):
        return ''
    return photo_media.rendition_url(photo, int(width))


@register.filter
def srcset(photo):
    if not photo or not getattr(photo, 'image', None):
        return ''
    return photo_media.srcset(photo)


@register.filter
def ratio_str(photo):
    """Proporcje bez lokalizacji (kropka dziesiętna) — do CSS."""
    return f'{photo.ratio:.4f}'


@register.filter
def pad_str(photo):
    return f'{100 / photo.ratio:.3f}'


@register.simple_tag
def photo_data(photo, show_exif=True, show_location=True, private=False):
    """Atrybuty data-* dla przeglądarki pełnoekranowej (bez współrzędnych GPS)."""
    from django.utils.html import format_html_join
    attrs = {
        'data-id': photo.pk,
        'data-srcset': photo_media.srcset(photo),
        'data-src': photo_media.rendition_url(photo, 1600),
        'data-title': photo.title or '',
        'data-desc': photo.description or '',
        'data-date': photo.taken_at.strftime('%d.%m.%Y') if photo.taken_at else '',
        'data-color': photo.color or '',
    }
    if show_location:
        attrs['data-place'] = photo.location or ''
    if show_exif:
        attrs['data-camera'] = photo.camera or ''
        attrs['data-lens'] = photo.lens or ''
        attrs['data-exif'] = photo.exif_summary
    if private:
        attrs['data-edit'] = reverse('edit_photo', args=[photo.pk])
        attrs['data-original'] = photo.image.url if photo.image else ''
        if photo.album_id:
            attrs['data-album'] = photo.album.name
            attrs['data-album-url'] = reverse('portfolio_album', args=[photo.album_id])
    return format_html_join(' ', '{}="{}"', attrs.items())
