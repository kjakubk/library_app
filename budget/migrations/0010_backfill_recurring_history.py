"""Przenosi dotychczasowy stan „opłacone” (last_paid_date) do historii płatności
i łączy istniejące automatyczne wydatki z ich płatnościami."""
from django.db import migrations

PREFIX = '[Stała opłata] '


def forwards(apps, schema_editor):
    RecurringPayment = apps.get_model('budget', 'RecurringPayment')
    Occurrence = apps.get_model('budget', 'RecurringPaymentOccurrence')
    Transaction = apps.get_model('budget', 'Transaction')

    for rec in RecurringPayment.objects.exclude(last_paid_date=None):
        paid = rec.last_paid_date
        tx = None
        if rec.account_id:
            tx = Transaction.objects.filter(
                account_id=rec.account_id, transaction_type='expense', title=PREFIX + rec.title,
                date__year=paid.year, date__month=paid.month,
            ).first()
        Occurrence.objects.get_or_create(
            payment=rec, year=paid.year, month=paid.month,
            defaults={'amount': tx.amount if tx else rec.amount, 'paid_date': paid, 'transaction': tx},
        )

    # Pensji oznaczonych wcześniej jako „wpłynęła” nie ruszamy: ich wpływy mogły być wpisane
    # ręcznie albo z importu CSV, a automatyczne powiązanie mogłoby je potem usunąć.


class Migration(migrations.Migration):
    dependencies = [('budget', '0009_recurring_history_income_tx')]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
