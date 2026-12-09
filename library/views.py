import json

import requests

from django.db.models import Q, Count
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.net_utils import safe_download_image, guess_image_extension
from .forms import BookForm, PorcelainForm
from .pagination import paginate
from .models import Book, Porcelain, VideoGame, DigitalGame, CATEGORY_CHOICES
from .book_services import (
    get_unified_book_data,
    download_and_save_book_cover,
    find_best_cover_for_book,
)


def _safe_filename(text, fallback='image'):
    name = ''.join(c for c in (text or '') if c.isalnum() or c in '-_')[:50]
    return name or fallback


def _attach_remote_image(field_file, url, base_name, headers=None):
    """Pobiera obraz bezpiecznie (ochrona SSRF) i zapisuje go w polu ImageField bez zapisu modelu."""
    data = safe_download_image(url, headers=headers)
    if not data:
        return False
    ext = guess_image_extension(data)
    field_file.save(f'{_safe_filename(base_name)}.{ext}', ContentFile(data), save=False)
    return True


PORCELAIN_IMAGE_FIELDS = ['signature_image', 'image_1', 'image_2', 'image_3']


def _porcelain_file_in_use(file_name, exclude_pk):
    """Sprawdza, czy plik zdjęcia jest współdzielony z innym elementem (np. po klonowaniu)."""
    q = Q()
    for f in PORCELAIN_IMAGE_FIELDS:
        q |= Q(**{f: file_name})
    return Porcelain.objects.filter(q).exclude(pk=exclude_pk).exists()


# ==========================================
# 1. PORCELANA
# ==========================================

@login_required
def porcelain_list(request):
    """Lista elementów porcelany z wyszukiwarką, filtrami i sortowaniem."""
    query = request.GET.get('q', '').strip()
    sort_by = request.GET.get('sort', 'name')
    selected_style = request.GET.get('style', '').strip()
    selected_signature = request.GET.get('signature', '').strip()
    
    items = Porcelain.objects.all()

    if query:
        items = items.filter(
            Q(name__icontains=query) |
            Q(signature__icontains=query) |
            Q(style__icontains=query)
        )

    if selected_style:
        items = items.filter(style=selected_style)

    if selected_signature:
        items = items.filter(signature=selected_signature)

    sort_mapping = {
        'name': 'name',
        '-name': '-name',
        'signature': 'signature',
        '-signature': '-signature',
        'condition': 'condition',
        '-condition': '-condition',
    }
    
    if sort_by in sort_mapping:
        items = items.order_by(sort_mapping[sort_by])

    # Optymalizacja: jedno zapytanie agregujące zamiast wielu `.count()`
    aggregates = Porcelain.objects.aggregate(
        total_collection_count=Count('id'),
        items_with_sig_photos=Count('id', filter=~Q(signature_image__isnull=True) & ~Q(signature_image__exact='')),
        cups_count=Count('id', filter=Q(name__icontains='filiżan') | Q(name__icontains='kubek')),
        saucers_count=Count('id', filter=Q(name__icontains='spodek') | Q(name__icontains='podstawek')),
        plates_count=Count('id', filter=Q(name__icontains='talerz'))
    )

    total_collection_count = aggregates['total_collection_count']
    items_with_sig_photos = aggregates['items_with_sig_photos']
    cups_count = aggregates['cups_count']
    saucers_count = aggregates['saucers_count']
    plates_count = aggregates['plates_count']

    available_styles = list(Porcelain.objects.exclude(style__isnull=True).exclude(style__exact='').values_list('style', flat=True).distinct().order_by('style'))
    available_signatures = list(Porcelain.objects.exclude(signature__isnull=True).exclude(signature__exact='').values_list('signature', flat=True).distinct().order_by('signature'))

    total_signatures_count = len(available_signatures)
    total_styles_count = len(available_styles)
    
    photo_coverage_pct = round((items_with_sig_photos / total_collection_count) * 100, 1) if total_collection_count else 0

    raw_name_stats = Porcelain.objects.values('name').annotate(count=Count('id')).order_by('-count')[:6]
    name_stats = [{'name': s['name'], 'count': s['count'], 'pct': round((s['count'] / total_collection_count) * 100, 1) if total_collection_count else 0} for s in raw_name_stats]

    raw_sig_stats = Porcelain.objects.exclude(signature__isnull=True).exclude(signature__exact='').values('signature').annotate(count=Count('id')).order_by('-count')[:6]
    signature_stats = [{'signature': s['signature'], 'count': s['count'], 'pct': round((s['count'] / total_collection_count) * 100, 1) if total_collection_count else 0} for s in raw_sig_stats]

    top_signature = signature_stats[0]['signature'] if signature_stats else '—'
    top_style_row = (
        Porcelain.objects.exclude(style__isnull=True).exclude(style__exact='')
        .values('style').annotate(count=Count('id')).order_by('-count').first()
    )
    top_style = top_style_row['style'] if top_style_row else '—'

    sets_count = min(cups_count, saucers_count)

    condition_stats = Porcelain.objects.exclude(condition__isnull=True).exclude(condition__exact='').values('condition').annotate(count=Count('id')).order_by('-count')
    
    total_count = items.count()

    page_obj = paginate(request, items)
    context = {
        'items': page_obj,
        'page_obj': page_obj,
        'name_stats': name_stats,
        'signature_stats': signature_stats,
        'condition_stats': condition_stats,
        'total_collection_count': total_collection_count,
        'total_signatures_count': total_signatures_count,
        'total_styles_count': total_styles_count,
        'items_with_sig_photos': items_with_sig_photos,
        'photo_coverage_pct': photo_coverage_pct,
        'top_signature': top_signature,
        'top_style': top_style,
        'cups_count': cups_count,
        'saucers_count': saucers_count,
        'plates_count': plates_count,
        'sets_count': sets_count,
        'total_count': total_count,
        'current_sort': sort_by,
        'available_styles': available_styles,
        'available_signatures': available_signatures,
        'selected_style': selected_style,
        'selected_signature': selected_signature,
    }
    return render(request, 'library/porcelain_list.html', context)


