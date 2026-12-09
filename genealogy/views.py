"""Drzewo genealogiczne: drzewo (rodzina / wachlarz), profile, edycja, krewni, wydarzenia, media,
mapa miejsc, import/eksport GEDCOM, ustawienia i publiczny link (tylko do odczytu)."""
import os
import subprocess
import sys
from collections import OrderedDict

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import F, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.net_utils import safe_next_url
from core.notify import _status_dir, read_status

from . import services
from .forms import EventForm, FamilyForm, ImportForm, MediaForm, PersonForm, RelativeForm, TreeSettingsForm
from .models import ChildLink, Event, Family, Media, Person, Place, TreeSettings

RELATIONS = OrderedDict([
    ('ojciec', 'ojca'), ('matka', 'matkę'), ('partner', 'partnera / partnerkę'),
    ('dziecko', 'dziecko'), ('rodzenstwo', 'brata / siostrę'),
])
IMPORT_STATUS = 'genealogy_import'
MODES = {'wachlarz': 'fan', 'potomkowie': 'desc', 'rodzina': 'family'}


# ------------------------------------------------------------------ pomocnicze

def _place_names():
    return list(Place.objects.order_by('name').values_list('name', flat=True)[:2000])


def _person_or_default(request):
    pk = request.GET.get('osoba')
    if pk and pk.isdigit():
        return Person.objects.filter(pk=pk).first() or services.default_person()
    return services.default_person()


def _public_settings(token):
    obj = TreeSettings.get()
    if not obj.is_public or token != obj.public_token:
        raise Http404
    return obj


def _profile_context(person, viewer):
    """Wspólne dane profilu (prywatnego i publicznego)."""
    parents = [p for p in person.parents()]
    my_parents = set(p.pk for p in parents)
    families = []
    for fam in person.own_families:
        partner = fam.other(person)
        kids = []
        for link in fam.child_links.select_related('child').order_by('order', 'child__birth_sort', 'pk'):
            n = services.node(link.child, viewer)
            n['relation_label'] = '' if link.relation == 'birth' else link.get_relation_display()
            kids.append((link, n))
        families.append({'family': fam, 'partner': services.node(partner, viewer) if partner else None, 'children': kids,
                         'marriage': '' if (viewer.public and partner and viewer.hidden(partner)) else fam.marriage_display})
    media = list(Media.objects.filter(Q(person=person) | Q(people=person)).distinct().prefetch_related('people'))
    places = []
    for label, place in (('Urodzenie', person.birth_place), ('Śmierć', person.death_place), ('Pochówek', person.burial_place)):
        if place and place.lat is not None:
            places.append({'lat': place.lat, 'lon': place.lon, 'title': f'{label}: {place.name}', 'date': '', 'url': '', 'thumb': ''})
    for e in person.events.select_related('place'):
        if e.place and e.place.lat is not None:
            places.append({'lat': e.place.lat, 'lon': e.place.lon, 'title': f'{e.get_type_display()}: {e.place.name}', 'date': e.date_display, 'url': '', 'thumb': ''})
    return {
        'person': person,
        'parents': [dict(services.node(p, viewer), label={'M': 'Ojciec', 'F': 'Matka'}.get(p.sex, 'Rodzic')) for p in parents],
        'siblings': [dict(services.node(s, viewer), half=set(x.pk for x in s.parents()) != my_parents) for s in person.siblings()],
        'families': families,
        'timeline': services.timeline(person, viewer),
        'photos': [m for m in media if m.kind == 'photo' and m.is_image],
        'documents': [m for m in media if not (m.kind == 'photo' and m.is_image)],
        'map_points': places,
        'portrait': services.portrait_url(person, 480),
        'viewer': viewer,
        'is_home': TreeSettings.get().home_person_id == person.pk,
        'home_relation': _home_relation(person, viewer),
    }


