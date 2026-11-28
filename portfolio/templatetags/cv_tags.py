from django import template
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

register = template.Library()


@register.simple_tag
def cv_blocks(blocks):
    """Renderuje opis podzielony przez cv_utils.bullet_lines: akapity i listy punktowane (z escapowaniem)."""
    parts = []
    for kind, value in blocks or []:
        if kind == 'ul':
            parts.append(format_html('<ul>{}</ul>', format_html_join('', '<li>{}</li>', ((li,) for li in value))))
        else:
            parts.append(format_html('<p>{}</p>', value))
    return mark_safe(''.join(parts))
