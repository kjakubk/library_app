"""Analizy całego drzewa: kontrola jakości danych, kandydaci na duplikaty, statystyki, rocznice."""
import datetime
import re
import unicodedata
from collections import Counter, defaultdict

from django.utils import timezone

from .graph import Graph

EXACT_DAY_RE = re.compile(r'^\s*(\d{1,2})\s+([A-Z]{3})\s+(\d{3,4})\s*$', re.I)
MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC']


def exact_day(raw):
    """Data z dokładnym dniem (bez „ok.”, „przed”…) → date; inaczej None."""
    m = EXACT_DAY_RE.match(raw or '')
    if not m or m.group(2).upper() not in MONTHS:
        return None
    try:
        return datetime.date(int(m.group(3)), MONTHS.index(m.group(2).upper()) + 1, int(m.group(1)))
    except ValueError:
        return None


def _years(a, b):
    return (b - a).days / 365.25


def lat(n):
    """Polska odmiana: 1 rok, 2–4 lata, 5 lat, 22 lata, 25 lat."""
    n = int(n)
    if n == 1:
        return '1 rok'
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f'{n} lata'
    return f'{n} lat'


def _was(sex):
    return {'M': 'miał', 'F': 'miała'}.get(sex, 'miał(a)')


# --------------------------------------------------------------------- kontrola jakości

CHECKS = {
    'death_before_birth': ('Śmierć przed urodzeniem', 'bi-x-octagon', 'danger'),
    'too_old': ('Nieprawdopodobny wiek (ponad 110 lat)', 'bi-hourglass-bottom', 'warning'),
    'living_too_old': ('Oznaczona jako żyjąca, a urodzona ponad 110 lat temu', 'bi-person-exclamation', 'warning'),
    'parent_too_young': ('Rodzic miał mniej niż 13 lat przy narodzinach dziecka', 'bi-exclamation-triangle', 'danger'),
    'mother_too_old': ('Matka miała ponad 55 lat przy porodzie', 'bi-exclamation-triangle', 'warning'),
    'father_too_old': ('Ojciec miał ponad 80 lat przy narodzinach dziecka', 'bi-exclamation-triangle', 'warning'),
    'born_after_mother_died': ('Dziecko urodzone po śmierci matki', 'bi-x-octagon', 'danger'),
    'born_long_after_father_died': ('Dziecko urodzone ponad rok po śmierci ojca', 'bi-x-octagon', 'danger'),
    'married_too_young': ('Ślub przed 14. rokiem życia', 'bi-heart', 'warning'),
    'married_after_death': ('Ślub po śmierci', 'bi-heart', 'danger'),
    'same_sex_parents_unknown': ('Rodzic z nieznaną płcią', 'bi-question-circle', 'info'),
    'no_dates': ('Brak jakichkolwiek dat', 'bi-calendar-x', 'info'),
}


def quality_issues(g=None):
    """Zwraca listę {kind, person, other, message}. Daty przybliżone traktowane łagodnie (margines)."""
    from .models import Family
    g = g or Graph()
    today = timezone.localdate()
    issues = []

    def add(kind, pid, message, other=None):
        issues.append({'kind': kind, 'person': g.people[pid], 'other': g.people.get(other) if other else None, 'message': message})

    for pid, p in g.people.items():
        b, d = p.birth_sort, p.death_sort
        if b and d and d < b:
            add('death_before_birth', pid, f'ur. {p.birth_year}, zm. {p.death_year}')
        elif b and d and _years(b, d) > 110:
            add('too_old', pid, f'{lat(_years(b, d))} ({p.years})')
        if p.is_living and b and _years(b, today) > 110:
            add('living_too_old', pid, f'ur. {p.birth_year} — może brakuje daty śmierci?')
        if not p.birth_date and not p.death_date and not g.partner_fams.get(pid) and not g.parent_fams.get(pid):
            add('no_dates', pid, 'brak dat i powiązań')
        elif not p.birth_date and not p.death_date:
            add('no_dates', pid, 'brak dat urodzenia i śmierci')
        for parent_id in g.parents(pid):
            par = g.people[parent_id]
            if par.sex == 'U':
                add('same_sex_parents_unknown', parent_id, f'rodzic osoby: {p.full_name}', other=pid)
            if not b:
                continue
            if par.birth_sort:
                age = _years(par.birth_sort, b)
                if age < 13:
                    add('parent_too_young', pid, f'{par.full_name} {_was(par.sex)} {lat(max(age, 0))}', other=parent_id)
                elif par.sex == 'F' and age > 55:
                    add('mother_too_old', pid, f'{par.full_name} miała {lat(age)}', other=parent_id)
                elif par.sex == 'M' and age > 80:
                    add('father_too_old', pid, f'{par.full_name} miał {lat(age)}', other=parent_id)
            if par.death_sort:
                # łagodnie: liczymy od końca roku śmierci, gdy data niepełna
                death = par.death_sort if exact_day(par.death_date) else datetime.date(par.death_sort.year, 12, 31)
                birth = b if exact_day(p.birth_date) else datetime.date(b.year, 1, 1)
                if par.sex == 'F' and birth > death:
                    add('born_after_mother_died', pid, f'{par.full_name} zm. {par.death_year}', other=parent_id)
                elif par.sex == 'M' and (birth - death).days > 300 + 365:
                    add('born_long_after_father_died', pid, f'{par.full_name} zm. {par.death_year}', other=parent_id)
    for fam in Family.objects.exclude(marriage_sort=None).values('partner1_id', 'partner2_id', 'marriage_sort'):
        for x in (fam['partner1_id'], fam['partner2_id']):
            p = g.people.get(x)
            if not p:
                continue
            if p.birth_sort and _years(p.birth_sort, fam['marriage_sort']) < 14:
                add('married_too_young', x, f'ślub w {fam["marriage_sort"].year}, ur. {p.birth_year}')
            if p.death_sort and fam['marriage_sort'] > p.death_sort and exact_day(p.death_date):
                add('married_after_death', x, f'ślub w {fam["marriage_sort"].year}, zm. {p.death_year}')
    return issues


