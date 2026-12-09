"""Wyszukiwarka globalna (Ctrl+K): jedno zapytanie przeszukuje wszystkie kolekcje."""
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import JsonResponse
from django.urls import reverse
from django.utils.http import urlencode

from .collections_meta import COLLECTIONS, first_image
from .templatetags.collection_tags import catalog_no, thumb

PER_COLLECTION = 6


@login_required
def global_search(request):
    query = (request.GET.get('q') or '').strip()
    if len(query) < 2:
        return JsonResponse({'query': query, 'groups': []})

    groups = []
    for c in COLLECTIONS:
        cond = Q()
        for field in c['search']:
            cond |= Q(**{f'{field}__icontains': query})
        objects = list(c['model'].objects.filter(cond)[:PER_COLLECTION])
        if not objects:
            continue
        items = []
        for obj in objects:
            name, needs_pk = c['detail_url']
            img = first_image(obj, c['images'])
            items.append({
                'title': c['title'](obj),
                'meta': c['meta'](obj),
                'catalog_no': catalog_no(obj.pk, c['prefix']),
                'url': reverse(name, args=[obj.pk]) if needs_pk else reverse(name),
                'thumb': thumb(img, 120) if img else '',
            })
        groups.append({
            'key': c['key'], 'name': c['name'], 'icon': c['icon'],
            'more_url': f"{reverse(c['list_url'])}?{urlencode({'q': query})}",
            'items': items,
        })
    return JsonResponse({'query': query, 'groups': groups})


@login_required
def book_isbn_diagnostics(request):
    """Strona diagnostyczna: co każde źródło zwraca dla danego ISBN i dlaczego okładka została odrzucona."""
    from django.shortcuts import render
    from .book_services import diagnose_isbn
    isbn = (request.GET.get('isbn') or '').strip()
    report = diagnose_isbn(isbn) if isbn else None
    return render(request, 'library/book_diagnostics.html', {'isbn': isbn, 'report': report})


@login_required
def duplicates_check(request):
    """JSON: czy przedmiot o takich danych już jest w kolekcji. Używane przez formularze i skaner."""
    from django.http import JsonResponse
    from . import duplicates
    key = request.GET.get('key', '')
    data = {k: v for k, v in request.GET.items() if k not in ('key', 'exclude')}
    exclude = request.GET.get('exclude')
    matches = duplicates.find(key, data, exclude_pk=int(exclude) if exclude and exclude.isdigit() else None)
    return JsonResponse({'matches': matches})
