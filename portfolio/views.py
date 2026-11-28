import os
import io
import json
import zipfile
from datetime import datetime

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.conf import settings
from django.core.management import call_command
from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_POST
from .models import Photo, Album, Experience, CVProfile
from core.net_utils import safe_next_url
from .forms import PhotoForm, PhotoEditForm, AlbumForm, LoginForm, UserAdminCreateForm, UserAdminPasswordChangeForm

from library.models import Book, Porcelain, VinylRecord, VideoGame, BoardGame, ConsoleHardware, Antique, DigitalGame

def _parse_price(value):
    """Zamienia cenę zapisaną tekstem (np. '40 - 60 zł', '15,50') na Decimal — bierze pierwszą liczbę."""
    import re
    from decimal import Decimal, InvalidOperation
    if value is None:
        return None
    if not isinstance(value, str):
        return value
    m = re.search(r'\d+(?:[.,]\d+)?', value.replace(' ', ''))
    if not m:
        return None
    try:
        return Decimal(m.group(0).replace(',', '.'))
    except InvalidOperation:
        return None


def home_view(request):
    """Strona główna „Mój gabinet”: kafle kolekcji, wartość zbiorów i ostatnio dodane pozycje."""
    from decimal import Decimal
    from django.db.models import Sum
    from django.urls import reverse
    from django.utils import timezone
    from library.collections_meta import COLLECTIONS, first_image
    from library.templatetags.collection_tags import catalog_no, thumb

    month_start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    tiles, recent_items = [], []
    total_items = added_this_month = 0
    total_value = Decimal('0')
    with_photo = 0

    for c in COLLECTIONS:
        model = c['model']
        date_field = c['date_field']
        qs = model.objects.all()
        count = qs.count()
        total_items += count
        added_this_month += qs.filter(**{f'{date_field}__gte': month_start}).count()

        # Wartość kolekcji (pola price: liczbowe lub tekstowe jak w porcelanie)
        value = None
        if hasattr(model, 'price'):
            field = model._meta.get_field('price')
            if field.get_internal_type() == 'DecimalField':
                value = qs.aggregate(s=Sum('price'))['s'] or Decimal('0')
            else:
                value = sum((_parse_price(p) or Decimal('0')) for p in qs.values_list('price', flat=True))
            total_value += value

        # Pokrycie zdjęciami
        photo_q = None
        from django.db.models import Q
        for f in c['images']:
            cond = Q(**{f'{f}__isnull': False}) & ~Q(**{f: ''})
            photo_q = cond if photo_q is None else (photo_q | cond)
        if photo_q is not None:
            with_photo += qs.filter(photo_q).count()

        latest = list(qs.order_by(f'-{date_field}')[:6])
        cover = None
        for obj in latest:
            img = first_image(obj, c['images'])
            if img:
                cover = thumb(img, 640)
                break

        tiles.append({
            'key': c['key'], 'name': c['name'], 'icon': c['icon'], 'count': count,
            'url': reverse(c['list_url']), 'add_url': reverse(c['add_url']),
            'cover': cover, 'value': value,
        })

        for obj in latest:
            img = first_image(obj, c['images'])
            name, _ = c['detail_url']
            recent_items.append({
                'key': c['key'], 'collection': c['name'], 'icon': c['icon'],
                'title': c['title'](obj), 'subtitle': c['meta'](obj),
                'catalog_no': catalog_no(obj.pk, c['prefix']),
                'url': reverse(name, args=[obj.pk]),
                'image_url': thumb(img, 160) if img else None,
                'date': getattr(obj, date_field),
            })

    recent_items.sort(key=lambda x: x['date'] or timezone.now(), reverse=True)

    context = {
        'profile': CVProfile.objects.first(),
        'tiles': tiles,
        'recent_items': recent_items[:10],
        'total_items': total_items,
        'total_value': total_value,
        'added_this_month': added_this_month,
        'photo_pct': round(with_photo * 100 / total_items) if total_items else 0,
        'collections_count': sum(1 for t in tiles if t['count']),
    }
    return render(request, 'portfolio/home.html', context)

