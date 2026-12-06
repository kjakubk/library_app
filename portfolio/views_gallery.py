"""Portfolio zdjęć: galeria prywatna, albumy-serie, publiczne portfolio, edycja zbiorcza,
oś czasu, mapa i statystyki sprzętu."""
import json
import os
from collections import Counter, OrderedDict

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.net_utils import safe_int, safe_next_url

from . import photo_media
from .forms import AlbumForm, PhotoEditForm, PhotoUploadForm, PortfolioSiteForm
from .models import Album, Photo, PortfolioSite

PAGE_SIZE = 60
MONTHS_PL = ['', 'Styczeń', 'Luty', 'Marzec', 'Kwiecień', 'Maj', 'Czerwiec', 'Lipiec', 'Sierpień',
             'Wrzesień', 'Październik', 'Listopad', 'Grudzień']


def _all_tags():
    tags = set()
    for value in Photo.objects.exclude(tags__isnull=True).exclude(tags='').values_list('tags', flat=True):
        tags.update(t.strip() for t in value.split(',') if t.strip())
    return sorted(tags, key=str.lower)


def _filtered_photos(request):
    qs = Photo.objects.select_related('album')
    album = request.GET.get('album', '')
    tag = request.GET.get('tag', '').strip()
    query = request.GET.get('q', '').strip()
    if album == 'brak':
        qs = qs.filter(album__isnull=True)
    elif album.isdigit():
        qs = qs.filter(album_id=int(album))
    if tag:
        qs = qs.filter(tags__icontains=tag)
    if query:
        qs = qs.filter(Q(title__icontains=query) | Q(description__icontains=query) | Q(location__icontains=query)
                       | Q(tags__icontains=query) | Q(camera__icontains=query) | Q(lens__icontains=query))
    if request.GET.get('wyroznione'):
        qs = qs.filter(is_featured=True)
    sort = request.GET.get('sort', 'newest')
    ordering = {
        'newest': ('-taken_at', '-uploaded_at'),
        'oldest': ('taken_at', 'uploaded_at'),
        'added': ('-uploaded_at',),
        'title': ('title', '-uploaded_at'),
        'order': ('sort_order', '-uploaded_at'),
    }.get(sort, ('-taken_at', '-uploaded_at'))
    # Zdjęcia bez daty wykonania lądują na końcu, a nie na początku listy.
    from django.db.models import F
    first, *rest = ordering
    if first.lstrip('-') == 'taken_at':
        expr = F('taken_at').desc(nulls_last=True) if first.startswith('-') else F('taken_at').asc(nulls_last=True)
        qs = qs.order_by(expr, *rest)
    else:
        qs = qs.order_by(*ordering)
    return qs, {'album': album, 'tag': tag, 'q': query, 'sort': sort, 'featured': bool(request.GET.get('wyroznione'))}


@login_required
def gallery(request):
    qs, filters = _filtered_photos(request)
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
    context = {
        'page_obj': page,
        'photos': page.object_list,
        'filters': filters,
        'albums': Album.objects.annotate(n=Count('photos')).order_by('sort_order', 'name'),
        'all_tags': _all_tags(),
        'total_photos': Photo.objects.count(),
        'no_album_count': Photo.objects.filter(album__isnull=True).count(),
        'site': PortfolioSite.get(),
        'gallery_tab': 'photos',
    }
    if request.GET.get('partial'):
        return render(request, 'portfolio/partials/photo_items.html', context)
    return render(request, 'portfolio/gallery.html', context)


@login_required
def album_detail(request, pk):
    album = get_object_or_404(Album, pk=pk)
    photos = list(album.ordered_photos())
    return render(request, 'portfolio/album.html', {
        'album': album,
        'photos': photos,
        'site': PortfolioSite.get(),
        'public': False,
        'show_exif': True,
        'show_location': True,
        'gallery_tab': 'albums',
        'all_albums': Album.objects.order_by('sort_order', 'name'),
        'public_url': request.build_absolute_uri(reverse('portfolio_public_album', args=[album.public_token])),
    })


