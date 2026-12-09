"""Daty genealogiczne (GEDCOM): „12 JAN 1900”, „ABT 1900”, „BEF 1900”, „BET 1890 AND 1900”, „FROM … TO …”.

Przechowujemy oryginalny zapis (żeby nic nie zgubić przy eksporcie), datę do sortowania i rok,
a w interfejsie pokazujemy wersję po polsku: „ok. 1900”, „przed 1900”, „12 stycznia 1900”.
"""
import re
from datetime import date

MONTHS = {'JAN': 1, 'FEB': 2, 'MAR': 3, 'APR': 4, 'MAY': 5, 'JUN': 6,
          'JUL': 7, 'AUG': 8, 'SEP': 9, 'OCT': 10, 'NOV': 11, 'DEC': 12}
MONTHS_GEN = ['', 'stycznia', 'lutego', 'marca', 'kwietnia', 'maja', 'czerwca', 'lipca', 'sierpnia',
              'września', 'października', 'listopada', 'grudnia']
MONTHS_NOM = ['', 'styczeń', 'luty', 'marzec', 'kwiecień', 'maj', 'czerwiec', 'lipiec', 'sierpień',
              'wrzesień', 'październik', 'listopad', 'grudzień']
QUALIFIERS = {'ABT': 'ok.', 'EST': 'ok.', 'CAL': 'ok.', 'BEF': 'przed', 'AFT': 'po', 'FROM': 'od', 'TO': 'do'}
# Zapis po polsku wpisany ręcznie → GEDCOM
PL_QUALIFIERS = {'ok.': 'ABT', 'ok': 'ABT', 'około': 'ABT', 'przed': 'BEF', 'po': 'AFT', 'ok.:': 'ABT'}
PL_MONTHS = {name: i for i, name in enumerate(MONTHS_GEN) if name} | {name: i for i, name in enumerate(MONTHS_NOM) if name}


def _parse_simple(text):
    """'12 JAN 1900' / 'JAN 1900' / '1900' → (rok, miesiąc|None, dzień|None)."""
    parts = text.strip().upper().split()
    year = month = day = None
    for p in parts:
        if p.isdigit() and len(p) >= 3:
            year = int(p)
        elif p in MONTHS:
            month = MONTHS[p]
        elif p.isdigit():
            day = int(p)
    return year, month, day


def parse(raw):
    """Zwraca słownik: raw, sort (date|None), year (int|None), display (str)."""
    raw = (raw or '').strip()
    if not raw:
        return {'raw': '', 'sort': None, 'year': None, 'display': ''}
    text = raw.upper().replace('(', ' ').replace(')', ' ')
    qual = ''
    between = re.match(r'^(?:BET|FROM)\s+(.+?)\s+(?:AND|TO)\s+(.+)$', text)
    if between:
        y1, m1, d1 = _parse_simple(between.group(1))
        y2, *_ = _parse_simple(between.group(2))
        sort = _safe_date(y1, m1, d1)
        word = 'między' if text.startswith('BET') else 'od'
        joint = 'a' if word == 'między' else 'do'
        return {'raw': raw, 'sort': sort, 'year': y1,
                'display': f'{word} {_display(*_parse_simple(between.group(1)))} {joint} {_display(*_parse_simple(between.group(2)))}'.strip()
                if y2 else _display(y1, m1, d1)}
    first = text.split()[0] if text.split() else ''
    if first in QUALIFIERS or first == 'INT':
        qual = QUALIFIERS.get(first, '')
        text = text[len(first):].strip()
    y, m, d = _parse_simple(text)
    if y is None:
        return {'raw': raw, 'sort': None, 'year': None, 'display': raw}
    shown = _display(y, m, d)
    return {'raw': raw, 'sort': _safe_date(y, m, d), 'year': y, 'display': f'{qual} {shown}'.strip()}


def _safe_date(y, m, d):
    if not y:
        return None
    try:
        return date(y, m or 1, d or 1)
    except ValueError:
        return date(y, 1, 1)


def _display(y, m, d):
    if not y:
        return ''
    if m and d:
        return f'{d} {MONTHS_GEN[m]} {y}'
    if m:
        return f'{MONTHS_NOM[m]} {y}'
    return str(y)


GEDCOM_RE = re.compile(r'^((ABT|EST|CAL|BEF|AFT|INT)\s+)?((\d{1,2}\s+)?(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\s+)?\d{3,4}$'
                       r'|^(BET|FROM)\s+.+\s+(AND|TO)\s+.+$')
MONTH_CODES = list(MONTHS)


def from_user(text):
    """Data z formularza → zapis GEDCOM. Przyjmuje: 1900, 12.01.1900, 1900-01-12, 12 stycznia 1900,
    „ok. 1900”, „przed 1900”, „po 1900”, a także gotowy zapis GEDCOM (ABT 1900, 12 JAN 1900)."""
    text = re.sub(r'\s+', ' ', (text or '').strip())
    if not text:
        return ''
    if GEDCOM_RE.match(text.upper()):
        return text.upper()
    qual, low = '', text.lower()
    for word in sorted(PL_QUALIFIERS, key=len, reverse=True):
        if low.startswith(word + ' '):
            qual, low = PL_QUALIFIERS[word] + ' ', low[len(word):].strip()
            break
    m = re.match(r'^(\d{4})-(\d{1,2})-(\d{1,2})$', low)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f'{qual}{d} {MONTH_CODES[mo - 1]} {y}' if 1 <= mo <= 12 else text
    m = re.match(r'^(\d{1,2})[./](\d{1,2})[./](\d{4})$', low)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f'{qual}{d} {MONTH_CODES[mo - 1]} {y}' if 1 <= mo <= 12 else text
    m = re.match(r'^(?:(\d{1,2}) )?([a-ząćęłńóśźż]+) (\d{4})$', low)
    if m and m.group(2) in PL_MONTHS:
        day = f'{int(m.group(1))} ' if m.group(1) else ''
        return f'{qual}{day}{MONTH_CODES[PL_MONTHS[m.group(2)] - 1]} {m.group(3)}'
    if re.match(r'^\d{3,4}$', low):
        return f'{qual}{low}'
    return text  # nierozpoznany zapis zostaje jak jest (GEDCOM dopuszcza dowolny tekst)
