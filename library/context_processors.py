from django.core.cache import cache

from .collections_meta import COLLECTIONS, collection_for_path


def navigation(request):
    """Dane do nawigacji: lista kolekcji z licznikami (cache 60 s) i aktywna kolekcja."""
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return {}
    counts = cache.get('nav_collection_counts')
    if counts is None:
        counts = {c['key']: c['model'].objects.count() for c in COLLECTIONS}
        cache.set('nav_collection_counts', counts, 60)
    active_loans = cache.get('nav_active_loans')
    if active_loans is None:
        from .models import Loan
        active_loans = Loan.objects.filter(returned_on__isnull=True).count()
        cache.set('nav_active_loans', active_loans, 60)
    nav = [
        {'key': c['key'], 'name': c['name'], 'icon': c['icon'], 'url': c['list_url'],
         'add_url': c['add_url'], 'path': c['path'], 'count': counts.get(c['key'], 0)}
        for c in COLLECTIONS
    ]
    active = collection_for_path(request.path)
    return {
        'nav_collections': nav,
        'active_collection': active['key'] if active else '',
        'nav_total_items': sum(counts.values()),
        'nav_active_loans': active_loans,
        'nav_wishlist': _wishlist_count(),
        'nav_valuations': _pending_valuations(),
        'nav_family_count': _family_count(),
    }


def _wishlist_count():
    from django.core.cache import cache
    count = cache.get('nav_wishlist')
    if count is None:
        from .models import WishlistItem
        count = WishlistItem.objects.filter(acquired_on__isnull=True).count()
        cache.set('nav_wishlist', count, 60)
    return count


def _pending_valuations():
    from django.core.cache import cache
    count = cache.get('nav_valuations')
    if count is None:
        from .models import Valuation
        count = Valuation.objects.filter(status='pending').count()
        cache.set('nav_valuations', count, 60)
    return count



def _family_count():
    count = cache.get('nav_family_count')
    if count is None:
        from genealogy.models import Person
        count = Person.objects.count()
        cache.set('nav_family_count', count, 60)
    return count
