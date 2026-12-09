"""
Pobieranie metadanych i okładek książek po numerze ISBN.

Źródła (odpytywane równolegle):
  1. e-ISBN (Biblioteka Narodowa) — rejestr polskich wydawców, format ONIX 3.0
  2. Katalog Biblioteki Narodowej — pełny rekord MARC 21 (MARCXML)
  3. Google Books
  4. Open Library
Okładki dodatkowo: Open Library Covers (po ISBN, a gdy brak — po tytule i autorze).

Każde pole jest brane z najlepszego dostępnego źródła (kolejność w FIELD_PRIORITY).
Okładki są weryfikowane (pobranie, wymiary, odrzucanie zaślepek „brak okładki”).
"""
import io
import logging
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from django.core.files.base import ContentFile

from core.net_utils import is_safe_external_url, safe_download_image

logger = logging.getLogger(__name__)

HTTP_TIMEOUT = 8          # sekundy na pojedyncze zapytanie
TOTAL_TIMEOUT = 12        # łączny czas oczekiwania na wszystkie źródła
MIN_COVER_W, MIN_COVER_H = 120, 160

HEADERS = {
    'User-Agent': 'GabinetKolekcjonera/1.0 (+domowy katalog ksiazek; kontakt: wlasciciel aplikacji)',
    'Accept-Language': 'pl-PL,pl;q=0.9,en;q=0.7',
}


# ==========================================
# 1. ISBN — czyszczenie i konwersje
# ==========================================

def clean_isbn_string(isbn_raw):
    """Czyści numer ISBN ze znaków specjalnych, spacji i myślników."""
    if not isbn_raw:
        return ''
    return re.sub(r'[^0-9X]', '', str(isbn_raw).upper().strip())


def isbn10_to_isbn13(isbn10):
    clean = clean_isbn_string(isbn10)
    if len(clean) != 10:
        return None
    core = '978' + clean[:9]
    checksum = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(core))
    return core + str((10 - checksum % 10) % 10)


def isbn13_to_isbn10(isbn13):
    clean = clean_isbn_string(isbn13)
    if len(clean) != 13 or not clean.startswith('978'):
        return None
    core = clean[3:12]
    checksum = sum(int(d) * (10 - i) for i, d in enumerate(core))
    remainder = (11 - checksum % 11) % 11
    return core + ('X' if remainder == 10 else str(remainder))


def get_all_isbn_variants(isbn_raw):
    """Lista wariantów ISBN: oryginał (oczyszczony), ISBN-13 i ISBN-10."""
    clean = clean_isbn_string(isbn_raw)
    variants = []
    if clean:
        variants.append(clean)
        other = isbn10_to_isbn13(clean) if len(clean) == 10 else isbn13_to_isbn10(clean) if len(clean) == 13 else None
        if other and other not in variants:
            variants.append(other)
    return variants


def isbn13_of(isbn_raw):
    clean = clean_isbn_string(isbn_raw)
    if len(clean) == 13:
        return clean
    return isbn10_to_isbn13(clean) or clean


# ==========================================
# 2. Pomocnicze: HTTP, tekst
# ==========================================

_session = None


def _http():
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update(HEADERS)
    return _session


def _get(url, **kwargs):
    kwargs.setdefault('timeout', HTTP_TIMEOUT)
    resp = _http().get(url, **kwargs)
    resp.raise_for_status()
    return resp


def _clean(text):
    if not text:
        return ''
    text = re.sub(r'\s+', ' ', str(text)).strip()
    return text.strip(' /:;,=').strip()


def _first_int(text):
    m = re.search(r'\d+', str(text or ''))
    return int(m.group(0)) if m else None


def _invert_name(name):
    """'Sapkowski, Andrzej (1948- )' -> 'Andrzej Sapkowski'."""
    name = re.sub(r'\(.*?\)', '', name or '').strip().rstrip(',.')
    if ',' in name:
        last, first = [p.strip() for p in name.split(',', 1)]
        first = first.rstrip(',.')
        return f'{first} {last}'.strip()
    return name


def _strip_html(text):
    if not text:
        return ''
    text = re.sub(r'<br\s*/?>|</p>', '\n', text, flags=re.I)
    text = re.sub(r'<[^>]+>', '', text)
    import html
    return re.sub(r'\n{3,}', '\n\n', html.unescape(text)).strip()


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _find_all(el, name):
    return [e for e in el.iter() if _local(e.tag) == name]