def _home_relation(person, viewer):
    """„Dla osoby startowej to: pradziadek” — na profilu (bez publicznego widoku, bo to układ prywatny)."""
    home_id = TreeSettings.get().home_person_id
    if viewer.public or not home_id or home_id == person.pk:
        return None
    from .graph import Graph
    from .kinship import relationship
    g = Graph()
    if home_id not in g.people:
        return None
    rel = relationship(g, home_id, person.pk)
    if rel['kind'] == 'none':
        return None
    return {'name': rel['name'], 'home': g.people[home_id],
            'url': reverse('genealogy_kinship') + f'?a={home_id}&b={person.pk}'}


def _add_child(family, child, relation='birth'):
    link, _ = ChildLink.objects.get_or_create(family=family, child=child, defaults={'relation': relation})
    return link


@transaction.atomic
def link_relative(person, relation, other, family=None):
    """Łączy dwie osoby. Zwraca (ok, komunikat)."""
    if other.pk == person.pk:
        return False, 'Nie można połączyć osoby z nią samą.'
    if relation in ('ojciec', 'matka'):
        want_sex = 'M' if relation == 'ojciec' else 'F'
        if other.sex == 'U':
            other.sex = want_sex
            other.save(update_fields=['sex'])
        fam = next(iter(person.parent_families), None)
        if fam is None:
            fam = Family.objects.create(partner1=other)
            _add_child(fam, person)
            return True, ''
        if other.pk in (fam.partner1_id, fam.partner2_id):
            return True, ''
        current = [p for p in (fam.partner1, fam.partner2) if p]
        if any(p.sex == want_sex for p in current) or len(current) == 2:
            return False, f'{person.full_name} ma już {"ojca" if want_sex == "M" else "matkę"} w drzewie.'
        if fam.partner1_id is None:
            fam.partner1 = other
        else:
            fam.partner2 = other
        fam.save()
        return True, ''
    if relation == 'partner':
        exists = Family.objects.filter(Q(partner1=person, partner2=other) | Q(partner1=other, partner2=person)).exists()
        if not exists:
            a, b = (other, person) if other.sex == 'M' and person.sex != 'M' else (person, other)
            Family.objects.create(partner1=a, partner2=b)
        return True, ''
    if relation == 'dziecko':
        if family is None:
            fams = person.own_families
            # Jedyny związek → tam; brak → nowa rodzina z jednym rodzicem
            family = fams[0] if len(fams) == 1 else Family.objects.create(partner1=person)
        if other.pk in (family.partner1_id, family.partner2_id):
            return False, 'Rodzic nie może być własnym dzieckiem.'
        _add_child(family, other)
        return True, ''
    if relation == 'rodzenstwo':
        fam = next(iter(person.parent_families), None)
        if fam is None:
            fam = Family.objects.create()
            _add_child(fam, person)
        _add_child(fam, other)
        return True, ''
    return False, 'Nieznany rodzaj pokrewieństwa.'


def truncated_names():
    """Osoby z imieniem/nazwiskiem uciętym przez pierwszą wersję importu (na literze „ą” zostawało „Ä”)."""
    return Person.objects.filter(Q(surname__contains='Ä') | Q(given_names__contains='Ä') | Q(birth_surname__contains='Ä')).count()


def _spawn_import(path, photos):
    log = open(os.path.join(_status_dir(), 'gedcom.log'), 'a')
    args = [sys.executable, os.path.join(settings.BASE_DIR, 'manage.py'), 'import_gedcom', path]
    if photos:
        args.append('--zdjecia')
    subprocess.Popen(args, cwd=str(settings.BASE_DIR), stdout=log, stderr=subprocess.STDOUT, start_new_session=True)


# ------------------------------------------------------------------ drzewo

def tree(request):
    person = _person_or_default(request)
    tree_settings = TreeSettings.get()
    ctx = {'tree_settings': tree_settings, 'person': person, 'mode': MODES.get(request.GET.get('widok'), 'family'),
           'people_count': Person.objects.count(), 'import_status': read_status(IMPORT_STATUS),
           'truncated': truncated_names()}
    if person:
        ctx['tree'] = services.tree_data(person, services.Viewer.private(), **_tree_args(request))
    return render(request, 'genealogy/tree.html', ctx)


