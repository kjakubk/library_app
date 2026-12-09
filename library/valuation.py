"""Wycena AI: Claude (domyślnie Haiku 5.5) + wyszukiwanie w internecie + zdjęcia przedmiotu.

Dla każdego przedmiotu model:
1. rozpoznaje, co to jest (wytwórnia, sygnatura, wzór, okres) — z opisu i zdjęć, zwłaszcza zdjęcia sygnatury,
2. szuka porównywalnych ofert i wyników aukcji w Polsce (do 3 wyszukiwań),
3. zwraca przedział wartości, najbardziej prawdopodobną cenę, pewność i uzasadnienie ze źródłami.

Wynik trafia do modelu Valuation jako „do przejrzenia” — cena przedmiotu zmienia się dopiero po akceptacji.
Klucz API zostaje na serwerze; do Anthropic trafiają tylko opis przedmiotu i pomniejszone zdjęcia.
"""
import base64
import io
import json
import logging
import re
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from .collections_meta import BY_KEY
from .models import Valuation

logger = logging.getLogger(__name__)

API_URL = 'https://api.anthropic.com/v1/messages'
API_VERSION = '2023-06-01'
SEARCH_TOOLS = ['web_search_20260209', 'web_search_20250305']  # nowszy (filtrowanie wyników), zapasowo podstawowy
MAX_SEARCHES = 3
MAX_IMAGES = 4
MAX_CONTINUATIONS = 4
_tool_index = 0  # zapamiętany działający wariant narzędzia (na czas procesu)


class ValuationError(Exception):
    pass


SYSTEM_PROMPT = """Jesteś doświadczonym rzeczoznawcą antyków, porcelany i przedmiotów kolekcjonerskich na rynku polskim.
Szacujesz REALNĄ wartość rynkową: kwotę, za którą taki przedmiot faktycznie sprzedaje się dziś w Polsce
(Allegro, OLX, Vinted, antykwariaty, domy aukcyjne jak Desa Unicum, Lavinia, Rempex, Ostoya), a nie ceny wywoławcze z pojedynczych ogłoszeń.

Postępuj tak:
1. Rozpoznaj przedmiot z opisu i zdjęć: wytwórnia (np. Ćmielów, Wałbrzych, Chodzież, Rosenthal, Meissen), znak/sygnatura i jej okres, wzór, forma, epoka, materiał.
   Zdjęcie sygnatury (znaku na spodzie) jest najważniejsze, jeśli jest.
2. Wyszukaj porównywalne przedmioty (najwyżej 3 wyszukiwania, po polsku; dodaj nazwę wytwórni/wzoru).
3. Uwzględnij stan zachowania, kompletność i to, że ceny ofert zwykle są wyższe niż ceny sprzedaży.
4. Jeśli nie da się ustalić wartości wiarygodnie, podaj szeroki przedział i niską pewność — nie zgaduj pewnie.

Na końcu odpowiedzi umieść DOKŁADNIE jeden blok (liczby w PLN, bez jednostek):
<wycena>{"rozpoznano": "krótko: co to jest", "wartosc": 120, "od": 80, "do": 160, "pewnosc": "niska|srednia|wysoka", "uzasadnienie": "2–4 zdania po polsku: na czym opierasz wycenę"}</wycena>"""


# ---------------------------------------------------------------- opis i zdjęcia przedmiotu

FIELD_LABELS = {
    'name': 'Nazwa', 'signature': 'Sygnatura / znak', 'style': 'Styl / wzór / epoka', 'material': 'Materiał',
    'year_of_origin': 'Rok / okres', 'condition': 'Stan', 'price': 'Moja obecna wycena (PLN)',
    'purchase_price': 'Cena zakupu (PLN)', 'purchase_date': 'Data zakupu', 'purchase_place': 'Miejsce zakupu',
}
IMAGE_FIELDS = {
    'porcelain': [('signature_image', 'Zdjęcie sygnatury (znak na spodzie)'), ('image_1', 'Zdjęcie 1'),
                  ('image_2', 'Zdjęcie 2'), ('image_3', 'Zdjęcie 3')],
    'antique': [('image', 'Zdjęcie przedmiotu')],
}


def describe_item(key, obj):
    meta = BY_KEY[key]
    lines = [f"Kolekcja: {meta['name']}"]
    for field, label in FIELD_LABELS.items():
        value = getattr(obj, field, None)
        if value not in (None, ''):
            lines.append(f'{label}: {value}')
    return '\n'.join(lines)


def _image_block(field_file):
    from PIL import Image, ImageOps
    with field_file.open('rb') as fh, Image.open(fh) as img:
        img = ImageOps.exif_transpose(img).convert('RGB')
        img.thumbnail((1024, 1024))
        buf = io.BytesIO()
        img.save(buf, 'JPEG', quality=85)
    return {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg',
                                        'data': base64.b64encode(buf.getvalue()).decode('ascii')}}


