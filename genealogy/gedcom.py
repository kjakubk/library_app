"""GEDCOM 5.5.1 — import (z rozszerzeniami MyHeritage) i eksport.

Import jest powtarzalny: osoby i rodziny są dopasowywane po identyfikatorze z pliku (@I1@, @F1@),
więc ponowny import świeżego eksportu z MyHeritage aktualizuje dane zamiast je dublować.
Wydarzenia dodane ręcznie w aplikacji i wgrane tu zdjęcia zostają nietknięte.
"""
import logging
import re
from dataclasses import dataclass, field
from datetime import date

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from .models import ChildLink, Event, Family, Media, Person, Place

logger = logging.getLogger(__name__)

LINE_RE = re.compile(r'^\s*(\d+)\s+(@[^@]+@\s+)?(\S+)(?:\s(.*))?$')
EVENT_TAGS = {t for t, _ in Event.TYPE_CHOICES}
LIVING_MAX_AGE = 110


@dataclass
class Node:
    level: int
    tag: str
    value: str = ''
    xref: str = ''
    children: list = field(default_factory=list)

    def first(self, tag):
        return next((c for c in self.children if c.tag == tag), None)

    def all(self, tag):
        return [c for c in self.children if c.tag == tag]

    def val(self, tag, default=''):
        node = self.first(tag)
        return node.value.strip() if node else default


def decode(raw: bytes) -> str:
    """Bajty pliku → tekst. Kodowanie z nagłówka (1 CHAR …), domyślnie UTF-8.

    MyHeritage zawija długie linie (CONC) w środku polskiej litery (2 bajty w UTF-8), więc ścisłe dekodowanie
    całego pliku się wywraca. Dlatego niepoprawne bajty są przechowywane (surrogateescape) i sklejane
    z powrotem w parse() po połączeniu linii CONC — wtedy znów tworzą poprawną literę."""
    if raw.startswith(b'\xef\xbb\xbf'):
        raw = raw[3:]
    head = raw[:3000].upper()
    m = re.search(rb'\n\s*1\s+CHAR\s+([A-Z0-9_-]+)', b'\n' + head)
    declared = m.group(1).decode('ascii', 'ignore') if m else ''
    if declared in ('ANSI', 'WINDOWS-1250', 'CP1250'):
        return raw.decode('cp1250', 'replace')
    if declared in ('ASCII', 'LATIN1', 'ISO-8859-1', 'IBMPC'):
        return raw.decode('latin-1')
    if declared in ('UTF-8', 'UTF8', 'UNICODE') or _looks_utf8(raw):
        return raw.decode('utf-8', 'surrogateescape')
    try:
        return raw.decode('cp1250')
    except UnicodeDecodeError:
        return raw.decode('utf-8', 'surrogateescape')


def _looks_utf8(raw):
    """Większość znaków spoza ASCII to poprawne sekwencje UTF-8 → plik jest w UTF-8."""
    valid = sum(len(m) for m in re.findall(rb'[\xc2-\xf4][\x80-\xbf]+', raw))  # bajty w poprawnych sekwencjach
    high = len(re.findall(rb'[\x80-\xff]', raw))
    return high == 0 or valid >= high * 0.6


_SURROGATES = re.compile('[\udc80-\udcff]')


def _fix_bytes(text):
    """Skleja bajty UTF-8 rozcięte przez CONC; resztę niepoprawnych bajtów zamienia na „�”."""
    if not text or not _SURROGATES.search(text):
        return text
    return text.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace')


def parse(text: str):
    """Zwraca listę rekordów najwyższego poziomu (Node) z połączonymi CONC/CONT."""
    roots, stack = [], []
    for line in re.split(r'\r\n|\r|\n', text):  # nie splitlines(): ten tnie też na \x85, \u2028 itp.
        if not line.strip():
            continue
        m = LINE_RE.match(line)
        if not m:
            continue
        level, xref, tag, value = int(m.group(1)), (m.group(2) or '').strip(), m.group(3).upper(), m.group(4) or ''
        if tag in ('CONC', 'CONT') and stack:
            parent = stack[-1] if stack[-1].level == level - 1 else next((n for n in reversed(stack) if n.level == level - 1), stack[-1])
            parent.value += ('\n' if tag == 'CONT' else '') + value
            continue
        node = Node(level=level, tag=tag, value=value, xref=xref)
        while stack and stack[-1].level >= level:
            stack.pop()
        if stack:
            stack[-1].children.append(node)
        else:
            roots.append(node)
        stack.append(node)

    def fix(nodes):
        for n in nodes:
            n.value = _fix_bytes(n.value)
            fix(n.children)
    fix(roots)
    return roots