def _find(el, name):
    for e in el.iter():
        if _local(e.tag) == name:
            return e
    return None


def _text(el, name):
    e = _find(el, name) if el is not None else None
    return (e.text or '').strip() if e is not None and e.text else ''


# ==========================================
# 3. Źródło: e-ISBN (ONIX 3.0)
# ==========================================

ONIX_ROLES = {
    'A01': 'authors', 'A02': 'authors', 'A03': 'authors',
    'B06': 'translators',
    'A12': 'illustrators', 'A35': 'illustrators',
    'B01': 'editors', 'B09': 'editors', 'B11': 'editors',
    'E07': 'narrators',
    'A13': 'photographers',
}
ONIX_FORMS = {
    'BB': 'Oprawa twarda', 'BC': 'Oprawa miękka', 'BA': 'Książka', 'BE': 'Oprawa spiralna',
    'BF': 'Broszura', 'BH': 'Książka kartonowa', 'AJ': 'Audiobook (plik)', 'AC': 'Audiobook (CD)',
    'ED': 'E-book', 'EA': 'Publikacja elektroniczna',
}
ONIX_LANGS = {'pol': 'PL', 'eng': 'EN', 'ger': 'DE', 'deu': 'DE', 'fre': 'FR', 'fra': 'FR', 'rus': 'RU', 'ukr': 'UK', 'spa': 'ES', 'ita': 'IT', 'cze': 'CS', 'ces': 'CS'}


def parse_onix(xml_text):
    """Parsuje odpowiedź ONIX 3.0 z e-ISBN (tagi referencyjne, z przestrzenią nazw lub bez)."""
    root = ET.fromstring(xml_text)
    product = _find(root, 'Product')
    if product is None:
        return {}
    data = {'covers': []}

    # Tytuł produktu to TitleDetail bezpośrednio w DescriptiveDetail (nie ten wewnątrz Collection = seria)
    descriptive = _find(product, 'DescriptiveDetail')
    title_el = None
    if descriptive is not None:
        title_el = next((c for c in descriptive if _local(c.tag) == 'TitleDetail'), None)
    if title_el is None:
        title_el = _find(product, 'TitleDetail')
    data['title'] = _clean(_text(title_el, 'TitleText'))
    data['subtitle'] = _clean(_text(title_el, 'Subtitle'))

    people = {}
    for c in _find_all(product, 'Contributor'):
        role = _text(c, 'ContributorRole')
        name = _text(c, 'PersonName') or _invert_name(_text(c, 'PersonNameInverted')) or _text(c, 'CorporateName')
        if name:
            people.setdefault(ONIX_ROLES.get(role, 'authors' if role.startswith('A') else 'editors'), []).append(_clean(name))
    for key, names in people.items():
        data[key] = ', '.join(dict.fromkeys(names))

    data['edition'] = _clean(_text(product, 'EditionStatement')) or (f"Wydanie {_text(product, 'EditionNumber')}" if _text(product, 'EditionNumber') else '')
    for extent in _find_all(product, 'Extent'):
        if _text(extent, 'ExtentType') in ('00', '05', '07', '08', '11') and _text(extent, 'ExtentValue').isdigit():
            data['page_count'] = int(_text(extent, 'ExtentValue'))
            break

    # Produkt może należeć do kilku kolekcji — pomijamy linie wydawnicze (np. „Klub Świata Komiksu”).
    for collection in _find_all(product, 'Collection'):
        name = _clean(_text(collection, 'TitleText')).rstrip(' .;,')
        part = _clean_volume(_text(collection, 'PartNumber'))
        if not name:
            continue
        if _is_imprint_series(name, part):
            data.setdefault('publisher_series', f'{name} ; {part}' if part else name)
            continue
        data['series'] = name
        if part:
            data['volume'] = part
        break

    form = _text(product, 'ProductForm')
    if form in ONIX_FORMS:
        data['format'] = ONIX_FORMS[form]

    lang = _text(product, 'LanguageCode').lower()
    if lang:
        data['language'] = ONIX_LANGS.get(lang, lang[:2].upper())

    subjects = [_clean(_text(s, 'SubjectHeadingText')) for s in _find_all(product, 'Subject')]
    subjects = [s for s in subjects if s]
    if subjects:
        data['categories'] = ', '.join(dict.fromkeys(subjects))

    pub = _find(product, 'PublishingDetail')
    if pub is not None:
        data['publisher'] = _clean(_text(pub, 'PublisherName'))
        date = _text(_find(pub, 'PublishingDate'), 'Date')
        if date:
            data['published_at'] = date[:4] if len(date) >= 4 else date

    descriptions = {}
    for tc in _find_all(product, 'TextContent'):
        descriptions[_text(tc, 'TextType')] = _strip_html(_text(tc, 'Text'))
    data['description'] = descriptions.get('03') or descriptions.get('02') or next(iter(descriptions.values()), '')

    for res in _find_all(product, 'SupportingResource'):
        if _text(res, 'ResourceContentType') in ('01', '02', '07'):
            for link in _find_all(res, 'ResourceLink'):
                if link.text and link.text.strip().startswith('http'):
                    data['covers'].append(link.text.strip())

    return {k: v for k, v in data.items() if v}


