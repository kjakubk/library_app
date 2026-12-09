"""Wspólny mechanizm list i formularzy kolekcji.

Zamiast sześciu niemal identycznych zestawów widoków (lista z filtrami i statystykami, dodawanie,
edycja, usuwanie) jest jedna implementacja sterowana konfiguracją COLLECTION_VIEWS. Szablony
zostają osobne — dostają dokładnie te same zmienne co wcześniej (np. `genre_stats`, `top_artist`,
`available_platforms`), więc wygląd stron się nie zmienia.

Nowa kolekcja = wpis w collections_meta.COLLECTIONS + wpis tutaj + szablony listy i formularza.
Książki i porcelana mają własne, rozbudowane widoki (import, galerie, duplikowanie) w views.py.
"""
from dataclasses import dataclass, field
from functools import reduce
from operator import or_
from typing import Callable, Optional

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.net_utils import safe_next_url

from . import duplicates
from .forms import (
    AntiqueForm, BoardGameForm, ConsoleHardwareForm, DigitalGameForm, VideoGameForm, VinylRecordForm,
)
from .models import Antique, BoardGame, ConsoleHardware, DigitalGame, VideoGame, VinylRecord
from .pagination import paginate


@dataclass
class Facet:
    """Pole, po którym liczymy statystyki (i opcjonalnie filtrujemy listę).

    Zmienne w szablonie: available_<plural>, total_<plural>_count, <field>_stats, top_<field>, selected_<field>.
    """
    field: str
    plural: str
    filterable: bool = True


@dataclass
class CollectionViews:
    key: str
    model: type
    form: type
    list_template: str
    form_template: str
    list_url: str
    default_sort: str
    search: list
    sorts: list
    facets: list
    photo_fields: list
    msg_created: str
    msg_updated: str
    msg_deleted: str
    title_create: str = ''
    title_edit: str = ''
    empty_top: str = '—'
    fallback_sort: Optional[str] = None
    extra_context: dict = field(default_factory=dict)
    before_save: Optional[Callable] = None  # (request, obj) → None, np. dociągnięcie okładki z adresu


def _attach_remote_cover(request, game):
    from .views import _attach_remote_image
    remote = (request.POST.get('remote_cover_url') or '').strip()
    if remote and not request.FILES.get('cover_image'):
        _attach_remote_image(game.cover_image, remote, f'cover_{game.title}')


COLLECTION_VIEWS = {c.key: c for c in [
    CollectionViews(
        key='vinyl', model=VinylRecord, form=VinylRecordForm,
        list_template='library/vinyl_list.html', form_template='library/vinyl_form.html', list_url='vinyl_list',
        default_sort='artist', search=['artist', 'title', 'label'],
        sorts=['artist', 'title', 'release_year', 'condition'],
        facets=[Facet('genre', 'genres'), Facet('artist', 'artists', filterable=False)],
        photo_fields=['front_cover', 'back_cover'],
        msg_created='Płyta winylowa została pomyślnie dodana!', msg_updated='Zaktualizowano dane płyty winylowej.',
        msg_deleted='Płyta winylowa została usunięta.',
    ),
    CollectionViews(
        key='videogame', model=VideoGame, form=VideoGameForm,
        list_template='library/video_game_list.html', form_template='library/video_game_form.html', list_url='video_game_list',
        default_sort='title', search=['title', 'platform', 'genre'],
        sorts=['title', 'platform', 'release_year', 'condition'],
        facets=[Facet('platform', 'platforms'), Facet('genre', 'genres')],
        photo_fields=['cover_image', 'media_image'],
        msg_created='Gra wideo została dodana do kolekcji!', msg_updated='Zaktualizowano dane gry.',
        msg_deleted='Gra została usunięta z kolekcji.',
    ),
    CollectionViews(
        key='boardgame', model=BoardGame, form=BoardGameForm,
        list_template='library/board_game_list.html', form_template='library/board_game_form.html', list_url='board_game_list',
        default_sort='title', search=['title', 'publisher', 'category'],
        sorts=['title', 'publisher', 'release_year', 'condition'],
        facets=[Facet('category', 'categories'), Facet('publisher', 'publishers')],
        photo_fields=['box_image', 'board_image'],
        msg_created='Gra planszowa została dodana do kolekcji!', msg_updated='Zaktualizowano dane gry planszowej.',
        msg_deleted='Gra planszowa została usunięta.',
    ),
    CollectionViews(
        key='console', model=ConsoleHardware, form=ConsoleHardwareForm,
        list_template='library/console_list.html', form_template='library/console_form.html', list_url='console_list',
        default_sort='name', search=['name', 'manufacturer', 'category'],
        sorts=['name', 'manufacturer', 'category', 'release_year', 'condition', 'price'],
        facets=[Facet('manufacturer', 'manufacturers'), Facet('category', 'categories')],
        photo_fields=['image'],
        msg_created='Pomyślnie dodano element.', msg_updated='Zaktualizowano pomyślnie.', msg_deleted='Usunięto pomyślnie.',
        title_create='Dodaj konsolę lub akcesorium', title_edit='Edytuj konsolę lub akcesorium',
    ),
    CollectionViews(
        key='antique', model=Antique, form=AntiqueForm,
        list_template='library/antique_list.html', form_template='library/antique_form.html', list_url='antique_list',
        default_sort='name', search=['name', 'material', 'style'],
        sorts=['name', 'material', 'style', 'year_of_origin', 'condition', 'price'],
        facets=[Facet('material', 'materials'), Facet('style', 'styles')],
        photo_fields=['image'],
        msg_created='Pomyślnie dodano antyk.', msg_updated='Zaktualizowano antyk.', msg_deleted='Usunięto pomyślnie.',
        title_create='Dodaj antyk', title_edit='Edytuj antyk',
    ),
    CollectionViews(
        key='digital', model=DigitalGame, form=DigitalGameForm,
        list_template='library/digital_game_list.html', form_template='library/digital_game_form.html', list_url='digital_game_list',
        default_sort='title', fallback_sort='title', search=['title', 'platform', 'genre'],
        sorts=['title', 'platform', 'release_year'],
        facets=[Facet('platform', 'platforms'), Facet('genre', 'genres')],
        photo_fields=['cover_image'], empty_top='Brak',
        msg_created='Dodano grę cyfrową!', msg_updated='Zaktualizowano grę!', msg_deleted='Usunięto grę cyfrową.',
        extra_context={'active_kolekcje': True}, before_save=_attach_remote_cover,
    ),
]}


