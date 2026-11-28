"""
Generowanie CV w PDF (ReportLab). Prosty, czytelny układ przyjazny systemom rekrutacyjnym (ATS):
prawdziwy tekst, jedna kolumna, bez grafik zastępujących treść, polskie znaki.
"""
import io
import os
from xml.sax.saxutils import escape

from django.conf import settings

FONT_DIR = os.path.join(settings.BASE_DIR, 'static', 'fonts', 'pdf')
_fonts_ready = False

INK = '#24211C'
MUTED = '#6F675B'
ACCENT = '#2B4A7E'
LINE = '#D9CFBC'


def _register_fonts():
    global _fonts_ready
    if _fonts_ready:
        return
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.fonts import addMapping
    pdfmetrics.registerFont(TTFont('Inter', os.path.join(FONT_DIR, 'Inter-Regular.ttf')))
    pdfmetrics.registerFont(TTFont('Inter-SemiBold', os.path.join(FONT_DIR, 'Inter-SemiBold.ttf')))
    pdfmetrics.registerFont(TTFont('Fraunces', os.path.join(FONT_DIR, 'Fraunces-SemiBold.ttf')))
    addMapping('Inter', 0, 0, 'Inter')
    addMapping('Inter', 1, 0, 'Inter-SemiBold')
    addMapping('Inter', 0, 1, 'Inter')
    addMapping('Inter', 1, 1, 'Inter-SemiBold')
    _fonts_ready = True


def _styles():
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.colors import HexColor
    base = dict(fontName='Inter', fontSize=9.6, leading=13.4, textColor=HexColor(INK))
    return {
        'name': ParagraphStyle('name', fontName='Fraunces', fontSize=24, leading=27, textColor=HexColor(INK)),
        'title': ParagraphStyle('title', fontName='Inter', fontSize=11.5, leading=15, textColor=HexColor(ACCENT), spaceBefore=2),
        'contact': ParagraphStyle('contact', fontName='Inter', fontSize=8.8, leading=12.5, textColor=HexColor(MUTED), spaceBefore=6),
        'h2': ParagraphStyle('h2', fontName='Inter-SemiBold', fontSize=9.2, leading=12, textColor=HexColor(ACCENT),
                             spaceBefore=13, spaceAfter=3),
        'item': ParagraphStyle('item', fontName='Inter-SemiBold', fontSize=10.2, leading=13.6, textColor=HexColor(INK), spaceBefore=6),
        'meta': ParagraphStyle('meta', fontName='Inter', fontSize=8.8, leading=12, textColor=HexColor(MUTED), spaceAfter=2),
        'body': ParagraphStyle('body', **base),
        'bullet': ParagraphStyle('bullet', leftIndent=11, bulletIndent=2, **base),
        'small': ParagraphStyle('small', fontName='Inter', fontSize=7.4, leading=9.8, textColor=HexColor(MUTED)),
    }


def _p(text):
    return escape(str(text or '')).replace('\n', '<br/>')


def _blocks(flow, blocks, st):
    from reportlab.platypus import Paragraph
    for kind, value in blocks:
        if kind == 'ul':
            for line in value:
                flow.append(Paragraph(_p(line), st['bullet'], bulletText='•'))
        else:
            flow.append(Paragraph(_p(value), st['body']))