def person_search(request):
    """Wyszukiwarka w drzewie (JSON): imię, nazwisko, nazwisko rodowe; do 12 wyników."""
    q = (request.GET.get('q') or '').strip()
    qs = Person.objects.select_related('birth_place').order_by('surname', 'given_names')
    for word in q.split()[:4]:
        qs = qs.filter(Q(given_names__icontains=word) | Q(surname__icontains=word) | Q(birth_surname__icontains=word) | Q(nickname__icontains=word))
    viewer = services.Viewer.private()
    return JsonResponse({'results': [services.node(p, viewer) for p in qs[:12]] if q else []})


@require_POST
def set_home(request, pk):
    person = get_object_or_404(Person, pk=pk)
    obj = TreeSettings.get()
    obj.home_person = person
    obj.save(update_fields=['home_person'])
    if request.headers.get('x-requested-with') == 'fetch':
        return JsonResponse({'ok': True, 'home': person.pk})
    messages.success(request, f'Drzewo będzie się teraz otwierać od: {person.full_name}.')
    return redirect(safe_next_url(request, reverse('genealogy_tree')))


def _tree_args(request):
    fam = request.GET.get('rodzina', '')
    return {'parent_family': int(fam) if fam.isdigit() else None,
            'with_descendants': request.GET.get('widok') == 'potomkowie'}


def tree_api(request, pk):
    person = get_object_or_404(Person, pk=pk)
    return JsonResponse(services.tree_data(person, services.Viewer.private(), **_tree_args(request)))


def public_tree(request, token):
    tree_settings = _public_settings(token)
    viewer = services.Viewer.for_token(tree_settings)
    person = _person_or_default(request)
    if person is None:
        raise Http404
    return render(request, 'genealogy/public_tree.html', {
        'tree_settings': tree_settings, 'tree': services.tree_data(person, viewer, **_tree_args(request)),
        'mode': MODES.get(request.GET.get('widok'), 'family'), 'token': token,
    })


def public_api(request, token, pk):
    tree_settings = _public_settings(token)
    person = get_object_or_404(Person, pk=pk)
    return JsonResponse(services.tree_data(person, services.Viewer.for_token(tree_settings), **_tree_args(request)))


def public_person(request, token, pk):
    tree_settings = _public_settings(token)
    viewer = services.Viewer.for_token(tree_settings)
    person = get_object_or_404(Person, pk=pk)
    if viewer.hidden(person):
        raise Http404
    ctx = _profile_context(person, viewer)
    ctx.update(tree_settings=tree_settings, token=token,
               tree_url=reverse('genealogy_public_tree', args=[token]) + f'?osoba={person.pk}')
    return render(request, 'genealogy/public_person.html', ctx)


# ------------------------------------------------------------------ osoby

PEOPLE_SORTS = {
    'nazwisko': ('surname', 'given_names', 'birth_sort'),
    'imie': ('given_names', 'surname'),
    'urodzenie': (F('birth_sort').asc(nulls_last=True), 'surname'),
    '-urodzenie': (F('birth_sort').desc(nulls_last=True), 'surname'),
    'miejsce': (F('birth_place__name').asc(nulls_last=True), 'surname'),
    'dodano': ('-created_at',),
}