@login_required
def album_list(request):
    albums = Album.objects.annotate(n=Count('photos')).order_by('sort_order', 'name')
    return render(request, 'portfolio/albums.html', {
        'albums': albums,
        'site': PortfolioSite.get(),
        'gallery_tab': 'albums',
    })


def photo_rendition(request, pk, width):
    """Wariant WebP zdjęcia (tworzony przy pierwszym użyciu). Bez logowania — tylko z albumów publicznych."""
    photo = get_object_or_404(Photo.objects.select_related('album'), pk=pk)
    if not request.user.is_authenticated and not (photo.album_id and photo.album.is_public):
        raise Http404
    if width not in photo_media.widths_for(photo):
        raise Http404
    path = photo_media.ensure_rendition(photo, width)
    if not path:
        raise Http404
    response = FileResponse(open(path, 'rb'), content_type='image/webp')
    response['Cache-Control'] = 'public, max-age=2592000'
    return response


# ---------------------------------------------------------------- dodawanie i edycja

@login_required
def add_photos(request):
    initial = {}
    if request.GET.get('album', '').isdigit():
        initial['album'] = int(request.GET['album'])
    if request.method == 'POST':
        form = PhotoUploadForm(request.POST, request.FILES)
        if form.is_valid():
            files = form.cleaned_data['images']
            data = form.cleaned_data
            created = []
            next_order = (Photo.objects.filter(album=data['album']).order_by('-sort_order')
                          .values_list('sort_order', flat=True).first() or 0) if data['album'] else 0
            for index, upload in enumerate(files, start=1):
                photo = Photo(
                    album=data['album'], image=upload,
                    title=data['title'] if len(files) == 1 else (data['title'] or ''),
                    description=data['description'] if len(files) == 1 else '',
                    location=data['location'], tags=data['tags'], is_featured=data['is_featured'],
                    sort_order=next_order + index,
                )
                photo.save()
                created.append(photo)
            messages.success(request, f'Dodano zdjęcia: {len(created)}. Parametry z aparatu uzupełniono automatycznie.')
            if data['album']:
                return redirect('portfolio_album', pk=data['album'].pk)
            return redirect('portfolio_gallery')
    else:
        form = PhotoUploadForm(initial=initial)
    return render(request, 'portfolio/add_photo.html', {'form': form, 'gallery_tab': 'photos'})


@login_required
def edit_photo(request, pk):
    photo = get_object_or_404(Photo, pk=pk)
    back = safe_next_url(request, reverse('portfolio_album', args=[photo.album_id]) if photo.album_id else reverse('portfolio_gallery'))
    if request.method == 'POST':
        form = PhotoEditForm(request.POST, instance=photo)
        if form.is_valid():
            form.save()
            messages.success(request, 'Zdjęcie zostało zaktualizowane.')
            return redirect(back)
    else:
        form = PhotoEditForm(instance=photo)
    return render(request, 'portfolio/edit_photo.html', {'form': form, 'photo': photo, 'back': back, 'gallery_tab': 'photos'})


@login_required
@require_POST
def delete_photo(request, pk):
    photo = get_object_or_404(Photo, pk=pk)
    album_id = photo.album_id
    _delete_photo_files(photo)
    photo.delete()
    messages.success(request, 'Zdjęcie zostało usunięte.')
    fallback = reverse('portfolio_album', args=[album_id]) if album_id else reverse('portfolio_gallery')
    return redirect(safe_next_url(request, fallback))


def _delete_photo_files(photo):
    paths = [photo_media.rendition_path(photo, w) for w in photo_media.RENDITION_WIDTHS]
    if photo.image:
        try:
            paths.append(photo.image.path)
        except Exception:
            pass
        paths.extend(photo_media.rendition_path(photo, w) for w in photo_media.widths_for(photo))
    for path in set(paths):
        try:
            os.remove(path)
        except OSError:
            pass


