import csv
import json
from decimal import Decimal, InvalidOperation
from datetime import datetime, date, timedelta

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_POST
from django.db.models import Sum, Q
from django.core.paginator import Paginator
from django.utils import timezone
from django.urls import reverse

from core.net_utils import safe_next_url, safe_int

from .models import (
    Account, Category, Transaction, MonthlyBudget,
    RecurringPayment, PlannedExpense, PlannedIncome
)
from . import services
from .forms import (
    TransactionForm, AccountForm, CategoryForm,
    MonthlyBudgetForm, RecurringPaymentForm, PlannedExpenseForm,
    PlannedIncomeForm
)


POLISH_MONTHS = [
    (1, 'Styczeń'), (2, 'Luty'), (3, 'Marzec'), (4, 'Kwiecień'),
    (5, 'Maj'), (6, 'Czerwiec'), (7, 'Lipiec'), (8, 'Sierpień'),
    (9, 'Wrzesień'), (10, 'Październik'), (11, 'Listopad'), (12, 'Grudzień')
]


@login_required
def budget_dashboard(request):
    today = timezone.now().date()
    
    # Pobieranie wybranego miesiąca i roku
    try:
        current_year = safe_int(request.GET.get('year'), today.year, 1900, 2200)
        current_month = safe_int(request.GET.get('month'), today.month, 1, 12)
        if current_month < 1 or current_month > 12:
            current_month = today.month
    except (ValueError, TypeError):
        current_year = today.year
        current_month = today.month

    selected_date = date(current_year, current_month, 1)

    # 1. Nawigacja miesięcy: Poprzedni, Następny oraz 6 najbliższych miesięcy
    if current_month == 1:
        prev_year = current_year - 1
        prev_month = 12
    else:
        prev_year = current_year
        prev_month = current_month - 1

    if current_month == 12:
        next_year = current_year + 1
        next_month = 1
    else:
        next_year = current_year
        next_month = current_month + 1

    # Szybkie skróty do miesięcy (np. od bieżącego do +5 miesięcy)
    month_tabs = []
    for i in range(-1, 6):
        tot_m = today.year * 12 + (today.month - 1) + i
        y = tot_m // 12
        m = (tot_m % 12) + 1
        m_name = dict(POLISH_MONTHS).get(m, '')
        month_tabs.append({
            'year': y,
            'month': m,
            'name': m_name,
            'short_name': m_name[:3],
            'is_selected': (y == current_year and m == current_month),
            'is_current': (y == today.year and m == today.month),
        })

    ensure_default_accounts()
    all_active_accounts = Account.objects.filter(is_active=True)
    total_wealth = sum(a.current_balance for a in all_active_accounts)

    # 2. PLANOWANE PENSJE & PRZYCHODY (W wybranym miesiącu)
    planned_incomes = PlannedIncome.objects.filter(year=current_year, month=current_month).select_related('target_account')
    total_planned_income = sum(pi.amount for pi in planned_incomes)
    received_planned_income = sum(pi.amount for pi in planned_incomes if pi.is_received)

    # Rzeczywiste zaksięgowane przychody z transakcji w tym miesiącu
    actual_incomes = Transaction.objects.filter(
        transaction_type='income',
        date__year=current_year,
        date__month=current_month
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')

    # 3. PLANOWANE WYDATKI NA KATEGORIE (Budżet miesięczny)
    budget_items, total_planned_expense, _categorized_spent = get_effective_budget_items(current_year, current_month)
    # Rzeczywiste wydatki liczymy ze WSZYSTKICH transakcji (także bez kategorii, np. po imporcie CSV)
    total_actual_spent = Transaction.objects.filter(
        transaction_type='expense',
        date__year=current_year,
        date__month=current_month
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    uncategorized_spent = total_actual_spent - _categorized_spent

    # 4. BILANS & WSKAŹNIKI FINANSOWE
    # Planowany bilans = Planowane pensje - Planowane wydatki na kategorie
    planned_balance = total_planned_income - total_planned_expense
    
    # Rzeczywisty bilans = Faktyczne przychody - Faktyczne wydatki
    actual_balance = actual_incomes - total_actual_spent
    
    # Procent wykonania budżetu wydatków
    execution_percentage = 0.0
    if total_planned_expense > 0:
        execution_percentage = min(100.0, float((total_actual_spent / total_planned_expense) * 100))

    # Procent wpłyniętych pensji
    income_received_percentage = 0.0
    if total_planned_income > 0:
        income_received_percentage = min(100.0, float((received_planned_income / total_planned_income) * 100))

    # 5. PLANOWANE ZAKUPY & CELE (Wishlist)
    planned_expenses = PlannedExpense.objects.filter(status='planned').select_related('category', 'target_account')[:6]
    total_wishlist_cost = PlannedExpense.objects.filter(status='planned').aggregate(total=Sum('estimated_amount'))['total'] or Decimal('0.00')

    # 6. PŁATNOŚCI STAŁE & RATY
    recurring_items = recurring_items_for_month(
        RecurringPayment.objects.filter(is_active=True), current_year, current_month, only_due=True)
    recurring_due_total = sum((i['obj'].amount for i in recurring_items), Decimal('0.00'))
    recurring_paid_total = sum((i['paid_amount'] for i in recurring_items if i['is_paid']), Decimal('0.00'))

    # 7. OSTATNIE TRANSAKCJE W TYM MIESIĄCU
    recent_transactions = Transaction.objects.filter(
        date__year=current_year,
        date__month=current_month
    ).select_related('account', 'destination_account', 'category')[:6]

    # Formularze
    income_form = PlannedIncomeForm(initial={'year': current_year, 'month': current_month})
    quick_tx_form = TransactionForm(initial={'date': today})
    category_form = CategoryForm()
    planned_expense_form = PlannedExpenseForm()

    context = {
        'current_year': current_year,
        'current_month': current_month,
        'month_name': dict(POLISH_MONTHS).get(current_month, ''),
        'polish_months': POLISH_MONTHS,
        'prev_year': prev_year,
        'prev_month': prev_month,
        'next_year': next_year,
        'next_month': next_month,
        'month_tabs': month_tabs,
        
        # Pensje / Przychody
        'planned_incomes': planned_incomes,
        'total_planned_income': total_planned_income,
        'received_planned_income': received_planned_income,
        'pending_planned_income': total_planned_income - received_planned_income,
        'actual_incomes': actual_incomes,
        'income_received_percentage': income_received_percentage,
        'income_form': income_form,

        # Kategorie / Limity
        'budget_items': budget_items,
        'total_planned_expense': total_planned_expense,
        'total_actual_spent': total_actual_spent,
        'uncategorized_spent': uncategorized_spent,
        'budget_remaining': total_planned_expense - total_actual_spent,
        'execution_percentage': execution_percentage,
        'category_form': category_form,

        # Bilans
        'planned_balance': planned_balance,
        'actual_balance': actual_balance,

        # Wishlist & Inne
        'planned_expenses': planned_expenses,
        'total_wishlist_cost': total_wishlist_cost,
        'planned_expense_form': planned_expense_form,
        'recurring_items': recurring_items,
        'recurring_due_total': recurring_due_total,
        'recurring_paid_total': recurring_paid_total,
        'recurring_unpaid_total': recurring_due_total - recurring_paid_total,
        'recent_transactions': recent_transactions,
        'quick_tx_form': quick_tx_form,
        'accounts': all_active_accounts,
        'total_wealth': total_wealth,
    }
    return render(request, 'budget/dashboard.html', context)


@login_required
def transaction_list(request):
    transactions = Transaction.objects.select_related('account', 'destination_account', 'category')

    # Filtrowanie po profilu właściciela
    owner = request.GET.get('owner')
    if owner and owner != 'all':
        transactions = transactions.filter(Q(account__owner=owner) | Q(destination_account__owner=owner))

    # Filtrowanie po typie
    t_type = request.GET.get('type')
    if t_type in ('expense', 'income', 'transfer'):
        transactions = transactions.filter(transaction_type=t_type)

    account_id = request.GET.get('account')
    if account_id:
        transactions = transactions.filter(Q(account_id=account_id) | Q(destination_account_id=account_id))

    category_id = request.GET.get('category')
    if category_id:
        transactions = transactions.filter(category_id=category_id)

    month = request.GET.get('month')
    year = request.GET.get('year')
    if month and year:
        try:
            transactions = transactions.filter(date__year=int(year), date__month=int(month))
        except ValueError:
            pass
    elif year:
        try:
            transactions = transactions.filter(date__year=int(year))
        except ValueError:
            pass

    q = request.GET.get('q', '').strip()
    if q:
        transactions = transactions.filter(
            Q(title__icontains=q) | Q(notes__icontains=q)
        )

    # Eksport CSV
    if request.GET.get('export') == 'csv':
        response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
        response['Content-Disposition'] = f'attachment; filename="transakcje_{timezone.now().strftime("%Y%m%d_%H%M")}.csv"'
        writer = csv.writer(response, delimiter=';')
        writer.writerow(['Data', 'Typ', 'Właściciel / Profil', 'Tytuł', 'Kwota (PLN)', 'Konto', 'Konto docelowe', 'Kategoria', 'Notatki'])
        
        for t in transactions:
            writer.writerow([
                t.date.strftime('%Y-%m-%d'),
                t.get_transaction_type_display(),
                t.account.get_owner_display() if t.account else '',
                t.title,
                f"{t.amount:.2f}",
                t.account.name if t.account else '',
                t.destination_account.name if t.destination_account else '',
                t.category.name if t.category else '',
                t.notes or ''
            ])
        return response

    # Statystyki przefiltrowanych
    total_income = transactions.filter(transaction_type='income').aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    total_expense = transactions.filter(transaction_type='expense').aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    net_total = total_income - total_expense

    # Paginacja
    paginator = Paginator(transactions, 25)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    accounts = Account.objects.all()
    categories = Category.objects.all()

    context = {
        'page_obj': page_obj,
        'total_income': total_income,
        'total_expense': total_expense,
        'net_total': net_total,
        'accounts': accounts,
        'categories': categories,
        'selected_owner': owner,
        'selected_type': t_type,
        'selected_account': account_id,
        'selected_category': category_id,
        'selected_month': month,
        'selected_year': year,
        'search_query': q,
        'polish_months': POLISH_MONTHS,
    }
    return render(request, 'budget/transaction_list.html', context)


@login_required
def transaction_create(request):
    if request.method == 'POST':
        form = TransactionForm(request.POST, request.FILES)
        if form.is_valid():
            tx = form.save()
            messages.success(request, f'Dodano transakcję: {tx.title} ({tx.amount:,.2f} PLN)')
            return redirect(safe_next_url(request, reverse('budget_dashboard')))
        else:
            messages.error(request, 'Wystąpił błąd formularza. Sprawdź poprawność wpisanych danych.')
    else:
        initial = {'date': timezone.now().date()}
        if request.GET.get('type'):
            initial['transaction_type'] = request.GET.get('type')
        if request.GET.get('account'):
            initial['account'] = request.GET.get('account')
        if request.GET.get('category'):
            initial['category'] = request.GET.get('category')
        form = TransactionForm(initial=initial)

    return render(request, 'budget/transaction_form.html', {'form': form, 'title': 'Nowa transakcja'})


@login_required
def transaction_edit(request, pk):
    tx = get_object_or_404(Transaction, pk=pk)
    if request.method == 'POST':
        form = TransactionForm(request.POST, request.FILES, instance=tx)
        if form.is_valid():
            form.save()
            messages.success(request, f'Zaktualizowano transakcję: {tx.title}')
            return redirect('transaction_list')
    else:
        form = TransactionForm(instance=tx)

    return render(request, 'budget/transaction_form.html', {'form': form, 'title': f'Edycja: {tx.title}', 'tx': tx})


@login_required
@require_POST
def transaction_delete(request, pk):
    tx = get_object_or_404(Transaction, pk=pk)
    title = tx.title
    tx.delete()
    messages.info(request, f'Usunięto transakcję: {title}')
    return redirect(safe_next_url(request, reverse('transaction_list')))


# ==========================================
# KONTA I PORTFELE
# ==========================================

@login_required
def account_list(request):
    accounts = Account.objects.all()
    total_wealth = sum(acc.current_balance for acc in accounts if acc.is_active)
    form = AccountForm()

    return render(request, 'budget/account_list.html', {
        'accounts': accounts,
        'total_wealth': total_wealth,
        'form': form
    })


@login_required
def account_create(request):
    if request.method == 'POST':
        form = AccountForm(request.POST)
        if form.is_valid():
            acc = form.save()
            messages.success(request, f'Utworzono konto: {acc.name}')
            return redirect('account_list')
    else:
        form = AccountForm()
    return render(request, 'budget/account_form.html', {'form': form, 'title': 'Nowe konto'})


@login_required
def account_edit(request, pk):
    acc = get_object_or_404(Account, pk=pk)
    if request.method == 'POST':
        form = AccountForm(request.POST, instance=acc)
        if form.is_valid():
            form.save()
            messages.success(request, f'Zaktualizowano konto: {acc.name}')
            return redirect('account_list')
    else:
        form = AccountForm(instance=acc)
    return render(request, 'budget/account_form.html', {'form': form, 'title': f'Edycja konta: {acc.name}', 'account': acc})


@login_required
@require_POST
def account_delete(request, pk):
    acc = get_object_or_404(Account, pk=pk)
    if acc.transactions.exists() or acc.incoming_transfers.exists():
        messages.error(request, f'Nie można usunąć konta "{acc.name}", ponieważ są do niego przypisane transakcje. Możesz je dezaktywować.')
    else:
        acc.delete()
        messages.success(request, f'Usunięto konto: {acc.name}')
    return redirect('account_list')


# ==========================================
def get_effective_budget_items(year, month):
    """
    Pobiera limity dla wszystkich kategorii wydatków na dany miesiąc.
    Jeśli dla danego miesiąca nie ma wpisu MonthlyBudget, dziedziczy limit
    z default_budget_limit kategorii lub z ostatniego skonfigurowanego miesiąca.
    """
    categories = Category.objects.filter(category_type='expense').order_by('order', 'name')
    explicit_budgets = {b.category_id: b for b in MonthlyBudget.objects.filter(year=year, month=month)}

    budget_items = []
    total_budget_limit = Decimal('0.00')
    total_budget_spent = Decimal('0.00')

    for cat in categories:
        explicit_b = explicit_budgets.get(cat.id)
        is_custom_month = False
        budget_pk = None

        if explicit_b:
            amount_limit = explicit_b.amount_limit
            is_custom_month = True
            budget_pk = explicit_b.pk
        elif cat.default_budget_limit > 0:
            amount_limit = cat.default_budget_limit
        else:
            # Szukamy ostatniego znanego limitu z przeszłości
            past_b = MonthlyBudget.objects.filter(
                category=cat,
                year__lte=year
            ).exclude(year=year, month__gt=month).order_by('-year', '-month').first()
            if past_b and past_b.amount_limit > 0:
                amount_limit = past_b.amount_limit
            else:
                amount_limit = Decimal('0.00')

        spent = Transaction.objects.filter(
            category=cat,
            transaction_type='expense',
            date__year=year,
            date__month=month
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')

        if amount_limit > 0 or spent > 0:
            total_budget_limit += amount_limit
            total_budget_spent += spent
            percentage = 0.0
            if amount_limit > 0:
                percentage = min(100.0, float((spent / amount_limit) * 100))

            budget_items.append({
                'category': cat,
                'category_id': cat.id,
                'limit': amount_limit,
                'spent': spent,
                'percentage': percentage,
                'remaining': amount_limit - spent,
                'is_exceeded': spent > amount_limit,
                'is_custom_month': is_custom_month,
                'budget_pk': budget_pk,
            })

    return budget_items, total_budget_limit, total_budget_spent


# ==========================================
# USTAWIENIA, LIMITY BUDŻETOWE & PŁATNOŚCI STAŁE
# ==========================================

def recurring_items_for_month(queryset, year, month, only_due=False):
    """Płatności cykliczne z ich stanem w danym miesiącu (termin, opłacenie, raty)."""
    items = []
    payments = queryset.select_related('category', 'account').prefetch_related('occurrences')
    for rec in payments:
        is_due = rec.is_due_in_month(year, month)
        if only_due and not is_due:
            continue
        occurrence = rec.occurrence_for(year, month)
        is_paid = rec.is_paid_in_month(year, month)
        next_due = None if is_due else rec.next_due_month(year, month)
        items.append({
            'obj': rec,
            'is_due': is_due,
            'is_paid': is_paid,
            'paid_amount': occurrence.amount if occurrence else rec.amount,
            'paid_date': occurrence.paid_date if occurrence else (rec.last_paid_date if is_paid else None),
            'next_due': date(next_due[0], next_due[1], 1) if next_due else None,
            'is_finished': not is_due and next_due is None,
            'history': list(rec.occurrences.all())[:6],
            'remaining_installments': rec.get_remaining_installments(year, month),
            'remaining_amount': rec.get_remaining_amount(year, month),
            'progress_percentage': rec.get_progress_percentage(year, month),
        })
    return items


@login_required
def budget_settings(request):
    today = timezone.now().date()
    current_year = safe_int(request.GET.get('year'), today.year, 1900, 2200)
    current_month = safe_int(request.GET.get('month'), today.month, 1, 12)

    categories_expense = Category.objects.filter(category_type='expense')
    categories_income = Category.objects.filter(category_type='income')
    
    budget_items, total_budget_limit, total_budget_spent = get_effective_budget_items(current_year, current_month)
    recurring_items = recurring_items_for_month(RecurringPayment.objects.all(), current_year, current_month)

    category_form = CategoryForm()
    budget_form = MonthlyBudgetForm(initial={'year': current_year, 'month': current_month})
    recurring_form = RecurringPaymentForm()

    context = {
        'categories_expense': categories_expense,
        'categories_income': categories_income,
        'budget_items': budget_items,
        'total_budget_limit': total_budget_limit,
        'total_budget_spent': total_budget_spent,
        'recurring_items': recurring_items,
        'current_year': current_year,
        'current_month': current_month,
        'month_name': dict(POLISH_MONTHS).get(current_month, ''),
        'polish_months': POLISH_MONTHS,
        'category_form': category_form,
        'budget_form': budget_form,
        'recurring_form': recurring_form,
    }
    return render(request, 'budget/budget_settings.html', context)


@login_required
@require_POST
def category_create(request):
    form = CategoryForm(request.POST)
    if form.is_valid():
        cat = form.save()
        messages.success(request, f'Dodano kategorię: {cat.name}')
    else:
        err_list = [f"{field}: {errs[0]}" if field != '__all__' else errs[0] for field, errs in form.errors.items()]
        messages.error(request, f'Błąd podczas tworzenia kategorii: {", ".join(err_list)}')
    return redirect('/budzet/ustawienia/?tab=categories')


@login_required
@require_POST
def category_delete(request, pk):
    cat = get_object_or_404(Category, pk=pk)
    name = cat.name
    cat.delete()
    messages.info(request, f'Usunięto kategorię: {name}')
    return redirect('/budzet/ustawienia/?tab=categories')


@login_required
@require_POST
def budget_goal_save(request):
    category_id = request.POST.get('category')
    year = safe_int(request.POST.get('year'), timezone.now().year, 1900, 2200)
    month = safe_int(request.POST.get('month'), timezone.now().month, 1, 12)
    try:
        amount = Decimal((request.POST.get('amount_limit') or '0').replace(' ', '').replace(',', '.'))
    except InvalidOperation:
        messages.error(request, 'Niepoprawna kwota limitu.')
        return redirect(f'/budzet/ustawienia/?year={year}&month={month}&tab=limits')
    if amount < 0:
        amount = Decimal('0.00')
    apply_to_future = request.POST.get('apply_to_all_future') == 'on' or request.POST.get('apply_to_all_future') == '1'

    category = get_object_or_404(Category, pk=category_id)

    if apply_to_future:
        category.default_budget_limit = amount
        category.save()

    budget_obj, created = MonthlyBudget.objects.update_or_create(
        category=category,
        year=year,
        month=month,
        defaults={'amount_limit': amount}
    )
    msg_suffix = " (i ustawiono jako stały limit na kolejne miesiące)" if apply_to_future else ""
    messages.success(request, f'Zapisano limit dla: {category.name} ({amount:,.2f} PLN){msg_suffix}')
    return redirect(f'/budzet/ustawienia/?year={year}&month={month}&tab=limits')


@login_required
@require_POST
def budget_goal_delete(request, pk):
    b = get_object_or_404(MonthlyBudget, pk=pk)
    y, m = b.year, b.month
    b.delete()
    messages.info(request, 'Usunięto miesięczny limit budżetowy.')
    return redirect(f'/budzet/ustawienia/?year={y}&month={m}&tab=limits')


@login_required
@require_POST
def recurring_payment_create(request):
    form = RecurringPaymentForm(request.POST)
    if form.is_valid():
        rec = form.save()
        messages.success(request, f'Dodano płatność stałą / ratę: {rec.title}')
        if form.cleaned_data.get('is_paid_this_month'):
            today = timezone.now().date()
            services.mark_recurring_paid(rec, today.year, today.month)
    else:
        err_list = [f"{field}: {errs[0]}" if field != '__all__' else errs[0] for field, errs in form.errors.items()]
        messages.error(request, f'Błąd podczas dodawania płatności stałej: {", ".join(err_list)}')
    return redirect('/budzet/ustawienia/?tab=recurring')


@login_required
@require_POST
def recurring_payment_toggle_paid(request, pk):
    rec = get_object_or_404(RecurringPayment, pk=pk)
    today = timezone.now().date()

    target_year = safe_int(request.POST.get('year'), today.year, 1900, 2200)
    target_month = safe_int(request.POST.get('month'), today.month, 1, 12)
    
    if not rec.is_paid_in_month(target_year, target_month):
        paid_date = None
        if target_year == today.year and target_month == today.month:
            paid_date = today
        _occ, created_tx = services.mark_recurring_paid(rec, target_year, target_month, paid_date=paid_date)
        if created_tx:
            messages.success(request, f'Oznaczono jako opłacone w {target_month:02d}/{target_year} i dodano wydatek {rec.amount:,.2f} PLN.')
        elif not rec.account_id:
            messages.success(request, f'Oznaczono płatność "{rec.title}" jako opłaconą (bez konta — nie dodano wydatku).')
        else:
            messages.success(request, f'Oznaczono płatność "{rec.title}" jako opłaconą.')
    else:
        services.unmark_recurring_paid(rec, target_year, target_month)
        messages.info(request, f'Cofnięto opłacenie „{rec.title}” w {target_month:02d}/{target_year} i usunięto powiązany wydatek.')

    return redirect(safe_next_url(request, reverse('budget_dashboard')))


@login_required
@require_POST
def recurring_payment_delete(request, pk):
    rec = get_object_or_404(RecurringPayment, pk=pk)
    title = rec.title
    rec.delete()
    messages.info(request, f'Usunięto płatność stałą: {title}')
    return redirect('budget_settings')


def ensure_default_accounts():
    if not Account.objects.filter(is_active=True).exists():
        Account.objects.create(
            name='Konto Prywatne (Jakub)',
            owner='personal',
            account_type='checking',
            initial_balance=Decimal('0.00'),
            currency='PLN',
            icon='bi-person-badge',
            color='#0284c7',
            notes='Główne konto osobiste / ROR'
        )
        Account.objects.create(
            name='Konto Firmowe (B2B / Działalność)',
            owner='business',
            account_type='checking',
            initial_balance=Decimal('0.00'),
            currency='PLN',
            icon='bi-briefcase',
            color='#8b5cf6',
            notes='Rachunek firmowy / B2B'
        )
        Account.objects.create(
            name='Konto Partnerki',
            owner='partner',
            account_type='checking',
            initial_balance=Decimal('0.00'),
            currency='PLN',
            icon='bi-person-heart',
            color='#ec4899',
            notes='Rachunek bankowy partnerki'
        )


# ==========================================
# IMPORT TRANSAKCJI Z PLIKÓW CSV BANKÓW
# ==========================================

@login_required
def import_csv_view(request):
    from .importer import parse_bank_csv, parse_date_str

    ensure_default_accounts()
    accounts = Account.objects.filter(is_active=True)
    categories = Category.objects.all()

    if request.method == 'POST' and request.FILES.get('csv_file'):
        account_id = request.POST.get('account')
        account = get_object_or_404(Account, pk=account_id)
        csv_file = request.FILES['csv_file']

        file_bytes = csv_file.read()
        parsed_rows = parse_bank_csv(file_bytes, account)

        if not parsed_rows:
            messages.warning(request, 'Nie znaleziono żadnych poprawnych transakcji w przesłanym pliku. Upewnij się, że plik ma format CSV.')
            return redirect('import_csv')

        # Zapisanie w sesji na potrzeby potwierdzenia
        session_data = []
        for r in parsed_rows:
            session_data.append({
                'date': r['date_str'],
                'title': r['title'],
                'amount': r['amount_str'],
                'type': r['type'],
                'category_id': r['category_id'],
                'is_duplicate': r['is_duplicate'],
            })
        request.session['import_csv_rows'] = session_data
        request.session['import_csv_account_id'] = account.id

        total_rows = len(parsed_rows)
        duplicates_count = sum(1 for r in parsed_rows if r['is_duplicate'])
        expenses_count = sum(1 for r in parsed_rows if r['type'] == 'expense')
        incomes_count = sum(1 for r in parsed_rows if r['type'] == 'income')

        return render(request, 'budget/import_csv.html', {
            'step': 'preview',
            'account': account,
            'parsed_rows': parsed_rows,
            'categories': categories,
            'total_rows': total_rows,
            'duplicates_count': duplicates_count,
            'expenses_count': expenses_count,
            'incomes_count': incomes_count,
        })

    return render(request, 'budget/import_csv.html', {
        'step': 'upload',
        'accounts': accounts,
    })


@login_required
@require_POST
def import_csv_confirm(request):
    from django.db import transaction as db_atomic
    from .importer import parse_date_str

    session_rows = request.session.get('import_csv_rows')
    account_id = request.session.get('import_csv_account_id')

    if not session_rows or not account_id:
        messages.error(request, 'Sesja importu wygasła lub plik nie został przesłany. Rozpocznij import ponownie.')
        return redirect('import_csv')

    account = get_object_or_404(Account, pk=account_id)
    
    # Obsługa pojedynczego pakietu JSON (wydajne dla setek/tysięcy rekordów)
    payload_str = request.POST.get('import_payload')
    items_to_import = []

    if payload_str:
        try:
            parsed_items = json.loads(payload_str)
            for item in parsed_items:
                idx = item.get('idx')
                cat_id = item.get('cat_id')
                if idx is not None and 0 <= idx < len(session_rows):
                    items_to_import.append((idx, cat_id))
        except Exception:
            items_to_import = []

    # Fallback dla klasycznego POST
    if not items_to_import:
        selected_indices = request.POST.getlist('selected_rows')
        for idx_str in selected_indices:
            try:
                idx = int(idx_str)
                if 0 <= idx < len(session_rows):
                    cat_id = request.POST.get(f'category_{idx}')
                    items_to_import.append((idx, cat_id))
            except (ValueError, TypeError):
                continue

    if not items_to_import:
        messages.warning(request, 'Nie zaznaczono żadnych transakcji do zaimportowania.')
        return redirect('import_csv')

    imported_count = 0
    with db_atomic.atomic():
        for idx, cat_id in items_to_import:
            row = session_rows[idx]

            # Sprawdzenie kategorii
            final_cat_id = cat_id or row.get('category_id')
            cat = None
            if final_cat_id:
                cat = Category.objects.filter(pk=final_cat_id).first()

            t_date = parse_date_str(row['date'])
            t_amount = Decimal(str(row['amount']))
            t_type = row['type']
            t_title = row['title']

            Transaction.objects.create(
                account=account,
                category=cat,
                transaction_type=t_type,
                amount=t_amount,
                date=t_date,
                title=t_title,
                notes="Zaimportowano z wyciągu bankowego CSV"
            )
            imported_count += 1

    request.session.pop('import_csv_rows', None)
    request.session.pop('import_csv_account_id', None)

    messages.success(request, f'Sukces! Zaimportowano {imported_count} transakcji do konta "{account.name}".')
    return redirect('transaction_list')


# ==========================================
# PLANOWANE WYDATKI & CELE ZAKUPOWE
# ==========================================

@login_required
def planned_expense_list(request):
    expenses = PlannedExpense.objects.select_related('category', 'target_account', 'transaction')

    status_filter = request.GET.get('status', 'planned')
    if status_filter in ('planned', 'purchased', 'cancelled'):
        expenses = expenses.filter(status=status_filter)

    priority_filter = request.GET.get('priority')
    if priority_filter in ('low', 'medium', 'high'):
        expenses = expenses.filter(priority=priority_filter)

    category_id = request.GET.get('category')
    if category_id:
        expenses = expenses.filter(category_id=category_id)

    # Obliczenia podsumowujące
    all_planned = PlannedExpense.objects.filter(status='planned')
    total_planned_amount = all_planned.aggregate(total=Sum('estimated_amount'))['total'] or Decimal('0.00')
    total_saved_amount = all_planned.aggregate(total=Sum('saved_amount'))['total'] or Decimal('0.00')
    planned_count = all_planned.count()
    purchased_count = PlannedExpense.objects.filter(status='purchased').count()

    form = PlannedExpenseForm()
    categories = Category.objects.filter(category_type='expense')
    accounts = Account.objects.filter(is_active=True)

    context = {
        'expenses': expenses,
        'status_filter': status_filter,
        'priority_filter': priority_filter,
        'total_planned_amount': total_planned_amount,
        'total_saved_amount': total_saved_amount,
        'planned_count': planned_count,
        'purchased_count': purchased_count,
        'form': form,
        'categories': categories,
        'accounts': accounts,
    }
    return render(request, 'budget/planned_expense_list.html', context)


@login_required
@require_POST
def planned_expense_create(request):
    form = PlannedExpenseForm(request.POST)
    if form.is_valid():
        item = form.save()
        messages.success(request, f'Dodano planowany wydatek: "{item.title}" ({item.estimated_amount:,.2f} PLN)')
    else:
        err_list = [f"{field}: {errs[0]}" if field != '__all__' else errs[0] for field, errs in form.errors.items()]
        messages.error(request, f'Błąd podczas dodawania planowanego wydatku: {", ".join(err_list)}')
    return redirect('planned_expense_list')


@login_required
def planned_expense_edit(request, pk):
    item = get_object_or_404(PlannedExpense, pk=pk)
    if request.method == 'POST':
        form = PlannedExpenseForm(request.POST, instance=item)
        if form.is_valid():
            form.save()
            messages.success(request, f'Zaktualizowano planowany zakup: "{item.title}"')
            return redirect('planned_expense_list')
    else:
        form = PlannedExpenseForm(instance=item)

    context = {
        'form': form,
        'item': item,
        'title': f'Edycja: {item.title}',
    }
    return render(request, 'budget/planned_expense_form.html', context)


@login_required
@require_POST
def planned_expense_delete(request, pk):
    item = get_object_or_404(PlannedExpense, pk=pk)
    title = item.title
    item.delete()
    messages.info(request, f'Usunięto planowany zakup: "{title}"')
    return redirect('planned_expense_list')


@login_required
@require_POST
def planned_expense_fulfill(request, pk):
    item = get_object_or_404(PlannedExpense, pk=pk)
    account_id = request.POST.get('account')
    account = Account.objects.filter(pk=account_id).first() if account_id else item.target_account
    
    amount_str = request.POST.get('amount')
    try:
        actual_amount = Decimal(amount_str.replace(',', '.')) if amount_str else item.estimated_amount
    except (InvalidOperation, AttributeError):
        actual_amount = item.estimated_amount

    today = timezone.now().date()
    item.status = 'purchased'
    item.purchased_date = today

    # Jeśli wybrano konto, automatycznie tworzymy transakcję wydatku
    if account:
        tx = Transaction.objects.create(
            account=account,
            category=item.category,
            transaction_type='expense',
            amount=actual_amount,
            date=today,
            title=f"[Zakup] {item.title}",
            notes=f"Zrealizowano planowany zakup: {item.title}"
        )
        item.transaction = tx
        messages.success(request, f'Gratulacje! Zakup "{item.title}" został oznaczony jako zrealizowany i zaksięgowany ({actual_amount:,.2f} PLN).')
    else:
        messages.success(request, f'Zakup "{item.title}" został oznaczony jako zrealizowany!')

    item.save()
    return redirect(safe_next_url(request, reverse('planned_expense_list')))


# ==========================================
# PLANOWANE PENSJE & PRZYCHODY NA MIESIĄCE
# ==========================================

@login_required
def planned_income_list(request):
    """Widok planowania pensji i wpływów na kolejne miesiące (harmonogram)."""
    today = timezone.now().date()
    current_year = safe_int(request.GET.get('year'), today.year, 1900, 2200)
    current_month = safe_int(request.GET.get('month'), today.month, 1, 12)

    # Pobieramy zestawienie na kolejne 6 miesięcy od wybranego
    months_data = []
    for i in range(6):
        tot_m = current_year * 12 + (current_month - 1) + i
        y = tot_m // 12
        m = (tot_m % 12) + 1
        m_name = dict(POLISH_MONTHS).get(m, '')
        
        incomes = PlannedIncome.objects.filter(year=y, month=m).select_related('target_account')
        total_m_income = sum(item.amount for item in incomes)
        received_m_income = sum(item.amount for item in incomes if item.is_received)
        
        months_data.append({
            'year': y,
            'month': m,
            'name': m_name,
            'incomes': incomes,
            'total_income': total_m_income,
            'received_income': received_m_income,
            'is_current': (y == today.year and m == today.month),
        })

    form = PlannedIncomeForm(initial={'year': current_year, 'month': current_month})

    context = {
        'months_data': months_data,
        'current_year': current_year,
        'current_month': current_month,
        'month_name': dict(POLISH_MONTHS).get(current_month, ''),
        'form': form,
        'accounts': Account.objects.filter(is_active=True),
    }
    return render(request, 'budget/planned_income_list.html', context)


@login_required
@require_POST
def planned_income_create(request):
    form = PlannedIncomeForm(request.POST)
    year = request.POST.get('year', timezone.now().year)
    month = request.POST.get('month', timezone.now().month)
    if form.is_valid():
        pi = form.save()
        extra = services.income_sync_message(pi, services.sync_income_transaction(pi))
        messages.success(request, f'Dodano planowaną pensję/wpływ: "{pi.title}" ({pi.amount:,.2f} PLN). {extra}'.strip())
    else:
        err_list = [f"{field}: {errs[0]}" if field != '__all__' else errs[0] for field, errs in form.errors.items()]
        messages.error(request, f'Błąd podczas dodawania pensji: {", ".join(err_list)}')
    
    next_url = safe_next_url(request, None)
    if next_url:
        return redirect(next_url)
    return redirect(f'/budzet/?year={year}&month={month}')


@login_required
def planned_income_edit(request, pk):
    item = get_object_or_404(PlannedIncome, pk=pk)
    if request.method == 'POST':
        form = PlannedIncomeForm(request.POST, instance=item)
        if form.is_valid():
            item = form.save()
            extra = services.income_sync_message(item, services.sync_income_transaction(item))
            messages.success(request, f'Zaktualizowano pensję: "{item.title}". {extra}'.strip())
            next_url = safe_next_url(request, None)
            if next_url:
                return redirect(next_url)
            return redirect(f'/budzet/?year={item.year}&month={item.month}')
    else:
        form = PlannedIncomeForm(instance=item)

    context = {
        'form': form,
        'item': item,
        'title': f'Edycja pensji: {item.title}',
    }
    return render(request, 'budget/planned_income_form.html', context)


@login_required
@require_POST
def planned_income_delete(request, pk):
    item = get_object_or_404(PlannedIncome, pk=pk)
    title = item.title
    y, m = item.year, item.month
    linked_tx = item.transaction
    item.delete()
    if linked_tx:
        linked_tx.delete()
        messages.info(request, f'Usunięto planowaną pensję: "{title}" i jej transakcję przychodu.')
    else:
        messages.info(request, f'Usunięto planowaną pensję: "{title}"')
    next_url = safe_next_url(request, None)
    if next_url:
        return redirect(next_url)
    return redirect(f'/budzet/?year={y}&month={m}')


@login_required
@require_POST
def planned_income_toggle_received(request, pk):
    item = get_object_or_404(PlannedIncome, pk=pk)
    today = timezone.now().date()
    item.is_received = not item.is_received
    item.received_date = today if item.is_received else None
    item.save()
    extra = services.income_sync_message(item, services.sync_income_transaction(item))

    status_str = "wpłynęła na konto" if item.is_received else "oznaczona jako oczekująca"
    messages.success(request, f'Pensja "{item.title}" została {status_str}. {extra}'.strip())
    next_url = safe_next_url(request, None)
    if next_url:
        return redirect(next_url)
    return redirect(f'/budzet/?year={item.year}&month={item.month}')


# ==========================================
# ZBIORCZY ZAPIS I KOPIOWANIE BUDŻETU
# ==========================================

@login_required
@require_POST
def budget_bulk_save(request):
    year = safe_int(request.POST.get('year'), timezone.now().year, 1900, 2200)
    month = safe_int(request.POST.get('month'), timezone.now().month, 1, 12)
    apply_defaults = request.POST.get('apply_to_all_future') in ('on', '1', 'true')

    categories = Category.objects.filter(category_type='expense')
    updated_count = 0

    for cat in categories:
        field_name = f'limit_{cat.id}'
        val_str = request.POST.get(field_name)
        if val_str is not None and val_str.strip() != '':
            try:
                amount = Decimal(val_str.replace(' ', '').replace(',', '.'))
                if amount < 0:
                    amount = Decimal('0.00')
                MonthlyBudget.objects.update_or_create(
                    category=cat,
                    year=year,
                    month=month,
                    defaults={'amount_limit': amount}
                )
                if apply_defaults:
                    cat.default_budget_limit = amount
                    cat.save()
                updated_count += 1
            except Exception:
                pass

    month_name = dict(POLISH_MONTHS).get(month, '')
    suffix = " oraz zapisano jako stałe limity na przyszłość" if apply_defaults else ""
    messages.success(request, f'Zapisano plan budżetu dla: {month_name} {year}{suffix} ({updated_count} kategorii).')
    return redirect(f'/budzet/?year={year}&month={month}')


@login_required
@require_POST
def budget_copy_previous_month(request):
    year = safe_int(request.POST.get('year'), timezone.now().year, 1900, 2200)
    month = safe_int(request.POST.get('month'), timezone.now().month, 1, 12)

    if month == 1:
        prev_year = year - 1
        prev_month = 12
    else:
        prev_year = year
        prev_month = month - 1

    # 1. Kopiuj pensje
    prev_incomes = PlannedIncome.objects.filter(year=prev_year, month=prev_month)
    inc_copied = 0
    for pi in prev_incomes:
        if not PlannedIncome.objects.filter(year=year, month=month, title=pi.title, person=pi.person).exists():
            PlannedIncome.objects.create(
                title=pi.title,
                person=pi.person,
                amount=pi.amount,
                year=year,
                month=month,
                target_account=pi.target_account,
                notes=pi.notes
            )
            inc_copied += 1

    # 2. Kopiuj limity kategorii
    prev_budgets = MonthlyBudget.objects.filter(year=prev_year, month=prev_month)
    bud_copied = 0
    for pb in prev_budgets:
        MonthlyBudget.objects.update_or_create(
            category=pb.category,
            year=year,
            month=month,
            defaults={'amount_limit': pb.amount_limit}
        )
        bud_copied += 1

    prev_month_name = dict(POLISH_MONTHS).get(prev_month, '')
    messages.success(request, f'Pomyślnie skopiowano plan z {prev_month_name} {prev_year} (Pensje: {inc_copied}, Limity kategorii: {bud_copied}).')
    return redirect(f'/budzet/?year={year}&month={month}')