# ---------------------------------------------------------------- import

def _place(node, coords):
    plac = node.first('PLAC') if node else None
    if not plac or not plac.value.strip():
        return None
    place = Place.get(plac.value)
    mp = plac.first('MAP')
    if mp and place and place.lat is None:
        lat, lon = _coord(mp.val('LATI')), _coord(mp.val('LONG'))
        if lat is not None and lon is not None:
            place.lat, place.lon = lat, lon
            place.save(update_fields=['lat', 'lon'])
            coords[0] += 1
    return place


def _coord(text):
    text = (text or '').strip().upper()
    if not text:
        return None
    sign = -1 if text[0] in 'SW' else 1
    try:
        return sign * float(text.lstrip('NSEW'))
    except ValueError:
        return None


def _note(node, notes):
    parts = []
    for n in node.all('NOTE'):
        value = n.value.strip()
        if value.startswith('@') and value.endswith('@'):
            value = notes.get(value, '')
        if value:
            parts.append(value.strip())
    return '\n\n'.join(parts)


def _name(indi):
    name = indi.first('NAME')
    given = surname = married = nick = ''
    if name:
        raw = name.value
        given = name.val('GIVN') or raw.split('/')[0].strip()
        surname = name.val('SURN') or (raw.split('/')[1].strip() if raw.count('/') >= 2 else '')
        married = name.val('_MARNM')
        nick = name.val('NICK')
    if married and married != surname:
        return given, married, surname, nick  # nazwisko po ślubie + rodowe
    return given, surname, '', nick


@dataclass
class ImportResult:
    people_new: int = 0
    people_updated: int = 0
    families: int = 0
    events: int = 0
    places_with_coords: int = 0
    photos: int = 0
    photo_errors: int = 0
    warnings: list = field(default_factory=list)

    def summary(self):
        text = (f'Osoby: {self.people_new} nowych, {self.people_updated} zaktualizowanych · rodziny: {self.families} · '
                f'wydarzenia: {self.events} · nowe miejsca na mapie: {self.places_with_coords}')
        if self.photos or self.photo_errors:
            text += f' · zdjęcia: {self.photos}' + (f' (nie udało się: {self.photo_errors})' if self.photo_errors else '')
        return text


def _is_living(indi, birth_year):
    if indi.first('DEAT') or indi.first('BURI') or indi.first('CREM'):
        return False
    return not (birth_year and birth_year < timezone.localdate().year - LIVING_MAX_AGE)