@login_required
def porcelain_create(request):
    """Dodawanie nowego elementu porcelany (z opcją szybkiego kopiowania ze wzorca)."""
    copy_from_id = request.GET.get('copy_from') or request.POST.get('copy_from')
    template_item = None

    if copy_from_id:
        try:
            template_item = Porcelain.objects.get(pk=copy_from_id)
        except Porcelain.DoesNotExist:
            pass

    if request.method == 'POST':
        form = PorcelainForm(request.POST, request.FILES)
        if form.is_valid():
            saved_item = form.save(commit=False)

            # Jeśli kopiowano ze wzorca i użytkownik nie wgrał nowych plików, przenosimy zdjęcia ze wzorca
            if template_item:
                if not saved_item.signature_image and template_item.signature_image:
                    saved_item.signature_image = template_item.signature_image
                if not saved_item.image_1 and template_item.image_1:
                    saved_item.image_1 = template_item.image_1
                if not saved_item.image_2 and template_item.image_2:
                    saved_item.image_2 = template_item.image_2
                if not saved_item.image_3 and template_item.image_3:
                    saved_item.image_3 = template_item.image_3

            saved_item.save()
            action = request.POST.get('action', '')

            if action == 'save_and_clone':
                messages.success(request, f'Pomyślnie zapisano „{saved_item.name}”. Formularz przygotowany do dodania kolejnego elementu z tej serii!')
                return redirect(f"{reverse('porcelain_create')}?copy_from={saved_item.pk}")
            else:
                messages.success(request, 'Pomyślnie dodano nowy element porcelany!')
                return redirect('porcelain_list')
    else:
        if template_item:
            initial_data = {
                'name': template_item.name,
                'style': template_item.style,
                'year_of_origin': template_item.year_of_origin,
                'condition': template_item.condition,
                'price': template_item.price,
            }
            form = PorcelainForm(initial=initial_data, instance=Porcelain(signature=template_item.signature))
        else:
            form = PorcelainForm(initial={k: v for k, v in request.GET.items() if k in PorcelainForm.base_fields})
        
    return render(request, 'library/porcelain_form.html', {
        'form': form, 
        'is_copied': bool(template_item),
        'template_item': template_item
    })


