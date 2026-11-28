"""Wspólne stronicowanie list kolekcji (?page=…&per_page=…)."""
from django.core.paginator import Paginator

from core.net_utils import safe_int

PER_PAGE_CHOICES = (24, 48, 96, 200)
DEFAULT_PER_PAGE = 48


def paginate(request, queryset, default=DEFAULT_PER_PAGE):
    per_page = safe_int(request.GET.get('per_page'), default, 1, 1000)
    if per_page not in PER_PAGE_CHOICES:
        per_page = default
    paginator = Paginator(queryset, per_page)
    page = paginator.get_page(request.GET.get('page'))
    page.per_page_choices = PER_PAGE_CHOICES
    page.per_page = per_page
    page.elided_range = list(paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1))
    return page