def people(request):
    from django.core.paginator import Paginator
    q = (request.GET.get('q') or '').strip()
    letter = (request.GET.get('litera') or '').strip()[:1].upper()
    sort = request.GET.get('sort') if request.GET.get('sort') in PEOPLE_SORTS else 'nazwisko'
    qs = Person.objects.select_related('birth_place').order_by(*PEOPLE_SORTS[sort])
    if q:
        for word in q.split()[:5]:
            qs = qs.filter(Q(given_names__icontains=word) | Q(surname__icontains=word) | Q(birth_surname__icontains=word)
                           | Q(nickname__icontains=word) | Q(birth_place__name__icontains=word))
    if letter:
        qs = qs.filter(Q(surname__startswith=letter) | Q(surname__startswith=letter.lower())
                       | Q(birth_surname__startswith=letter) | Q(birth_surname__startswith=letter.lower()))
    # Indeks nazwisk (z nazwiskami rodowymi) — w Pythonie, żeby polskie litery liczyły się poprawnie
    surnames = {}
    for s_, b_ in Person.objects.values_list('surname', 'birth_surname'):
        for name in {s_, b_}:
            if name:
                surnames[name] = surnames.get(name, 0) + 1
    letters = sorted({n[0].upper() for n in surnames}, key=lambda c: (c.translate(PL_ORDER), c))
    page = Paginator(qs, 60).get_page(request.GET.get('strona'))
    params = request.GET.copy()
    params.pop('strona', None)
    return render(request, 'genealogy/people.html', {
        'page': page, 'people': page.object_list, 'q': q, 'letter': letter, 'letters': letters, 'sort': sort,
        'surnames': sorted(surnames.items(), key=lambda kv: (-kv[1], kv[0]))[:40],
        'total': Person.objects.count(), 'query': params.urlencode(),
        'sorts': [('nazwisko', 'Nazwisko'), ('imie', 'Imię'), ('urodzenie', 'Najstarsi'), ('-urodzenie', 'Najmłodsi'),
                  ('miejsce', 'Miejsce urodzenia'), ('dodano', 'Ostatnio dodane')],
    })


# Kolejność polskiego alfabetu dla indeksu liter: Ą po A, Ć po C…
PL_ORDER = str.maketrans({'Ą': 'A~', 'Ć': 'C~', 'Ę': 'E~', 'Ł': 'L~', 'Ń': 'N~', 'Ó': 'O~', 'Ś': 'S~', 'Ź': 'Z~', 'Ż': 'Z~~'})


def person_detail(request, pk):
    person = get_object_or_404(Person.objects.select_related('birth_place', 'death_place', 'burial_place'), pk=pk)
    ctx = _profile_context(person, services.Viewer.private())
    ctx.update(media_form=MediaForm(), relations=RELATIONS,
               tree_url=reverse('genealogy_tree') + f'?osoba={person.pk}', map_tile_url=getattr(settings, 'MAP_TILE_URL', ''))
    return render(request, 'genealogy/person.html', ctx)


def person_create(request):
    form = PersonForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        person = form.save()
        tree_settings = TreeSettings.get()
        if not tree_settings.home_person_id:
            tree_settings.home_person = person
            tree_settings.save(update_fields=['home_person'])
        messages.success(request, f'Dodano: {person.full_name}.')
        return redirect('genealogy_person', pk=person.pk)
    return render(request, 'genealogy/person_form.html', {'form': form, 'places': _place_names(), 'title': 'Nowa osoba'})


def person_edit(request, pk):
    person = get_object_or_404(Person, pk=pk)
    form = PersonForm(request.POST or None, request.FILES or None, instance=person)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Zapisano zmiany.')
        return redirect('genealogy_person', pk=person.pk)
    return render(request, 'genealogy/person_form.html', {'form': form, 'person': person, 'places': _place_names(),
                                                          'title': f'Edycja: {person.full_name}'})


@require_POST
def person_delete(request, pk):
    person = get_object_or_404(Person, pk=pk)
    name = person.full_name
    with transaction.atomic():
        families = list(Family.objects.filter(Q(partner1=person) | Q(partner2=person)))
        person.delete()
        # Puste związki (bez partnerów i dzieci) nie są potrzebne
        for fam in families:
            fam.refresh_from_db()
            if not fam.partner1_id and not fam.partner2_id and not fam.child_links.exists():
                fam.delete()
    messages.success(request, f'Usunięto: {name}.')
    return redirect('genealogy_tree')