@login_required
def porcelain_duplicate(request, pk):
    """Szybkie powielenie (klonowanie) istniejącego elementu porcelany N razy ze wszystkimi zdjęciami i bez numerowania."""
    item = get_object_or_404(Porcelain, pk=pk)

    if request.method == 'POST':
        try:
            copies = int(request.POST.get('copies_count', 1))
        except (ValueError, TypeError):
            copies = 1

        copies = max(1, min(copies, 50)) # Limit od 1 do 50 kopii naraz

        for _ in range(copies):
            Porcelain.objects.create(
                name=item.name, # Dokładnie ta sama nazwa bez dodatkowego numerowania
                style=item.style,
                signature=item.signature,
                year_of_origin=item.year_of_origin,
                condition=item.condition,
                price=item.price,
                signature_image=item.signature_image,
                image_1=item.image_1,
                image_2=item.image_2,
                image_3=item.image_3
            )

        if copies == 1:
            messages.success(request, f'Pomyślnie skopiowano element „{item.name}” (wraz ze wszystkimi zdjęciami).')
        else:
            messages.success(request, f'Pomyślnie utworzono {copies} identycznych sztuk elementu „{item.name}” (wraz ze wszystkimi zdjęciami)!')

        return redirect('porcelain_list')

    # W przypadku GET przekierowujemy do formularza z pre-filled danymi
    return redirect(f"{reverse('porcelain_create')}?copy_from={item.pk}")


@login_required
def porcelain_edit(request, pk):
    """Edycja elementu porcelany z opcją usuwania pojedynczych zdjęć i szybkiego powielania."""
    item = get_object_or_404(Porcelain, pk=pk)

    # Usuwanie pojedynczego zdjęcia — tylko przez POST (przycisk w formularzu).
    delete_img_field = request.POST.get('delete_img') if request.method == 'POST' else None
    if delete_img_field in PORCELAIN_IMAGE_FIELDS:
        image_field = getattr(item, delete_img_field, None)
        if image_field:
            file_name = image_field.name
            # Kopie utworzone przez klonowanie współdzielą pliki — kasujemy plik z dysku
            # tylko wtedy, gdy nie używa go żaden inny element.
            if not _porcelain_file_in_use(file_name, item.pk):
                image_field.delete(save=False)
            setattr(item, delete_img_field, None)
            item.save()
            messages.success(request, 'Zdjęcie zostało pomyślnie usunięte.')
        return redirect('porcelain_edit', pk=item.pk)

    if request.method == 'POST':
        form = PorcelainForm(request.POST, request.FILES, instance=item)
        if form.is_valid():
            saved_item = form.save()
            action = request.POST.get('action', '')

            if action == 'save_and_clone':
                messages.success(request, f'Zapisano zmiany w „{saved_item.name}”. Formularz przygotowany do dodania kolejnego elementu z tej serii!')
                return redirect(f"{reverse('porcelain_create')}?copy_from={saved_item.pk}")
            else:
                messages.success(request, 'Zmiany w elemencie porcelany zostały pomyślnie zapisane.')
                return redirect('porcelain_list')
    else:
        form = PorcelainForm(instance=item)
    
    return render(request, 'library/porcelain_form.html', {'form': form, 'item': item})


@login_required
def porcelain_delete(request, pk):
    """Usuwanie elementu porcelany."""
    item = get_object_or_404(Porcelain, pk=pk)
    if request.method == 'POST':
        item.delete()
        messages.success(request, 'Element porcelany został pomyślnie usunięty z kolekcji.')
        return redirect('porcelain_list')
    
    return render(request, 'library/porcelain_confirm_delete.html', {'item': item})


# ==========================================
# 2. PŁYTY WINYLOWE
# ==========================================


# ==========================================
# 3. GRY WIDEO
# ==========================================


# ==========================================
# 4. GRY PLANSZOWE
# ==========================================


# ==========================================
# 5. KSIĄŻKI & SMART ENGINE
# ==========================================