def fetch_eisbn(isbn13):
    resp = _get('https://e-isbn.pl/IsbnWeb/api.xml', params={'isbn': isbn13})
    if not resp.content.strip():
        return {}
    return parse_onix(resp.content)


# ==========================================
# 4. Źródło: Biblioteka Narodowa (MARC 21)
# ==========================================

MARC_RELATORS = {
    'trl': 'translators', 'tłumaczenie': 'translators', 'tłumacz': 'translators',
    'ill': 'illustrators', 'ilustracje': 'illustrators', 'ilustrator': 'illustrators',
    'edt': 'editors', 'redakcja': 'editors', 'redaktor': 'editors', 'oprac': 'editors', 'opracowanie': 'editors',
    'nrt': 'narrators', 'lektor': 'narrators',
    'pht': 'photographers', 'fotografie': 'photographers', 'fotograf': 'photographers',
    'aut': 'authors', 'autor': 'authors', 'tekst': 'authors',
}
MARC_LANGS = ONIX_LANGS


def _marc_fields(record, tag):
    out = []
    for df in _find_all(record, 'datafield'):
        if df.get('tag') == tag:
            subs = {}
            for sf in df:
                if _local(sf.tag) == 'subfield' and sf.text:
                    subs.setdefault(sf.get('code'), []).append(sf.text.strip())
            out.append(subs)
    return out


def _sf(fields, code, idx=0):
    if not fields:
        return ''
    vals = fields[idx].get(code) or []
    return vals[0] if vals else ''


# Serie wydawnicze „parasolowe” (linie wydawnicze z własną numeracją), a nie cykle, do których
# należy książka. Przykład: Egmont numeruje wszystkie komiksy jako „Klub Świata Komiksu ; album 3765”,
# a właściwa seria to „Wiedźmin ; 10”.
IMPRINT_SERIES_PATTERNS = [
    r'klub\s+[śs]wiata\s+komiksu',
    r'^[śs]wiat\s+komiksu$',
    r'^egmont\b',
    r'^komiks\s+(dla\s+doros|egmont)',
    r'^seria\s+(z|wydawnicza)\b',
    r'^(kolekcja|biblioteka)\s+(egmont|znaku|gazety|wyborczej|polityki)\b',
    r'^nowości\b',
]
IMPRINT_SERIES_RE = re.compile('|'.join(IMPRINT_SERIES_PATTERNS), re.IGNORECASE)


def _clean_volume(vol):
    """„t. 10”, „tom 10.”, „nr 3” → „10”, „3”; inne zapisy bez zmian."""
    vol = _clean(vol).strip(' .;,')
    m = re.fullmatch(r'(?:t\.?|tom|vol\.?|nr|cz\.?|część|księga|ks\.?)\s*([0-9]+[a-z]?)', vol, re.IGNORECASE)
    return m.group(1) if m else vol


def _is_imprint_series(name, volume=''):
    if IMPRINT_SERIES_RE.search(name or ''):
        return True
    # Numeracja typu „album 3765” — kolejny numer w linii wydawniczej, a nie tom cyklu
    return bool(re.fullmatch(r'(album|nr|poz\.?)\s*\d{3,}', (volume or '').strip(), re.IGNORECASE))