def import_gedcom(text, download_photos=False, progress=None):
    """Importuje GEDCOM. Zwraca ImportResult. progress(n, total) — opcjonalnie do paska postępu."""
    from core.net_utils import guess_image_extension, safe_download_image
    from . import dates as gdates

    records = parse(text)
    notes = {r.xref: r.value for r in records if r.tag == 'NOTE' and r.xref}
    objects = {r.xref: r for r in records if r.tag == 'OBJE' and r.xref}
    indis = [r for r in records if r.tag == 'INDI' and r.xref]
    fams = [r for r in records if r.tag == 'FAM' and r.xref]
    result, coords = ImportResult(), [0]
    people, photo_jobs = {}, []

    with transaction.atomic():
        for indi in indis:
            given, surname, birth_surname, nick = _name(indi)
            birt, deat, buri = indi.first('BIRT'), indi.first('DEAT'), indi.first('BURI')
            birth_date = birt.val('DATE') if birt else ''
            person = Person.objects.filter(gedcom_id=indi.xref).first()
            created = person is None
            person = person or Person(gedcom_id=indi.xref)
            person.given_names, person.surname, person.birth_surname, person.nickname = given[:200], surname[:150], birth_surname[:150], nick[:100]
            person.sex = indi.val('SEX', 'U')[:1].upper() if indi.val('SEX', 'U')[:1].upper() in 'MFU' else 'U'
            person.birth_date = birth_date[:80]
            person.birth_place = _place(birt, coords)
            person.death_date = (deat.val('DATE') if deat else '')[:80]
            person.death_place = _place(deat, coords)
            person.burial_place = _place(buri, coords)
            person.is_living = _is_living(indi, gdates.parse(birth_date)['year'])
            occu = indi.first('OCCU')
            person.occupation = (occu.value.strip() if occu else '')[:200]
            note = _note(indi, notes)
            if note:
                person.notes = note
            person.save()
            people[indi.xref] = person
            result.people_new += created
            result.people_updated += not created

            person.events.filter(from_gedcom=True).delete()
            for node in indi.children:
                if node.tag not in EVENT_TAGS:
                    continue
                if node.tag == 'OCCU' and not node.first('DATE') and not node.first('PLAC'):
                    continue  # sam zawód jest już w polu „Zawód”
                Event.objects.create(
                    person=person, type=node.tag, from_gedcom=True,
                    title=(node.value.strip() if node.value.strip() not in ('Y', '') else node.val('TYPE'))[:200],
                    date=node.val('DATE')[:80], place=_place(node, coords), description=_note(node, notes),
                )
                result.events += 1

            for obje in indi.all('OBJE'):
                obj = objects.get(obje.value.strip(), obje) if obje.value.strip().startswith('@') else obje
                fnode = obj.first('FILE')
                url = (fnode.value.strip() if fnode else '')
                if url.startswith('http'):
                    title = obj.val('TITL') or (fnode.val('TITL') if fnode else '')
                    primary = obj.val('_PRIM').upper() == 'Y'
                    photo_jobs.append((person, url, title, primary))

        for fam in fams:
            family = Family.objects.filter(gedcom_id=fam.xref).first() or Family(gedcom_id=fam.xref)
            husb, wife = people.get(fam.val('HUSB')), people.get(fam.val('WIFE'))
            family.partner1, family.partner2 = husb, wife
            marr = fam.first('MARR')
            family.marriage_date = (marr.val('DATE') if marr else '')[:80]
            family.marriage_place = _place(marr, coords)
            family.divorced = bool(fam.first('DIV'))
            family.save()
            family.child_links.all().delete()
            for order, chil in enumerate(fam.all('CHIL')):
                child = people.get(chil.value.strip())
                if not child:
                    continue
                rel = (chil.val('_FREL') or chil.val('_MREL') or chil.val('PEDI') or '').lower()
                relation = 'adopted' if 'adopt' in rel else 'foster' if 'foster' in rel else 'step' if 'step' in rel else 'birth'
                ChildLink.objects.get_or_create(family=family, child=child, defaults={'relation': relation, 'order': order})
            result.families += 1

    result.places_with_coords = coords[0]
    # Miejsca, do których nic już nie prowadzi (np. stare, źle zapisane nazwy) — sprzątnij
    Place.objects.filter(births=None, deaths=None, burials=None, events=None, marriages=None).delete()

    # Zdjęcia poza transakcją — pobieranie trwa, a dane osób są już zapisane
    if download_photos:
        for i, (person, url, title, primary) in enumerate(photo_jobs, start=1):
            if progress:
                progress(i, len(photo_jobs))
            if person.media.filter(source_url=url[:500]).exists():
                continue
            data = safe_download_image(url, timeout=30)
            if not data:
                result.photo_errors += 1
                continue
            ext = guess_image_extension(data)
            media = Media(person=person, kind='photo', title=title[:200], source_url=url[:500])
            media.file.save(f'{person.pk}_{i}.{ext}', ContentFile(data), save=True)
            if primary and not person.photo:
                person.photo.save(f'portret_{person.pk}.{ext}', ContentFile(data), save=True)
            result.photos += 1
    elif photo_jobs:
        result.warnings.append(f'W pliku są linki do {len(photo_jobs)} zdjęć — zaznacz „Pobierz zdjęcia”, żeby je zaimportować.')
    return result