@login_required
def book_list(request):
    """Lista książek z grupowaniem alfabetycznym, wyszukiwaniem i zaawansowanymi statystykami."""
    query = request.GET.get('q', '').strip()
    selected_category = request.GET.get('category', '').strip()
    selected_status = request.GET.get('status', '').strip()
    
    all_books = Book.objects.all()
    books = all_books.order_by('title')
    
    if query:
        books = books.filter(
            Q(title__icontains=query) |
            Q(authors__icontains=query) |
            Q(publisher__icontains=query) |
            Q(isbn__icontains=query)
        )
        
    if selected_category == '__none__':
        books = books.filter(Q(categories__isnull=True) | Q(categories__exact='') | Q(categories__iexact='brak'))
    elif selected_category:
        books = books.filter(categories__icontains=selected_category)
        
    if selected_status == 'read':
        books = books.filter(read=True)
    elif selected_status == 'unread':
        books = books.filter(read=False)

    categories_list = [choice[0] for choice in CATEGORY_CHOICES]
    
    # Optymalizacja zapytań o KPI
    aggregates = Book.objects.aggregate(
        total_collection=Count('id'),
        read_books=Count('id', filter=Q(read=True)),
        with_covers=Count('id', filter=~Q(image__isnull=True) & ~Q(image__exact=''))
    )
    
    total_collection_count = aggregates['total_collection']
    read_books_count = aggregates['read_books']
    items_with_covers = aggregates['with_covers']

    total_authors_count = all_books.exclude(authors__isnull=True).exclude(authors__exact='').values('authors').distinct().count()
    total_categories_count = all_books.exclude(categories__isnull=True).exclude(categories__exact='').values('categories').distinct().count()

    read_pct = round((read_books_count / total_collection_count) * 100, 1) if total_collection_count else 0
    photo_coverage_pct = round((items_with_covers / total_collection_count) * 100, 1) if total_collection_count else 0

    raw_cat_stats = all_books.exclude(categories__isnull=True).exclude(categories__exact='').values('categories').annotate(count=Count('id')).order_by('-count')[:6]
    category_stats = [{'category': s['categories'], 'count': s['count'], 'pct': round((s['count'] / total_collection_count) * 100, 1) if total_collection_count else 0} for s in raw_cat_stats]

    raw_author_stats = all_books.exclude(authors__isnull=True).exclude(authors__exact='').values('authors').annotate(count=Count('id')).order_by('-count')[:6]
    author_stats = [{'author': s['authors'], 'count': s['count'], 'pct': round((s['count'] / total_collection_count) * 100, 1) if total_collection_count else 0} for s in raw_author_stats]

    top_category = category_stats[0]['category'] if category_stats else '—'
    top_author = author_stats[0]['author'] if author_stats else '—'
    total_count = books.count()
    page_obj = paginate(request, books)

    # Gatunki do filtrów: pole „categories” może mieć kilka wartości po przecinku.
    genre_filters = sorted({
        part.strip()
        for value in all_books.exclude(categories__isnull=True).exclude(categories__exact='').values_list('categories', flat=True).distinct()
        for part in value.split(',') if part.strip() and part.strip().lower() != 'brak'
    }, key=str.lower)

    alphabet_groups = {}
    for book in page_obj:
        first_letter = book.title[0].upper() if book.title else '#'
        if first_letter not in alphabet_groups:
            alphabet_groups[first_letter] = []
        alphabet_groups[first_letter].append(book)
    
    grouped_books = [(letter, alphabet_groups[letter]) for letter in sorted(alphabet_groups.keys())]

    context = {
        'grouped_books': grouped_books,
        'books': page_obj,
        'page_obj': page_obj,
        'genre_filters': genre_filters,
        'search_query': query,
        'total_count': total_count,
        'total_collection_count': total_collection_count,
        'total_authors_count': total_authors_count,
        'total_categories_count': total_categories_count,
        'read_books_count': read_books_count,
        'read_pct': read_pct,
        'items_with_covers': items_with_covers,
        'photo_coverage_pct': photo_coverage_pct,
        'category_stats': category_stats,
        'author_stats': author_stats,
        'top_category': top_category,
        'top_author': top_author,
        'categories_list': categories_list,
        'selected_category': selected_category,
        'selected_status': selected_status,
    }
    return render(request, 'library/book_list.html', context)


@login_required
def book_detail(request, pk):
    """Szczegółowe informacje o książce."""
    book = get_object_or_404(Book, pk=pk)
    return render(request, 'library/book_detail.html', {'book': book})


