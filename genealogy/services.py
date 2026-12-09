"""Dane do widoków drzewa (rodzinnego i wachlarza) oraz zasady prywatności.

Prywatność: w trybie publicznym osoby żyjące (chyba że ustawienia mówią inaczej) są pokazywane jako
„Osoba żyjąca” — bez imienia, nazwiska, dat, miejsc, zdjęć i linku do profilu.
"""
from django.urls import reverse

from .models import Family, Person, TreeSettings

import datetime as _dt
_FAR = _dt.date(9999, 1, 1)
ANCESTOR_DEPTH = 40  # przodkowie: „wszystkie pokolenia” (bezpieczny limit); ile pokazać, wybiera przeglądarka
FAMILY_ANCESTORS = 40
DESCENDANT_DEPTH = 2  # dzieci i wnuki


class Viewer:
    """Kto ogląda: zalogowany właściciel (wszystko) albo gość z publicznego linku."""

    def __init__(self, public=False, token='', show_living=False):
        self.public, self.token, self.show_living = public, token, show_living

    @classmethod
    def private(cls):
        return cls(public=False)

    @classmethod
    def for_token(cls, settings_obj):
        return cls(public=True, token=settings_obj.public_token, show_living=settings_obj.show_living)

    def hidden(self, person):
        return self.public and person.is_living and not self.show_living

    def person_url(self, person):
        if self.hidden(person):
            return ''
        if self.public:
            return reverse('genealogy_public_person', args=[self.token, person.pk])
        return reverse('genealogy_person', args=[person.pk])

    def api_url(self, person):
        if self.public:
            return reverse('genealogy_public_api', args=[self.token, person.pk])
        return reverse('genealogy_api', args=[person.pk])


def portrait_url(person, size=160):
    if not person.photo:
        return ''
    from library.templatetags.collection_tags import thumb
    try:
        return thumb(person.photo, size)
    except Exception:
        return ''


def node(person, viewer):
    if person is None:
        return None
    if viewer.hidden(person):
        return {'id': person.pk, 'hidden': True, 'name': 'Osoba żyjąca', 'given': 'Osoba', 'surname': 'żyjąca',
                'years': '', 'sex': person.sex, 'photo': '', 'url': '', 'api': viewer.api_url(person), 'initials': '•'}
    initials = ''.join(p[0] for p in (person.first_name, person.surname) if p)[:2].upper() or '?'
    return {
        'id': person.pk, 'hidden': False, 'name': person.full_name, 'given': person.first_name,
        'surname': person.surname, 'birth_surname': person.birth_surname, 'years': person.years,
        'sex': person.sex, 'living': person.is_living, 'photo': portrait_url(person),
        'url': viewer.person_url(person), 'api': viewer.api_url(person), 'initials': initials,
        'birth_place': person.birth_place.short if person.birth_place else '',
    }


def ancestors(person, depth, viewer, parent_family=None):
    """Zagnieżdżone drzewo przodków (father/mother). Relacje całego drzewa wczytywane są dwoma zapytaniami,
    osoby jednym — zamiast kilku zapytań na każdego przodka (przy tysiącach osób to robi różnicę)."""
    if person is None:
        return None
    from .models import ChildLink
    first_family = {}
    # rodzice biologiczni mają pierwszeństwo przed adopcyjnymi/przybranymi
    links = sorted(ChildLink.objects.values_list('child_id', 'family_id', 'relation', 'pk'), key=lambda r: (r[2] != 'birth', r[3]))
    for child_id, family_id, _rel, _pk in links:
        first_family.setdefault(child_id, family_id)
    if parent_family:  # wybrana para rodziców osoby w środku
        first_family[person.pk] = parent_family
    couples = {fid: (a, b) for fid, a, b in Family.objects.values_list('id', 'partner1_id', 'partner2_id')}

    # 1) zbierz identyfikatory przodków (z ochroną przed pętlami w błędnych danych)
    wanted, frontier = {person.pk}, [person.pk]
    for _ in range(depth):
        nxt = []
        for pid in frontier:
            for parent in couples.get(first_family.get(pid), ()):
                if parent and parent not in wanted:
                    wanted.add(parent)
                    nxt.append(parent)
        if not nxt:
            break
        frontier = nxt
    people = Person.objects.select_related('birth_place').in_bulk(wanted)
    people[person.pk] = person

    def pair(pid):
        a, b = (people.get(x) for x in couples.get(first_family.get(pid), (None, None)))
        if (a and a.sex == 'F') or (b and b.sex == 'M'):
            a, b = b, a
        return a, b

    def build(p, level, path):
        data = node(p, viewer)
        if level > 0 and not viewer.hidden(p):
            father, mother = pair(p.pk)
            for key, parent in (('father', father), ('mother', mother)):
                if parent is not None and parent.pk not in path:  # pętla w danych — przerwij
                    data[key] = build(parent, level - 1, path | {parent.pk})
                else:
                    data[key] = None
        return data

    return build(person, depth, frozenset([person.pk]))