# --------------------------------------------------------------------- duplikaty

def _norm(text):
    text = unicodedata.normalize('NFKD', (text or '').casefold())
    return ''.join(c for c in text if not unicodedata.combining(c)).replace('ł', 'l').strip()


def duplicate_candidates(g=None, limit=300):
    """Pary osób, które mogą być tą samą osobą. Zwraca listę (a, b, score, reasons) malejąco po score."""
    from .models import DismissedDuplicate
    g = g or Graph()
    dismissed = {tuple(sorted(x)) for x in DismissedDuplicate.objects.values_list('person_a_id', 'person_b_id')}
    groups = defaultdict(list)
    for pid, p in g.people.items():
        first = _norm(p.first_name)
        if not first:
            continue
        for sur in {_norm(p.surname), _norm(p.birth_surname)}:
            if sur:
                groups[(first, sur)].append(pid)
    pairs = {}
    for ids in groups.values():
        if len(ids) < 2 or len(ids) > 60:
            continue
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                key = tuple(sorted((a, b)))
                if key in dismissed or key in pairs:
                    continue
                pa, pb = g.people[a], g.people[b]
                if b in g.parents(a) or a in g.parents(b) or b in g.partners(a):
                    continue
                score, reasons = 1, ['to samo imię i nazwisko']
                if pa.birth_year and pb.birth_year:
                    diff = abs(pa.birth_year - pb.birth_year)
                    if diff > 2:
                        continue
                    score += 3 if diff == 0 else 1
                    reasons.append('ten sam rok urodzenia' if diff == 0 else 'podobny rok urodzenia')
                    if pa.birth_date and pa.birth_date == pb.birth_date:
                        score += 2
                        reasons.append('ta sama data urodzenia')
                if pa.death_year and pb.death_year:
                    if abs(pa.death_year - pb.death_year) > 2:
                        continue
                    score += 2
                    reasons.append('ten sam rok śmierci' if pa.death_year == pb.death_year else 'podobny rok śmierci')
                if pa.birth_place_id and pa.birth_place_id == pb.birth_place_id:
                    score += 2
                    reasons.append('to samo miejsce urodzenia')
                shared_parents = set(g.parents(a)) & set(g.parents(b))
                if shared_parents:
                    score += 3
                    reasons.append('ci sami rodzice')
                partner_names = lambda x: {_norm(g.people[s].full_name) for s in g.partners(x)}
                if partner_names(a) & partner_names(b):
                    score += 3
                    reasons.append('partner o tym samym imieniu i nazwisku')
                if pa.sex in 'MF' and pb.sex in 'MF' and pa.sex != pb.sex:
                    continue
                if pa.surname and pb.surname and _norm(pa.surname) != _norm(pb.surname):
                    score -= 2
                    reasons.append('różne obecne nazwiska — sprawdź, czy to nie siostry')
                if score < 4:
                    continue  # samo imię i nazwisko bez dat to za mało (np. kilku Janów Kowalskich)
                pairs[key] = (g.people[key[0]], g.people[key[1]], score, reasons)
    return sorted(pairs.values(), key=lambda x: (-x[2], x[0].surname or '', x[0].given_names or ''))[:limit]


# --------------------------------------------------------------------- statystyki

