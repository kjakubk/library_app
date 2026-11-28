from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Account, Category, PlannedIncome, RecurringPayment, RecurringPaymentOccurrence, Transaction
from . import services


class RecurringScheduleTests(TestCase):
    def make(self, **kw):
        data = dict(title='Czynsz', amount=Decimal('1000'), frequency='monthly', due_day=10, start_date=date(2026, 1, 15))
        data.update(kw)
        return RecurringPayment.objects.create(**data)

    def test_monthly_due_every_month_from_start(self):
        rec = self.make()
        self.assertFalse(rec.is_due_in_month(2025, 12))
        self.assertTrue(rec.is_due_in_month(2026, 1))
        self.assertTrue(rec.is_due_in_month(2026, 7))

    def test_quarterly_and_yearly(self):
        q = self.make(frequency='quarterly')
        self.assertEqual([m for m in range(1, 13) if q.is_due_in_month(2026, m)], [1, 4, 7, 10])
        y = self.make(frequency='yearly', start_date=date(2025, 3, 1))
        self.assertTrue(y.is_due_in_month(2026, 3))
        self.assertFalse(y.is_due_in_month(2026, 4))
        self.assertEqual(y.next_due_month(2026, 4), (2027, 3))

    def test_installments_limit_and_remaining(self):
        rec = self.make(total_installments=3)
        self.assertTrue(rec.is_due_in_month(2026, 3))
        self.assertFalse(rec.is_due_in_month(2026, 4))
        self.assertIsNone(rec.next_due_month(2026, 4))
        self.assertEqual(rec.get_remaining_installments(2026, 2), 2)
        q = self.make(frequency='quarterly', total_installments=4)
        # Raty: 01, 04, 07, 10. W maju zostały 07 i 10.
        self.assertEqual(q.get_remaining_installments(2026, 5), 2)
        self.assertEqual(q.get_progress_percentage(2026, 5), 50.0)

    def test_end_date_limit(self):
        rec = self.make(frequency='quarterly', end_date=date(2026, 9, 30))
        self.assertTrue(rec.is_due_in_month(2026, 7))
        self.assertFalse(rec.is_due_in_month(2026, 10))
        self.assertEqual(rec.get_remaining_installments(2026, 1), 3)

    def test_due_date_clamped_to_month_length(self):
        self.assertEqual(services.due_date_in_month(31, 2026, 2), date(2026, 2, 28))


class BudgetFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('jakub', password='x-Haslo-123')
        self.client.force_login(self.user)
        self.account = Account.objects.create(name='ROR', owner='personal')
        self.salary_cat = Category.objects.filter(category_type='income', name__startswith='Wynagrodzenie').first()

    def test_mark_and_unmark_paid_keeps_history_per_month(self):
        rec = RecurringPayment.objects.create(title='Netflix', amount=Decimal('60'), account=self.account,
                                              due_day=5, start_date=date(2026, 1, 1))
        url = reverse('recurring_payment_toggle_paid', args=[rec.pk])
        self.client.post(url, {'year': 2026, 'month': 2})
        self.client.post(url, {'year': 2026, 'month': 3})
        rec.refresh_from_db()
        self.assertTrue(rec.is_paid_in_month(2026, 2))
        self.assertTrue(rec.is_paid_in_month(2026, 3))
        self.assertEqual(Transaction.objects.filter(transaction_type='expense').count(), 2)
        self.assertEqual(rec.last_paid_date, date(2026, 3, 5))

        # Cofnięcie lutego nie rusza marca.
        self.client.post(url, {'year': 2026, 'month': 2})
        rec.refresh_from_db()
        self.assertFalse(rec.is_paid_in_month(2026, 2))
        self.assertTrue(rec.is_paid_in_month(2026, 3))
        self.assertEqual(Transaction.objects.filter(transaction_type='expense').count(), 1)
        self.assertEqual(RecurringPaymentOccurrence.objects.count(), 1)

    def test_dashboard_shows_only_due_payments(self):
        RecurringPayment.objects.create(title='Ubezpieczenie roczne', amount=Decimal('900'), frequency='yearly',
                                        start_date=date(2026, 5, 1))
        RecurringPayment.objects.create(title='Prąd', amount=Decimal('200'), start_date=date(2026, 1, 1))
        resp = self.client.get(reverse('budget_dashboard'), {'year': 2026, 'month': 6})
        self.assertContains(resp, 'Prąd')
        self.assertNotContains(resp, 'Ubezpieczenie roczne')
        resp = self.client.get(reverse('budget_dashboard'), {'year': 2027, 'month': 5})
        self.assertContains(resp, 'Ubezpieczenie roczne')

    def test_settings_page_renders_next_due(self):
        RecurringPayment.objects.create(title='OC auta', amount=Decimal('900'), frequency='yearly',
                                        start_date=date(2026, 5, 1))
        resp = self.client.get(reverse('budget_settings'), {'year': 2026, 'month': 6})
        self.assertContains(resp, 'Następna: 05.2027')

    def test_received_income_creates_and_removes_transaction(self):
        pi = PlannedIncome.objects.create(title='Pensja Jakub', person='jakub', amount=Decimal('8000'),
                                          year=2026, month=11, target_account=self.account)
        url = reverse('planned_income_toggle_received', args=[pi.pk])
        self.client.post(url)
        pi.refresh_from_db()
        self.assertTrue(pi.is_received)
        self.assertIsNotNone(pi.transaction)
        self.assertEqual(pi.transaction.transaction_type, 'income')
        self.assertEqual(pi.transaction.amount, Decimal('8000'))
        self.assertEqual(pi.transaction.category, self.salary_cat)
        self.assertEqual(self.account.current_balance, Decimal('8000'))

        self.client.post(url)
        pi.refresh_from_db()
        self.assertFalse(pi.is_received)
        self.assertIsNone(pi.transaction)
        self.assertFalse(Transaction.objects.exists())

    def test_edit_received_income_updates_transaction(self):
        pi = PlannedIncome.objects.create(title='Pensja', person='jakub', amount=Decimal('8000'), year=2026, month=11,
                                          target_account=self.account, is_received=True, received_date=date(2026, 11, 10))
        services.sync_income_transaction(pi)
        self.client.post(reverse('planned_income_edit', args=[pi.pk]), {
            'title': 'Pensja', 'person': 'jakub', 'amount': '8200.00', 'year': 2026, 'month': 11,
            'target_account': self.account.pk, 'is_received': 'on', 'received_date': '2026-11-12',
        })
        pi.refresh_from_db()
        self.assertEqual(pi.transaction.amount, Decimal('8200.00'))
        self.assertEqual(pi.transaction.date, date(2026, 11, 12))
        self.assertEqual(Transaction.objects.count(), 1)

    def test_received_income_without_account_creates_no_transaction(self):
        pi = PlannedIncome.objects.create(title='Premia', person='other', amount=Decimal('500'), year=2026, month=11)
        self.client.post(reverse('planned_income_toggle_received', args=[pi.pk]))
        pi.refresh_from_db()
        self.assertTrue(pi.is_received)
        self.assertFalse(Transaction.objects.exists())

    def test_deleting_income_removes_its_transaction(self):
        pi = PlannedIncome.objects.create(title='Pensja', person='jakub', amount=Decimal('100'), year=2026, month=11,
                                          target_account=self.account, is_received=True)
        services.sync_income_transaction(pi)
        self.client.post(reverse('planned_income_delete', args=[pi.pk]))
        self.assertFalse(Transaction.objects.exists())
