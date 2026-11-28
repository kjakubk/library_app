"""
Moduł „Moje CV”: edycja na stronie, wersje CV, publiczny link, PDF, zmiana kolejności przeciąganiem.
"""
import json
from datetime import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from .cv_utils import CEFR_LEVELS, collect_cv, safe_url
from .models import Certificate, CVProfile, CVVersion, Education, Experience, Hobby, Language, Project, Skill


def _back(anchor=''):
    return redirect(reverse('cv_view') + (f'#{anchor}' if anchor else ''))


def _post(request, name, default=''):
    return (request.POST.get(name, default) or '').strip()


def _parse_date(value):
    value = (value or '').strip()
    for fmt in ('%Y-%m-%d', '%Y-%m'):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


# ==========================================
# Strona CV (edytor)
# ==========================================

def _attach_edit_json(cv):
    """Dane do formularzy edycji (bez przekazywania tekstu przez argumenty JavaScript)."""
    def dump(obj, fields):
        data = {}
        for f in fields:
            v = getattr(obj, f)
            data[f] = v.isoformat() if hasattr(v, 'isoformat') else v
        return json.dumps(data, ensure_ascii=False)
    for e in cv['experiences']:
        e.edit_json = dump(e, ['job_title', 'company', 'location', 'start_date', 'end_date', 'is_current', 'description'])
    for p in cv['projects']:
        p.edit_json = dump(p, ['title', 'role', 'technologies', 'url', 'description'])
    for ed in cv['educations']:
        ed.edit_json = dump(ed, ['school', 'degree', 'field_of_study', 'years', 'description'])
    for c in cv['certificates']:
        c.edit_json = dump(c, ['title', 'issuer', 'year', 'url', 'credential_id'])
    for s in cv['skills']:
        s.edit_json = dump(s, ['name', 'category', 'level'])
    for l in cv['languages']:
        l.edit_json = dump(l, ['name', 'level'])
    for h in cv['hobbies']:
        h.edit_json = dump(h, ['name'])


@login_required
def cv_view(request):
    cv = collect_cv(None)
    _attach_edit_json(cv)
    versions = list(CVVersion.objects.prefetch_related(*VERSION_RELATIONS))
    for v in versions:
        v.public_url = request.build_absolute_uri(reverse('cv_public', args=[v.public_token]))
        payload = {f: getattr(v, f) for f in ('name', 'language', 'title_override', 'summary_override', 'rodo_override',
                                              'is_public', 'show_photo', 'show_contact', 'show_skill_levels',
                                              'show_rodo', 'select_items')}
        for rel in VERSION_RELATIONS:
            payload[rel] = [o.pk for o in getattr(v, rel).all()]
        v.edit_json = json.dumps(payload, ensure_ascii=False)
    cv.update({
        'editable': True,
        'versions': versions,
        'cefr_levels': CEFR_LEVELS,
        'all_items': {
            'experiences': Experience.objects.all(), 'educations': Education.objects.all(),
            'skills': Skill.objects.all(), 'languages': Language.objects.all(),
            'certificates': Certificate.objects.all(), 'projects': Project.objects.all(),
            'hobbies': Hobby.objects.all(),
        },
        'skill_categories': sorted(set(Skill.objects.values_list('category', flat=True))),
        'active_cv': True,
    })
    return render(request, 'portfolio/cv.html', cv)


@login_required
@require_POST
def cv_profile_update(request):
    profile = CVProfile.objects.first() or CVProfile()
    profile.full_name = _post(request, 'full_name') or profile.full_name
    profile.title = _post(request, 'title')
    profile.summary = _post(request, 'summary')
    profile.email = _post(request, 'email')
    profile.phone = _post(request, 'phone')
    profile.location = _post(request, 'location')
    profile.linkedin = safe_url(_post(request, 'linkedin'))
    profile.github = safe_url(_post(request, 'github'))
    profile.website = safe_url(_post(request, 'website'))
    if 'rodo_clause' in request.POST:
        profile.rodo_clause = _post(request, 'rodo_clause')
    if request.FILES.get('avatar'):
        profile.avatar = request.FILES['avatar']
    elif request.POST.get('remove_avatar') == '1' and profile.avatar:
        profile.avatar = None
    profile.save()
    messages.success(request, 'Zapisano dane profilu.')
    return _back('profil')


# ==========================================
# Sekcje: doświadczenie, edukacja, projekty, certyfikaty
# ==========================================