# ---------------------------------------------------------------- eksport

def _lines_for_text(level, tag, text):
    lines = (text or '').split('\n')
    out = [f'{level} {tag} {lines[0]}'.rstrip()]
    out += [f'{level + 1} CONT {line}'.rstrip() for line in lines[1:]]
    return out


def _event_lines(level, tag, date_text, place, value=''):
    if not (date_text or place or value):
        return []
    out = [f'{level} {tag} {value}'.rstrip() if value else f'{level} {tag}' + ('' if (date_text or place) else ' Y')]
    if date_text:
        out.append(f'{level + 1} DATE {date_text}')
    if place:
        out.append(f'{level + 1} PLAC {place.name}')
        if place.lat is not None and place.lon is not None:
            out.append(f'{level + 2} MAP')
            out.append(f"{level + 3} LATI {'N' if place.lat >= 0 else 'S'}{abs(place.lat):.6f}")
            out.append(f"{level + 3} LONG {'E' if place.lon >= 0 else 'W'}{abs(place.lon):.6f}")
    return out


def export_gedcom(base_url=''):
    out = ['0 HEAD', '1 SOUR GABINET', '2 NAME Gabinet — drzewo genealogiczne', '1 GEDC', '2 VERS 5.5.1', '2 FORM LINEAGE-LINKED',
           '1 CHAR UTF-8', f"1 DATE {date.today().strftime('%d %b %Y').upper()}"]
    for p in Person.objects.select_related('birth_place', 'death_place', 'burial_place').prefetch_related('events__place', 'media'):
        out.append(f'0 @I{p.pk}@ INDI')
        surname = p.birth_surname or p.surname
        out.append(f'1 NAME {p.given_names} /{surname}/'.replace('  ', ' '))
        if p.given_names:
            out.append(f'2 GIVN {p.given_names}')
        if surname:
            out.append(f'2 SURN {surname}')
        if p.birth_surname and p.surname and p.surname != p.birth_surname:
            out.append(f'2 _MARNM {p.surname}')
        if p.nickname:
            out.append(f'2 NICK {p.nickname}')
        out.append(f'1 SEX {p.sex}')
        out += _event_lines(1, 'BIRT', p.birth_date, p.birth_place)
        if not p.is_living:
            out += _event_lines(1, 'DEAT', p.death_date, p.death_place) or ['1 DEAT Y']
        out += _event_lines(1, 'BURI', '', p.burial_place)
        if p.occupation:
            out.append(f'1 OCCU {p.occupation}')
        for e in p.events.all():
            out += _event_lines(1, e.type, e.date, e.place, e.title) or [f'1 {e.type} Y']
            if e.description:
                out += _lines_for_text(2, 'NOTE', e.description)
        if p.notes:
            out += _lines_for_text(1, 'NOTE', p.notes)
        for m in p.media.all():
            out += ['1 OBJE', f'2 FILE {base_url}{m.file.url}', f"3 FORM {m.file.name.rsplit('.', 1)[-1].lower()}"]
            if m.title:
                out.append(f'2 TITL {m.title}')
        for f in Family.objects.filter(child_links__child=p):
            out.append(f'1 FAMC @F{f.pk}@')
        for f in p.own_families:
            out.append(f'1 FAMS @F{f.pk}@')
    for f in Family.objects.select_related('marriage_place').prefetch_related('child_links'):
        out.append(f'0 @F{f.pk}@ FAM')
        if f.partner1_id:
            out.append(f'1 {"WIFE" if f.partner1 and f.partner1.sex == "F" else "HUSB"} @I{f.partner1_id}@')
        if f.partner2_id:
            out.append(f'1 {"HUSB" if f.partner2 and f.partner2.sex == "M" else "WIFE"} @I{f.partner2_id}@')
        out += _event_lines(1, 'MARR', f.marriage_date, f.marriage_place)
        if f.divorced:
            out.append('1 DIV Y')
        for link in f.child_links.all():
            out.append(f'1 CHIL @I{link.child_id}@')
    out.append('0 TRLR')
    return '\n'.join(out) + '\n'
