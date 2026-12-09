"""Lista życzeń: rzeczy do kupienia z każdej kolekcji, z ostrzeżeniem „już to masz”."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from core.net_utils import safe_next_url

from . import duplicates
from .collections_meta import BY_KEY
from .forms import WishlistItemForm
from .models import WishlistItem


@login_required
def wishlist(request):
    if request.method == 'POST':
        form = WishlistItemForm(request.POST)
        if form.is_valid():
            item = form.save()
            cache.delete('nav_wishlist')
            owned = duplicates.find(item.collection, item.duplicate_data())
            if owned:
                messages.warning(request, f'Dodano „{item.title}” — ale wygląda na to, że już to masz ({owned[0]["number"]}).')
            else:
                messages.success(request, f'Dodano do listy życzeń: „{item.title}”.')
            return redirect('wishlist')
    else:
        form = WishlistItemForm(initial={'collection': request.GET.get('kolekcja', 'book')})

    pending = list(WishlistItem.objects.filter(acquired_on__isnull=True))
    for item in pending:
        item.owned = duplicates.find(item.collection, item.duplicate_data(), limit=1)
        meta = BY_KEY.get(item.collection)
        item.icon = meta['icon'] if meta else 'bi-bag'
    total = sum((i.target_price or 0) for i in pending)
    return render(request, 'library/wishlist.html', {
        'form': form,
        'pending': pending,
        'acquired': WishlistItem.objects.filter(acquired_on__isnull=False).order_by('-acquired_on')[:20],
        'total_price': total,
    })


@login_required
@require_POST
def wishlist_acquired(request, pk):
    """„Kupione”: zaznacza pozycję i otwiera formularz kolekcji z wypełnionymi danymi."""
    item = get_object_or_404(WishlistItem, pk=pk)
    item.acquired_on = timezone.localdate()
    item.save(update_fields=['acquired_on'])
    cache.delete('nav_wishlist')
    meta = BY_KEY.get(item.collection)
    if not meta:
        return redirect('wishlist')
    messages.success(request, f'„{item.title}” oznaczone jako kupione — uzupełnij dane i zapisz w kolekcji.')
    return redirect(f"{reverse(meta['add_url'])}?{urlencode(item.form_initial())}")


@login_required
@require_POST
def wishlist_restore(request, pk):
    item = get_object_or_404(WishlistItem, pk=pk)
    item.acquired_on = None
    item.save(update_fields=['acquired_on'])
    cache.delete('nav_wishlist')
    messages.info(request, f'„{item.title}” wróciło na listę życzeń.')
    return redirect('wishlist')


@login_required
def wishlist_edit(request, pk):
    item = get_object_or_404(WishlistItem, pk=pk)
    form = WishlistItemForm(request.POST or None, instance=item)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Zapisano zmiany.')
        return redirect('wishlist')
    return render(request, 'library/wishlist_edit.html', {'form': form, 'item': item})


@login_required
@require_POST
def wishlist_delete(request, pk):
    item = get_object_or_404(WishlistItem, pk=pk)
    item.delete()
    cache.delete('nav_wishlist')
    messages.info(request, f'Usunięto z listy życzeń: „{item.title}”.')
    return redirect(safe_next_url(request, reverse('wishlist')))