def relative_add(request, pk, relation):
    person = get_object_or_404(Person, pk=pk)
    if relation not in RELATIONS:
        raise Http404
    families = person.own_families
    initial = {'surname': person.surname if relation in ('ojciec', 'dziecko', 'rodzenstwo') else '',
               'sex': {'ojciec': 'M', 'matka': 'F'}.get(relation, 'U')}
    if relation == 'partner' and person.sex in 'MF':
        initial['sex'] = 'F' if person.sex == 'M' else 'M'
    if relation == 'dziecko':
        initial['surname'] = person.surname if person.sex == 'M' or not families else \
            next((f.other(person).surname for f in families if f.other(person) and f.other(person).sex == 'M'), person.surname)
    form = RelativeForm(request.POST or None, request.FILES or None, initial=initial, exclude_pk=person.pk)
    family_choice = request.POST.get('rodzina') or request.GET.get('rodzina') or ''
    if request.method == 'POST' and form.is_valid():
        family = None
        if relation == 'dziecko' and family_choice:
            if family_choice == 'nowa':
                family = Family.objects.create(partner1=person)
            else:
                family = get_object_or_404(Family, Q(partner1=person) | Q(partner2=person), pk=family_choice)
        with transaction.atomic():
            other = form.cleaned_data.get('existing') or form.save()
            ok, msg = link_relative(person, relation, other, family)
            if not ok:
                transaction.set_rollback(True)
        if ok:
            messages.success(request, f'Dodano {RELATIONS[relation]}: {other.full_name}.')
            if request.POST.get('dalej') == 'drzewo':
                return redirect(reverse('genealogy_tree') + f'?osoba={person.pk}')
            return redirect('genealogy_person', pk=person.pk)
        form.add_error(None, msg)
    return render(request, 'genealogy/relative_form.html', {
        'form': form, 'person': person, 'relation': relation, 'relation_label': RELATIONS[relation],
        'families': families, 'family_choice': family_choice, 'places': _place_names(),
    })


@require_POST
def child_unlink(request, pk):
    link = get_object_or_404(ChildLink, pk=pk)
    back = request.POST.get('osoba') or link.child_id
    link.delete()
    messages.success(request, 'Usunięto powiązanie (osoba została w drzewie).')
    return redirect('genealogy_person', pk=back)


def family_edit(request, pk):
    family = get_object_or_404(Family, pk=pk)
    back = request.GET.get('osoba') or request.POST.get('osoba') or family.partner1_id or family.partner2_id
    form = FamilyForm(request.POST or None, instance=family)
    if request.method == 'POST':
        if request.POST.get('usun') and not family.child_links.exists():
            family.delete()
            messages.success(request, 'Usunięto związek (obie osoby zostały w drzewie).')
            return redirect('genealogy_person', pk=back)
        if form.is_valid():
            form.save()
            messages.success(request, 'Zapisano związek.')
            return redirect('genealogy_person', pk=back)
    return render(request, 'genealogy/family_form.html', {'form': form, 'family': family, 'back': back, 'places': _place_names()})


# ------------------------------------------------------------------ wydarzenia i media

def event_edit(request, pk=None, person_pk=None):
    event = get_object_or_404(Event, pk=pk) if pk else None
    person = event.person if event else get_object_or_404(Person, pk=person_pk)
    form = EventForm(request.POST or None, instance=event)
    if request.method == 'POST':
        if event and request.POST.get('usun'):
            event.delete()
            messages.success(request, 'Usunięto wydarzenie.')
            return redirect('genealogy_person', pk=person.pk)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.person = person
            obj.from_gedcom = False  # edytowane ręcznie — ponowny import go nie nadpisze
            form.save_places(obj)
            obj.save()
            messages.success(request, 'Zapisano wydarzenie.')
            return redirect(reverse('genealogy_person', args=[person.pk]) + '#os-zycia')
    return render(request, 'genealogy/event_form.html', {'form': form, 'event': event, 'person': person, 'places': _place_names()})


