"""Galeria z Immicha: albumy i zdjęcia pobierane na żywo przez API (z pamięcią podręczną)."""
import re

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from . import immich

UUID_RE = re.compile(r'^[0-9a-f-]{36}$')


@login_required
def immich_albums(request):
    context = {'configured': immich.is_configured(), 'albums': [], 'error': ''}
    if context['configured']:
        try:
            context['albums'] = immich.list_albums()
        except immich.ImmichError as exc:
            context['error'] = str(exc)
    from .models import Album
    context['gallery_tab'] = 'immich'
    context['linked'] = {a.immich_album_id: a for a in Album.objects.exclude(immich_album_id='')}
    return render(request, 'portfolio/immich_albums.html', context)


@login_required
def immich_album(request, album_id):
    if not UUID_RE.match(album_id):
        raise Http404
    from .models import Album, Photo
    try:
        album = immich.album_assets(album_id)
        error = ''
    except immich.ImmichError as exc:
        album, error = None, str(exc)
    imported = set()
    if album:
        ids = [a['id'] for a in album['assets']]
        imported = set(Photo.objects.filter(immich_asset_id__in=ids).values_list('immich_asset_id', flat=True))
    return render(request, 'portfolio/immich_album.html', {
        'album': album, 'error': error, 'imported': imported,
        'linked_album': Album.objects.filter(immich_album_id=album_id).first(),
        'albums': Album.objects.order_by('sort_order', 'name'),
        'gallery_tab': 'immich',
    })


@login_required
@require_GET
def immich_asset(request, asset_id, size):
    if not UUID_RE.match(asset_id) or size not in ('thumbnail', 'preview') or not immich.asset_allowed(asset_id):
        raise Http404
    try:
        content, ctype = immich.fetch_thumbnail(asset_id, size)
    except immich.ImmichError:
        raise Http404
    response = HttpResponse(content, content_type=ctype)
    response['Cache-Control'] = 'private, max-age=86400'
    return response


# ---------------------------------------------------------------- import do portfolio

from django.contrib import messages  # noqa: E402
from django.shortcuts import get_object_or_404, redirect  # noqa: E402
from django.views.decorators.http import require_POST  # noqa: E402

from .immich_import import import_assets, summary  # noqa: E402
from .models import Album  # noqa: E402


@login_required
@require_POST
def immich_import(request, album_id):
    """Import zaznaczonych (albo wszystkich) zdjęć albumu z Immicha do portfolio."""
    if not UUID_RE.match(album_id):
        raise Http404
    try:
        source = immich.album_assets(album_id)
    except immich.ImmichError as exc:
        messages.error(request, str(exc))
        return redirect('immich_album', album_id=album_id)

    image_ids = [a['id'] for a in source['assets'] if a.get('type', 'IMAGE') == 'IMAGE']
    selected = [i for i in request.POST.getlist('assets') if i in set(image_ids)]
    asset_ids = selected or image_ids

    target = request.POST.get('target', 'linked')
    if target.isdigit():
        album = get_object_or_404(Album, pk=int(target))
    elif target == 'none':
        album = None
    else:
        # Album portfolio powiązany z tym albumem Immicha (tworzony przy pierwszym imporcie).
        album = Album.objects.filter(immich_album_id=album_id).first()
        if album is None:
            album = Album.objects.create(name=source['name'][:200], description=(source.get('description') or '')[:500] or None,
                                         immich_album_id=album_id)

    result = import_assets(asset_ids, album)
    (messages.warning if result['errors'] else messages.success)(request, summary(result))
    if album is not None:
        return redirect('portfolio_album', pk=album.pk)
    return redirect('portfolio_gallery')


@login_required
@require_POST
def immich_sync_album(request, pk):
    """Dociąga nowe zdjęcia z powiązanego albumu w Immichu."""
    album = get_object_or_404(Album, pk=pk)
    if not album.immich_album_id:
        messages.error(request, 'Ten album nie jest powiązany z albumem w Immichu.')
        return redirect('portfolio_album', pk=pk)
    from django.core.cache import cache
    cache.delete(f'immich:album:{album.immich_album_id}')
    try:
        source = immich.album_assets(album.immich_album_id)
    except immich.ImmichError as exc:
        messages.error(request, str(exc))
        return redirect('portfolio_album', pk=pk)
    ids = [a['id'] for a in source['assets'] if a.get('type', 'IMAGE') == 'IMAGE']
    result = import_assets(ids, album)
    if not result['imported'] and not result['errors'] and not result['remaining']:
        messages.info(request, 'Album jest aktualny — w Immichu nie ma nowych zdjęć.')
    else:
        (messages.warning if result['errors'] else messages.success)(request, summary(result))
    return redirect('portfolio_album', pk=pk)