def _non_empty(qs, field_name):
    return qs.exclude(**{f'{field_name}__isnull': True}).exclude(**{f'{field_name}__exact': ''})


def build_list_context(request, cfg):
    query = request.GET.get('q', '').strip()
    sort_by = request.GET.get('sort', cfg.default_sort)
    all_items = cfg.model.objects.all()
    items = all_items

    if query:
        items = items.filter(reduce(or_, (Q(**{f'{f}__icontains': query}) for f in cfg.search)))

    context = {'query': query, 'current_sort': sort_by, **cfg.extra_context}
    for facet in cfg.facets:
        selected = request.GET.get(facet.field, '').strip() if facet.filterable else ''
        if selected:
            items = items.filter(**{facet.field: selected})
        if facet.filterable:
            context[f'selected_{facet.field}'] = selected

    allowed = {s for name in cfg.sorts for s in (name, f'-{name}')}
    if sort_by in allowed:
        items = items.order_by(sort_by)
    elif cfg.fallback_sort:
        items = items.order_by(cfg.fallback_sort)

    total = all_items.count()
    for facet in cfg.facets:
        available = _non_empty(cfg.model.objects, facet.field).values_list(facet.field, flat=True).distinct().order_by(facet.field)
        raw = _non_empty(cfg.model.objects, facet.field).values(facet.field).annotate(count=Count('id')).order_by('-count')[:6]
        stats = [{facet.field: s[facet.field], 'count': s['count'],
                  'pct': round(s['count'] / total * 100, 1) if total else 0} for s in raw]
        context.update({
            f'available_{facet.plural}': available,
            f'total_{facet.plural}_count': available.count(),
            f'{facet.field}_stats': stats,
            f'top_{facet.field}': stats[0][facet.field] if stats else cfg.empty_top,
        })
        if cfg.key == 'digital':  # starsze nazwy używane w szablonie gier cyfrowych
            context[facet.plural] = available

    photo_q = reduce(or_, ((Q(**{f'{f}__isnull': False}) & ~Q(**{f: ''})) for f in cfg.photo_fields))
    with_photos = all_items.filter(photo_q).count()
    page_obj = paginate(request, items)
    context.update({
        'items': page_obj,
        'page_obj': page_obj,
        'total_collection_count': total,
        'items_with_covers': with_photos,
        'photo_coverage_pct': round(with_photos / total * 100, 1) if total else 0,
        'total_count': items.count(),
    })
    return context


def list_view(key):
    cfg = COLLECTION_VIEWS[key]

    @login_required
    def view(request):
        return render(request, cfg.list_template, build_list_context(request, cfg))
    view.__name__ = f'{key}_list'
    return view


def _form_context(cfg, form, item=None):
    return {
        'form': form,
        'item': item,
        'is_edit': item is not None,
        'title': cfg.title_edit if item is not None else cfg.title_create,
        'duplicates': duplicates.find_for_form(cfg.key, form) if item is None else [],
        **cfg.extra_context,
    }


def _save(request, cfg, form):
    obj = form.save(commit=False)
    if cfg.before_save:
        cfg.before_save(request, obj)
    obj.save()
    form.save_m2m()
    return obj


def create_view(key):
    cfg = COLLECTION_VIEWS[key]

    @login_required
    def view(request):
        if request.method == 'POST':
            form = cfg.form(request.POST, request.FILES)
            if form.is_valid():
                obj = _save(request, cfg, form)
                messages.success(request, cfg.msg_created)
                duplicates.after_create(request, cfg.key, obj)
                return redirect(safe_next_url(request, reverse(cfg.list_url)))
        else:
            # Wstępne wartości z adresu (np. z listy życzeń: ?title=…&platform=…)
            initial = {k: v for k, v in request.GET.items() if k in cfg.form.base_fields}
            form = cfg.form(initial=initial)
        return render(request, cfg.form_template, _form_context(cfg, form))
    view.__name__ = f'{key}_create'
    return view


def edit_view(key):
    cfg = COLLECTION_VIEWS[key]

    @login_required
    def view(request, pk):
        item = get_object_or_404(cfg.model, pk=pk)
        if request.method == 'POST':
            form = cfg.form(request.POST, request.FILES, instance=item)
            if form.is_valid():
                _save(request, cfg, form)
                messages.success(request, cfg.msg_updated)
                return redirect(safe_next_url(request, reverse(cfg.list_url)))
        else:
            form = cfg.form(instance=item)
        return render(request, cfg.form_template, _form_context(cfg, form, item))
    view.__name__ = f'{key}_edit'
    return view


def delete_view(key):
    cfg = COLLECTION_VIEWS[key]

    @login_required
    def view(request, pk):
        item = get_object_or_404(cfg.model, pk=pk)
        if request.method == 'POST':
            item.delete()
            messages.success(request, cfg.msg_deleted)
        return redirect(cfg.list_url)
    view.__name__ = f'{key}_delete'
    return view