@require_POST
def media_add(request, pk):
    person = get_object_or_404(Person, pk=pk)
    form = MediaForm(request.POST, request.FILES)
    if form.is_valid():
        media = form.save(commit=False)
        media.person = person
        media.save()
        if request.POST.get('portret') and media.is_image:
            person.photo = media.file.name
            person.save(update_fields=['photo'])
        messages.success(request, 'Dodano plik.')
    else:
        messages.error(request, ' '.join(e for errs in form.errors.values() for e in errs))
    return redirect(reverse('genealogy_person', args=[person.pk]) + '#media')


@require_POST
def media_delete(request, pk):
    media = get_object_or_404(Media, pk=pk)
    person = media.person
    if person.photo and person.photo.name == media.file.name:
        person.photo = None
        person.save(update_fields=['photo'])
    media.file.delete(save=False)
    media.delete()
    messages.success(request, 'Usunięto plik.')
    return redirect(reverse('genealogy_person', args=[person.pk]) + '#media')


@require_POST
def media_portrait(request, pk):
    media = get_object_or_404(Media, pk=pk)
    if media.is_image:
        media.person.photo = media.file.name
        media.person.save(update_fields=['photo'])
        messages.success(request, 'Ustawiono zdjęcie profilowe.')
    return redirect('genealogy_person', pk=media.person_id)


@require_POST
def media_people(request, pk):
    media = get_object_or_404(Media, pk=pk)
    back = request.POST.get('osoba') or media.person_id
    pid = request.POST.get('dodaj', '')
    if pid.isdigit():
        other = Person.objects.filter(pk=pid).first()
        if other and other.pk != media.person_id:
            media.people.add(other)
            messages.success(request, f'Oznaczono na zdjęciu: {other.full_name}.')
    rm = request.POST.get('usun', '')
    if rm.isdigit():
        media.people.remove(int(rm))
    return redirect(reverse('genealogy_person', args=[back]) + '#media')


def immich_pick(request, pk):
    """Dodawanie zdjęć do profilu prosto z Immicha: albumy → zdjęcia → zaznacz → zapisz."""
    from portfolio import immich
    person = get_object_or_404(Person, pk=pk)
    ctx = {'person': person, 'configured': immich.is_configured()}
    album_id = request.GET.get('album') or request.POST.get('album') or ''
    try:
        if request.method == 'POST':
            from django.core.files.base import ContentFile
            from portfolio.immich_import import _image_bytes
            ids = request.POST.getlist('asset')[:30]
            immich.album_assets(album_id)  # uprawnienia: tylko zdjęcia z udostępnionych albumów
            added = 0
            for asset_id in ids:
                if not immich.asset_allowed(asset_id) or person.media.filter(source_url=f'immich:{asset_id}').exists():
                    continue
                info = immich.asset_info(asset_id)
                if (info.get('type') or 'IMAGE') != 'IMAGE':
                    continue
                content, filename = _image_bytes(asset_id, info.get('originalFileName'))
                media = Media(person=person, kind='photo', source_url=f'immich:{asset_id}',
                              date=(info.get('localDateTime') or info.get('fileCreatedAt') or '')[:4])
                media.file.save(f'immich_{person.pk}_{filename}', ContentFile(content), save=True)
                added += 1
            messages.success(request, f'Dodano zdjęć z Immicha: {added}.')
            return redirect(reverse('genealogy_person', args=[person.pk]) + '#media')
        if ctx['configured']:
            if album_id:
                ctx['album'] = immich.album_assets(album_id)
                ctx['album']['assets'] = [a for a in ctx['album']['assets'] if a['type'] == 'IMAGE'][:600]
            else:
                ctx['albums'] = immich.list_albums()
    except immich.ImmichError as exc:
        ctx['error'] = str(exc)
    return render(request, 'genealogy/immich_pick.html', ctx)


# ------------------------------------------------------------------ mapa

