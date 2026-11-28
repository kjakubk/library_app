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
    return render(request, 'portfolio/immich_albums.html', context)


@login_required
def immich_album(request, album_id):
    if not UUID_RE.match(album_id):
        raise Http404
    try:
        album = immich.album_assets(album_id)
        error = ''
    except immich.ImmichError as exc:
        album, error = None, str(exc)
    return render(request, 'portfolio/immich_album.html', {'album': album, 'error': error})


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