def portfolio_gallery(request):
    """Galeria zdjęć z filtrowaniem, tagami i sekcją wyróżnionych."""
    selected_album = request.GET.get('album', '')
    selected_tag = request.GET.get('tag', '')
    sort_by = request.GET.get('sort', 'order')  # order | newest | oldest | title

    albums = Album.objects.all()

    photos_qs = Photo.objects.select_related('album')
    if selected_album:
        photos_qs = photos_qs.filter(album__id=selected_album)
    if selected_tag:
        photos_qs = photos_qs.filter(tags__icontains=selected_tag)

    if sort_by == 'newest':
        photos_qs = photos_qs.order_by('-uploaded_at')
    elif sort_by == 'oldest':
        photos_qs = photos_qs.order_by('uploaded_at')
    elif sort_by == 'title':
        photos_qs = photos_qs.order_by('title')
    else:  # order (default)
        photos_qs = photos_qs.order_by('sort_order', '-uploaded_at')

    photos = list(photos_qs)
    featured_photos = Photo.objects.filter(is_featured=True).order_by('sort_order', '-uploaded_at') if not selected_album and not selected_tag else []

    # Zbierz wszystkie tagi ze wszystkich zdjęć
    all_tags = set()
    for p in Photo.objects.exclude(tags__isnull=True).exclude(tags='').values_list('tags', flat=True):
        for t in p.split(','):
            t = t.strip()
            if t:
                all_tags.add(t)
    all_tags = sorted(all_tags)

    # Statystyki
    total_photos = Photo.objects.count()
    total_albums = albums.count()
    featured_count = Photo.objects.filter(is_featured=True).count()
    with_location = Photo.objects.exclude(location__isnull=True).exclude(location='').count()

    context = {
        'photos': photos,
        'albums': albums,
        'selected_album': int(selected_album) if selected_album and selected_album.isdigit() else '',
        'selected_tag': selected_tag,
        'sort_by': sort_by,
        'all_tags': all_tags,
        'featured_photos': featured_photos,
        'total_photos': total_photos,
        'total_albums': total_albums,
        'featured_count': featured_count,
        'with_location': with_location,
    }
    return render(request, 'portfolio/gallery.html', context)


@login_required
def add_photo(request):
    """Dodawanie nowego zdjęcia z automatycznym odczytem EXIF."""
    if request.method == 'POST':
        form = PhotoForm(request.POST, request.FILES)
        if form.is_valid():
            form.save()
            messages.success(request, 'Zdjęcie zostało pomyślnie dodane do galerii!')
            return redirect('portfolio_gallery')
    else:
        form = PhotoForm()

    return render(request, 'portfolio/add_photo.html', {'form': form})


@login_required
def edit_photo(request, pk):
    """Edycja istniejącego zdjęcia."""
    photo = get_object_or_404(Photo, pk=pk)
    if request.method == 'POST':
        form = PhotoEditForm(request.POST, instance=photo)
        if form.is_valid():
            form.save()
            messages.success(request, 'Zdjęcie zostało zaktualizowane.')
            return redirect('portfolio_gallery')
    else:
        form = PhotoEditForm(instance=photo)

    return render(request, 'portfolio/edit_photo.html', {'form': form, 'photo': photo})


@login_required
def add_album(request):
    """Tworzenie nowego albumu w galerii."""
    if request.method == 'POST':
        form = AlbumForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Album został pomyślnie utworzony!')
            return redirect('portfolio_gallery')
    else:
        form = AlbumForm()

    return render(request, 'portfolio/add_album.html', {'form': form})


@login_required
def edit_album(request, pk):
    """Edycja albumu."""
    album = get_object_or_404(Album, pk=pk)
    if request.method == 'POST':
        form = AlbumForm(request.POST, instance=album)
        if form.is_valid():
            form.save()
            messages.success(request, f'Album „{album.name}" zaktualizowany.')
            return redirect('portfolio_gallery')
    else:
        form = AlbumForm(instance=album)
    return render(request, 'portfolio/add_album.html', {'form': form, 'album': album})


