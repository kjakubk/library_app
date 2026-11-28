"""Wypożyczenia przedmiotów z dowolnej kolekcji."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.net_utils import safe_next_url

from .collections_meta import BY_KEY, COLLECTIONS
from .forms import LoanForm
from .models import Loan


def collection_for_model(model):
    for c in COLLECTIONS:
        if c['model'] is model:
            return c
    return None


def item_url(collection, obj):
    name, with_pk = collection['detail_url']
    return reverse(name, args=[obj.pk]) if with_pk else reverse(name)


def describe_loan(loan):
    """Słownik do szablonu: wypożyczenie + kolekcja + link do przedmiotu (może już nie istnieć)."""
    model = loan.content_type.model_class()
    collection = collection_for_model(model)
    obj = loan.item
    return {
        'loan': loan,
        'collection': collection,
        'item': obj,
        'title': collection['title'](obj) if (collection and obj) else 'Usunięty przedmiot',
        'url': item_url(collection, obj) if (collection and obj) else '',
    }


@login_required
def loan_list(request):
    show = request.GET.get('pokaz', 'aktywne')
    loans = Loan.objects.select_related('content_type')
    active = [describe_loan(l) for l in loans.filter(returned_on__isnull=True).order_by('due_on', 'lent_on')]
    returned = [describe_loan(l) for l in loans.filter(returned_on__isnull=False).order_by('-returned_on')[:100]] if show == 'wszystkie' else []
    today = timezone.localdate()
    return render(request, 'library/loan_list.html', {
        'active_loans': active,
        'returned_loans': returned,
        'show': show,
        'overdue_count': sum(1 for l in active if l['loan'].is_overdue),
        'returned_count': loans.filter(returned_on__isnull=False).count(),
        'today': today,
    })


@login_required
@require_POST
def loan_create(request, key, pk):
    collection = BY_KEY.get(key)
    if not collection:
        raise Http404
    obj = get_object_or_404(collection['model'], pk=pk)
    back = safe_next_url(request, item_url(collection, obj))
    if Loan.objects.filter(content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk,
                           returned_on__isnull=True).exists():
        messages.warning(request, 'Ten przedmiot jest już wypożyczony — najpierw oznacz zwrot.')
        return redirect(back)
    form = LoanForm(request.POST)
    if form.is_valid():
        loan = form.save(commit=False)
        loan.item = obj
        loan.save()
        cache.delete('nav_active_loans')
        messages.success(request, f'Zapisano wypożyczenie: „{collection["title"](obj)}” → {loan.borrower}.')
    else:
        errors = '; '.join(e for errs in form.errors.values() for e in errs)
        messages.error(request, f'Nie zapisano wypożyczenia: {errors}')
    return redirect(back)


@login_required
@require_POST
def loan_return(request, pk):
    loan = get_object_or_404(Loan, pk=pk)
    if loan.returned_on:
        loan.returned_on = None
        messages.info(request, f'Cofnięto zwrot — przedmiot znów jest u: {loan.borrower}.')
    else:
        loan.returned_on = timezone.localdate()
        messages.success(request, f'Oznaczono zwrot od: {loan.borrower}.')
    loan.save(update_fields=['returned_on'])
    cache.delete('nav_active_loans')
    return redirect(safe_next_url(request, reverse('loan_list')))


@login_required
@require_POST
def loan_delete(request, pk):
    loan = get_object_or_404(Loan, pk=pk)
    loan.delete()
    cache.delete('nav_active_loans')
    messages.info(request, 'Usunięto wpis o wypożyczeniu.')
    return redirect(safe_next_url(request, reverse('loan_list')))