@login_required
def book_create(request):
    """Dodawanie nowej książki z inteligentnym pobieraniem okładki."""
    if request.method == 'POST':
        form = BookForm(request.POST, request.FILES)
        image_url = request.POST.get('cover_url', '').strip()
        
        if form.is_valid():
            isbn_val = form.cleaned_data.get('isbn')
            
            existing_book = Book.objects.filter(isbn=isbn_val).first() if isbn_val else None
                
            if existing_book:
                existing_book.number_of_copies = (existing_book.number_of_copies or 1) + 1
                existing_book.save()
                messages.success(request, f"Książka '{existing_book.title}' już była w bazie. Zwiększono liczbę egzemplarzy do {existing_book.number_of_copies}!")
                return redirect('book_list')
            else:
                book = form.save()
                
                # Jeśli użytkownik nie wgrał ręcznie pliku, a mamy link do okładki -> pobierz ją
                if image_url and not request.FILES.get('image'):
                    download_and_save_book_cover(book, image_url)
                
                messages.success(request, f"Książka '{book.title}' została pomyślnie dodana!")
                return redirect('book_list')
    else:
        # Wstępne wartości z adresu (lista życzeń, skrót „Skanuj książkę” z ekranu głównego telefonu)
        form = BookForm(initial={k: v for k, v in request.GET.items() if k in BookForm.base_fields})
        image_url = ''

    from . import duplicates
    return render(request, 'library/book_form.html', {
        'form': form, 'cover_url': image_url, 'duplicates': duplicates.find_for_form('book', form),
    })


@login_required
def book_edit(request, pk):
    """Edycja książki z możliwością aktualizacji okładki po linku."""
    book = get_object_or_404(Book, pk=pk)
    if request.method == 'POST':
        form = BookForm(request.POST, request.FILES, instance=book)
        image_url = request.POST.get('cover_url', '').strip()
        
        if form.is_valid():
            book = form.save()

            current_url = book.image.url if book.image else ''
            if image_url.startswith(('http://', 'https://')) and image_url != current_url and not request.FILES.get('image'):
                download_and_save_book_cover(book, image_url)

            messages.success(request, 'Zaktualizowano dane książki.')
            return redirect('book_detail', pk=book.pk)
    else:
        form = BookForm(instance=book)
        # Pole cover_url służy tylko do NOWEJ okładki z API — istniejąca jest pokazywana z form.instance.image
        image_url = ''
    
    return render(request, 'library/book_form.html', {'form': form, 'cover_url': image_url, 'book': book})


@login_required
def book_delete(request, pk):
    """Usuwanie książki."""
    book = get_object_or_404(Book, pk=pk)
    if request.method == 'POST':
        title = book.title
        book.delete()
        messages.success(request, f'Książka „{title}” została pomyślnie usunięta z bazy.')
        return redirect('book_list')
    return redirect('book_detail', pk=pk)


@login_required
def book_import_csv(request):
    """
    Import książek z pliku CSV.
    Logika wydzielona do library/import_services.py.
    """
    if request.method == 'POST':
        if 'csv_file' not in request.FILES:
            messages.error(request, 'Nie wybrano pliku CSV.')
            return redirect('book_list')
            
        csv_file = request.FILES['csv_file']
        
        from .import_services import process_csv_import
        imported_count, covers_count, error = process_csv_import(csv_file)
        
        if error:
            if "pusty" in error:
                messages.warning(request, error)
            else:
                messages.error(request, f"Błąd podczas importu CSV: {error}")
        else:
            messages.success(request, f"Sukces! Zaimportowano {imported_count} pozycji (pomyślnie pobrano {covers_count} okładek).")
            
        return redirect('book_list')

    return render(request, 'library/book_import.html')


@login_required
def fetch_book_data(request, isbn):
    """Nowy, zunifikowany endpoint pobierania metadanych i okładek z wielu źródeł."""
    data = get_unified_book_data(isbn)
    if data and (data.get('title') or data.get('cover_url')):
        return JsonResponse(data)
    
    return JsonResponse({'error': 'Nie znaleziono książki w bazach zewnętrznych.'}, status=404)


FIX_COVERS_TIME_BUDGET = 20  # sekund na jedno kliknięcie (limit czasu żądania na serwerze to zwykle 30 s)


