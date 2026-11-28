"""Wspólne narzędzia modułu CV: bezpieczne linki, czas trwania, zbieranie treści wersji, etykiety PL/EN."""
import re
from datetime import date
from urllib.parse import urlparse

CEFR_LEVELS = ['A1', 'A2', 'B1', 'B2', 'C1', 'C2', 'Ojczysty']
CEFR_LEVELS_EN = {'Ojczysty': 'Native'}

LABELS = {
    'pl': {
        'summary': 'Podsumowanie zawodowe', 'experience': 'Doświadczenie zawodowe', 'projects': 'Wybrane projekty',
        'education': 'Wykształcenie', 'skills': 'Umiejętności', 'languages': 'Języki obce',
        'certificates': 'Certyfikaty i kursy', 'hobbies': 'Zainteresowania', 'contact': 'Kontakt',
        'present': 'obecnie', 'total_experience': 'Łączne doświadczenie', 'role': 'Rola', 'tech': 'Technologie',
        'credential': 'Nr', 'verify': 'weryfikacja',
    },
    'en': {
        'summary': 'Professional summary', 'experience': 'Work experience', 'projects': 'Selected projects',
        'education': 'Education', 'skills': 'Skills', 'languages': 'Languages',
        'certificates': 'Certificates & courses', 'hobbies': 'Interests', 'contact': 'Contact',
        'present': 'present', 'total_experience': 'Total experience', 'role': 'Role', 'tech': 'Technologies',
        'credential': 'ID', 'verify': 'verify',
    },
}

MONTHS_PL = ['sty', 'lut', 'mar', 'kwi', 'maj', 'cze', 'lip', 'sie', 'wrz', 'paź', 'lis', 'gru']
MONTHS_EN = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']


def safe_url(value):
    """
    Dopuszcza tylko linki http(s). Gołą domenę (np. 'github.com/jan') uzupełnia o https://.
    Adresy typu 'javascript:' albo 'data:' zamienia na pusty tekst.
    """
    value = (value or '').strip()
    if not value:
        return ''
    if re.match(r'^[a-z][a-z0-9+.-]*:', value, re.I) and not value.lower().startswith(('http://', 'https://')):
        return ''
    if not value.lower().startswith(('http://', 'https://')):
        value = 'https://' + value.lstrip('/')
    parsed = urlparse(value)
    if not parsed.netloc or ' ' in parsed.netloc:
        return ''
    return value


def months_between(start, end):
    if not start:
        return 0
    end = end or date.today()
    return max(0, (end.year - start.year) * 12 + (end.month - start.month) + 1)


def format_months(months, lang='pl'):
    if months <= 0:
        return ''
    years, rest = divmod(months, 12)
    if lang == 'en':
        parts = []
        if years:
            parts.append(f'{years} yr' + ('s' if years > 1 else ''))
        if rest:
            parts.append(f'{rest} mo')
        return ' '.join(parts)
    def plural_years(n):
        if n == 1:
            return 'rok'
        if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
            return 'lata'
        return 'lat'
    parts = []
    if years:
        parts.append(f'{years} {plural_years(years)}')
    if rest:
        parts.append(f'{rest} mies.')
    return ' '.join(parts)


def total_experience_months(experiences):
    """Suma miesięcy pracy z połączeniem nakładających się okresów (dwie prace naraz nie liczą się podwójnie)."""
    ranges = []
    for e in experiences:
        if not e.start_date:
            continue
        end = None if e.is_current else e.end_date
        start_idx = e.start_date.year * 12 + e.start_date.month
        end_d = end or date.today()
        end_idx = end_d.year * 12 + end_d.month
        ranges.append((start_idx, max(start_idx, end_idx)))
    ranges.sort()
    total, cur_s, cur_e = 0, None, None
    for s, e in ranges:
        if cur_s is None:
            cur_s, cur_e = s, e
        elif s <= cur_e + 1:
            cur_e = max(cur_e, e)
        else:
            total += cur_e - cur_s + 1
            cur_s, cur_e = s, e
    if cur_s is not None:
        total += cur_e - cur_s + 1
    return total