def statistics(g=None, home_id=None):
    from .models import Place
    g = g or Graph()
    people = list(g.people.values())
    total = len(people)
    living = sum(1 for p in people if p.is_living)
    male = sum(1 for p in people if p.sex == 'M')
    female = sum(1 for p in people if p.sex == 'F')
    names_m = Counter(p.first_name for p in people if p.sex == 'M' and p.first_name).most_common(12)
    names_f = Counter(p.first_name for p in people if p.sex == 'F' and p.first_name).most_common(12)
    surnames = Counter()
    for p in people:
        for s in {p.surname, p.birth_surname}:
            if s:
                surnames[s] += 1
    lifespans = defaultdict(list)
    oldest = []
    for p in people:
        if p.birth_sort and p.death_sort and p.death_sort >= p.birth_sort:
            age = int(_years(p.birth_sort, p.death_sort))
            if age <= 110:
                lifespans[(p.birth_year // 100) + 1].append(age)
                oldest.append((age, p))
    oldest.sort(key=lambda x: -x[0])
    by_century = [{'century': c, 'avg': round(sum(v) / len(v), 1), 'n': len(v)} for c, v in sorted(lifespans.items()) if len(v) >= 3]
    decades = Counter((p.birth_year // 10) * 10 for p in people if p.birth_year)
    decade_rows = [{'decade': d, 'n': decades[d]} for d in sorted(decades)]

    place_names = dict(Place.objects.values_list('id', 'name'))
    countries, regions, towns = Counter(), Counter(), Counter()
    for p in people:
        name = place_names.get(p.birth_place_id)
        if not name:
            continue
        parts = [x.strip() for x in name.split(',') if x.strip()]
        towns[parts[0]] += 1
        if len(parts) >= 2:
            countries[parts[-1]] += 1
        if len(parts) >= 3:
            regions[f'{parts[-2]}, {parts[-1]}'] += 1

    generations = []
    if home_id and home_id in g.people:
        level, seen = [home_id], {home_id}
        for gen in range(1, 13):
            nxt = []
            for x in level:
                for par in g.birth_parents(x):
                    if par not in seen:
                        seen.add(par)
                        nxt.append(par)
            if not nxt:
                break
            generations.append({'gen': gen, 'found': len(nxt), 'possible': 2 ** gen,
                                'pct': round(100 * len(nxt) / 2 ** gen)})
            level = nxt
    max_decade = max((r['n'] for r in decade_rows), default=1)
    max_age = max((r['avg'] for r in by_century), default=1)
    return {
        'total': total, 'living': living, 'dead': total - living, 'male': male, 'female': female,
        'families': len(g.couples),
        'names_m': names_m, 'names_f': names_f, 'surnames': surnames.most_common(20),
        'by_century': [dict(r, w=round(100 * r['avg'] / max_age)) for r in by_century],
        'decades': [dict(r, w=round(100 * r['n'] / max_decade)) for r in decade_rows],
        'oldest': oldest[:10], 'countries': countries.most_common(10), 'regions': regions.most_common(10),
        'towns': towns.most_common(15), 'generations': generations,
        'with_photo': sum(1 for p in people if p.photo),
        'earliest': min((p for p in people if p.birth_year), key=lambda p: p.birth_year, default=None),
    }


# --------------------------------------------------------------------- rocznice

def _ordinal_years(then, today):
    return today.year - then.year


def anniversaries(day=None, days_ahead=0, g=None):
    """Urodziny żyjących, rocznice urodzin i śmierci zmarłych, rocznice ślubów — dziś (+ kolejne dni)."""
    from .models import Family
    g = g or Graph()
    day = day or timezone.localdate()
    wanted = {(day + datetime.timedelta(days=i)).strftime('%m%d'): i for i in range(days_ahead + 1)}
    out = []

    def hit(date):
        if not date:
            return None
        key = date.strftime('%m%d')
        if key == '0229' and '0228' in wanted and not _leap(day.year):
            key = '0228'
        return wanted.get(key)

    for pid, p in g.people.items():
        bd = exact_day(p.birth_date)
        offset = hit(bd)
        if offset is not None:
            when = day + datetime.timedelta(days=offset)
            years = when.year - bd.year
            if p.is_living and years <= 105:
                out.append({'kind': 'birthday', 'offset': offset, 'person': p, 'years': years, 'icon': 'bi-cake2',
                            'text': f'{p.full_name} kończy {lat(years)}'})
            elif not p.is_living and (years % 25 == 0 or offset == 0):  # zmarli: dziś zawsze, w kolejne dni tylko okrągłe
                out.append({'kind': 'birth_anniv', 'offset': offset, 'person': p, 'years': years, 'icon': 'bi-stars',
                            'text': f'{years}. rocznica urodzin: {p.full_name}'})
        dd = exact_day(p.death_date)
        offset = hit(dd)
        if offset is not None and offset == 0:
            years = day.year - dd.year
            if years > 0:
                out.append({'kind': 'death_anniv', 'offset': 0, 'person': p, 'years': years, 'icon': 'bi-flower3',
                            'text': f'{years}. rocznica śmierci: {p.full_name}'})
    for fid, a, b, mdate in Family.objects.exclude(marriage_date='').values_list('id', 'partner1_id', 'partner2_id', 'marriage_date'):
        md = exact_day(mdate)
        offset = hit(md)
        if offset is None:
            continue
        pa, pb = g.people.get(a), g.people.get(b)
        if not pa or not pb:
            continue
        years = (day + datetime.timedelta(days=offset)).year - md.year
        both_alive = pa.is_living and pb.is_living
        if years > 0 and (both_alive or offset == 0):
            out.append({'kind': 'wedding', 'offset': offset, 'person': pa, 'other': pb, 'years': years, 'icon': 'bi-heart',
                        'text': f'{years}. rocznica ślubu: {pa.first_name} i {pb.full_name}'})
    out.sort(key=lambda x: (x['offset'], x['kind'] != 'birthday', -x['years']))
    return out


def _leap(y):
    return y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