def build_content(key, obj):
    content, sent = [], 0
    for field, label in IMAGE_FIELDS.get(key, []):
        if sent >= MAX_IMAGES:
            break
        f = getattr(obj, field, None)
        if not f:
            continue
        try:
            block = _image_block(f)
        except Exception as exc:  # brak pliku albo nieobsługiwany format — wycena i tak może ruszyć
            logger.info('Pominięto zdjęcie %s przedmiotu %s: %s', field, obj.pk, exc)
            continue
        content += [{'type': 'text', 'text': label + ':'}, block]
        sent += 1
    content.append({'type': 'text', 'text': describe_item(key, obj) + '\n\nOszacuj wartość rynkową tego przedmiotu.'})
    return content, sent


# ---------------------------------------------------------------- wywołanie API

def _search_tool():
    return {
        'type': SEARCH_TOOLS[_tool_index], 'name': 'web_search', 'max_uses': MAX_SEARCHES,
        'user_location': {'type': 'approximate', 'country': 'PL', 'timezone': 'Europe/Warsaw'},
    }


def _post(payload):
    resp = requests.post(API_URL, json=payload, timeout=180, headers={
        'x-api-key': settings.ANTHROPIC_API_KEY,
        'anthropic-version': API_VERSION,
        'content-type': 'application/json',
    })
    if resp.status_code != 200:
        try:
            message = resp.json().get('error', {}).get('message', resp.text[:300])
        except ValueError:
            message = resp.text[:300]
        raise ValuationError(f'API Anthropic: HTTP {resp.status_code} — {message}')
    return resp.json()


def call_claude(content):
    """Rozmowa z Claude z obsługą pause_turn. Zwraca (bloki odpowiedzi, sumaryczne użycie)."""
    global _tool_index
    if not settings.ANTHROPIC_API_KEY:
        raise ValuationError('Brak ANTHROPIC_API_KEY w .env.')
    messages = [{'role': 'user', 'content': content}]
    usage = {'input': 0, 'output': 0, 'cache_write': 0, 'cache_read': 0, 'searches': 0}
    collected = []  # wszystkie bloki odpowiedzi (także sprzed pause_turn) — tekst i źródła
    for _ in range(MAX_CONTINUATIONS):
        payload = {'model': settings.AI_VALUATION_MODEL, 'max_tokens': 2000, 'system': SYSTEM_PROMPT,
                   'messages': messages, 'tools': [_search_tool()]}
        try:
            data = _post(payload)
        except ValuationError as exc:
            # Starsze/nowsze modele mogą nie znać danej wersji narzędzia — próbujemy podstawowej
            if 'HTTP 400' in str(exc) and _tool_index < len(SEARCH_TOOLS) - 1 and ('tool' in str(exc).lower() or 'web_search' in str(exc)):
                _tool_index += 1
                continue
            raise
        u = data.get('usage') or {}
        usage['input'] += u.get('input_tokens', 0) or 0
        usage['output'] += u.get('output_tokens', 0) or 0
        usage['cache_write'] += u.get('cache_creation_input_tokens', 0) or 0
        usage['cache_read'] += u.get('cache_read_input_tokens', 0) or 0
        usage['searches'] += ((u.get('server_tool_use') or {}).get('web_search_requests', 0)) or 0
        collected += data.get('content') or []
        if data.get('stop_reason') == 'pause_turn':
            # Długie wyszukiwanie: odsyłamy niezmienioną dotychczasową odpowiedź, żeby model dokończył
            messages = messages[:1] + [{'role': 'assistant', 'content': list(collected)}]
            continue
        return collected, usage
    return collected, usage


def cost_usd(usage):
    p_in, p_out = settings.AI_PRICE_INPUT_PER_MTOK, settings.AI_PRICE_OUTPUT_PER_MTOK
    tokens = (usage['input'] + usage['cache_write'] * 1.25 + usage['cache_read'] * 0.1) * p_in + usage['output'] * p_out
    return round(tokens / 1e6 + usage['searches'] * settings.AI_PRICE_PER_SEARCH, 4)


# ---------------------------------------------------------------- odczyt wyniku

def _money(value):
    if value in (None, ''):
        return None
    text = re.sub(r'[^\d,.\-]', '', str(value)).replace(',', '.')
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return number.quantize(Decimal('0.01')) if number >= 0 else None