@login_required
def album_form(request, pk=None):
    album = get_object_or_404(Album, pk=pk) if pk else None
    if request.method == 'POST':
        form = AlbumForm(request.POST, instance=album)
        if form.is_valid():
            album = form.save()
            messages.success(request, f'Zapisano album „{album.name}”.')
            return redirect('portfolio_album', pk=album.pk)
    else:
        form = AlbumForm(instance=album)
    if album:
        form.fields['cover_photo'].queryset = album.photos.all()
    else:
        form.fields['cover_photo'].queryset = Photo.objects.none()
    return render(request, 'portfolio/add_album.html', {'form': form, 'album': album, 'gallery_tab': 'albums'})


@login_required
@require_POST
def delete_album(request, pk):
    album = get_object_or_404(Album, pk=pk)
    name = album.name
    album.delete()
    messages.success(request, f'Album „{name}” został usunięty (zdjęcia zostały w galerii, bez albumu).')
    return redirect('portfolio_albums')


@login_required
@require_POST
def album_new_link(request, pk):
    album = get_object_or_404(Album, pk=pk)
    album.regenerate_token()
    messages.success(request, 'Wygenerowano nowy link do albumu — stary przestał działać.')
    return redirect('portfolio_album', pk=pk)


@login_required
@require_POST
def album_toggle_public(request, pk):
    album = get_object_or_404(Album, pk=pk)
    album.is_public = not album.is_public
    album.save(update_fields=['is_public'])
    messages.success(request, 'Album jest teraz publiczny (dostępny pod linkiem).' if album.is_public
                     else 'Album jest teraz prywatny.')
    return redirect(safe_next_url(request, reverse('portfolio_album', args=[pk])))


@login_required
@require_POST
def reorder_photos(request):
    """JSON: {"ids": [5, 3, 9]} — nowa kolejność zdjęć (np. w albumie)."""
    try:
        ids = [int(i) for i in json.loads(request.body or '{}').get('ids', [])]
    except (ValueError, TypeError):
        return JsonResponse({'ok': False}, status=400)
    for order, pk in enumerate(ids, start=1):
        Photo.objects.filter(pk=pk).update(sort_order=order)
    return JsonResponse({'ok': True, 'count': len(ids)})


@login_required
@require_POST
def reorder_albums(request):
    try:
        ids = [int(i) for i in json.loads(request.body or '{}').get('ids', [])]
    except (ValueError, TypeError):
        return JsonResponse({'ok': False}, status=400)
    for order, pk in enumerate(ids, start=1):
        Album.objects.filter(pk=pk).update(sort_order=order)
    return JsonResponse({'ok': True})


@login_required
@require_POST
def bulk_action(request):
    ids = [int(i) for i in request.POST.getlist('ids') if str(i).isdigit()]
    photos = Photo.objects.filter(pk__in=ids)
    action = request.POST.get('action', '')
    count = photos.count()
    back = safe_next_url(request, reverse('portfolio_gallery'))
    if not count:
        messages.warning(request, 'Nie zaznaczono żadnych zdjęć.')
        return redirect(back)

    if action == 'album':
        target = request.POST.get('album', '')
        if target == 'nowy':
            name = request.POST.get('new_album', '').strip()[:200]
            if not name:
                messages.error(request, 'Podaj nazwę nowego albumu.')
                return redirect(back)
            album = Album.objects.create(name=name)
        elif target.isdigit():
            album = get_object_or_404(Album, pk=int(target))
        else:
            album = None
        photos.update(album=album)
        messages.success(request, f'Przeniesiono {count} zdjęć ' + (f'do albumu „{album.name}”.' if album else 'poza albumy.'))
    elif action == 'tags':
        new_tags = [t.strip() for t in request.POST.get('tags', '').split(',') if t.strip()]
        for photo in photos:
            merged = photo.tag_list + [t for t in new_tags if t.lower() not in {x.lower() for x in photo.tag_list}]
            photo.tags = ', '.join(merged)[:300]
            photo.save(update_fields=['tags'])
        messages.success(request, f'Dodano tagi do {count} zdjęć.')
    elif action == 'location':
        photos.update(location=request.POST.get('location', '').strip()[:200] or None)
        messages.success(request, f'Ustawiono miejsce dla {count} zdjęć.')
    elif action == 'feature':
        photos.update(is_featured=True)
        messages.success(request, f'Wyróżniono {count} zdjęć.')
    elif action == 'unfeature':
        photos.update(is_featured=False)
        messages.success(request, f'Zdjęto wyróżnienie z {count} zdjęć.')
    elif action == 'delete':
        for photo in photos:
            _delete_photo_files(photo)
        photos.delete()
        messages.success(request, f'Usunięto {count} zdjęć.')
    else:
        messages.error(request, 'Nieznana akcja.')
    return redirect(back)


