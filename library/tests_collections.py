"""Stronicowanie, pola zakupu, wypożyczenia i eksport kolekcji."""
import csv
import io
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from library.collections_meta import COLLECTIONS
from library.models import Antique, Book, Loan, VinylRecord


class CollectionsTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('jakub', password='Haslo-Testowe-123!')
        self.client.force_login(self.user)


class PaginationTests(CollectionsTestCase):
    def test_vinyl_list_is_paginated_and_keeps_filters(self):
        for i in range(30):
            VinylRecord.objects.create(artist=f'Artysta {i:02d}', title=f'Album {i:02d}')
        resp = self.client.get(reverse('vinyl_list'), {'per_page': 24, 'sort': 'artist'})
        self.assertEqual(len(resp.context['items']), 24)
        self.assertEqual(resp.context['total_count'], 30)
        self.assertContains(resp, 'Pozycje <strong class="text-body">1–24</strong> z <strong class="text-body">30</strong>', html=False)
        self.assertContains(resp, 'page=2')
        self.assertContains(resp, 'sort=artist')
        resp = self.client.get(reverse('vinyl_list'), {'per_page': 24, 'page': 2})
        self.assertEqual(len(resp.context['items']), 6)

    def test_bad_page_number_falls_back(self):
        VinylRecord.objects.create(artist='A', title='B')
        resp = self.client.get(reverse('vinyl_list'), {'page': 'abc', 'per_page': '9999'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['page_obj'].number, 1)

    def test_every_list_has_pagination_and_export(self):
        for c in COLLECTIONS:
            resp = self.client.get(reverse(c['list_url']))
            self.assertEqual(resp.status_code, 200, c['key'])
            self.assertIn('page_obj', resp.context, c['key'])
            self.assertContains(resp, reverse('collection_export', args=[c['key'], 'xlsx']))

    def test_book_list_server_side_filters(self):
        Book.objects.create(title='Diuna', authors='Herbert', categories='Sci-fi, Fantastyka', read=True)
        Book.objects.create(title='Bez kategorii', authors='X')
        Book.objects.create(title='Lalka', authors='Prus', categories='Literatura piękna polska')
        resp = self.client.get(reverse('book_list'), {'category': 'Fantastyka'})
        self.assertEqual([b.title for b in resp.context['books']], ['Diuna'])
        resp = self.client.get(reverse('book_list'), {'category': '__none__'})
        self.assertEqual([b.title for b in resp.context['books']], ['Bez kategorii'])
        resp = self.client.get(reverse('book_list'), {'status': 'read'})
        self.assertEqual([b.title for b in resp.context['books']], ['Diuna'])
        self.assertIn('Sci-fi', resp.context['genre_filters'])
        self.assertIn('Fantastyka', resp.context['genre_filters'])


class OwnershipFieldsTests(CollectionsTestCase):
    def test_saving_purchase_info_on_antique(self):
        resp = self.client.post(reverse('antique_create'), {
            'name': 'Lampa naftowa', 'purchase_date': '2026-05-01', 'purchase_place': 'Pchli targ',
            'purchase_price': '120.50', 'storage_location': 'Salon, komoda',
        })
        self.assertEqual(resp.status_code, 302, getattr(resp, 'context', None) and resp.context['form'].errors)
        item = Antique.objects.get()
        self.assertEqual(item.purchase_date, date(2026, 5, 1))
        self.assertEqual(item.purchase_price, Decimal('120.50'))
        self.assertEqual(item.storage_location, 'Salon, komoda')

    def test_form_shows_section_and_location_suggestions(self):
        VinylRecord.objects.create(artist='A', title='B', storage_location='Regał w salonie')
        resp = self.client.get(reverse('antique_create'))
        self.assertContains(resp, 'Zakup i miejsce w domu')
        self.assertContains(resp, '<option value="Regał w salonie">', html=False)

    def test_book_form_renders_ownership_once(self):
        resp = self.client.get(reverse('book_create'))
        self.assertEqual(resp.content.decode().count('name="storage_location"'), 1)


class LoanTests(CollectionsTestCase):
    def setUp(self):
        super().setUp()
        self.book = Book.objects.create(title='Wiedźmin', authors='Sapkowski')

    def test_lend_and_return_from_item_page(self):
        url = reverse('loan_create', args=['book', self.book.pk])
        resp = self.client.post(url, {'borrower': 'Marek', 'lent_on': '2026-11-01', 'due_on': '2026-11-20'})
        self.assertEqual(resp.status_code, 302)
        loan = Loan.objects.get()
        self.assertEqual(loan.item, self.book)
        self.assertTrue(loan.is_active)

        detail = self.client.get(reverse('book_detail', args=[self.book.pk]))
        self.assertContains(detail, 'Wypożyczone: Marek')

        # Drugie wypożyczenie tego samego przedmiotu jest blokowane.
        self.client.post(url, {'borrower': 'Ola', 'lent_on': '2026-11-02'})
        self.assertEqual(Loan.objects.count(), 1)

        listing = self.client.get(reverse('loan_list'))
        self.assertContains(listing, 'Wiedźmin')
        self.assertContains(listing, 'Marek')

        self.client.post(reverse('loan_return', args=[loan.pk]))
        loan.refresh_from_db()
        self.assertEqual(loan.returned_on, timezone.localdate())
        detail = self.client.get(reverse('book_detail', args=[self.book.pk]))
        self.assertContains(detail, 'Historia:')

    def test_overdue_and_validation(self):
        Loan.objects.create(item=self.book, borrower='Kasia', lent_on=date(2026, 1, 1),
                            due_on=timezone.localdate() - timedelta(days=1))
        resp = self.client.get(reverse('loan_list'))
        self.assertContains(resp, 'po terminie')
        self.assertEqual(resp.context['overdue_count'], 1)

        other = VinylRecord.objects.create(artist='A', title='B')
        self.client.post(reverse('loan_create', args=['vinyl', other.pk]),
                         {'borrower': 'Ola', 'lent_on': '2026-11-10', 'due_on': '2026-11-01'})
        self.assertFalse(Loan.objects.filter(borrower='Ola').exists())

    def test_deleting_item_deletes_its_loans(self):
        Loan.objects.create(item=self.book, borrower='Kasia')
        self.book.delete()
        self.assertFalse(Loan.objects.exists())

    def test_unknown_collection_404(self):
        resp = self.client.post(reverse('loan_create', args=['nieznana', 1]), {'borrower': 'x'})
        self.assertEqual(resp.status_code, 404)


class ExportTests(CollectionsTestCase):
    def setUp(self):
        super().setUp()
        self.book = Book.objects.create(title='Łódź i żaba', authors='Ćma', purchase_price=Decimal('39.90'),
                                        purchase_date=date(2026, 3, 1))
        Book.objects.create(title='Inna', authors='Ktoś')
        Loan.objects.create(item=self.book, borrower='Marek', lent_on=date(2026, 11, 1))

    def test_csv_export(self):
        resp = self.client.get(reverse('collection_export', args=['book', 'csv']))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('attachment; filename="kolekcja_book_', resp['Content-Disposition'])
        text = resp.content.decode('utf-8-sig')
        rows = list(csv.reader(io.StringIO(text), delimiter=';'))
        header = rows[0]
        self.assertEqual(header[0], 'Numer katalogowy')
        self.assertIn('Cena zakupu (PLN)', header)
        self.assertIn('Wypożyczone komu', header)
        row = next(r for r in rows[1:] if 'Łódź i żaba' in r)
        self.assertIn('39,90', row)
        self.assertIn('2026-03-01', row)
        self.assertIn('Marek', row)
        self.assertEqual(row[0], f'KSI-{self.book.pk:04d}')

    def test_xlsx_export_respects_search(self):
        from openpyxl import load_workbook
        resp = self.client.get(reverse('collection_export', args=['book', 'xlsx']), {'q': 'żaba'})
        self.assertEqual(resp.status_code, 200)
        wb = load_workbook(io.BytesIO(resp.content))
        ws = wb.active
        self.assertEqual(ws.max_row, 2)
        values = [c.value for c in ws[2]]
        self.assertIn('Łódź i żaba', values)

    def test_bad_format_404(self):
        self.assertEqual(self.client.get(reverse('collection_export', args=['book', 'pdf'])).status_code, 404)
