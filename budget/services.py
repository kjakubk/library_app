"""Operacje budżetu, które tworzą lub usuwają powiązane transakcje.

Trzymamy je w jednym miejscu, żeby widoki i formularze robiły to tak samo:
- opłacenie płatności cyklicznej w danym miesiącu → wpis w historii + wydatek,
- pensja oznaczona jako „wpłynęła” → transakcja przychodu na koncie docelowym.
"""
import calendar
from datetime import date

from django.db import transaction as db_transaction
from django.utils import timezone

from .models import Category, PlannedIncome, RecurringPaymentOccurrence, Transaction

RECURRING_PREFIX = '[Stała opłata] '

# Domyślne kategorie przychodu (z migracji 0003) dla poszczególnych źródeł pensji.
INCOME_CATEGORY_HINTS = {
    'jakub': 'Wynagrodzenie',
    'partner': 'Wynagrodzenie',
    'business': 'Faktura B2B',
    'other': 'Inne przychody',
}


def due_date_in_month(day, year, month):
    """Dzień płatności przycięty do długości miesiąca (31 → 28/29/30)."""
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, max(1, min(int(day or 1), last_day)))


@db_transaction.atomic
def mark_recurring_paid(payment, year, month, paid_date=None, amount=None):
    """Oznacza płatność jako opłaconą w miesiącu. Zwraca (wpis, czy_utworzono_wydatek)."""
    existing = RecurringPaymentOccurrence.objects.filter(payment=payment, year=year, month=month).first()
    if existing:
        return existing, False

    paid_date = paid_date or due_date_in_month(payment.due_day, year, month)
    amount = payment.amount if amount is None else amount
    tx = None
    if payment.account_id:
        tx = Transaction.objects.create(
            account=payment.account,
            category=payment.category,
            transaction_type='expense',
            amount=amount,
            date=paid_date,
            title=f'{RECURRING_PREFIX}{payment.title}',
            notes=f'Automatyczny wpis z listy opłat cyklicznych ({payment.get_frequency_display()})',
        )
    occurrence = RecurringPaymentOccurrence.objects.create(
        payment=payment, year=year, month=month, amount=amount, paid_date=paid_date, transaction=tx,
    )
    if not payment.last_paid_date or paid_date >= payment.last_paid_date:
        payment.last_paid_date = paid_date
        payment.save(update_fields=['last_paid_date'])
    return occurrence, tx is not None


@db_transaction.atomic
def unmark_recurring_paid(payment, year, month):
    """Cofa opłacenie w miesiącu i usuwa wydatek, który został wtedy utworzony."""
    occurrences = RecurringPaymentOccurrence.objects.filter(payment=payment, year=year, month=month)
    removed = False
    for occ in occurrences:
        if occ.transaction_id:
            Transaction.objects.filter(pk=occ.transaction_id).delete()
        occ.delete()
        removed = True

    # Wpisy sprzed wersji z historią: dopasowanie po tytule, jak dawniej.
    if payment.last_paid_date and (payment.last_paid_date.year, payment.last_paid_date.month) == (year, month):
        if payment.account_id:
            Transaction.objects.filter(
                account=payment.account, title=f'{RECURRING_PREFIX}{payment.title}',
                date__year=year, date__month=month,
            ).delete()
        removed = True

    latest = RecurringPaymentOccurrence.objects.filter(payment=payment).order_by('-paid_date').first()
    payment.last_paid_date = latest.paid_date if latest else None
    payment.save(update_fields=['last_paid_date'])
    return removed


def default_income_category(person):
    hint = INCOME_CATEGORY_HINTS.get(person)
    qs = Category.objects.filter(category_type='income')
    if hint:
        match = qs.filter(name__istartswith=hint).first()
        if match:
            return match
    return qs.first()


@db_transaction.atomic
def sync_income_transaction(income: PlannedIncome):
    """Dopasowuje transakcję przychodu do stanu pensji.

    Zwraca 'created', 'updated', 'deleted', 'no_account' albo None (nic do zrobienia).
    """
    tx = income.transaction
    if not income.is_received:
        if tx:
            income.transaction = None
            income.save(update_fields=['transaction'])
            tx.delete()
            return 'deleted'
        return None

    if not income.received_date:
        income.received_date = timezone.now().date()
        income.save(update_fields=['received_date'])

    if not income.target_account_id:
        return 'no_account'

    title = income.title
    if tx:
        changed = False
        for field, value in (('account_id', income.target_account_id), ('amount', income.amount),
                             ('date', income.received_date), ('title', title)):
            if getattr(tx, field) != value:
                setattr(tx, field, value)
                changed = True
        if changed:
            tx.save()
            return 'updated'
        return None

    income.transaction = Transaction.objects.create(
        account=income.target_account,
        category=default_income_category(income.person),
        transaction_type='income',
        amount=income.amount,
        date=income.received_date,
        title=title,
        notes=f'Automatyczny wpis z planu pensji ({income.month:02d}/{income.year})',
    )
    income.save(update_fields=['transaction'])
    return 'created'


INCOME_SYNC_MESSAGES = {
    'created': 'Dodano transakcję przychodu na koncie {account}.',
    'updated': 'Zaktualizowano powiązaną transakcję przychodu.',
    'deleted': 'Usunięto powiązaną transakcję przychodu.',
    'no_account': 'Nie wybrano konta docelowego, więc nie dodano transakcji przychodu.',
}


def income_sync_message(income, result):
    template = INCOME_SYNC_MESSAGES.get(result)
    if not template:
        return ''
    account = income.target_account.name if income.target_account_id else ''
    return template.format(account=account)