def _series_candidates(record):
    """Wszystkie serie z rekordu MARC: (nazwa, tom), w kolejności 830/800/810 → 490 → 440."""
    out = []
    for tag in ('830', '800', '810', '490', '440'):
        for f in _marc_fields(record, tag):
            name = (f.get('t') or f.get('a') or [''])[0] if tag in ('800', '810') else (f.get('a') or [''])[0]
            name = _clean(name).rstrip(' .;,')
            if not name:
                continue
            out.append((name, _clean_volume((f.get('v') or [''])[0])))
    seen, unique = set(), []
    for name, vol in out:
        key = name.lower()
        if key not in seen:
            seen.add(key)
            unique.append((name, vol))
    return unique


def parse_marcxml(xml_text):
    """Parsuje rekord MARC 21 (MARCXML) z katalogu Biblioteki Narodowej."""
    root = ET.fromstring(xml_text)
    record = _find(root, 'record')
    if record is None:
        return {}
    data = {}

    f245 = _marc_fields(record, '245')
    data['title'] = _clean(_sf(f245, 'a')).rstrip(' .;:/')
    data['subtitle'] = _clean(_sf(f245, 'b')).rstrip(' .;:/')
    title_series = None
    if f245 and (f245[0].get('n') or f245[0].get('p')):
        # 245 $a Wiedźmin. $n T. 10, $p Niedźwiedź i motyl → seria „Wiedźmin”, tom 10, tytuł części
        number = _clean_volume((f245[0].get('n') or [''])[0])
        part = _clean((f245[0].get('p') or [''])[0]).rstrip(' .;:/')
        if part:
            title_series = (data['title'], number)
            data['title'] = part
        elif number:
            data['volume'] = number

    people = {}
    main = _marc_fields(record, '100')
    if main:
        people.setdefault('authors', []).append(_invert_name(_sf(main, 'a')))
    for f in _marc_fields(record, '700'):
        name = _invert_name((f.get('a') or [''])[0])
        if not name:
            continue
        roles = [r.strip(' .,').lower() for r in (f.get('e') or []) + (f.get('4') or [])]
        key = next((MARC_RELATORS[r] for r in roles if r in MARC_RELATORS), 'authors' if not roles else 'editors')
        people.setdefault(key, []).append(name)
    for key, names in people.items():
        names = [n for n in names if n]
        if names:
            data[key] = ', '.join(dict.fromkeys(names))

    data['edition'] = _clean(_sf(_marc_fields(record, '250'), 'a')).rstrip('.')

    pub = _marc_fields(record, '264') or _marc_fields(record, '260')
    if pub:
        data['publisher'] = _clean(_sf(pub, 'b')).strip('[]')
        year = re.search(r'\d{4}', _sf(pub, 'c'))
        if year:
            data['published_at'] = year.group(0)

    f300 = _marc_fields(record, '300')
    if f300:
        pages = re.search(r'(\d+)\s*(?:,\s*\[\d+\]\s*)?(?:s\.|stron|str|strony|stronic|p\.)', _sf(f300, 'a'))
        data['page_count'] = int(pages.group(1)) if pages else _first_int(_sf(f300, 'a'))

    candidates = _series_candidates(record)
    real = [(n, v) for n, v in candidates if not _is_imprint_series(n, v)]
    if title_series:
        real.insert(0, title_series)
    if real:
        name, vol = real[0]
        data['series'] = name
        if vol and not data.get('volume'):
            data['volume'] = vol
    imprints = [f'{n} ; {v}' if v else n for n, v in candidates if _is_imprint_series(n, v)]
    if imprints:
        data['publisher_series'] = ', '.join(imprints)

    for f in _marc_fields(record, '020'):
        q = ' '.join(f.get('q') or [])
        if 'twarda' in q:
            data['format'] = 'Oprawa twarda'
        elif 'miękka' in q or 'miekka' in q:
            data['format'] = 'Oprawa miękka'
        if data.get('format'):
            break

    subjects = []
    for tag in ('655', '650', '380'):
        for f in _marc_fields(record, tag):
            val = _clean((f.get('a') or [''])[0])
            if val and val not in subjects:
                subjects.append(val)
    if subjects:
        data['categories'] = ', '.join(subjects[:5])

    for cf in _find_all(record, 'controlfield'):
        if cf.get('tag') == '008' and cf.text and len(cf.text) >= 38:
            lang = cf.text[35:38].lower()
            if lang.strip():
                data['language'] = MARC_LANGS.get(lang, lang[:2].upper())

    summary = _clean(_sf(_marc_fields(record, '520'), 'a'))
    if summary:
        data['description'] = summary

    return {k: v for k, v in data.items() if v}


