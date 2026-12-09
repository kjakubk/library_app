"""Całe drzewo w pamięci, wczytane kilkoma zapytaniami — do analiz (pokrewieństwo, kontrola danych,
duplikaty, statystyki, rocznice). Przy kilku tysiącach osób to ułamek sekundy, a zapytań nie przybywa
z liczbą osób."""
from collections import defaultdict

from .models import ChildLink, Family, Person

PERSON_FIELDS = ('id', 'given_names', 'surname', 'birth_surname', 'nickname', 'sex', 'is_living',
                 'birth_date', 'birth_sort', 'birth_year', 'death_date', 'death_sort', 'death_year',
                 'birth_place_id', 'death_place_id', 'burial_place_id', 'photo')


class P:
    """Lekka osoba (bez ORM)."""
    __slots__ = PERSON_FIELDS

    def __init__(self, row):
        for k in PERSON_FIELDS:
            setattr(self, k, row[k])

    @property
    def first_name(self):
        return (self.given_names or '').split(' ')[0]

    @property
    def full_name(self):
        return ' '.join(x for x in (self.given_names, self.surname) if x) or '(bez imienia)'

    @property
    def years(self):
        b, d = self.birth_year, self.death_year
        if b and d:
            return f'{b}–{d}'
        if b:
            return f'ur. {b}' if self.is_living else f'{b}–?'
        if d:
            return f'?–{d}'
        return ''


class Graph:
    def __init__(self):
        self.people = {r['id']: P(r) for r in Person.objects.values(*PERSON_FIELDS)}
        self.couples = {}
        self.married = {}
        self.divorced = {}
        self.partner_fams = defaultdict(list)
        for fid, a, b, mdate, div in Family.objects.values_list('id', 'partner1_id', 'partner2_id', 'marriage_date', 'divorced'):
            self.couples[fid] = (a, b)
            self.married[fid] = bool(mdate)
            self.divorced[fid] = div
            for x in (a, b):
                if x:
                    self.partner_fams[x].append(fid)
        self.parent_fams = defaultdict(list)   # dziecko → [(rodzina, relacja)], biologiczne najpierw
        self.kids = defaultdict(list)          # rodzina → [dziecko]
        for child, fid, rel in ChildLink.objects.order_by('order', 'pk').values_list('child_id', 'family_id', 'relation'):
            self.parent_fams[child].append((fid, rel))
            self.kids[fid].append(child)
        for child in self.parent_fams:
            self.parent_fams[child].sort(key=lambda fr: fr[1] != 'birth')

    def parents(self, pid, all_families=True):
        out = []
        fams = self.parent_fams.get(pid, [])
        for fid, _rel in (fams if all_families else fams[:1]):
            out += [x for x in self.couples.get(fid, ()) if x]
        return list(dict.fromkeys(out))

    def birth_parents(self, pid):
        """Rodzice z pierwszej (zwykle biologicznej) rodziny."""
        return self.parents(pid, all_families=False)

    def children(self, pid):
        out = []
        for fid in self.partner_fams.get(pid, []):
            out += self.kids.get(fid, [])
        return list(dict.fromkeys(out))

    def partners(self, pid):
        out = []
        for fid in self.partner_fams.get(pid, []):
            out += [x for x in self.couples[fid] if x and x != pid]
        return list(dict.fromkeys(out))

    def family_between(self, a, b):
        for fid in self.partner_fams.get(a, []):
            if b in self.couples[fid]:
                return fid
        return None

    def siblings(self, pid):
        out = []
        for fid, _rel in self.parent_fams.get(pid, []):
            out += [k for k in self.kids.get(fid, []) if k != pid]
        return list(dict.fromkeys(out))