def places_map(request):
    """Wszystkie miejsca ze współrzędnymi i osoby z nimi związane — kilka zapytań niezależnie od wielkości drzewa."""
    places = {p.pk: p for p in Place.objects.filter(lat__isnull=False, lon__isnull=False)}
    names = {}
    links = {}  # (osoba, miejsce) → [co]
    for pid, g_, s_, bp, dp, up in Person.objects.values_list('id', 'given_names', 'surname', 'birth_place_id', 'death_place_id', 'burial_place_id'):
        names[pid] = ' '.join(x for x in (g_, s_) if x) or '(bez imienia)'
        for what, place_id in (('ur.', bp), ('zm.', dp), ('poch.', up)):
            if place_id in places:
                links.setdefault((pid, place_id), []).append(what)
    for pid, place_id, etype in Event.objects.filter(place_id__in=list(places)).values_list('person_id', 'place_id', 'type'):
        links.setdefault((pid, place_id), []).append(dict(Event.TYPE_CHOICES).get(etype, 'wydarzenie').lower())
    counts = {}
    points = []
    for (pid, place_id), what in links.items():
        place = places[place_id]
        counts[place_id] = counts.get(place_id, 0) + 1
        points.append({'lat': place.lat, 'lon': place.lon, 'title': f'{names.get(pid, "?")} — {place.short}',
                       'date': ', '.join(dict.fromkeys(what)), 'url': reverse('genealogy_person', args=[pid]), 'thumb': ''})
    top = sorted(((places[k], n) for k, n in counts.items()), key=lambda x: (-x[1], x[0].name))[:60]
    return render(request, 'genealogy/map.html', {
        'points': points, 'places': [{'name': p.name, 'short': p.short, 'n': n} for p, n in top],
        'missing': Place.objects.filter(lat__isnull=True).count(),
        'map_tile_url': getattr(settings, 'MAP_TILE_URL', ''), 'map_tile_attr': getattr(settings, 'MAP_TILE_ATTR', ''),
    })


# ------------------------------------------------------------------ analizy

def kinship_view(request):
    from .graph import Graph
    from .kinship import relationship
    a_id, b_id = request.GET.get('a', ''), request.GET.get('b', '')
    home = TreeSettings.get().home_person
    a = Person.objects.filter(pk=a_id).first() if a_id.isdigit() else home
    b = Person.objects.filter(pk=b_id).first() if b_id.isdigit() else None
    result = None
    if a and b:
        g = Graph()
        rel = relationship(g, a.pk, b.pk)
        viewer = services.Viewer.private()
        people = Person.objects.select_related('birth_place').in_bulk([pid for pid, _ in rel['path']])
        result = dict(rel, steps=[{'node': services.node(people[pid], viewer), 'label': label} for pid, label in rel['path'] if pid in people])
        back = relationship(g, b.pk, a.pk)
        result['reverse'] = back['name']
    return render(request, 'genealogy/kinship.html', {'a': a, 'b': b, 'result': result})


def quality_view(request):
    from .analysis import CHECKS, quality_issues
    issues = quality_issues()
    kind = request.GET.get('rodzaj', '')
    groups = OrderedDict()
    for key, (label, icon, level) in CHECKS.items():
        items = [i for i in issues if i['kind'] == key]
        if items:
            groups[key] = {'label': label, 'icon': icon, 'level': level, 'count': len(items), 'items': items[:300 if key == kind else 25]}
    return render(request, 'genealogy/quality.html', {'groups': groups, 'total': len([i for i in issues if i['kind'] != 'no_dates']), 'kind': kind})


def duplicates_view(request):
    from .analysis import duplicate_candidates
    from .graph import Graph
    g = Graph()
    pairs = duplicate_candidates(g)
    places = dict(Place.objects.values_list('id', 'name'))

    def info(p):
        return {'p': p, 'place': places.get(p.birth_place_id, ''),
                'parents': ', '.join(g.people[x].full_name for x in g.parents(p.id)),
                'partners': ', '.join(g.people[x].full_name for x in g.partners(p.id)),
                'children': len(g.children(p.id))}
    return render(request, 'genealogy/duplicates.html', {
        'pairs': [{'a': info(a), 'b': info(b), 'score': sc, 'reasons': r} for a, b, sc, r in pairs[:100]],
        'total': len(pairs)})