# ---------------------------------------------------------------- oś czasu, mapa, statystyki

@login_required
def timeline(request):
    photos = Photo.objects.select_related('album').order_by('-taken_at', '-uploaded_at')
    groups = OrderedDict()
    undated = []
    for photo in photos:
        if not photo.taken_at:
            undated.append(photo)
            continue
        year = groups.setdefault(photo.taken_at.year, OrderedDict())
        year.setdefault(photo.taken_at.month, []).append(photo)
    years = [
        {'year': y, 'count': sum(len(v) for v in months.values()),
         'months': [{'name': MONTHS_PL[m], 'photos': ps} for m, ps in months.items()]}
        for y, months in groups.items()
    ]
    return render(request, 'portfolio/timeline.html', {
        'years': years, 'undated': undated, 'gallery_tab': 'timeline',
    })


@login_required
def photo_map(request):
    points = [
        {
            'id': p.pk, 'lat': p.gps_lat, 'lon': p.gps_lon,
            'title': p.title or p.location or f'Zdjęcie #{p.pk}',
            'thumb': photo_media.rendition_url(p, 480),
            'date': p.taken_at.strftime('%d.%m.%Y') if p.taken_at else '',
            'url': reverse('portfolio_album', args=[p.album_id]) + f'#z-{p.pk}' if p.album_id else reverse('portfolio_gallery') + f'#z-{p.pk}',
        }
        for p in Photo.objects.exclude(gps_lat__isnull=True).exclude(gps_lon__isnull=True)
    ]
    return render(request, 'portfolio/map.html', {
        'points': points,
        'without_gps': Photo.objects.filter(Q(gps_lat__isnull=True) | Q(gps_lon__isnull=True)).count(),
        'map_tile_url': settings.MAP_TILE_URL,
        'map_tile_attr': settings.MAP_TILE_ATTRIBUTION,
        'gallery_tab': 'map',
    })


def _bucket_focal(value):
    try:
        mm = float(str(value).lower().replace('mm', '').strip())
    except ValueError:
        return None
    for limit, label in ((16, '≤16 mm (ultraszeroki)'), (28, '17–28 mm (szeroki)'), (40, '29–40 mm'),
                         (60, '41–60 mm (standard)'), (105, '61–105 mm (portretowy)'), (200, '106–200 mm (tele)')):
        if mm <= limit:
            return label
    return '>200 mm (superteleobiektyw)'


def _bucket_iso(value):
    try:
        iso = int(str(value).split()[0])
    except (ValueError, IndexError):
        return None
    for limit in (100, 200, 400, 800, 1600, 3200, 6400):
        if iso <= limit:
            return f'≤ {limit}'
    return '> 6400'


def _bars(counter, limit=10, order=None):
    items = counter.most_common(limit) if order is None else [(k, counter[k]) for k in order if counter.get(k)]
    top = max((v for _k, v in items), default=0) or 1
    return [{'label': k, 'count': v, 'pct': round(v * 100 / top, 1)} for k, v in items]


