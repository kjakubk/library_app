"""„Jak jesteśmy spokrewnieni?” — najkrótsze pokrewieństwo między dwiema osobami i jego polska nazwa.

Pokrewieństwo krwi: najbliższy wspólny przodek (A idzie w górę o `up` pokoleń, B o `down`).
Powinowactwo: B jest małżonkiem krewnego A albo krewnym małżonka A (teść, synowa, szwagier…).
Nazwy są budowane jako (mianownik, dopełniacz), żeby dało się je składać: „wnuk brata”, „kuzyn ojca”.
"""
from collections import deque


class Rel:
    def __init__(self, nom, gen=None):
        self.nom, self.gen = nom, gen or nom

    def __repr__(self):
        return self.nom


def _f(sex, m, f, u=None):
    return f if sex == 'F' else m if sex == 'M' else (u or m)


def pra(n):
    return 'pra' * max(0, n)


def ancestor_rel(n, sex):
    """n pokoleń w górę: ojciec, dziadek, pradziadek, prapradziadek…"""
    if n == 1:
        return Rel(_f(sex, 'ojciec', 'matka', 'rodzic'), _f(sex, 'ojca', 'matki', 'rodzica'))
    p = pra(n - 2)
    return Rel(p + _f(sex, 'dziadek', 'babcia', 'dziadek/babcia'), p + _f(sex, 'dziadka', 'babci', 'dziadka/babci'))


def descendant_rel(n, sex):
    if n == 1:
        return Rel(_f(sex, 'syn', 'córka', 'dziecko'), _f(sex, 'syna', 'córki', 'dziecka'))
    p = pra(n - 2)
    return Rel(p + _f(sex, 'wnuk', 'wnuczka', 'wnuk/wnuczka'), p + _f(sex, 'wnuka', 'wnuczki', 'wnuka/wnuczki'))


def blood_name(g, a, b, up, down, path_a, path_b, half=False):
    """path_a: [a, rodzic a, …, wspólny przodek]; path_b: [b, rodzic b, …, wspólny przodek]."""
    sb = g.people[b].sex
    if up == 0 and down == 0:
        return Rel('ta sama osoba')
    if up == 0:
        return descendant_rel(down, sb)
    if down == 0:
        return ancestor_rel(up, sb)
    if up == 1 and down == 1:
        if half:
            return Rel(_f(sb, 'brat przyrodni', 'siostra przyrodnia', 'rodzeństwo przyrodnie'),
                       _f(sb, 'brata przyrodniego', 'siostry przyrodniej', 'rodzeństwa przyrodniego'))
        return Rel(_f(sb, 'brat', 'siostra', 'rodzeństwo'), _f(sb, 'brata', 'siostry', 'rodzeństwa'))
    if up == 1:
        # potomek rodzeństwa A; rodzeństwo = przodek B tuż pod wspólnym przodkiem
        sib = g.people[path_b[down - 1]].sex
        if down == 2:
            if sib == 'F':
                return Rel(_f(sb, 'siostrzeniec', 'siostrzenica'), _f(sb, 'siostrzeńca', 'siostrzenicy'))
            return Rel(_f(sb, 'bratanek', 'bratanica'), _f(sb, 'bratanka', 'bratanicy'))
        d = descendant_rel(down - 1, sb)
        tail = _f(sib, 'brata', 'siostry', 'rodzeństwa')
        return Rel(f'{d.nom} {tail}', f'{d.gen} {tail}')
    if down == 1:
        # rodzeństwo przodka A
        if up == 2:
            parent_sex = g.people[path_a[1]].sex
            if sb == 'F':
                return Rel('ciotka', 'ciotki')
            if parent_sex == 'F':
                return Rel('wuj', 'wuja')
            return Rel('stryj', 'stryja') if parent_sex == 'M' else Rel('wuj', 'wuja')
        anc = ancestor_rel(up - 1, g.people[path_a[up - 1]].sex)
        head = Rel(_f(sb, 'brat', 'siostra', 'rodzeństwo'), _f(sb, 'brata', 'siostry', 'rodzeństwa'))
        return Rel(f'{head.nom} {anc.gen}', f'{head.gen} {anc.gen}')
    # kuzyni
    k, r = min(up, down) - 1, abs(up - down)
    if k == 1:
        base = Rel(_f(sb, 'kuzyn', 'kuzynka', 'kuzyn/kuzynka'), _f(sb, 'kuzyna', 'kuzynki', 'kuzyna/kuzynki'))
        if r == 0:
            # brat stryjeczny / cioteczny / wujeczny
            pa, pb = g.people[path_a[1]].sex, g.people[path_b[1]].sex  # rodzic A i rodzic B (rodzeństwo)
            if pa == 'M' and pb == 'M':
                kind = 'stryjeczn'
            elif pa == 'F' and pb == 'M':
                kind = 'wujeczn'
            else:
                kind = 'cioteczn'
            word = _f(sb, f'brat {kind}y', f'siostra {kind}a', '')
            if word:
                return Rel(f'{base.nom} ({word})', base.gen)
            return base
    else:
        suffix = f' {k}. stopnia'
        base = Rel(_f(sb, 'kuzyn', 'kuzynka', 'kuzyn/kuzynka') + suffix, _f(sb, 'kuzyna', 'kuzynki', 'kuzyna/kuzynki') + suffix)
    if r == 0:
        return base
    if up > down:
        # B jest kuzynem przodka A
        anc = ancestor_rel(r, g.people[path_a[r]].sex)
        return Rel(f'{base.nom} {anc.gen}', f'{base.gen} {anc.gen}')
    # B jest potomkiem kuzyna A
    cousin_sex = g.people[path_b[r]].sex
    d = descendant_rel(r, g.people[b].sex)
    cz = _f(cousin_sex, 'kuzyna', 'kuzynki', 'kuzyna/kuzynki') + ('' if k == 1 else f' {k}. stopnia')
    return Rel(f'{d.nom} {cz}', f'{d.gen} {cz}')