@login_required
@require_POST
def fix_missing_covers(request):
    """
    Szuka okładek dla książek bez okładki (e-ISBN, Google Books, Open Library — równolegle, po 3 książki naraz).
    Działa najwyżej ok. 20 sekund na kliknięcie. Książki, dla których okładki nie znaleziono,
    są zapamiętywane w sesji i pomijane przy kolejnych uruchomieniach.
    """
    import time
    from concurrent.futures import ThreadPoolExecutor

    tried = set(request.session.get('cover_tried_ids', []))
    queue = list(
        Book.objects.filter(Q(image='') | Q(image__isnull=True)).exclude(pk__in=tried).order_by('pk')
    )
    started = time.monotonic()
    fixed_count = checked = 0

    def work(book):
        url = find_best_cover_for_book(isbn=book.isbn, title=book.title, authors=book.authors)
        return book, url

    with ThreadPoolExecutor(max_workers=3) as pool:
        idx = 0
        while idx < len(queue) and time.monotonic() - started < FIX_COVERS_TIME_BUDGET:
            batch = queue[idx:idx + 3]
            idx += len(batch)
            for book, url in pool.map(work, batch):
                checked += 1
                if url and download_and_save_book_cover(book, url):
                    fixed_count += 1
                else:
                    tried.add(book.pk)

    request.session['cover_tried_ids'] = sorted(tried)
    left = len(queue) - checked
    msg = f"Sprawdzono {checked} książek, dodano okładki dla {fixed_count}."
    if left > 0:
        msg += f" Zostało jeszcze {left} do sprawdzenia — kliknij ponownie, aby kontynuować."
    elif tried:
        msg += f" Dla {len(tried)} książek nie znaleziono okładki w bazach — możesz zrobić zdjęcie okładki w edycji książki."
    messages.success(request, msg)
    return redirect('book_list')


@login_required
@require_POST
def fix_all_covers(request):
    """Alias do fix_missing_covers."""
    return fix_missing_covers(request)


@login_required
def book_update_progress(request, pk):
    """Aktualizacja liczby przeczytanych stron z poziomu karty szczegółów."""
    book = get_object_or_404(Book, pk=pk)
    if request.method == 'POST':
        pages_read_str = request.POST.get('pages_read')
        
        if pages_read_str and pages_read_str.isdigit():
            try:
                pages_read = int(pages_read_str)
                if book.page_count and pages_read > book.page_count:
                    pages_read = book.page_count
                if pages_read < 0:
                    pages_read = 0
                
                book.pages_read = pages_read
                book.read = bool(book.page_count and pages_read >= book.page_count)
                book.save()
                messages.success(request, 'Postęp czytania został zaktualizowany.')
            except ValueError:
                pass
                
    return redirect('book_detail', pk=book.pk)


@login_required
def book_bulk_update(request):
    """Masowa aktualizacja kategorii lub statusu przeczytania dla zaznaczonych książek."""
    if request.method == 'POST':
        selected_ids = request.POST.get('selected_books', '')
        new_category = request.POST.get('new_category', '').strip()
        action_type = request.POST.get('action_type', '')
        
        if not selected_ids:
            messages.warning(request, "Nie wybrano żadnych książek.")
            return redirect('book_list')
            
        id_list = [int(pk) for pk in selected_ids.split(',') if pk.isdigit()]
        books = Book.objects.filter(pk__in=id_list)
        
        if action_type == 'category':
            for book in books:
                if new_category:
                    current_cats = [c.strip() for c in book.categories.split(',')] if book.categories else []
                    if new_category not in current_cats:
                        current_cats.append(new_category)
                        book.categories = ", ".join(current_cats)
                        book.save()
            messages.success(request, f"Pomyślnie zaktualizowano kategorię dla {books.count()} książek!")
            
        elif action_type == 'read_status':
            status_val = request.POST.get('status_val') == 'true'
            books.update(read=status_val)
            messages.success(request, f"Zmieniono status przeczytania dla {books.count()} książek!")
            
    return redirect('book_list')


@login_required
def toggle_book_read(request, pk):
    """Szybka zmiana statusu przeczytania przez AJAX."""
    if request.method == 'POST':
        try:
            book = Book.objects.get(pk=pk)
            book.read = not book.read
            book.save()
            return JsonResponse({'success': True, 'is_read': book.read})
        except Book.DoesNotExist:
            return JsonResponse({'success': False, 'error': 'Książka nie istnieje'}, status=404)
    return JsonResponse({'success': False, 'error': 'Invalid method'}, status=405)


# ==========================================
# 6. KONSOLE I AKCESORIA
# ==========================================


# ==========================================
# 7. INNE ANTYKI
# ==========================================


# ==========================================
# 8. GRY CYFROWE
# ==========================================


# =======================================================
# STEAM MASS IMPORT
# =======================================================