@login_required
def delete_album(request, pk):
    """Usuwanie albumu (zdjęcia pozostają, album = NULL)."""
    album = get_object_or_404(Album, pk=pk)
    if request.method == 'POST':
        name = album.name
        album.delete()
        messages.success(request, f'Album „{name}" został usunięty.')
        return redirect('portfolio_gallery')
    return redirect('portfolio_gallery')


@login_required
def delete_photo(request, pk):
    """Usuwanie zdjęcia z galerii."""
    photo = get_object_or_404(Photo, pk=pk)
    if request.method == 'POST':
        photo.delete()
        messages.success(request, 'Zdjęcie zostało usunięte.')
        return redirect('portfolio_gallery')
    return redirect('portfolio_gallery')


@login_required
@require_POST
def update_photo_order(request):
    """AJAX: aktualizacja sort_order zdjęć po przeciągnięciu."""
    try:
        data = json.loads(request.body)
        order_list = data.get('order', [])  # [{id: 5, order: 0}, ...]
        for item in order_list:
            Photo.objects.filter(pk=item['id']).update(sort_order=item['order'])
        return JsonResponse({'status': 'ok'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)




def _is_whitelisted(user):
    whitelist = getattr(settings, 'AUTH_WHITELIST', [])
    return (
        user.is_superuser
        or user.is_staff
        or (user.username and user.username.lower() in whitelist)
        or (user.email and user.email.lower() in whitelist)
    )


def login_view(request):
    """
    Logowanie: whitelist, blokada po 5 nieudanych próbach (15 min) i — jeśli włączone —
    drugi krok z kodem z aplikacji uwierzytelniającej.
    """
    from .security import client_ip, lockout_remaining, register_failure, reset_failures

    if request.user.is_authenticated:
        return redirect('home')

    ip = client_ip(request)
    if request.method == 'POST':
        username = (request.POST.get('username') or '').strip()
        remaining = lockout_remaining(username, ip)
        if remaining:
            messages.error(request, f'Zbyt wiele nieudanych prób logowania. Spróbuj ponownie za {remaining // 60 + 1} min.')
            return render(request, 'portfolio/login.html', {'form': LoginForm()}, status=429)

        form = LoginForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            if not _is_whitelisted(user):
                messages.error(
                    request,
                    f'Odmowa dostępu: Konto "{user.username}" nie znajduje się na liście dozwolonych użytkowników (whitelist). Skontaktuj się z administratorem.'
                )
                return render(request, 'portfolio/login.html', {'form': form})

            reset_failures(username, ip)
            two_factor = getattr(user, 'two_factor', None)
            if two_factor and two_factor.enabled:
                # Drugi krok: zapamiętujemy użytkownika w sesji i prosimy o kod
                request.session['pending_2fa_user'] = user.pk
                request.session['pending_2fa_backend'] = user.backend
                request.session['pending_2fa_next'] = safe_next_url(request, '')
                request.session.set_expiry(600)
                return redirect('login_code')

            login(request, user)
            request.session.set_expiry(None)
            messages.success(request, f'Witaj, {user.username}!')
            return redirect(safe_next_url(request, 'home'))
        else:
            register_failure(username, ip)
            messages.error(request, 'Niepoprawna nazwa użytkownika lub hasło.')
    else:
        form = LoginForm()

    return render(request, 'portfolio/login.html', {'form': form})


def login_code_view(request):
    """Drugi krok logowania: kod z aplikacji uwierzytelniającej albo kod zapasowy."""
    from .models import UserTwoFactor
    from .security import client_ip, hash_recovery_code, lockout_remaining, register_failure, reset_failures, verify_totp

    user_id = request.session.get('pending_2fa_user')
    if not user_id:
        return redirect('login')
    two_factor = UserTwoFactor.objects.filter(user_id=user_id, enabled=True).select_related('user').first()
    if not two_factor:
        request.session.flush()
        return redirect('login')

    user = two_factor.user
    ip = client_ip(request)
    if request.method == 'POST':
        remaining = lockout_remaining(user.username, ip)
        if remaining:
            messages.error(request, f'Zbyt wiele błędnych kodów. Spróbuj ponownie za {remaining // 60 + 1} min.')
            return render(request, 'portfolio/login_code.html', status=429)

        code = (request.POST.get('code') or '').strip()
        ok = False
        step = verify_totp(two_factor.secret, code, last_step=two_factor.last_step)
        if step is not None:
            two_factor.last_step = step
            two_factor.save(update_fields=['last_step'])
            ok = True
        else:
            hashed = hash_recovery_code(code)
            if hashed in (two_factor.recovery_hashes or []):
                two_factor.recovery_hashes = [h for h in two_factor.recovery_hashes if h != hashed]
                two_factor.save(update_fields=['recovery_hashes'])
                ok = True
                messages.warning(request, f'Użyto kodu zapasowego. Zostało ich {len(two_factor.recovery_hashes)}.')

        if ok:
            backend = request.session.get('pending_2fa_backend')
            next_url = request.session.get('pending_2fa_next') or 'home'
            for key in ('pending_2fa_user', 'pending_2fa_backend', 'pending_2fa_next'):
                request.session.pop(key, None)
            reset_failures(user.username, ip)
            login(request, user, backend=backend)
            request.session.set_expiry(None)
            messages.success(request, f'Witaj, {user.username}!')
            return redirect(next_url)

        register_failure(user.username, ip)
        messages.error(request, 'Nieprawidłowy kod. Sprawdź, czy zegar w telefonie jest ustawiony automatycznie.')

    return render(request, 'portfolio/login_code.html')


@login_required
def security_view(request):
    """Ustawienia bezpieczeństwa konta: włączanie/wyłączanie logowania dwuskładnikowego, kody zapasowe."""
    from .models import UserTwoFactor
    from .security import new_recovery_codes, new_secret, provisioning_uri, verify_totp

    two_factor = UserTwoFactor.objects.filter(user=request.user).first()
    recovery_codes = None

    if request.method == 'POST':
        action = request.POST.get('action')
        code = request.POST.get('code', '')

        if action == 'start':
            two_factor, _ = UserTwoFactor.objects.update_or_create(
                user=request.user, defaults={'secret': new_secret(), 'enabled': False, 'last_step': None, 'recovery_hashes': []})
        elif action == 'confirm' and two_factor and not two_factor.enabled:
            step = verify_totp(two_factor.secret, code)
            if step is None:
                messages.error(request, 'Kod się nie zgadza. Zeskanuj kod QR jeszcze raz i wpisz aktualny kod z aplikacji.')
            else:
                recovery_codes, hashes = new_recovery_codes()
                two_factor.enabled = True
                two_factor.last_step = step
                two_factor.recovery_hashes = hashes
                two_factor.save()
                messages.success(request, 'Logowanie dwuskładnikowe jest włączone. Zapisz kody zapasowe poniżej!')
        elif action == 'recovery' and two_factor and two_factor.enabled:
            if verify_totp(two_factor.secret, code) is None:
                messages.error(request, 'Aby wygenerować nowe kody zapasowe, podaj aktualny kod z aplikacji.')
            else:
                recovery_codes, hashes = new_recovery_codes()
                two_factor.recovery_hashes = hashes
                two_factor.save(update_fields=['recovery_hashes'])
                messages.success(request, 'Wygenerowano nowe kody zapasowe. Stare przestały działać.')
        elif action == 'disable' and two_factor:
            if two_factor.enabled and verify_totp(two_factor.secret, code) is None:
                messages.error(request, 'Aby wyłączyć logowanie dwuskładnikowe, podaj aktualny kod z aplikacji.')
            else:
                two_factor.delete()
                two_factor = None
                messages.info(request, 'Logowanie dwuskładnikowe zostało wyłączone.')
        if recovery_codes is None:
            return redirect('security')

    context = {'two_factor': two_factor, 'recovery_codes': recovery_codes}
    if two_factor and not two_factor.enabled:
        context['otp_uri'] = provisioning_uri(two_factor.secret, request.user.username)
        context['secret_grouped'] = ' '.join(two_factor.secret[i:i + 4] for i in range(0, len(two_factor.secret), 4))
    if two_factor and two_factor.enabled:
        context['recovery_left'] = len(two_factor.recovery_hashes or [])
    return render(request, 'portfolio/security.html', context)


def logout_view(request):
    """Wylogowanie użytkownika."""
    if request.user.is_authenticated:
        logout(request)
        messages.info(request, 'Zostałeś pomyślnie wylogowany.')
    return redirect('login')


# ==========================================
# ZARZĄDZANIE UŻYTKOWNIKAMI Z POZIOMU PANELU
# ==========================================

def _is_superuser(user):
    return user.is_authenticated and user.is_superuser


superuser_required = user_passes_test(_is_superuser, login_url='home')


@login_required
@superuser_required
def user_list_view(request):
    """Lista wszystkich użytkowników w systemie z możliwością zarządzania."""
    users = User.objects.all().order_by('-is_superuser', '-date_joined')
    return render(request, 'portfolio/user_list.html', {'users_list': users})


@login_required
@superuser_required
def user_create_view(request):
    """Dodawanie nowego użytkownika z poziomu panelu po zalogowaniu."""
    if request.method == 'POST':
        form = UserAdminCreateForm(request.POST)
        if form.is_valid():
            username = form.cleaned_data['username']
            email = form.cleaned_data.get('email', '')
            password = form.cleaned_data['password']
            is_admin = form.cleaned_data.get('is_administrator', False)

            # Tworzymy użytkownika
            new_user = User.objects.create_user(
                username=username,
                email=email,
                password=password
            )
            if is_admin:
                new_user.is_staff = True
                new_user.is_superuser = True
            else:
                new_user.is_staff = False
                new_user.is_superuser = False
            new_user.save()

            messages.success(request, f'Pomyślnie utworzono konto dla użytkownika „{username}”. Może się już zalogować do portalu!')
            return redirect('user_list')
    else:
        form = UserAdminCreateForm()

    return render(request, 'portfolio/user_form.html', {'form': form})


@login_required
@superuser_required
def user_delete_view(request, pk):
    """Usuwanie użytkownika z poziomu panelu."""
    user_to_delete = get_object_or_404(User, pk=pk)
    
    # Blokada usunięcia samego siebie
    if user_to_delete.pk == request.user.pk:
        messages.error(request, 'Nie możesz usunąć swojego własnego konta!')
        return redirect('user_list')
        
    if request.method == 'POST':
        username = user_to_delete.username
        user_to_delete.delete()
        messages.success(request, f'Użytkownik „{username}” został pomyślnie usunięty z systemu.')
        return redirect('user_list')
        
    return redirect('user_list')


@login_required
@superuser_required
def user_change_password_view(request, pk):
    """Zmiana hasła dla wskazanego użytkownika z panelu."""
    target_user = get_object_or_404(User, pk=pk)
    if request.method == 'POST':
        form = UserAdminPasswordChangeForm(request.POST, user=target_user)
        if form.is_valid():
            new_pass = form.cleaned_data['new_password']
            target_user.set_password(new_pass)
            target_user.save()
            if target_user.pk == request.user.pk:
                # Zmiana własnego hasła nie wylogowuje bieżącej sesji
                from django.contrib.auth import update_session_auth_hash
                update_session_auth_hash(request, target_user)
            messages.success(request, f'Pomyślnie zmieniono hasło dla użytkownika „{target_user.username}”.')
            return redirect('user_list')
    else:
        form = UserAdminPasswordChangeForm(user=target_user)

    return render(request, 'portfolio/user_password_form.html', {'form': form, 'target_user': target_user})


@login_required
def download_backup_zip(request):
    """Pobranie pełnej kopii zapasowej (baza, zrzut JSON, zdjęcia) — tylko administrator."""
    import tempfile
    from django.http import FileResponse
    from .backup import backup_filename, write_backup_zip

    if not request.user.is_superuser and not request.user.is_staff:
        messages.error(request, 'Tylko administrator może pobrać kopię zapasową bazy danych!')
        return redirect('home')

    # Archiwum w pliku tymczasowym (a nie w RAM), żeby duży folder media/ nie zapchał pamięci serwera
    tmp = tempfile.TemporaryFile()
    write_backup_zip(tmp, generated_by=request.user.username)
    tmp.seek(0)
    return FileResponse(tmp, as_attachment=True, filename=backup_filename(), content_type='application/zip')

