"""Wykrywanie duplikatów w kolekcjach: „tę książkę już masz” przy skanowaniu, dodawaniu i na liście życzeń."""
import re

from django.contrib import messages
from django.db.models import Q

from .collections_meta import BY_KEY

# Dla każdej kolekcji: zestawy pól — zgodność WSZYSTKICH pól z zestawu oznacza duplikat.
# Puste pole w formularzu wyłącza dany zestaw (np. bez platformy porównujemy samą nazwą tylko tam, gdzie tak wpisano).
RULES = {
    'book': [('isbn',), ('title', 'authors')],
    'vinyl': [('artist', 'title')],
    'videogame': [('title', 'platform')],
    'digital': [('title', 'platform')],
    'boardgame': [('title',)],
    'console': [('name', 'manufacturer')],
    'antique': [('name',)],
    'porcelain': [('name', 'signature')],
}


def _norm(value):
    return re.sub(r'\s+', ' ', str(value or '')).strip()


def _isbn_q(raw):
    """ISBN-10/13 w dowolnym zapisie (z myślnikami, spacjami) — porównanie po samych cyfrach."""
    from .book_services import clean_isbn_string, get_all_isbn_variants
    clean = clean_isbn_string(raw or '')
    if not clean:
        return None
    variants = {v.upper() for v in set(get_all_isbn_variants(clean)) | {clean}}
    return Q(isbn_digits__in=variants)


def _with_isbn_digits(qs):
    from django.db.models import Value
    from django.db.models.functions import Replace, Upper
    return qs.annotate(isbn_digits=Replace(Replace(Upper('isbn'), Value('-'), Value('')), Value(' '), Value('')))


def _fold(value):
    """Porównanie bez wielkości liter także dla polskich znaków (SQLite robi to tylko dla ASCII)."""
    return _norm(value).casefold()


def _text_matches(key, fields, data, model, exclude_pk=None):
    """Pk przedmiotów, których WSZYSTKIE pola z reguły zgadzają się z danymi."""
    wanted = {}
    for f in fields:
        value = _fold(data.get(f))
        if not value:
            return set()
        wanted[f] = value.split(',')[0].strip() if (key == 'book' and f == 'authors') else value
    rows = model.objects.values_list('pk', *fields)
    if exclude_pk:
        rows = rows.exclude(pk=exclude_pk)
    out = set()
    for pk, *values in rows.iterator():
        ok = True
        for f, value in zip(fields, values):
            have = _fold(value)
            if key == 'book' and f == 'authors':
                ok = wanted[f] in have
            else:
                ok = have == wanted[f]
            if not ok:
                break
        if ok:
            out.add(pk)
    return out


def find(key, data, exclude_pk=None, limit=5):
    """Zwraca listę już posiadanych przedmiotów pasujących do danych (słowniki z tytułem i linkiem)."""
    meta = BY_KEY.get(key)
    if not meta or key not in RULES:
        return []
    model = meta['model']
    pks = set()
    for fields in RULES[key]:
        if key == 'book' and fields == ('isbn',):
            q = _isbn_q(_norm(data.get('isbn')))
            if q is not None:
                qs = _with_isbn_digits(model.objects.all()).filter(q)
                if exclude_pk:
                    qs = qs.exclude(pk=exclude_pk)
                pks.update(qs.values_list('pk', flat=True))
        else:
            pks |= _text_matches(key, fields, data, model, exclude_pk)
    if not pks:
        return []
    out = []
    from .views_loans import item_url
    for obj in model.objects.filter(pk__in=pks).order_by('pk')[:limit]:
        out.append({
            'pk': obj.pk,
            'title': meta['title'](obj),
            'meta': meta['meta'](obj),
            'number': f"{meta['prefix']}-{obj.pk:04d}",
            'url': item_url(meta, obj),
        })
    return out


def find_for_form(key, form):
    """Duplikaty dla danych z formularza (wartości wstępne albo przesłane)."""
    try:
        if form.is_bound:
            data = {k: form.data.get(k) for k in form.fields}
        else:
            data = {k: form.initial.get(k) for k in form.fields}
        exclude = form.instance.pk if getattr(form, 'instance', None) is not None else None
        return find(key, data, exclude_pk=exclude)
    except Exception:
        return []


def after_create(request, key, obj):
    """Po dodaniu: ostrzeżenie, jeśli w kolekcji był już taki przedmiot."""
    meta = BY_KEY.get(key)
    if not meta:
        return
    data = {f: getattr(obj, f, '') for fields in RULES.get(key, []) for f in fields}
    matches = find(key, data, exclude_pk=obj.pk)
    if matches:
        numbers = ', '.join(m['number'] for m in matches)
        messages.warning(request, f'Uwaga: „{meta["title"](obj)}” był już w kolekcji ({numbers}). '
                                  'Jeśli to pomyłka, usuń jeden egzemplarz.')