def descendants(person, depth, viewer):
    families = []
    for fam in person.own_families:
        partner = fam.other(person)
        kids = []
        for link in fam.child_links.select_related('child').order_by('order', 'child__birth_sort', 'pk'):
            child = node(link.child, viewer)
            child['relation'] = link.relation
            if depth > 1:
                child['children'] = [node(gc, viewer) for gc in link.child.children()]
            kids.append(child)
        families.append({
            'id': fam.pk, 'partner': node(partner, viewer),
            'marriage': '' if (viewer.public and (person.is_living or (partner and partner.is_living)) and not viewer.show_living) else fam.marriage_display,
            'divorced': fam.divorced, 'children': kids,
        })
    return families


DESC_LIMIT = 2500  # zabezpieczenie: tyle osób maksymalnie w widoku potomków


def descendant_tree(person, depth, viewer):
    """Potomkowie na wiele pokoleń: {…node, unions: [{partner, divorced, children: [podobne węzły]}]}.
    Wczytywane hurtowo (kilka zapytań niezależnie od liczby osób)."""
    from .models import ChildLink
    fams_of = {}
    couples = {}
    for fid, a, b, div in Family.objects.values_list('id', 'partner1_id', 'partner2_id', 'divorced'):
        couples[fid] = (a, b, div)
        for x in (a, b):
            if x:
                fams_of.setdefault(x, []).append(fid)
    kids = {}
    for fid, child, rel in ChildLink.objects.order_by('order', 'pk').values_list('family_id', 'child_id', 'relation'):
        kids.setdefault(fid, []).append((child, rel))
    # zbierz identyfikatory
    wanted, frontier = {person.pk}, [person.pk]
    for _ in range(depth):
        nxt = []
        for pid in frontier:
            for fid in fams_of.get(pid, []):
                a, b, _d = couples[fid]
                for x in (a, b):
                    if x and x not in wanted:
                        wanted.add(x)
                for child, _rel in kids.get(fid, []):
                    if child not in wanted:
                        wanted.add(child)
                        nxt.append(child)
        if not nxt or len(wanted) > DESC_LIMIT:
            break
        frontier = nxt
    people = Person.objects.select_related('birth_place').in_bulk(wanted)
    people[person.pk] = person

    def build(p, level, path):
        data = node(p, viewer)
        data['unions'] = []
        if viewer.hidden(p):
            return data
        for fid in fams_of.get(p.pk, []):
            a, b, div = couples[fid]
            other = b if a == p.pk else a
            partner = people.get(other)
            union = {'id': fid, 'partner': node(partner, viewer) if partner else None, 'divorced': div, 'children': []}
            if level > 0:
                ordered = sorted(kids.get(fid, []), key=lambda cr: (people[cr[0]].birth_sort or _FAR) if cr[0] in people else _FAR)
                for child_id, rel in ordered:
                    child = people.get(child_id)
                    if child is None or child_id in path:
                        continue
                    sub = build(child, level - 1, path | {child_id})
                    sub['relation'] = rel
                    union['children'].append(sub)
            data['unions'].append(union)
        return data

    return build(person, depth, frozenset([person.pk]))


def parent_family_choices(person):
    """Gdy osoba ma kilka par rodziców (np. biologiczni i adopcyjni) — lista do przełącznika."""
    links = list(person.child_links.select_related('family__partner1', 'family__partner2'))
    if len(links) < 2:
        return []
    links.sort(key=lambda l: (l.relation != 'birth', l.pk))
    labels = {'birth': 'biologiczni', 'adopted': 'adopcyjni', 'step': 'przybrani (ojczym/macocha)', 'foster': 'zastępczy'}
    out = []
    for link in links:
        names = ' i '.join(p.first_name for p in (link.family.partner1, link.family.partner2) if p) or 'nieznani'
        out.append({'id': link.family_id, 'label': f'Rodzice {labels.get(link.relation, "")}: {names}'.replace('  ', ' ')})
    return out