def _ancestors(g, start, limit=60):
    """BFS w górę: {przodek: (odległość, dziecko-po-drodze)}."""
    seen = {start: (0, None)}
    q = deque([start])
    while q:
        x = q.popleft()
        dist = seen[x][0]
        if dist >= limit:
            continue
        for p in g.parents(x):
            if p not in seen:
                seen[p] = (dist + 1, x)
                q.append(p)
    return seen


def _path_up(seen, start, ancestor):
    path, x = [], ancestor
    while x is not None:
        path.append(x)
        x = seen[x][1]
    return list(reversed(path))  # [start, …, ancestor]


def blood(g, a, b):
    """Zwraca dict(up, down, ancestor, path_a, path_b, half) albo None."""
    sa, sb = _ancestors(g, a), _ancestors(g, b)
    common = set(sa) & set(sb)
    if not common:
        return None
    best = min(common, key=lambda c: (sa[c][0] + sb[c][0], max(sa[c][0], sb[c][0]), c))
    up, down = sa[best][0], sb[best][0]
    # Pełne rodzeństwo/kuzynostwo: drugi wspólny przodek w tej samej odległości (zwykle partner)
    half = up >= 1 and down >= 1 and not any(
        c != best and sa[c][0] == up and sb[c][0] == down for c in common)
    return {'up': up, 'down': down, 'ancestor': best, 'half': half,
            'path_a': _path_up(sa, a, best), 'path_b': _path_up(sb, b, best)}


SPOUSE_OF = {  # krewny R → nazwa jego małżonka (mężczyzna, kobieta); None = brak zwyczajowej nazwy
    'syn': (None, 'synowa'), 'córka': ('zięć', None),
    'brat': (None, 'bratowa'), 'siostra': ('szwagier', None),
    'ojciec': (None, 'macocha'), 'matka': ('ojczym', None),
    'stryj': (None, 'stryjenka'), 'wuj': (None, 'wujenka'), 'ciotka': ('wujek (mąż ciotki)', None),
}
OF_SPOUSE = {'ojciec': 'teść', 'matka': 'teściowa', 'brat': 'szwagier', 'siostra': 'szwagierka',
             'syn': 'pasierb', 'córka': 'pasierbica'}


def _spouse_word(g, x, other):
    fid = g.family_between(x, other)
    married = fid and g.married.get(fid)
    sex = g.people[x].sex
    if fid and g.divorced.get(fid):
        return Rel(_f(sex, 'były mąż', 'była żona', 'były partner'), _f(sex, 'byłego męża', 'byłej żony', 'byłego partnera'))
    if married or sex in 'MF':
        return Rel(_f(sex, 'mąż', 'żona', 'małżonek'), _f(sex, 'męża', 'żony', 'małżonka'))
    return Rel('partner', 'partnera')