def build_cv_pdf(cv):
    """Zwraca bajty PDF dla danych z cv_utils.collect_cv()."""
    _register_fonts()
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import (HRFlowable, Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer,
                                    Table, TableStyle)

    st = _styles()
    L = cv['labels']
    profile = cv['profile']
    buf = io.BytesIO()

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont('Inter', 7.2)
        canvas.setFillColor(HexColor(MUTED))
        name = profile.full_name if profile else ''
        canvas.drawRightString(A4[0] - 16 * mm, 9 * mm, f'{name} · {doc.page}')
        canvas.restoreState()

    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=17 * mm, rightMargin=17 * mm, topMargin=15 * mm, bottomMargin=16 * mm,
        title=f"CV — {profile.full_name if profile else ''}", author=profile.full_name if profile else '',
    )
    flow = []

    # --- Nagłówek ---
    head = [Paragraph(_p(profile.full_name if profile else 'CV'), st['name'])]
    if cv['title']:
        head.append(Paragraph(_p(cv['title']), st['title']))
    contact = []
    if profile:
        if cv['show_contact'] and profile.email:
            contact.append(escape(profile.email))
        if cv['show_contact'] and profile.phone:
            contact.append(escape(profile.phone))
        if profile.location:
            contact.append(escape(profile.location))
    for link in cv['links']:
        contact.append(f'<link href="{escape(link["url"])}" color="{ACCENT}">{escape(link["text"])}</link>')
    if contact:
        head.append(Paragraph('  ·  '.join(contact), st['contact']))

    photo = None
    if profile and cv['show_photo'] and profile.avatar:
        try:
            photo = Image(profile.avatar.path, width=26 * mm, height=26 * mm)
        except Exception:
            photo = None
    if photo:
        t = Table([[head, photo]], colWidths=[doc.width - 30 * mm, 30 * mm])
        t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
                               ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0)]))
        flow.append(t)
    else:
        flow.extend(head)
    flow.append(Spacer(1, 4))
    flow.append(HRFlowable(width='100%', thickness=0.8, color=HexColor(LINE), spaceBefore=6, spaceAfter=2))

    def section(title):
        flow.append(Paragraph(_p(title.upper()), st['h2']))

    # --- Podsumowanie ---
    if cv['summary_blocks']:
        section(L['summary'])
        _blocks(flow, cv['summary_blocks'], st)

    # --- Doświadczenie ---
    if cv['experiences']:
        section(L['experience'] + (f"  ·  {cv['total_experience']}" if cv['total_experience'] else ''))
        for e in cv['experiences']:
            part = [Paragraph(f"{_p(e.job_title)} <font color='{MUTED}'>—</font> {_p(e.company)}", st['item'])]
            meta = ' · '.join(x for x in [e.period_text, e.duration_text, e.location] if x)
            if meta:
                part.append(Paragraph(_p(meta), st['meta']))
            item_flow = []
            _blocks(item_flow, e.blocks, st)
            flow.append(KeepTogether(part + item_flow[:2]))
            flow.extend(item_flow[2:])

    # --- Projekty ---
    if cv['projects']:
        section(L['projects'])
        for p in cv['projects']:
            title = _p(p.title)
            if p.safe_url:
                title += f"  <font size='8.4'><link href='{escape(p.safe_url)}' color='{ACCENT}'>{escape(p.safe_url.replace('https://', ''))}</link></font>"
            part = [Paragraph(title, st['item'])]
            meta = ' · '.join(x for x in [p.role, ', '.join(p.tech_list)] if x)
            if meta:
                part.append(Paragraph(_p(meta), st['meta']))
            item_flow = []
            _blocks(item_flow, p.blocks, st)
            flow.append(KeepTogether(part + item_flow))

    # --- Wykształcenie ---
    if cv['educations']:
        section(L['education'])
        for ed in cv['educations']:
            part = [Paragraph(f"{_p(ed.degree)}{', ' + _p(ed.field_of_study) if ed.field_of_study else ''}", st['item']),
                    Paragraph(_p(' · '.join(x for x in [ed.school, ed.years] if x)), st['meta'])]
            item_flow = []
            _blocks(item_flow, ed.blocks, st)
            flow.append(KeepTogether(part + item_flow))

    # --- Umiejętności ---
    if cv['skills_by_category']:
        section(L['skills'])
        for cat, skills in cv['skills_by_category'].items():
            names = ', '.join(escape(s.name) + (f" <font color='{MUTED}'>({s.level}/5)</font>" if cv['show_skill_levels'] else '') for s in skills)
            flow.append(Paragraph(f"<b>{_p(cat)}:</b> {names}", st['body']))

    # --- Języki ---
    if cv['languages']:
        section(L['languages'])
        flow.append(Paragraph(' · '.join(f"{escape(l.name)} — {escape(l.level_display)}" for l in cv['languages']), st['body']))

    # --- Certyfikaty ---
    if cv['certificates']:
        section(L['certificates'])
        for c in cv['certificates']:
            line = f"<b>{_p(c.title)}</b>"
            meta = ', '.join(escape(x) for x in [c.issuer, c.year] if x)
            if meta:
                line += f" <font color='{MUTED}'>— {meta}</font>"
            if c.credential_id:
                line += f" <font color='{MUTED}'>· {L['credential']} {escape(c.credential_id)}</font>"
            if c.safe_url:
                line += f" · <link href='{escape(c.safe_url)}' color='{ACCENT}'>{L['verify']}</link>"
            flow.append(Paragraph(line, st['body']))

    # --- Zainteresowania ---
    if cv['hobbies']:
        section(L['hobbies'])
        flow.append(Paragraph(_p(', '.join(h.name for h in cv['hobbies'])), st['body']))

    # --- RODO ---
    if cv['rodo']:
        flow.append(Spacer(1, 14))
        flow.append(KeepTogether([HRFlowable(width='100%', thickness=0.5, color=HexColor(LINE), spaceAfter=4),
                                  Paragraph(_p(cv['rodo']), st['small'])]))

    doc.build(flow, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
