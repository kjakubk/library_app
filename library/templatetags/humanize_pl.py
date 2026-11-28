from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


@register.filter
def zl(value, decimals=0):
    """Kwota po polsku: 12 345 zł (spacja niełamliwa jako separator tysięcy)."""
    try:
        d = Decimal(str(value or 0))
        decimals = int(decimals)
    except (InvalidOperation, ValueError, TypeError):
        return value
    text = f'{d:,.{decimals}f}'.replace(',', ' ').replace('.', ',')
    return f'{text} zł'