def _fetch_bn_simple(variant):
    """Zapasowo: uproszczony format JSON katalogu BN (mniej pól)."""
    bibs = _get('https://data.bn.org.pl/api/bibs.json', params={'isbnIssn': variant, 'limit': 1}).json().get('bibs') or []
    if not bibs:
        return {}
    info = bibs[0]
    title = _clean((info.get('title') or '').split(' / ')[0])
    data = {
        'title': title.split(' : ')[0] if ' : ' in title else title,
        'subtitle': title.split(' : ', 1)[1] if ' : ' in title else '',
        'authors': _invert_name(info.get('author') or ''),
        'publisher': _clean(info.get('publisher')),
        'published_at': str(info.get('publicationYear') or '')[:4],
        'categories': _clean(info.get('genre')),
    }
    return {k: v for k, v in data.items() if v}


def fetch_bn(isbn13):
    for variant in get_all_isbn_variants(isbn13):
        try:
            resp = _get('https://data.bn.org.pl/api/institutions/bibs.marcxml', params={'isbnIssn': variant, 'limit': 1})
            data = parse_marcxml(resp.content)
        except Exception as exc:
            logger.info('BN MARCXML niedostępny (%s), próba formatu JSON', exc)
            data = _fetch_bn_simple(variant)
        if data.get('title'):
            return data
    return {}


# ==========================================
# 5. Źródło: Google Books
# ==========================================

def _google_cover(volume_info):
    links = (volume_info or {}).get('imageLinks') or {}
    for key in ('extraLarge', 'large', 'medium', 'small', 'thumbnail', 'smallThumbnail'):
        if links.get(key):
            url = links[key].replace('http://', 'https://').replace('&edge=curl', '')
            url = re.sub(r'zoom=\d', 'zoom=1', url)
            # fife=w800 prosi serwer Google o większą wersję okładki (zamiast miniatury 128 px)
            return url + ('&' if '?' in url else '?') + 'fife=w800'
    return None


def fetch_google(isbn13, api_key=''):
    import os
    api_key = api_key or os.getenv('GOOGLE_BOOKS_API_KEY', '').strip()
    for variant in get_all_isbn_variants(isbn13):
        params = {'q': f'isbn:{variant}', 'maxResults': 1}
        if api_key:
            params['key'] = api_key
        items = _get('https://www.googleapis.com/books/v1/volumes', params=params).json().get('items') or []
        if not items:
            continue
        v = items[0].get('volumeInfo', {})
        data = {
            'title': _clean(v.get('title')),
            'subtitle': _clean(v.get('subtitle')),
            'authors': ', '.join(v.get('authors') or []),
            'publisher': _clean(v.get('publisher')),
            'published_at': (v.get('publishedDate') or '')[:4],
            'page_count': v.get('pageCount') or None,
            'description': _strip_html(v.get('description') or ''),
            'categories': ', '.join(v.get('categories') or []),
            'language': (v.get('language') or '').upper()[:2],
            'covers': [c for c in [_google_cover(v)] if c],
        }
        return {k: val for k, val in data.items() if val}
    return {}


# ==========================================
# 6. Źródło: Open Library
# ==========================================

def fetch_openlibrary(isbn13):
    keys = ','.join(f'ISBN:{v}' for v in get_all_isbn_variants(isbn13))
    payload = _get('https://openlibrary.org/api/books', params={'bibkeys': keys, 'format': 'json', 'jscmd': 'data'}).json()
    info = next(iter(payload.values()), None)
    if not info:
        return {}
    data = {
        'title': _clean(info.get('title')),
        'subtitle': _clean(info.get('subtitle')),
        'authors': ', '.join(a.get('name', '') for a in info.get('authors') or []),
        'publisher': ', '.join(p.get('name', '') for p in info.get('publishers') or []),
        'published_at': (re.search(r'\d{4}', info.get('publish_date') or '') or [None])[0] if info.get('publish_date') else '',
        'page_count': info.get('number_of_pages'),
        'categories': ', '.join(s.get('name', '') for s in (info.get('subjects') or [])[:4]),
        'covers': [c for c in [(info.get('cover') or {}).get('large')] if c],
    }
    return {k: v for k, v in data.items() if v}