def _collect_sources(blocks):
    seen, out = set(), []

    def add(url, title):
        if url and url.startswith('http') and url not in seen and len(out) < 8:
            seen.add(url)
            out.append({'url': url, 'title': (title or url)[:200]})

    for b in blocks:
        if b.get('type') == 'text':
            for c in b.get('citations') or []:
                add(c.get('url'), c.get('title'))
    for b in blocks:  # potem pozostałe przejrzane strony
        if b.get('type') == 'web_search_tool_result' and isinstance(b.get('content'), list):
            for r in b['content']:
                add(r.get('url'), r.get('title'))
    return out


def parse_result(blocks):
    text = ''.join(b.get('text', '') for b in blocks if b.get('type') == 'text')
    match = re.search(r'<wycena>\s*(\{.*?\})\s*</wycena>', text, re.S)
    if not match:
        raise ValuationError('Model nie zwrócił bloku <wycena> — spróbuj ponownie.')
    try:
        data = json.loads(match.group(1))
    except ValueError as exc:
        raise ValuationError(f'Nieczytelny wynik wyceny: {exc}')
    confidence = {'niska': 'low', 'srednia': 'medium', 'średnia': 'medium', 'wysoka': 'high'}.get(
        str(data.get('pewnosc', '')).strip().lower(), 'low')
    estimate, low, high = _money(data.get('wartosc')), _money(data.get('od')), _money(data.get('do'))
    if estimate is None and low is not None and high is not None:
        estimate = ((low + high) / 2).quantize(Decimal('0.01'))
    if estimate is None:
        raise ValuationError('Wynik nie zawiera kwoty.')
    low = low if low is not None else estimate
    high = high if high is not None else estimate
    if low > high:
        low, high = high, low
    return {
        'estimate': estimate, 'estimate_low': low, 'estimate_high': high, 'confidence': confidence,
        'identified_as': str(data.get('rozpoznano', ''))[:300],
        'summary': str(data.get('uzasadnienie', '')).strip()[:2000],
        'sources': _collect_sources(blocks),
    }


# ---------------------------------------------------------------- całość

def value_item(key, obj):
    """Wycenia jeden przedmiot i zapisuje Valuation (także przy błędzie — z opisem błędu)."""
    ct = ContentType.objects.get_for_model(obj)
    valuation = Valuation(content_type=ct, object_id=obj.pk, model_name=settings.AI_VALUATION_MODEL)
    try:
        content, images = build_content(key, obj)
        valuation.images_sent = images
        blocks, usage = call_claude(content)
        valuation.searches = usage['searches']
        valuation.input_tokens = usage['input'] + usage['cache_write'] + usage['cache_read']
        valuation.output_tokens = usage['output']
        valuation.cost_usd = Decimal(str(cost_usd(usage)))
        for field, value in parse_result(blocks).items():
            setattr(valuation, field, value)
        valuation.status = 'pending'
    except (ValuationError, requests.RequestException) as exc:
        valuation.status = 'error'
        valuation.error = str(exc)[:1000]
    valuation.save()
    return valuation


def items_to_value(collections=None, include_valued=False, older_than_days=None):
    """Przedmioty do wyceny: domyślnie te, które nie mają jeszcze żadnej udanej wyceny."""
    out = []
    for key in collections or settings.AI_VALUATION_COLLECTIONS:
        meta = BY_KEY.get(key)
        if not meta:
            continue
        model = meta['model']
        ct = ContentType.objects.get_for_model(model)
        done = Valuation.objects.filter(content_type=ct).exclude(status='error')
        if older_than_days:
            done = done.filter(created_at__gte=timezone.now() - timezone.timedelta(days=older_than_days))
        skip = set() if include_valued else set(done.values_list('object_id', flat=True))
        for obj in model.objects.order_by('pk'):
            if obj.pk not in skip:
                out.append((key, obj))
    return out


def latest_for(obj):
    ct = ContentType.objects.get_for_model(obj)
    return Valuation.objects.filter(content_type=ct, object_id=obj.pk).exclude(status='error').first()


def apply_price(valuation):
    """Akceptacja: wpisuje wycenę jako cenę przedmiotu (poprzednia cena zostaje zapisana w wycenie)."""
    obj = valuation.item
    if obj is None or valuation.estimate is None:
        raise ValuationError('Przedmiot albo kwota nie istnieje.')
    current = getattr(obj, 'price', None)
    valuation.previous_price = '' if current is None else str(current)
    field = obj._meta.get_field('price')
    if field.get_internal_type() == 'DecimalField':
        obj.price = valuation.estimate
    else:  # porcelana trzyma cenę jako tekst, np. „15”
        obj.price = f'{valuation.estimate:.0f}'
    obj.save(update_fields=['price'])
    valuation.status = 'accepted'
    valuation.reviewed_at = timezone.now()
    valuation.save(update_fields=['status', 'reviewed_at', 'previous_price'])