def tree_data(person, viewer, parent_family=None, with_descendants=False):
    """Wszystko, czego potrzebują widoki (rodzina, wachlarz, potomkowie) dla wybranej osoby."""
    choices = [] if viewer.hidden(person) else parent_family_choices(person)
    if parent_family and not any(c['id'] == parent_family for c in choices):
        parent_family = None
    focus = ancestors(person, ANCESTOR_DEPTH, viewer, parent_family)
    siblings = []
    if not viewer.hidden(person):
        my_parents = set(p.pk for p in person.parents())
        for sib in person.siblings():
            item = node(sib, viewer)
            item['older'] = bool(sib.birth_sort and person.birth_sort and sib.birth_sort < person.birth_sort)
            if set(p.pk for p in sib.parents()) != my_parents:
                item['relation'] = 'half'
            siblings.append(item)
    return {
        'focus': focus,
        'siblings': siblings,
        'families': [] if viewer.hidden(person) else descendants(person, DESCENDANT_DEPTH, viewer),
        # potomkowie tylko na żądanie (widok „Potomkowie”) — u dawnych przodków to setki osób
        'descendants': descendant_tree(person, ANCESTOR_DEPTH, viewer) if with_descendants else None,
        'family_depth': FAMILY_ANCESTORS,
        'parent_families': choices,
        'parent_family': parent_family or (choices[0]['id'] if choices else None),
    }


def default_person():
    settings_obj = TreeSettings.get()
    if settings_obj.home_person_id:
        return settings_obj.home_person
    # Najmłodsza osoba z rodzicami w drzewie — zwykle „ja”
    return (Person.objects.filter(child_links__isnull=False).order_by('-birth_sort', '-pk').first()
            or Person.objects.order_by('pk').first())


def timeline(person, viewer):
    """Oś życia: narodziny, wydarzenia, związki, dzieci, śmierć rodziców/partnerów, śmierć — po kolei."""
    items = []

    def add(sort, kind, icon, title, date_text='', place=None, detail='', link_person=None, event_id=None):
        items.append({'sort': sort, 'kind': kind, 'icon': icon, 'title': title, 'date': date_text, 'event_id': event_id,
                      'place': place.name if place else '', 'detail': detail,
                      'person': node(link_person, viewer) if link_person else None})

    if person.birth_date or person.birth_place:
        add(person.birth_sort, 'birth', 'bi-stars', 'Narodziny', person.birth_display, person.birth_place)
    has_burial_event = False
    for e in person.events.select_related('place'):
        has_burial_event |= e.type in ('BURI', 'CREM')
        add(e.sort_date, 'event', e.icon, e.get_type_display() + (f': {e.title}' if e.title else ''), e.date_display, e.place, e.description, event_id=e.pk)
    for fam in person.own_families:
        partner = fam.other(person)
        if partner and not viewer.hidden(partner):
            word = 'Ślub' if fam.marriage_date or fam.marriage_place else 'Związek'
            add(fam.marriage_sort, 'family', 'bi-heart', f'{word} z: {partner.full_name}', fam.marriage_display, fam.marriage_place, link_person=partner)
        for link in fam.child_links.select_related('child', 'child__birth_place'):
            child = link.child
            if not viewer.hidden(child):
                label = {'F': 'córki', 'M': 'syna'}.get(child.sex, 'dziecka')
                add(child.birth_sort, 'child', 'bi-balloon-heart', f'Narodziny {label}: {child.full_name}', child.birth_display, child.birth_place, link_person=child)
    for relative in [*person.parents(), *person.partners()]:
        if relative and not relative.is_living and relative.death_sort and (not person.death_sort or relative.death_sort <= person.death_sort) \
                and (not person.birth_sort or relative.death_sort >= person.birth_sort):
            who = 'ojca' if relative in person.parents() and relative.sex == 'M' else 'matki' if relative in person.parents() else 'partnera' if relative.sex == 'M' else 'partnerki'
            add(relative.death_sort, 'relative', 'bi-flower2', f'Śmierć {who}: {relative.full_name}', relative.death_display, relative.death_place, link_person=relative)
    if not person.is_living:
        add(person.death_sort, 'death', 'bi-flower3', 'Śmierć' + (f' w wieku {person.age} lat' if person.age else ''), person.death_display, person.death_place)
        if person.burial_place and not has_burial_event:
            add(person.death_sort, 'event', 'bi-flower3', 'Pochówek', '', person.burial_place)
    import datetime
    far = datetime.date(9999, 1, 1)
    items.sort(key=lambda i: (i['sort'] or far))
    return items


def family_ids_for(person):
    return list(Family.objects.filter(child_links__child=person).values_list('pk', flat=True))