# ==========================================
# 7. Okładki: wyszukiwanie dodatkowe i weryfikacja
# ==========================================

def openlibrary_cdn_candidates(isbn_variants):
    return [f'https://covers.openlibrary.org/b/isbn/{v}-L.jpg?default=false' for v in isbn_variants]


def bookstore_cover_candidates(isbn13):
    """
    Okładki z polskiej księgarni internetowej (taniaksiazka.pl) — adres wyliczany wprost z EAN,
    bez wyszukiwania: folder to 3 pierwsze znaki skrótu MD5 numeru EAN, np.
    9788328169739 → .../popups/4B2/9788328169739.jpg. Księgarnie mają okładki nowości
    (komiksy, świeże wydania) zanim trafią do bibliotek i Open Library.
    """
    import hashlib
    isbn13 = isbn13_of(isbn13 or '')
    if not isbn13 or len(isbn13) != 13 or not isbn13.isdigit():
        return []
    folder = hashlib.md5(isbn13.encode('ascii')).hexdigest()[:3].upper()
    return [f'https://bigimg.taniaksiazka.pl/images/popups/{folder}/{isbn13}.jpg']


def find_cover_in_openlibrary_search(title, authors=None):
    if not title:
        return []
    params = {'title': title.split('/')[0].split(':')[0].strip(), 'limit': 3}
    if authors:
        params['author'] = authors.split(',')[0].strip()
    docs = _get('https://openlibrary.org/search.json', params=params).json().get('docs') or []
    return [f"https://covers.openlibrary.org/b/id/{d['cover_i']}-L.jpg" for d in docs if d.get('cover_i')]


def looks_like_placeholder(img):
    """
    Rozpoznaje zaślepki „brak okładki” (np. z Google Books): prawie jednolite, jasne obrazy.
    Prawdziwe okładki mają zwykle wyraźnie zróżnicowane kolory.
    """
    from PIL import ImageStat
    small = img.convert('L').resize((48, 72))
    stat = ImageStat.Stat(small)
    std = stat.stddev[0]
    mean = stat.mean[0]
    pixels = list(small.getdata())
    near_white = sum(1 for p in pixels if p > 225) / len(pixels)
    return std < 12 or (near_white > 0.82 and mean > 215)


def explain_cover(url):
    """Sprawdza okładkę i zwraca (rozmiar lub None, powód odrzucenia)."""
    if not is_safe_external_url(url):
        return None, 'adres niedozwolony lub nie rozwiązuje się'
    data = safe_download_image(url, timeout=HTTP_TIMEOUT)
    if not data:
        return None, 'nie udało się pobrać obrazu (brak, błąd HTTP albo to nie jest obraz)'
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as img:
            w, h = img.size
            if w < MIN_COVER_W or h < MIN_COVER_H:
                return None, f'za mały obraz ({w}×{h}px)'
            if looks_like_placeholder(img):
                return None, f'wygląda na zaślepkę „brak okładki” ({w}×{h}px)'
            return (w, h), 'OK'
    except Exception as exc:
        return None, f'błąd odczytu obrazu: {exc}'


def check_cover(url):
    """Pobiera obraz i zwraca (szerokość, wysokość) jeśli to sensowna okładka, inaczej None."""
    return explain_cover(url)[0]


def rank_covers(urls, limit=4):
    """Sprawdza kandydatów równolegle; zwraca najlepsze (największe) okładki."""
    urls = list(dict.fromkeys(u for u in urls if u))
    if not urls:
        return []
    results = []
    with ThreadPoolExecutor(max_workers=min(8, len(urls))) as pool:
        futures = {pool.submit(check_cover, u): (i, u) for i, u in enumerate(urls)}
        try:
            for fut in as_completed(futures, timeout=TOTAL_TIMEOUT):
                i, u = futures[fut]
                try:
                    size = fut.result()
                except Exception:
                    size = None
                if size:
                    results.append((i, u, size))
        except Exception:
            pass  # przekroczony łączny czas — bierzemy to, co już jest
    # Kolejność źródeł ma pierwszeństwo, ale bardzo małe miniatury lądują na końcu
    results.sort(key=lambda r: (r[2][0] * r[2][1] < 250 * 350, r[0]))
    return [{'url': u, 'width': s[0], 'height': s[1]} for _, u, s in results[:limit]]