@login_required
def steam_fetch_games(request):
    steam_id = request.GET.get('steam_id', '').strip()
    api_key = request.GET.get('api_key', '').strip()
    
    if not steam_id or not api_key:
        return JsonResponse({'error': 'Missing API Key or ID'}, status=400)
        
    is_steam_id64 = steam_id.isdigit() and len(steam_id) == 17 and steam_id.startswith('7656')
    
    if not is_steam_id64:
        vanity_url = f'https://api.steampowered.com/ISteamUser/ResolveVanityURL/v0001/?key={api_key}&vanityurl={steam_id}'
        try:
            r = requests.get(vanity_url, timeout=10)
            if r.status_code != 200:
                return JsonResponse({'error': f'Steam API odrzuciło żądanie (Vanity). Status: {r.status_code}'}, status=400)
            data = r.json()
            if data.get('response', {}).get('success') == 1:
                steam_id = data['response']['steamid']
            else:
                return JsonResponse({'error': 'Nie znaleziono profilu Steam o tej nazwie'}, status=400)
        except Exception as e:
            return JsonResponse({'error': f'Błąd przy sprawdzaniu nazwy: {str(e)}'}, status=500)
            
    owned_games_url = f'https://api.steampowered.com/IPlayerService/GetOwnedGames/v0001/?key={api_key}&steamid={steam_id}&include_appinfo=1&include_played_free_games=1'
    try:
        r = requests.get(owned_games_url, timeout=15)
        if r.status_code != 200:
            return JsonResponse({'error': f'Steam API zwróciło błąd. Status: {r.status_code}'}, status=400)
        data = r.json()
        games = data.get('response', {}).get('games', [])
        if not games:
            return JsonResponse({'games': []})
            
        existing_titles = set(DigitalGame.objects.filter(platform='Steam').values_list('title', flat=True))
        
        results = []
        for g in games:
            name = g.get('name', 'Unknown')
            if name not in existing_titles:
                results.append({
                    'appid': g.get('appid'),
                    'name': name
                })
        return JsonResponse({'games': results})
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