@login_required
def stats(request):
    photos = list(Photo.objects.only('camera', 'lens', 'focal_length', 'aperture', 'iso', 'taken_at'))
    total = len(photos)
    cameras = Counter(p.camera for p in photos if p.camera)
    lenses = Counter(p.lens for p in photos if p.lens)
    focal = Counter(b for b in (_bucket_focal(p.focal_length) for p in photos if p.focal_length) if b)
    apertures = Counter(p.aperture for p in photos if p.aperture)
    isos = Counter(b for b in (_bucket_iso(p.iso) for p in photos if p.iso) if b)
    years = Counter(p.taken_at.year for p in photos if p.taken_at)
    focal_order = ['≤16 mm (ultraszeroki)', '17–28 mm (szeroki)', '29–40 mm', '41–60 mm (standard)',
                   '61–105 mm (portretowy)', '106–200 mm (tele)', '>200 mm (superteleobiektyw)']
    iso_order = [f'≤ {x}' for x in (100, 200, 400, 800, 1600, 3200, 6400)] + ['> 6400']
    return render(request, 'portfolio/stats.html', {
        'total': total,
        'with_exif': sum(1 for p in photos if p.camera),
        'sections': [
            {'title': 'Aparaty', 'icon': 'bi-camera', 'bars': _bars(cameras)},
            {'title': 'Obiektywy', 'icon': 'bi-circle', 'bars': _bars(lenses)},
            {'title': 'Ogniskowe', 'icon': 'bi-arrows-angle-expand', 'bars': _bars(focal, order=focal_order)},
            {'title': 'Przysłony', 'icon': 'bi-record-circle', 'bars': _bars(apertures, limit=8)},
            {'title': 'ISO', 'icon': 'bi-brightness-high', 'bars': _bars(isos, order=iso_order)},
            {'title': 'Zdjęcia w latach', 'icon': 'bi-calendar3', 'bars': _bars(years, order=sorted(years, reverse=True))},
        ],
        'gallery_tab': 'stats',
    })


# ---------------------------------------------------------------- udostępnianie

@login_required
def share_settings(request):
    site = PortfolioSite.get()
    if request.method == 'POST':
        if request.POST.get('action') == 'new_link':
            site.regenerate_token()
            messages.success(request, 'Wygenerowano nowy link do portfolio — stary przestał działać.')
            return redirect('portfolio_share')
        form = PortfolioSiteForm(request.POST, instance=site)
        if form.is_valid():
            form.save()
            public_ids = {int(i) for i in request.POST.getlist('public_albums') if str(i).isdigit()}
            for album in Album.objects.all():
                should = album.pk in public_ids
                if album.is_public != should:
                    album.is_public = should
                    album.save(update_fields=['is_public'])
            messages.success(request, 'Zapisano ustawienia publicznego portfolio.')
            return redirect('portfolio_share')
    else:
        form = PortfolioSiteForm(instance=site)
    return render(request, 'portfolio/share.html', {
        'form': form,
        'site': site,
        'albums': Album.objects.annotate(n=Count('photos')).order_by('sort_order', 'name'),
        'site_url': request.build_absolute_uri(reverse('portfolio_public_site', args=[site.public_token])),
        'gallery_tab': 'share',
    })


def _public_response(request, template, context, site):
    response = render(request, template, context)
    if not site.allow_indexing:
        response['X-Robots-Tag'] = 'noindex, nofollow'
    response['Referrer-Policy'] = 'same-origin'
    return response


def public_site(request, token):
    site = PortfolioSite.objects.filter(public_token=token, is_public=True).first()
    if not site:
        raise Http404
    albums = [a for a in Album.objects.filter(is_public=True).order_by('sort_order', 'name') if a.cover]
    featured = list(Photo.objects.filter(is_featured=True, album__is_public=True).order_by('sort_order', '-taken_at')[:24])
    return _public_response(request, 'portfolio/public_site.html', {
        'site': site, 'albums': albums, 'photos': featured, 'public': True,
        'show_exif': site.show_exif, 'show_location': site.show_location, 'site_token': token,
    }, site)


def public_album(request, token):
    album = Album.objects.filter(public_token=token, is_public=True).first()
    if not album:
        raise Http404
    site = PortfolioSite.get()
    site_token = request.GET.get('s', '')
    back_url = reverse('portfolio_public_site', args=[site.public_token]) if (site.is_public and site_token == site.public_token) else ''
    return _public_response(request, 'portfolio/public_album.html', {
        'site': site, 'album': album, 'photos': list(album.ordered_photos()), 'public': True,
        'show_exif': site.show_exif, 'show_location': site.show_location, 'back_url': back_url,
    }, site)