# ==========================================
# 8. Scalanie źródeł
# ==========================================

SOURCES = [
    ('e-ISBN (Biblioteka Narodowa)', fetch_eisbn),
    ('Katalog Biblioteki Narodowej', fetch_bn),
    ('Google Books', fetch_google),
    ('Open Library', fetch_openlibrary),
]

# Dla każdego pola: kolejność źródeł, z których bierzemy wartość
FIELD_PRIORITY = {
    'default': ['e-ISBN (Biblioteka Narodowa)', 'Katalog Biblioteki Narodowej', 'Google Books', 'Open Library'],
    'description': ['e-ISBN (Biblioteka Narodowa)', 'Google Books', 'Katalog Biblioteki Narodowej', 'Open Library'],
    'categories': ['Katalog Biblioteki Narodowej', 'e-ISBN (Biblioteka Narodowa)', 'Google Books', 'Open Library'],
    'page_count': ['Katalog Biblioteki Narodowej', 'e-ISBN (Biblioteka Narodowa)', 'Google Books', 'Open Library'],
}

BOOK_FIELDS = [
    'title', 'subtitle', 'authors', 'publisher', 'published_at', 'page_count', 'language', 'categories',
    'description', 'translators', 'illustrators', 'editors', 'narrators', 'photographers',
    'format', 'edition', 'series', 'volume',
]


def merge_sources(per_source):
    result = {f: '' for f in BOOK_FIELDS}
    field_sources = {}
    for field in BOOK_FIELDS:
        for source in FIELD_PRIORITY.get(field, FIELD_PRIORITY['default']):
            value = (per_source.get(source) or {}).get(field)
            if value:
                result[field] = value
                field_sources[field] = source
                break
    if not result['language']:
        result['language'] = 'PL'
    # Przycięcie do długości pól w modelu Book (Postgres odrzuciłby za długie wartości)
    from .models import Book
    for field in BOOK_FIELDS:
        value = result[field]
        max_len = getattr(Book._meta.get_field(field), 'max_length', None)
        if isinstance(value, str) and max_len and len(value) > max_len:
            result[field] = value[:max_len - 1].rstrip(' ,') + '…'
        if field == 'page_count' and value and not isinstance(value, int):
            result[field] = _first_int(value)
    return result, field_sources


def get_unified_book_data(isbn_raw, with_covers=True):
    """
    Pobiera i scala metadane ze wszystkich źródeł (równolegle).
    Zwraca słownik z polami książki oraz: cover_url, cover_candidates, sources_used, field_sources.
    """
    clean = clean_isbn_string(isbn_raw)
    if not clean:
        return None
    isbn13 = isbn13_of(clean)

    per_source = {}
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        futures = {pool.submit(fn, isbn13): name for name, fn in SOURCES}
        try:
            for fut in as_completed(futures, timeout=TOTAL_TIMEOUT):
                name = futures[fut]
                try:
                    data = fut.result()
                    if data:
                        per_source[name] = data
                except Exception as exc:
                    logger.info('Źródło %s nie odpowiedziało dla %s: %s', name, isbn13, exc)
        except Exception:
            logger.info('Przekroczono łączny czas oczekiwania na źródła dla %s', isbn13)

    result, field_sources = merge_sources(per_source)
    result['isbn'] = clean
    result['sources_used'] = [name for name, _ in SOURCES if name in per_source]
    result['field_sources'] = field_sources

    if with_covers:
        candidates = []
        for name, _ in SOURCES:
            candidates += (per_source.get(name) or {}).get('covers', [])
        candidates += bookstore_cover_candidates(isbn13)
        candidates += openlibrary_cdn_candidates(get_all_isbn_variants(isbn13))
        ranked = rank_covers(candidates)
        if not ranked and result['title']:
            try:
                ranked = rank_covers(find_cover_in_openlibrary_search(result['title'], result['authors']))
            except Exception:
                ranked = []
        result['cover_candidates'] = ranked
        result['cover_url'] = ranked[0]['url'] if ranked else ''
    return result