@login_required
@require_POST
def steam_import_game(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST only'}, status=400)
    try:
        data = json.loads(request.body)
        appid = data.get('appid')
        name = data.get('name')
        
        if not appid or not name:
            return JsonResponse({'error': 'Missing data'}, status=400)
            
        if DigitalGame.objects.filter(platform='Steam', title=name).exists():
            return JsonResponse({'status': 'skipped'})
            
        game = DigitalGame(
            title=name,
            platform='Steam',
            is_finished=False
        )
        
        appid = _safe_filename(str(appid), 'app')
        base = f'https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{appid}'
        if not _attach_remote_image(game.cover_image, f'{base}/library_600x900.jpg', f'steam_{appid}'):
            _attach_remote_image(game.cover_image, f'{base}/header.jpg', f'steam_{appid}_header')
            
        game.save()
        return JsonResponse({'status': 'ok'})
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@login_required
@require_POST
def heroic_import(request):
    """Import gier Epic Games lub GOG z pliku JSON z Heroic Games Launcher."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST only'}, status=400)
    try:
        data = json.loads(request.body)
        app_name = data.get('app_name', '')
        title = data.get('title', '').strip()
        cover_url = data.get('cover_url', '').strip()
        platform = data.get('platform', 'Epic Games')  # 'Epic Games' lub 'GOG'

        if not title:
            return JsonResponse({'error': 'Missing title'}, status=400)

        existing_game = DigitalGame.objects.filter(platform=platform, title=title).first()

        # If game already exists and has a cover, skip
        if existing_game and existing_game.cover_image:
            return JsonResponse({'status': 'skipped'})

        # Determine target game object
        game = existing_game if existing_game else DigitalGame(
            title=title,
            platform=platform,
            is_finished=False
        )

        if cover_url:
            prefix = 'epic' if platform == 'Epic Games' else 'gog'
            referer = 'https://store.epicgames.com/' if platform == 'Epic Games' else 'https://www.gog.com/'
            safe_name = _safe_filename(app_name) if app_name else _safe_filename(title)
            _attach_remote_image(game.cover_image, cover_url, f'{prefix}_{safe_name}',
                                 headers={'Referer': referer, 'Accept-Language': 'en-US,en;q=0.9,pl;q=0.8'})

        game.save()
        return JsonResponse({'status': 'ok'})
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@login_required
@require_POST
def digital_game_bulk_delete(request):
    """Masowe usuwanie gier cyfrowych po liście ID."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST only'}, status=400)
    try:
        data = json.loads(request.body)
        ids = data.get('ids', [])
        if not ids:
            return JsonResponse({'error': 'No IDs provided'}, status=400)
        ids = [int(i) for i in ids if str(i).isdigit()]
        deleted_count, _ = DigitalGame.objects.filter(pk__in=ids).delete()
        return JsonResponse({'deleted': deleted_count})
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@login_required
@require_POST
def libib_import_game(request):
    """Import pojedynczej gry z Libib (HTML scraper) do VideoGame lub DigitalGame."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST only'}, status=400)
    try:
        data = json.loads(request.body)
        title = data.get('title', '').strip()
        platform = data.get('platform', '').strip() or 'Inna'
        cover_url = data.get('cover_url', '').strip()
        target = data.get('target', 'videogame')  # 'videogame' (fizyczna) lub 'digitalgame' (cyfrowa)

        if not title:
            return JsonResponse({'error': 'Missing title'}, status=400)

        # Usunięcie zbędnych sufiksów z Libib
        clean_title = title
        for suffix in [' Standard Edition', ' Standard', ' EU Version', ' Region Free', ' Edition', ' (Renewed)', ' (Certified Refurbished)']:
            if clean_title.endswith(suffix):
                clean_title = clean_title[:-len(suffix)].strip()

        # Usunięcie ewentualnych formatowań markdown w URL okładki
        if '[' in cover_url:
            cover_url = cover_url.replace('[', '').replace(']', '').split('(')[-1].replace(')', '').strip()
        if 'missing.png' in cover_url:
            cover_url = ''

        if target == 'digitalgame':
            existing = DigitalGame.objects.filter(platform=platform, title=clean_title).first()
            game = existing if existing else DigitalGame(title=clean_title, platform=platform, is_finished=False)
        else:
            existing = VideoGame.objects.filter(platform=platform, title=clean_title).first()
            game = existing if existing else VideoGame(title=clean_title, platform=platform)

        # Jeśli gra już istnieje i ma okładkę, pomijamy
        if existing and existing.cover_image:
            return JsonResponse({'status': 'skipped'})

        # Pobieranie okładki
        if cover_url and cover_url.startswith('http'):
            _attach_remote_image(game.cover_image, cover_url, f'libib_{_safe_filename(clean_title, "game")}',
                                 headers={'Referer': 'https://www.libib.com/'})

        game.save()
        return JsonResponse({'status': 'ok'})
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@login_required
@require_POST
def video_game_bulk_delete(request):
    """Masowe usuwanie fizycznych gier wideo po liście ID."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST only'}, status=400)
    try:
        data = json.loads(request.body)
        ids = data.get('ids', [])
        if not ids:
            return JsonResponse({'error': 'No IDs provided'}, status=400)
        ids = [int(i) for i in ids if str(i).isdigit()]
        deleted_count, _ = VideoGame.objects.filter(pk__in=ids).delete()
        return JsonResponse({'deleted': deleted_count})
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

# ==========================================
# KOLEKCJE OBSŁUGIWANE PRZEZ WSPÓLNY MECHANIZM (collection_views.py)
# ==========================================
from .collection_views import create_view, delete_view, edit_view, list_view  # noqa: E402

vinyl_list = list_view('vinyl')
vinyl_create = create_view('vinyl')
vinyl_edit = edit_view('vinyl')
vinyl_delete = delete_view('vinyl')
video_game_list = list_view('videogame')
video_game_create = create_view('videogame')
video_game_edit = edit_view('videogame')
video_game_delete = delete_view('videogame')
board_game_list = list_view('boardgame')
board_game_create = create_view('boardgame')
board_game_edit = edit_view('boardgame')
board_game_delete = delete_view('boardgame')
console_list = list_view('console')
console_create = create_view('console')
console_update = edit_view('console')
console_delete = delete_view('console')
antique_list = list_view('antique')
antique_create = create_view('antique')
antique_update = edit_view('antique')
antique_delete = delete_view('antique')
digital_game_list = list_view('digital')
digital_game_create = create_view('digital')
digital_game_edit = edit_view('digital')
digital_game_delete = delete_view('digital')
