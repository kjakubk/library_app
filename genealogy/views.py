"""Drzewo genealogiczne: drzewo (rodzina / wachlarz), profile, edycja, krewni, wydarzenia, media,
mapa miejsc, import/eksport GEDCOM, ustawienia i publiczny link (tylko do odczytu)."""
import os
import subprocess
import sys
from collections import OrderedDict

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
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
    media = list(person.media.all())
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
        'siblings': [services.node(s, viewer) for s in person.siblings()],
        'families': families,
        'timeline': services.timeline(person, viewer),
        'photos': [m for m in media if m.kind == 'photo' and m.is_image],
        'documents': [m for m in media if not (m.kind == 'photo' and m.is_image)],
        'map_points': places,
        'portrait': services.portrait_url(person, 480),
        'viewer': viewer,
        'is_home': TreeSettings.get().home_person_id == person.pk,
    }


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
    ctx = {'tree_settings': tree_settings, 'person': person, 'mode': 'fan' if request.GET.get('widok') == 'wachlarz' else 'family',
           'people_count': Person.objects.count(), 'import_status': read_status(IMPORT_STATUS),
           'truncated': truncated_names()}
    if person:
        ctx['tree'] = services.tree_data(person, services.Viewer.private())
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


def tree_api(request, pk):
    person = get_object_or_404(Person, pk=pk)
    return JsonResponse(services.tree_data(person, services.Viewer.private()))


def public_tree(request, token):
    tree_settings = _public_settings(token)
    viewer = services.Viewer.for_token(tree_settings)
    person = _person_or_default(request)
    if person is None:
        raise Http404
    return render(request, 'genealogy/public_tree.html', {
        'tree_settings': tree_settings, 'tree': services.tree_data(person, viewer),
        'mode': 'fan' if request.GET.get('widok') == 'wachlarz' else 'family', 'token': token,
    })


def public_api(request, token, pk):
    tree_settings = _public_settings(token)
    person = get_object_or_404(Person, pk=pk)
    return JsonResponse(services.tree_data(person, services.Viewer.for_token(tree_settings)))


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

def people(request):
    q = (request.GET.get('q') or '').strip()
    letter = (request.GET.get('litera') or '').strip()[:1].upper()
    qs = Person.objects.select_related('birth_place', 'death_place').order_by('surname', 'given_names', 'birth_sort')
    if q:
        for word in q.split():
            qs = qs.filter(Q(given_names__icontains=word) | Q(surname__icontains=word) | Q(birth_surname__icontains=word)
                           | Q(nickname__icontains=word) | Q(birth_place__name__icontains=word))
    # Indeks nazwisk (z nazwiskami rodowymi) — w Pythonie, żeby polskie litery liczyły się poprawnie
    surnames = {}
    for s, b in Person.objects.values_list('surname', 'birth_surname'):
        for name in {s, b}:
            if name:
                surnames[name] = surnames.get(name, 0) + 1
    letters = sorted({n[0].upper() for n in surnames})
    if letter:
        qs = [p for p in qs if (p.surname[:1].upper() == letter or p.birth_surname[:1].upper() == letter)]
    return render(request, 'genealogy/people.html', {
        'people': qs, 'q': q, 'letter': letter, 'letters': letters,
        'surnames': sorted(surnames.items(), key=lambda kv: (-kv[1], kv[0]))[:40],
        'total': Person.objects.count(),
    })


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


# ------------------------------------------------------------------ mapa

def places_map(request):
    places = (Place.objects.filter(lat__isnull=False, lon__isnull=False)
              .annotate(n=Count('births', distinct=True) + Count('deaths', distinct=True) + Count('burials', distinct=True) + Count('events', distinct=True)))
    points = []
    for place in places:
        people_here = OrderedDict()
        for p in Person.objects.filter(Q(birth_place=place) | Q(death_place=place) | Q(burial_place=place) | Q(events__place=place)).distinct()[:60]:
            what = [w for w, f in (('ur.', p.birth_place_id), ('zm.', p.death_place_id), ('poch.', p.burial_place_id)) if f == place.pk]
            people_here[p.pk] = {'lat': place.lat, 'lon': place.lon, 'title': f'{p.full_name} — {place.short}',
                                 'date': ' '.join(what) or 'wydarzenie', 'url': reverse('genealogy_person', args=[p.pk]), 'thumb': ''}
        points += list(people_here.values())
    missing = Place.objects.filter(lat__isnull=True).count()
    return render(request, 'genealogy/map.html', {
        'points': points, 'places': places.order_by('-n', 'name')[:60], 'missing': missing,
        'map_tile_url': getattr(settings, 'MAP_TILE_URL', ''), 'map_tile_attr': getattr(settings, 'MAP_TILE_ATTR', ''),
    })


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
    form.fields['home_person'].queryset = Person.objects.order_by('surname', 'given_names')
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