def find_best_cover_for_book(isbn=None, title=None, authors=None):
    """Najlepsza okładka dla istniejącej książki (używane przez „Napraw okładki”)."""
    candidates = []
    if isbn:
        data = get_unified_book_data(isbn)
        if data and data.get('cover_url'):
            return data['cover_url']
    if title:
        try:
            candidates += find_cover_in_openlibrary_search(title, authors)
        except Exception:
            pass
    ranked = rank_covers(candidates, limit=1)
    return ranked[0]['url'] if ranked else None


# ==========================================
# 9. Zapis okładki do modelu
# ==========================================

def download_and_save_book_cover(book_instance, image_url):
    """Pobiera obraz (bezpiecznie) i zapisuje go w polu image książki. Zwraca True/False."""
    if not image_url or not book_instance:
        return False
    if image_url.startswith('http://'):
        image_url = image_url.replace('http://', 'https://', 1)
    data = safe_download_image(image_url, timeout=HTTP_TIMEOUT)
    if not data or len(data) <= 800:
        return False
    try:
        from core.net_utils import guess_image_extension
        ext = guess_image_extension(data)
        book_instance.image.save(f"cover_{book_instance.isbn or book_instance.pk or 'book'}.{ext}", ContentFile(data), save=True)
        return True
    except Exception as e:
        logger.warning('Błąd zapisu okładki dla %s: %s', book_instance, e)
        return False


# ==========================================
# 10. Diagnostyka — co zwraca każde źródło
# ==========================================

def diagnose_isbn(isbn_raw):
    """
    Odpytuje każde źródło osobno i opisuje wynik: czas, błąd, znalezione pola, kandydaci okładek
    i powód odrzucenia każdej okładki. Używane przez stronę diagnostyczną.
    """
    import time
    clean = clean_isbn_string(isbn_raw)
    isbn13 = isbn13_of(clean)
    report = {'isbn': clean, 'isbn13': isbn13, 'variants': get_all_isbn_variants(clean), 'sources': [], 'covers': []}
    candidates = []

    def run(name, fn):
        started = time.monotonic()
        entry = {'name': name, 'ok': False, 'error': '', 'fields': {}, 'covers': [], 'seconds': 0}
        try:
            data = fn(isbn13) or {}
            entry['ok'] = bool(data)
            entry['covers'] = data.get('covers', [])
            entry['fields'] = {k: v for k, v in data.items() if k != 'covers'}
            if not data:
                entry['error'] = 'brak rekordu dla tego ISBN'
        except requests.Timeout:
            entry['error'] = f'przekroczony czas ({HTTP_TIMEOUT} s)'
        except requests.HTTPError as exc:
            entry['error'] = f'błąd HTTP {exc.response.status_code if exc.response is not None else ""}'
        except requests.RequestException as exc:
            entry['error'] = f'brak połączenia: {exc.__class__.__name__}'
        except Exception as exc:
            entry['error'] = f'{exc.__class__.__name__}: {exc}'
        entry['seconds'] = round(time.monotonic() - started, 2)
        return entry

    with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        futures = [pool.submit(run, name, fn) for name, fn in SOURCES]
        report['sources'] = [f.result() for f in futures]

    for entry in report['sources']:
        candidates += [(entry['name'], u) for u in entry['covers']]
    candidates += [('Księgarnia taniaksiazka.pl (po EAN)', u) for u in bookstore_cover_candidates(isbn13)]
    candidates += [('Open Library Covers (po ISBN)', u) for u in openlibrary_cdn_candidates(report['variants'])]
    title = next((e['fields'].get('title') for e in report['sources'] if e['fields'].get('title')), '')
    authors = next((e['fields'].get('authors') for e in report['sources'] if e['fields'].get('authors')), '')
    if title:
        try:
            candidates += [('Open Library (po tytule)', u) for u in find_cover_in_openlibrary_search(title, authors)]
        except Exception as exc:
            report['sources'].append({'name': 'Open Library (wyszukiwanie po tytule)', 'ok': False,
                                      'error': str(exc), 'fields': {}, 'covers': [], 'seconds': 0})

    with ThreadPoolExecutor(max_workers=max(1, min(8, len(candidates)))) as pool:
        results = list(pool.map(lambda c: explain_cover(c[1]), candidates))
    for (source, url), (size, reason) in zip(candidates, results):
        report['covers'].append({'source': source, 'url': url, 'ok': bool(size),
                                 'size': f'{size[0]}×{size[1]}' if size else '', 'reason': reason})
    return report