@login_required
@require_POST
def cv_experience_save(request, pk=None):
    exp = get_object_or_404(Experience, pk=pk) if pk else Experience()
    exp.job_title = _post(request, 'job_title')
    exp.company = _post(request, 'company')
    exp.location = _post(request, 'location')
    exp.is_current = bool(request.POST.get('is_current'))
    exp.start_date = _parse_date(request.POST.get('start_date'))
    exp.end_date = None if exp.is_current else _parse_date(request.POST.get('end_date'))
    exp.description = _post(request, 'description')
    if not (exp.job_title and exp.company):
        messages.error(request, 'Podaj przynajmniej stanowisko i nazwę firmy.')
        return _back('doswiadczenie')
    if not pk:
        exp.order = -1  # nowe stanowisko na górze listy (do czasu ręcznego ułożenia)
    exp.save()
    messages.success(request, 'Zapisano doświadczenie zawodowe.')
    return _back('doswiadczenie')


@login_required
@require_POST
def cv_education_save(request, pk=None):
    edu = get_object_or_404(Education, pk=pk) if pk else Education()
    edu.school = _post(request, 'school')
    edu.degree = _post(request, 'degree')
    edu.field_of_study = _post(request, 'field_of_study')
    edu.years = _post(request, 'years')
    edu.description = _post(request, 'description')
    if not (edu.school and edu.degree):
        messages.error(request, 'Podaj nazwę szkoły/uczelni i uzyskany tytuł.')
        return _back('edukacja')
    edu.save()
    messages.success(request, 'Zapisano wykształcenie.')
    return _back('edukacja')


@login_required
@require_POST
def cv_project_save(request, pk=None):
    project = get_object_or_404(Project, pk=pk) if pk else Project()
    project.title = _post(request, 'title')
    project.role = _post(request, 'role')
    project.technologies = _post(request, 'technologies')
    project.url = safe_url(_post(request, 'url'))
    project.description = _post(request, 'description')
    if request.FILES.get('image'):
        project.image = request.FILES['image']
    elif request.POST.get('remove_image') == '1':
        project.image = None
    if not project.title:
        messages.error(request, 'Podaj nazwę projektu.')
        return _back('projekty')
    project.save()
    messages.success(request, f'Zapisano projekt „{project.title}”.')
    return _back('projekty')


@login_required
@require_POST
def cv_certificate_save(request, pk=None):
    cert = get_object_or_404(Certificate, pk=pk) if pk else Certificate()
    cert.title = _post(request, 'title')
    cert.issuer = _post(request, 'issuer')
    cert.year = _post(request, 'year')
    cert.url = safe_url(_post(request, 'url'))
    cert.credential_id = _post(request, 'credential_id')
    if not cert.title:
        messages.error(request, 'Podaj nazwę certyfikatu lub kursu.')
        return _back('certyfikaty')
    cert.save()
    messages.success(request, f'Zapisano certyfikat „{cert.title}”.')
    return _back('certyfikaty')


@login_required
@require_POST
def cv_skill_save(request, pk=None):
    skill = get_object_or_404(Skill, pk=pk) if pk else Skill()
    skill.name = _post(request, 'name')
    skill.category = _post(request, 'category') or 'Umiejętności techniczne'
    try:
        skill.level = min(5, max(1, int(request.POST.get('level', 4))))
    except (TypeError, ValueError):
        skill.level = 4
    if skill.name:
        skill.save()
        messages.success(request, f'Zapisano umiejętność: {skill.name}')
    return _back('umiejetnosci')


@login_required
@require_POST
def cv_language_save(request, pk=None):
    lang = get_object_or_404(Language, pk=pk) if pk else Language()
    lang.name = _post(request, 'name')
    lang.level = _post(request, 'level') or 'B2'
    if lang.name:
        lang.save()
        messages.success(request, f'Zapisano język: {lang.name}')
    return _back('jezyki')


@login_required
@require_POST
def cv_hobby_save(request, pk=None):
    hobby = get_object_or_404(Hobby, pk=pk) if pk else Hobby()
    hobby.name = _post(request, 'name')
    hobby.icon = ''
    if hobby.name:
        hobby.save()
        messages.success(request, f'Zapisano zainteresowanie: {hobby.name}')
    return _back('zainteresowania')


DELETABLE = {
    'experience': (Experience, 'doswiadczenie'), 'education': (Education, 'edukacja'),
    'skill': (Skill, 'umiejetnosci'), 'language': (Language, 'jezyki'), 'certificate': (Certificate, 'certyfikaty'),
    'project': (Project, 'projekty'), 'hobby': (Hobby, 'zainteresowania'),
}