def format_month(d, lang='pl'):
    if not d:
        return ''
    names = MONTHS_EN if lang == 'en' else MONTHS_PL
    return f'{names[d.month - 1]} {d.year}'


def bullet_lines(text):
    """Dzieli opis na akapity i punkty. Linie zaczynające się od '-', '•', '*' lub '–' stają się punktami."""
    blocks = []
    for raw in (text or '').splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r'^[-•*–]\s+(.*)$', line)
        if m:
            if blocks and blocks[-1][0] == 'ul':
                blocks[-1][1].append(m.group(1))
            else:
                blocks.append(('ul', [m.group(1)]))
        else:
            blocks.append(('p', line))
    return blocks


def collect_cv(version=None):
    """Zbiera treść CV (całość albo wybrane pozycje wersji) w jednym słowniku."""
    from .models import Certificate, CVProfile, Education, Experience, Hobby, Language, Project, Skill

    profile = CVProfile.objects.first()
    lang = version.language if version else 'pl'

    def pick(model, rel_name):
        qs = model.objects.all()
        if version and version.select_items:
            qs = qs.filter(pk__in=getattr(version, rel_name).values_list('pk', flat=True))
        return list(qs)

    experiences = pick(Experience, 'experiences')
    for e in experiences:
        e.duration_text = format_months(months_between(e.start_date, None if e.is_current else e.end_date), lang)
        e.period_text = f"{format_month(e.start_date, lang)} – {LABELS[lang]['present'] if e.is_current else format_month(e.end_date, lang)}".strip(' –')
        e.blocks = bullet_lines(e.description)

    projects = pick(Project, 'projects')
    for p in projects:
        p.blocks = bullet_lines(p.description)
        p.safe_url = safe_url(p.url)
        p.tech_list = [t.strip() for t in (p.technologies or '').split(',') if t.strip()]

    educations = pick(Education, 'educations')
    for ed in educations:
        ed.blocks = bullet_lines(ed.description)

    certificates = pick(Certificate, 'certificates')
    for c in certificates:
        c.safe_url = safe_url(c.url)

    skills = pick(Skill, 'skills')
    skills_by_category = {}
    for s in skills:
        skills_by_category.setdefault(s.category or 'Inne', []).append(s)

    languages = pick(Language, 'languages')
    if lang == 'en':
        for l in languages:
            l.level_display = CEFR_LEVELS_EN.get(l.level, l.level)
    else:
        for l in languages:
            l.level_display = l.level

    title = (version.title_override if version and version.title_override else (profile.title if profile else ''))
    summary = (version.summary_override if version and version.summary_override else (profile.summary if profile else ''))
    rodo = ''
    if profile and (not version or version.show_rodo):
        rodo = (version.rodo_override if version and version.rodo_override else profile.rodo_clause)

    links = []
    if profile:
        for label, value in (('LinkedIn', profile.linkedin), ('GitHub', profile.github), ('WWW', profile.website)):
            url = safe_url(value)
            if url:
                links.append({'label': label, 'url': url, 'text': re.sub(r'^https?://(www\.)?', '', url).rstrip('/')})

    return {
        'profile': profile,
        'lang': lang,
        'labels': LABELS[lang],
        'title': title,
        'summary_blocks': bullet_lines(summary),
        'summary': summary,
        'rodo': rodo,
        'links': links,
        'show_photo': version.show_photo if version else True,
        'show_contact': version.show_contact if version else True,
        'show_skill_levels': version.show_skill_levels if version else True,
        'experiences': experiences,
        'total_experience': format_months(total_experience_months(experiences), lang),
        'projects': projects,
        'educations': educations,
        'certificates': certificates,
        'skills': skills,
        'skills_by_category': skills_by_category,
        'languages': languages,
        'hobbies': pick(Hobby, 'hobbies'),
        'version': version,
    }