def relationship(g, a, b):
    """Zwraca dict: name (str), kind ('blood'|'inlaw'|'none'), path ([(osoba, etykieta)]), detail."""
    if a == b:
        return {'name': 'ta sama osoba', 'kind': 'blood', 'path': [(a, '')]}
    res = blood(g, a, b)
    if res:
        rel = blood_name(g, a, b, res['up'], res['down'], res['path_a'], res['path_b'], res['half'])
        return {'name': rel.nom, 'kind': 'blood', 'path': _blood_path(g, res),
                'detail': _degree_text(res)}
    # małżonek
    if b in g.partners(a):
        return {'name': _spouse_word(g, b, a).nom, 'kind': 'inlaw', 'path': [(a, ''), (b, _spouse_word(g, b, a).nom)]}
    # B — małżonek krewnego A
    best = None
    for r in g.partners(b):
        res = blood(g, a, r)
        if res and (best is None or res['up'] + res['down'] < best[1]['up'] + best[1]['down']):
            best = (r, res)
    if best:
        r, res = best
        rel = blood_name(g, a, r, res['up'], res['down'], res['path_a'], res['path_b'], res['half'])
        special = SPOUSE_OF.get(rel.nom)
        sex = g.people[b].sex
        word = special[1 if sex == 'F' else 0] if special and sex in 'MF' else None
        spouse = _spouse_word(g, b, r)
        return {'name': word or f'{spouse.nom} ({rel.gen})', 'kind': 'inlaw',
                'path': _blood_path(g, res) + [(b, spouse.nom)]}
    # B — krewny małżonka A
    for s in g.partners(a):
        res = blood(g, s, b)
        if res:
            rel = blood_name(g, s, b, res['up'], res['down'], res['path_a'], res['path_b'], res['half'])
            sp = _spouse_word(g, s, a)
            base = rel.nom.split(' (')[0]
            name = OF_SPOUSE.get(base) if not res['half'] else None
            return {'name': name or f'{rel.nom} ({sp.gen})', 'kind': 'inlaw',
                    'path': [(a, ''), (s, sp.nom)] + _blood_path(g, res)[1:]}
    # Dalsze powinowactwo: jakakolwiek ścieżka przez rodziców, dzieci i małżonków
    path = any_path(g, a, b)
    if path:
        return {'name': 'dalekie powinowactwo', 'kind': 'inlaw', 'path': path}
    return {'name': 'brak powiązania w drzewie', 'kind': 'none', 'path': []}


def _degree_text(res):
    up, down = res['up'], res['down']
    if up and down:
        return f'Wspólny przodek: {up} pokol. wyżej od pierwszej osoby i {down} od drugiej.'
    return ''


def _blood_path(g, res):
    """[(osoba, etykieta względem poprzedniej)]: w górę „ojciec/matka”, w dół „syn/córka”."""
    out = [(res['path_a'][0], '')]
    for x in res['path_a'][1:]:
        out.append((x, _f(g.people[x].sex, 'ojciec', 'matka', 'rodzic')))
    down = list(reversed(res['path_b']))[1:]
    for x in down:
        out.append((x, _f(g.people[x].sex, 'syn', 'córka', 'dziecko')))
    return out


def any_path(g, a, b):
    prev = {a: (None, '')}
    q = deque([a])
    while q:
        x = q.popleft()
        if x == b:
            break
        steps = [(p, _f(g.people[p].sex, 'ojciec', 'matka', 'rodzic')) for p in g.parents(x)] + \
                [(c, _f(g.people[c].sex, 'syn', 'córka', 'dziecko')) for c in g.children(x)] + \
                [(s, _spouse_word(g, s, x).nom) for s in g.partners(x)]
        for y, label in steps:
            if y not in prev:
                prev[y] = (x, label)
                q.append(y)
        if len(prev) > 200000:
            break
    if b not in prev:
        return []
    path, x = [], b
    while x is not None:
        path.append((x, prev[x][1]))
        x = prev[x][0]
    path.reverse()
    return path
