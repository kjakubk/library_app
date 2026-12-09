"""Duplikaty, lista życzeń, aplikacja na telefon (PWA), strona główna i wspólny mechanizm kolekcji."""
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from library import duplicates
from library.collection_views import COLLECTION_VIEWS
from library.models import Book, DigitalGame, VideoGame, VinylRecord, WishlistItem


class LoggedIn(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('jakub', password='Haslo-Testowe-123!')
        self.client.force_login(self.user)


class DuplicateTests(LoggedIn):
    def test_book_isbn_variants_and_title_author(self):
        book = Book.objects.create(title='Krew elfów', authors='Andrzej Sapkowski', isbn='978-83-7578-064-2')
        self.assertEqual(duplicates.find('book', {'isbn': '9788375780642'})[0]['pk'], book.pk)
        self.assertEqual(duplicates.find('book', {'isbn': '8375780642'})[0]['pk'], book.pk)  # ISBN-10
        self.assertEqual(duplicates.find('book', {'title': 'krew elfów', 'authors': 'Sapkowski Andrzej, X'}), [])
        self.assertEqual(len(duplicates.find('book', {'title': 'KREW ELFÓW', 'authors': 'Andrzej Sapkowski'})), 1)
        self.assertEqual(duplicates.find('book', {'isbn': '9788328169739'}), [])
        self.assertEqual(duplicates.find('book', {'isbn': '9788375780642'}, exclude_pk=book.pk), [])

    def test_other_collections_need_all_rule_fields(self):
        VinylRecord.objects.create(artist='Kult', title='Spokojnie')
        self.assertEqual(len(duplicates.find('vinyl', {'artist': 'kult', 'title': ' Spokojnie '})), 1)
        self.assertEqual(duplicates.find('vinyl', {'title': 'Spokojnie'}), [])  # bez wykonawcy nie zgadujemy
        self.assertEqual(duplicates.find('nieznana', {'title': 'x'}), [])

    def test_json_endpoint(self):
        game = VideoGame.objects.create(title='Zelda', platform='Switch')
        resp = self.client.get(reverse('duplicates_check'), {'key': 'videogame', 'title': 'zelda', 'platform': 'switch'})
        self.assertEqual(resp.json()['matches'][0]['pk'], game.pk)
        resp = self.client.get(reverse('duplicates_check'), {'key': 'videogame', 'title': 'zelda', 'platform': 'switch', 'exclude': game.pk})
        self.assertEqual(resp.json()['matches'], [])

    def test_create_warns_after_saving_duplicate(self):
        VinylRecord.objects.create(artist='Kult', title='Spokojnie')
        resp = self.client.post(reverse('vinyl_create'), {'artist': 'Kult', 'title': 'Spokojnie', 'disc_count': 1}, follow=True)
        self.assertContains(resp, 'był już w kolekcji')
        self.assertEqual(VinylRecord.objects.count(), 2)

    def test_form_shows_warning_box_for_prefilled_duplicate(self):
        Book.objects.create(title='Diuna', authors='Frank Herbert', isbn='9788382024234')
        resp = self.client.get(reverse('book_create'), {'isbn': '9788382024234'})
        self.assertContains(resp, 'Chyba już to masz')
        self.assertEqual(len(resp.context['duplicates']), 1)
        self.assertContains(resp, 'data-key="book"')


class SharedCollectionViewsTests(LoggedIn):
    def test_every_configured_collection_lists_creates_edits_deletes(self):
        for key, cfg in COLLECTION_VIEWS.items():
            with self.subTest(key=key):
                self.assertEqual(self.client.get(reverse(cfg.list_url), {'sort': '-' + cfg.sorts[0], 'q': 'x'}).status_code, 200)
                self.assertEqual(self.client.get(reverse(cfg.list_url.replace('_list', '_create'))).status_code, 200)

    def test_prefill_from_query_string(self):
        resp = self.client.get(reverse('digital_game_create'), {'title': 'Hades', 'platform': 'Steam', 'nieznane': 'x'})
        self.assertEqual(resp.context['form'].initial, {'title': 'Hades', 'platform': 'Steam'})

    def test_edit_and_delete_and_next(self):
        game = DigitalGame.objects.create(title='Hades', platform='Steam')
        edit = reverse('digital_game_edit', args=[game.pk])
        resp = self.client.post(edit + '?next=/kolekcje/', {'title': 'Hades II', 'platform': 'Steam'})
        self.assertEqual(resp['Location'], '/kolekcje/')
        game.refresh_from_db()
        self.assertEqual(game.title, 'Hades II')
        self.client.post(reverse('digital_game_delete', args=[game.pk]))
        self.assertFalse(DigitalGame.objects.exists())

    def test_digital_list_shows_top_genre_and_cover_count(self):
        DigitalGame.objects.create(title='A', platform='Steam', genre='RPG')
        resp = self.client.get(reverse('digital_game_list'))
        self.assertEqual(resp.context['top_genre'], 'RPG')
        self.assertEqual(resp.context['items_with_covers'], 0)
        self.assertIn('platforms', resp.context)


class WishlistTests(LoggedIn):
    def test_add_acquire_prefills_collection_form(self):
        resp = self.client.post(reverse('wishlist'), {
            'collection': 'book', 'title': 'Wiedźmin. Tom 11', 'creator': 'Simon Spurrier', 'code': '9788328100000',
            'target_price': '34.99', 'priority': 1, 'where': 'Egmont',
        })
        self.assertRedirects(resp, reverse('wishlist'))
        item = WishlistItem.objects.get()
        page = self.client.get(reverse('wishlist'))
        self.assertContains(page, 'Wiedźmin. Tom 11')
        self.assertContains(page, 'Muszę mieć')

        resp = self.client.post(reverse('wishlist_acquired', args=[item.pk]))
        url = urlparse(resp['Location'])
        self.assertEqual(url.path, reverse('book_create'))
        params = parse_qs(url.query)
        self.assertEqual(params['title'], ['Wiedźmin. Tom 11'])
        self.assertEqual(params['authors'], ['Simon Spurrier'])
        self.assertEqual(params['isbn'], ['9788328100000'])
        self.assertEqual(params['purchase_price'], ['34.99'])
        self.assertEqual(params['purchase_place'], ['Egmont'])
        item.refresh_from_db()
        self.assertEqual(item.acquired_on, timezone.localdate())

        form_page = self.client.get(resp['Location'])
        self.assertEqual(form_page.context['form'].initial['title'], 'Wiedźmin. Tom 11')

        self.client.post(reverse('wishlist_restore', args=[item.pk]))
        item.refresh_from_db()
        self.assertIsNone(item.acquired_on)

    def test_warns_when_already_owned(self):
        VideoGame.objects.create(title='Zelda', platform='Switch')
        resp = self.client.post(reverse('wishlist'), {'collection': 'videogame', 'title': 'Zelda', 'creator': 'Switch', 'priority': 2}, follow=True)
        self.assertContains(resp, 'już to masz')
        self.assertContains(resp, 'Już masz:')

    def test_edit_and_delete(self):
        item = WishlistItem.objects.create(title='A', collection='vinyl', target_price=Decimal('10'))
        self.client.post(reverse('wishlist_edit', args=[item.pk]), {'collection': 'vinyl', 'title': 'B', 'priority': 3})
        item.refresh_from_db()
        self.assertEqual(item.title, 'B')
        self.client.post(reverse('wishlist_delete', args=[item.pk]))
        self.assertFalse(WishlistItem.objects.exists())


class PwaAndHomeTests(TestCase):
    def test_pwa_files_public(self):
        m = self.client.get('/manifest.webmanifest')
        self.assertEqual(m.status_code, 200)
        data = m.json()
        self.assertEqual(data['short_name'], 'Gabinet')
        self.assertTrue(any('skanuj' in s['url'] for s in data['shortcuts']))
        sw = self.client.get('/sw.js')
        self.assertEqual(sw.status_code, 200)
        self.assertIn('javascript', sw['Content-Type'])
        self.assertIn("req.mode === 'navigate'", sw.content.decode())
        self.assertEqual(self.client.get('/offline/').status_code, 200)

    def test_home_shows_panels(self):
        from library.models import Loan
        user = User.objects.create_user('jakub', password='x-Haslo-123')
        self.client.force_login(user)
        book = Book.objects.create(title='Diuna')
        Loan.objects.create(item=book, borrower='Ola', due_on=timezone.localdate() - timezone.timedelta(days=1))
        WishlistItem.objects.create(title='Wiedźmin 11', priority=1)
        resp = self.client.get('/')
        self.assertContains(resp, 'Do ogarnięcia')
        self.assertContains(resp, '1 po terminie')
        self.assertContains(resp, 'Wiedźmin 11')
        self.assertContains(resp, 'rel="manifest"')