@require_POST
def duplicates_action(request):
    from .merge import dismiss, merge_people
    a = get_object_or_404(Person, pk=request.POST.get('a'))
    b = get_object_or_404(Person, pk=request.POST.get('b'))
    action = request.POST.get('akcja')
    if action == 'rozne':
        dismiss(a, b)
        messages.info(request, f'Zapamiętano: {a.full_name} i {b.full_name} to różne osoby.')
    elif action in ('zostaw_a', 'zostaw_b'):
        keep, drop = (a, b) if action == 'zostaw_a' else (b, a)
        merge_people(keep, drop)
        messages.success(request, f'Połączono w jedną osobę: {keep.full_name}.')
        if request.POST.get('next') == 'profil':
            return redirect('genealogy_person', pk=keep.pk)
    return redirect('genealogy_duplicates')


def stats_view(request):
    from .analysis import statistics
    home = TreeSettings.get().home_person
    return render(request, 'genealogy/stats.html', {'s': statistics(home_id=home.pk if home else None), 'home': home})


def poster_view(request):
    """Plakat do druku / PDF: całe drzewo dopasowane do kartki A3 (wydruk z przeglądarki)."""
    person = _person_or_default(request)
    if person is None:
        return redirect('genealogy_tree')
    mode = MODES.get(request.GET.get('widok'), 'family')
    tree = services.tree_data(person, services.Viewer.private(), with_descendants=mode == 'desc')
    return render(request, 'genealogy/poster.html', {
        'tree': tree, 'mode': mode, 'person': person, 'tree_settings': TreeSettings.get(),
        'gens': request.GET.get('pokolenia', '5'), 'paper': request.GET.get('papier', 'A3'),
        'orientation': 'portrait' if request.GET.get('orientacja') == 'pion' else 'landscape'})


# ------------------------------------------------------------------ import / eksport / ustawienia

def import_view(request):
    status = read_status(IMPORT_STATUS)
    form = ImportForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        if status.get('running') and timezone.now().timestamp() - status.get('at', 0) < 3600:
            messages.warning(request, 'Import już trwa — poczekaj, aż się skończy.')
            return redirect('genealogy_import')
        path = os.path.join(_status_dir(), 'gedcom_upload.ged')
        with open(path, 'wb') as out:
            for chunk in form.cleaned_data['file'].chunks():
                out.write(chunk)
        from core.notify import write_status
        write_status(IMPORT_STATUS, running=True, done=0, total=0, message='Start importu…')
        _spawn_import(path, form.cleaned_data['download_photos'])
        messages.info(request, 'Import ruszył w tle. Ta strona pokaże postęp.')
        return redirect('genealogy_import')
    if request.GET.get('format') == 'json':
        return JsonResponse(status)
    return render(request, 'genealogy/import.html', {'form': form, 'status': status, 'people_count': Person.objects.count()})


def export_view(request):
    from .gedcom import export_gedcom
    text = export_gedcom(base_url=request.build_absolute_uri('/')[:-1])
    response = HttpResponse(text, content_type='text/plain; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="drzewo-{timezone.localdate():%Y-%m-%d}.ged"'
    return response


def settings_view(request):
    obj = TreeSettings.get()
    form = TreeSettingsForm(request.POST or None, instance=obj)
    if request.method == 'POST':
        if request.POST.get('nowy_link'):
            obj.regenerate_token()
            messages.success(request, 'Wygenerowano nowy link — stary przestał działać.')
            return redirect('genealogy_settings')
        if form.is_valid():
            form.save()
            messages.success(request, 'Zapisano ustawienia drzewa.')
            return redirect('genealogy_settings')
    public_url = request.build_absolute_uri(reverse('genealogy_public_tree', args=[obj.public_token]))
    return render(request, 'genealogy/settings.html', {'form': form, 'obj': obj, 'public_url': public_url,
                                                        'stats': {'people': Person.objects.count(), 'families': Family.objects.count(),
                                                                  'living': Person.objects.filter(is_living=True).count(),
                                                                  'media': Media.objects.count()}})
