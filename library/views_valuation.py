"""Ekran wycen AI: przegląd, akceptacja (pojedynczo i zbiorczo), cofnięcie, uruchamianie wyceny w tle."""
import os
import subprocess
import sys
from collections import OrderedDict
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.net_utils import safe_next_url
from core.notify import _status_dir, read_status

from .collections_meta import BY_KEY, first_image
from .management.commands.wycen import EST_COST_PER_ITEM
from .models import Valuation
from .templatetags.collection_tags import thumb
from .valuation import ValuationError, apply_price, items_to_value
from .views_loans import collection_for_model, item_url


def _row(v):
    obj = v.item
    meta = collection_for_model(type(obj)) if obj is not None else None
    img = first_image(obj, meta['images']) if (obj is not None and meta) else None
    price = getattr(obj, 'price', None) if obj is not None else None
    try:
        own = Decimal(str(price).replace(',', '.').replace('zł', '').strip()) if price not in (None, '') else None
    except Exception:
        own = None
    diff = None
    if own and v.estimate is not None:
        diff = round((v.estimate - own) / own * 100) if own else None
    return {
        'v': v, 'obj': obj, 'meta': meta,
        'title': meta['title'](obj) if (meta and obj is not None) else 'Usunięty przedmiot',
        'url': item_url(meta, obj) if (meta and obj is not None) else '',
        'thumb': thumb(img, 160) if img else None,
        'own_price': own, 'diff_pct': diff,
    }


def spawn_valuation(*args):
    """Uruchamia `manage.py wycen …` w tle (żeby strona nie czekała minutami na odpowiedź)."""
    log = open(os.path.join(_status_dir(), 'wycena.log'), 'a')
    subprocess.Popen([sys.executable, os.path.join(settings.BASE_DIR, 'manage.py'), 'wycen', *args],
                     cwd=str(settings.BASE_DIR), stdout=log, stderr=subprocess.STDOUT, start_new_session=True)


@login_required
def valuation_list(request):
    pending = [_row(v) for v in Valuation.objects.filter(status='pending').order_by('-created_at')]
    errors = [_row(v) for v in Valuation.objects.filter(status='error').order_by('-created_at')[:10]]
    recent = [_row(v) for v in Valuation.objects.filter(status__in=['accepted', 'rejected']).order_by('-reviewed_at')[:15]]
    month_start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    todo = items_to_value()
    status = read_status('ai_valuation')
    return render(request, 'library/valuations.html', {
        'pending': pending, 'errors': errors, 'recent': recent,
        'todo_count': len(todo), 'todo_cost': len(todo) * EST_COST_PER_ITEM,
        'budget': settings.AI_VALUATION_BUDGET_USD,
        'cost_month': Valuation.objects.filter(created_at__gte=month_start).aggregate(s=Sum('cost_usd'))['s'] or 0,
        'cost_total': Valuation.objects.aggregate(s=Sum('cost_usd'))['s'] or 0,
        'pending_sum': sum((r['v'].estimate or 0) for r in pending),
        'own_sum': sum((r['own_price'] or 0) for r in pending),
        'configured': bool(settings.ANTHROPIC_API_KEY),
        'running': status.get('running') and status,
        'collections': [BY_KEY[k]['name'] for k in settings.AI_VALUATION_COLLECTIONS if k in BY_KEY],
        'model_name': settings.AI_VALUATION_MODEL,
    })


@login_required
@require_POST
def valuation_accept(request, pk):
    v = get_object_or_404(Valuation, pk=pk, status='pending')
    try:
        apply_price(v)
        messages.success(request, f'Przyjęto wycenę {v.estimate:.0f} zł.')
    except ValuationError as exc:
        messages.error(request, str(exc))
    cache.delete('nav_valuations')
    return redirect(safe_next_url(request, reverse('valuation_list')))


@login_required
@require_POST
def valuation_reject(request, pk):
    v = get_object_or_404(Valuation, pk=pk, status='pending')
    v.status = 'rejected'
    v.reviewed_at = timezone.now()
    v.save(update_fields=['status', 'reviewed_at'])
    cache.delete('nav_valuations')
    messages.info(request, 'Odrzucono wycenę — cena przedmiotu bez zmian.')
    return redirect(safe_next_url(request, reverse('valuation_list')))


@login_required
@require_POST
def valuation_bulk(request):
    ids = [int(i) for i in request.POST.getlist('ids') if str(i).isdigit()]
    action = request.POST.get('action')
    count = 0
    for v in Valuation.objects.filter(pk__in=ids, status='pending'):
        if action == 'accept':
            try:
                apply_price(v)
                count += 1
            except ValuationError:
                pass
        elif action == 'reject':
            v.status, v.reviewed_at = 'rejected', timezone.now()
            v.save(update_fields=['status', 'reviewed_at'])
            count += 1
    cache.delete('nav_valuations')
    messages.success(request, f'{"Przyjęto" if action == "accept" else "Odrzucono"} wyceny: {count}.')
    return redirect('valuation_list')


@login_required
@require_POST
def valuation_undo(request, pk):
    """Cofnięcie akceptacji: przywraca poprzednią cenę i wraca do „do przejrzenia”."""
    v = get_object_or_404(Valuation, pk=pk, status__in=['accepted', 'rejected'])
    obj = v.item
    if v.status == 'accepted' and obj is not None:
        field = obj._meta.get_field('price')
        if field.get_internal_type() == 'DecimalField':
            obj.price = Decimal(v.previous_price) if v.previous_price not in ('', 'None') else None
        else:
            obj.price = v.previous_price or None
        obj.save(update_fields=['price'])
    v.status, v.reviewed_at = 'pending', None
    v.save(update_fields=['status', 'reviewed_at'])
    cache.delete('nav_valuations')
    messages.info(request, 'Cofnięto — przywrócono poprzednią cenę.')
    return redirect('valuation_list')


@login_required
@require_POST
def valuation_run(request):
    if not settings.ANTHROPIC_API_KEY:
        messages.error(request, 'Najpierw ustaw ANTHROPIC_API_KEY w .env na serwerze.')
        return redirect('valuation_list')
    if read_status('ai_valuation').get('running'):
        messages.warning(request, 'Wycena już trwa.')
        return redirect('valuation_list')
    key, pk = request.POST.get('key', ''), request.POST.get('pk', '')
    if key in BY_KEY and pk.isdigit():
        spawn_valuation('--przedmiot', f'{key}:{pk}', '--bez-powiadomienia')
        messages.success(request, 'Wycena przedmiotu ruszyła w tle — wynik pojawi się tu za ok. pół minuty (odśwież stronę).')
        return redirect(safe_next_url(request, reverse('valuation_list')))
    limit = request.POST.get('limit', '')
    args = ['--limit', limit] if limit.isdigit() else []
    spawn_valuation(*args)
    messages.success(request, 'Wycena ruszyła w tle. Postęp widać na tej stronie; po zakończeniu dostaniesz WhatsAppa (jeśli skonfigurowany).')
    return redirect('valuation_list')