@login_required
@require_POST
def cv_item_delete(request, kind, pk):
    if kind not in DELETABLE:
        raise Http404
    model, anchor = DELETABLE[kind]
    get_object_or_404(model, pk=pk).delete()
    messages.info(request, 'Usunięto pozycję z CV.')
    return _back(anchor)


@login_required
@require_POST
def cv_reorder(request):
    """Zapisuje kolejność po przeciągnięciu: {"kind": "experience", "ids": [5, 2, 9]}."""
    try:
        data = json.loads(request.body)
        model = DELETABLE[data['kind']][0]
        ids = [int(i) for i in data['ids']]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({'ok': False}, status=400)
    for position, pk in enumerate(ids):
        model.objects.filter(pk=pk).update(order=position)
    return JsonResponse({'ok': True})


# ==========================================
# Wersje CV
# ==========================================

VERSION_RELATIONS = ['experiences', 'educations', 'skills', 'languages', 'certificates', 'projects', 'hobbies']


@login_required
@require_POST
def cv_version_save(request, pk=None):
    version = get_object_or_404(CVVersion, pk=pk) if pk else CVVersion()
    version.name = _post(request, 'name') or 'Nowa wersja'
    version.language = 'en' if request.POST.get('language') == 'en' else 'pl'
    version.title_override = _post(request, 'title_override')
    version.summary_override = _post(request, 'summary_override')
    version.rodo_override = _post(request, 'rodo_override')
    for flag in ('is_public', 'show_photo', 'show_contact', 'show_skill_levels', 'show_rodo', 'select_items'):
        setattr(version, flag, bool(request.POST.get(flag)))
    version.save()
    for rel in VERSION_RELATIONS:
        ids = [int(i) for i in request.POST.getlist(rel) if str(i).isdigit()]
        getattr(version, rel).set(ids)
    messages.success(request, f'Zapisano wersję CV „{version.name}”.')
    return _back('wersje')


@login_required
@require_POST
def cv_version_delete(request, pk):
    version = get_object_or_404(CVVersion, pk=pk)
    version.delete()
    messages.info(request, f'Usunięto wersję „{version.name}”. Jej publiczny link przestał działać.')
    return _back('wersje')


@login_required
@require_POST
def cv_version_new_link(request, pk):
    version = get_object_or_404(CVVersion, pk=pk)
    version.regenerate_token()
    version.save()
    messages.success(request, f'Wygenerowano nowy link dla „{version.name}”. Poprzedni przestał działać.')
    return _back('wersje')


# ==========================================
# PDF i publiczny podgląd
# ==========================================

def _pdf_response(cv, inline=True):
    from .cv_pdf import build_cv_pdf
    pdf = build_cv_pdf(cv)
    name = slugify(cv['profile'].full_name if cv['profile'] else 'cv') or 'cv'
    suffix = f"-{slugify(cv['version'].name)}" if cv.get('version') else ''
    response = HttpResponse(pdf, content_type='application/pdf')
    disposition = 'inline' if inline else 'attachment'
    response['Content-Disposition'] = f'{disposition}; filename="CV-{name}{suffix}.pdf"'
    return response


@login_required
def cv_pdf(request, pk=None):
    version = get_object_or_404(CVVersion, pk=pk) if pk else None
    cv = collect_cv(version)
    if not cv['profile']:
        messages.warning(request, 'Najpierw uzupełnij dane profilu CV.')
        return _back('profil')
    return _pdf_response(cv, inline=request.GET.get('download') != '1')


def _public_version(token):
    version = CVVersion.objects.filter(public_token=token, is_public=True).first()
    if not version:
        raise Http404('Ten link do CV jest nieaktywny.')
    return version


def cv_public(request, token):
    """Publiczny podgląd wersji CV (bez logowania). Strona nie jest indeksowana przez wyszukiwarki."""
    version = _public_version(token)
    cv = collect_cv(version)
    if not cv['profile']:
        raise Http404
    cv.update({'editable': False, 'public_token': token})
    response = render(request, 'portfolio/cv_public.html', cv)
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response


def cv_public_pdf(request, token):
    version = _public_version(token)
    cv = collect_cv(version)
    if not cv['profile']:
        raise Http404
    response = _pdf_response(cv, inline=request.GET.get('download') != '1')
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response
