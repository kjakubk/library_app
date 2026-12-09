"""
Testy dymne (smoke tests) i testy bezpieczeństwa.
Uruchomienie:  python manage.py test
"""
import json

from django.contrib.auth.models import User
from django.test import TestCase, Client, RequestFactory
from django.urls import reverse

from core.net_utils import is_safe_external_url, safe_next_url, safe_int
from library.models import DigitalGame, Porcelain, VideoGame


LIST_URLS = [
    'home', 'porcelain_list', 'vinyl_list', 'video_game_list', 'board_game_list',
    'book_list', 'console_list', 'antique_list', 'digital_game_list',
    'loan_list', 'portfolio_gallery', 'cv_view',
]

FORM_URLS = [
    'porcelain_create', 'vinyl_create', 'video_game_create', 'board_game_create',
    'book_create', 'console_create', 'antique_create', 'digital_game_create',
]


class SmokeTests(TestCase):
    """Każda strona listy i formularza musi się otworzyć (status 200), także z wyszukiwaniem."""

    def setUp(self):
        self.admin = User.objects.create_superuser('admin_test', 'a@example.com', 'Haslo-Testowe-123!')
        self.client.force_login(self.admin)
        VideoGame.objects.create(title='Wiedźmin 3', platform='PS4')
        DigitalGame.objects.create(title='Hades', platform='Steam')
        Porcelain.objects.create(name='Filiżanka', style='China Blau', signature='Bavaria')

    def test_list_pages(self):
        for name in LIST_URLS:
            with self.subTest(url=name):
                resp = self.client.get(reverse(name))
                self.assertEqual(resp.status_code, 200)

    def test_list_pages_with_search(self):
        for name in LIST_URLS:
            with self.subTest(url=name):
                resp = self.client.get(reverse(name), {'q': 'test'})
                self.assertEqual(resp.status_code, 200)

    def test_form_pages(self):
        for name in FORM_URLS:
            with self.subTest(url=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_digital_game_platform_filter_has_options(self):
        resp = self.client.get(reverse('digital_game_list'))
        self.assertContains(resp, '<option value="Steam"')


class SecurityTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_superuser('admin_test', 'a@example.com', 'Haslo-Testowe-123!')
        self.regular = User.objects.create_user('zwykly', 'z@example.com', 'Haslo-Testowe-123!')

    def test_regular_user_cannot_manage_users(self):
        self.client.force_login(self.regular)
        for name, kwargs in [('user_list', {}), ('user_create', {}),
                             ('user_change_password', {'pk': self.admin.pk})]:
            with self.subTest(url=name):
                resp = self.client.get(reverse(name, kwargs=kwargs))
                self.assertEqual(resp.status_code, 302)
        resp = self.client.post(reverse('user_change_password', kwargs={'pk': self.admin.pk}),
                                {'new_password': 'Nowe-Haslo-987!', 'new_password_confirm': 'Nowe-Haslo-987!'})
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password('Haslo-Testowe-123!'))

    def test_bulk_delete_requires_csrf(self):
        game = DigitalGame.objects.create(title='Hades', platform='Steam')
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        resp = client.post(reverse('digital_game_bulk_delete'),
                           data=json.dumps({'ids': [game.pk]}), content_type='text/plain')
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(DigitalGame.objects.filter(pk=game.pk).exists())

    def test_login_rejects_external_next(self):
        resp = self.client.post(reverse('login') + '?next=https://zla-strona.example',
                                {'username': 'admin_test', 'password': 'Haslo-Testowe-123!'})
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn('zla-strona', resp['Location'])

    def test_new_user_form_not_admin_by_default(self):
        from portfolio.forms import UserAdminCreateForm
        self.assertFalse(UserAdminCreateForm().fields['is_administrator'].initial)

    def test_weak_password_rejected(self):
        from portfolio.forms import UserAdminCreateForm
        form = UserAdminCreateForm(data={'username': 'nowy', 'email': '', 'password': '1234',
                                         'password_confirm': '1234'})
        self.assertFalse(form.is_valid())


class HelperTests(TestCase):

    def test_ssrf_guard(self):
        self.assertFalse(is_safe_external_url('http://127.0.0.1:8000/admin'))
        self.assertFalse(is_safe_external_url('http://192.168.1.226:2283/api'))
        self.assertFalse(is_safe_external_url('file:///etc/passwd'))
        self.assertFalse(is_safe_external_url('http://localhost/'))

    def test_safe_next_url(self):
        rf = RequestFactory()
        self.assertEqual(safe_next_url(rf.get('/', {'next': '/kolekcje/'}), '/'), '/kolekcje/')
        self.assertEqual(safe_next_url(rf.get('/', {'next': 'https://evil.example/'}), '/'), '/')
        self.assertEqual(safe_next_url(rf.get('/', {'next': '//evil.example/'}), '/'), '/')

    def test_safe_int(self):
        self.assertEqual(safe_int('5', 1, 1, 12), 5)
        self.assertEqual(safe_int('13', 1, 1, 12), 1)
        self.assertEqual(safe_int('abc', 7), 7)


class RedesignTests(TestCase):
    """Nowe elementy interfejsu: wyszukiwarka globalna, numery katalogowe, miniatury, strona główna."""

    def setUp(self):
        self.admin = User.objects.create_superuser('admin_test', 'a@example.com', 'Haslo-Testowe-123!')
        self.client.force_login(self.admin)

    def test_global_search(self):
        VideoGame.objects.create(title='Wiedźmin 3', platform='PS4')
        resp = self.client.get(reverse('global_search'), {'q': 'wied'})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['groups'][0]['key'], 'videogame')
        self.assertEqual(data['groups'][0]['items'][0]['title'], 'Wiedźmin 3')
        self.assertTrue(data['groups'][0]['items'][0]['catalog_no'].startswith('GRY-'))

    def test_global_search_short_query(self):
        resp = self.client.get(reverse('global_search'), {'q': 'w'})
        self.assertEqual(resp.json()['groups'], [])

    def test_catalog_no(self):
        from library.templatetags.collection_tags import catalog_no
        self.assertEqual(catalog_no(42, 'POR'), 'POR-0042')
        self.assertEqual(catalog_no(None, 'POR'), '')

    def test_home_shows_collections_and_value(self):
        from decimal import Decimal
        VideoGame.objects.create(title='Gra', platform='PC', price=Decimal('100'))
        Porcelain.objects.create(name='Filiżanka', price='40 - 60 zł')
        resp = self.client.get(reverse('home'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['total_value'], Decimal('140'))
        self.assertContains(resp, 'coll-tile')

    def test_thumbnail_is_generated(self):
        import io, os, shutil, tempfile
        from PIL import Image
        from django.core.files.base import ContentFile
        from django.test import override_settings
        from library.templatetags.collection_tags import thumb
        tmp = tempfile.mkdtemp()
        try:
            with override_settings(MEDIA_ROOT=tmp, MEDIA_URL='/media/'):
                buf = io.BytesIO()
                Image.new('RGB', (2000, 1500), (40, 70, 120)).save(buf, 'PNG')
                game = DigitalGame(title='Hades', platform='Steam')
                game.cover_image.save('big.png', ContentFile(buf.getvalue()), save=True)
                url = thumb(game.cover_image, 480)
                self.assertTrue(url.startswith('/media/thumbs/480/'))
                path = os.path.join(tmp, url[len('/media/'):])
                with Image.open(path) as t:
                    self.assertEqual(max(t.size), 480)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class BookDataSourcesTests(TestCase):
    """Parsowanie e-ISBN (ONIX) i katalogu BN (MARC), scalanie źródeł, rozpoznawanie zaślepek okładek."""

    FIXTURES = __import__('pathlib').Path(__file__).resolve().parent / 'test_fixtures'

    def test_parse_onix(self):
        from library.book_services import parse_onix
        d = parse_onix((self.FIXTURES / 'onix_sample.xml').read_bytes())
        self.assertEqual(d['title'], 'Ostatnie życzenie')
        self.assertEqual(d['subtitle'], 'opowiadania')
        self.assertEqual(d['authors'], 'Andrzej Sapkowski')
        self.assertEqual(d['series'], 'Saga o wiedźminie')
        self.assertEqual(d['volume'], '1')
        self.assertEqual(d['page_count'], 332)
        self.assertEqual(d['format'], 'Oprawa miękka')
        self.assertEqual(d['published_at'], '2014')
        self.assertEqual(d['description'], 'Pierwszy tom sagi.')
        self.assertTrue(d['covers'][0].endswith('.jpg'))

    def test_bookstore_cover_url_from_ean(self):
        from library.book_services import bookstore_cover_candidates
        # Adresy sprawdzone na stronach taniaksiazka.pl (folder = MD5(EAN)[:3]).
        self.assertEqual(bookstore_cover_candidates('9788328169739'),
                         ['https://bigimg.taniaksiazka.pl/images/popups/4B2/9788328169739.jpg'])
        self.assertEqual(bookstore_cover_candidates('978-83-8241-138-6'),
                         ['https://bigimg.taniaksiazka.pl/images/popups/1A4/9788382411386.jpg'])
        # ISBN-10 jest zamieniany na EAN-13
        self.assertEqual(bookstore_cover_candidates('8328169738'), bookstore_cover_candidates('9788328169739'))
        self.assertEqual(bookstore_cover_candidates(''), [])

    def test_bookstore_cover_is_a_candidate_before_open_library(self):
        from unittest import mock
        from library import book_services as bs
        seen = []

        def fake_rank(urls, limit=4):
            seen.extend(urls)
            return [{'url': urls[0], 'width': 600, 'height': 900}]

        with mock.patch.object(bs, 'SOURCES', [('Pusta', lambda isbn: {})]), mock.patch.object(bs, 'rank_covers', side_effect=fake_rank):
            data = bs.get_unified_book_data('9788328169739')
        self.assertTrue(seen[0].startswith('https://bigimg.taniaksiazka.pl/'))
        self.assertTrue(any('openlibrary' in u for u in seen[1:]))
        self.assertEqual(data['cover_url'], seen[0])

    MARC_TMPL = ('<record xmlns="http://www.loc.gov/MARC21/slim">{fields}</record>')

    def marc(self, *fields):
        xml = ''
        for tag, subs in fields:
            xml += f'<datafield tag="{tag}" ind1=" " ind2=" ">' + ''.join(
                f'<subfield code="{c}">{v}</subfield>' for c, v in subs) + '</datafield>'
        return self.MARC_TMPL.format(fields=xml).encode('utf-8')

    def test_marc_skips_publisher_imprint_series(self):
        from library.book_services import parse_marcxml
        d = parse_marcxml(self.marc(
            ('245', [('a', 'Niedźwiedź i motyl /'), ('c', 'scen. Simon Spurrier.')]),
            ('490', [('a', 'Klub Świata Komiksu ;'), ('v', 'album 3765')]),
            ('490', [('a', 'Wiedźmin ;'), ('v', 't. 10')]),
        ))
        self.assertEqual(d['title'], 'Niedźwiedź i motyl')
        self.assertEqual(d['series'], 'Wiedźmin')
        self.assertEqual(d['volume'], '10')
        self.assertEqual(d['publisher_series'], 'Klub Świata Komiksu ; album 3765')

    def test_marc_series_from_title_parts(self):
        from library.book_services import parse_marcxml
        d = parse_marcxml(self.marc(
            ('245', [('a', 'Wiedźmin.'), ('n', 'T. 10,'), ('p', 'Niedźwiedź i motyl /')]),
            ('490', [('a', 'Klub Świata Komiksu ;'), ('v', 'album 3765')]),
        ))
        self.assertEqual((d['title'], d['series'], d['volume']), ('Niedźwiedź i motyl', 'Wiedźmin', '10'))

    def test_marc_only_imprint_leaves_series_empty(self):
        from library.book_services import parse_marcxml
        d = parse_marcxml(self.marc(
            ('245', [('a', 'Niedźwiedź i motyl')]),
            ('490', [('a', 'Klub Świata Komiksu'), ('v', 'album 3765')]),
        ))
        self.assertNotIn('series', d)
        self.assertNotIn('volume', d)

    def test_marc_regular_series_kept(self):
        from library.book_services import parse_marcxml
        d = parse_marcxml(self.marc(('245', [('a', 'Krew elfów')]), ('490', [('a', 'Saga o wiedźminie ;'), ('v', 't. 3')])))
        self.assertEqual((d['series'], d['volume']), ('Saga o wiedźminie', '3'))

    def test_parse_marcxml(self):
        from library.book_services import parse_marcxml
        d = parse_marcxml((self.FIXTURES / 'marc_sample.xml').read_bytes())
        self.assertEqual(d['title'], 'Ostatnie życzenie')
        self.assertEqual(d['authors'], 'Andrzej Sapkowski')
        self.assertEqual(d['translators'], 'Anna Nowak')
        self.assertEqual(d['illustrators'], 'Piotr Wiśniewski')
        self.assertEqual(d['page_count'], 332)
        self.assertEqual(d['publisher'], 'SuperNowa')
        self.assertEqual(d['edition'], 'Wydanie 3')
        self.assertEqual(d['language'], 'PL')
        self.assertIn('Fantastyka', d['categories'])

    def test_placeholder_detection(self):
        from PIL import Image, ImageDraw
        from library.book_services import looks_like_placeholder
        blank = Image.new('RGB', (128, 190), (245, 245, 245))
        ImageDraw.Draw(blank).text((10, 90), 'Image not available', fill=(150, 150, 150))
        self.assertTrue(looks_like_placeholder(blank))
        cover = Image.new('RGB', (128, 190), (30, 60, 120))
        d = ImageDraw.Draw(cover)
        for i in range(0, 190, 12):
            d.rectangle([0, i, 128, i + 6], fill=(200, 80, 40))
        self.assertFalse(looks_like_placeholder(cover))

    def test_unified_data_merges_sources(self):
        from unittest import mock
        from library import book_services as bs
        fake_sources = [
            ('e-ISBN (Biblioteka Narodowa)', lambda isbn: {'title': 'Tytuł z e-ISBN', 'series': 'Seria', 'covers': ['https://example.org/a.jpg']}),
            ('Katalog Biblioteki Narodowej', lambda isbn: {'title': 'Tytuł z BN', 'translators': 'Anna Nowak', 'page_count': 300}),
            ('Google Books', lambda isbn: (_ for _ in ()).throw(RuntimeError('brak sieci'))),
            ('Open Library', lambda isbn: {}),
        ]
        with mock.patch.object(bs, 'SOURCES', fake_sources), \
             mock.patch.object(bs, 'rank_covers', lambda urls, limit=4: [{'url': u, 'width': 600, 'height': 900} for u in urls[:1]]):
            d = bs.get_unified_book_data('978-83-7578-063-5')
        self.assertEqual(d['title'], 'Tytuł z e-ISBN')
        self.assertEqual(d['translators'], 'Anna Nowak')
        self.assertEqual(d['page_count'], 300)
        self.assertEqual(d['series'], 'Seria')
        self.assertEqual(d['cover_url'], 'https://example.org/a.jpg')
        self.assertEqual(d['sources_used'], ['e-ISBN (Biblioteka Narodowa)', 'Katalog Biblioteki Narodowej'])

    def test_isbn_variants(self):
        from library.book_services import get_all_isbn_variants, isbn13_of
        self.assertEqual(get_all_isbn_variants('83-7578-063-5'), ['8375780635', '9788375780635'])
        self.assertEqual(isbn13_of('8375780635'), '9788375780635')

    def test_book_form_uses_local_scanner_and_cropper(self):
        admin = User.objects.create_superuser('admin_test', 'a@example.com', 'Haslo-Testowe-123!')
        self.client.force_login(admin)
        resp = self.client.get(reverse('book_create'))
        self.assertContains(resp, 'vendor/html5-qrcode/html5-qrcode.min.js')
        self.assertContains(resp, 'vendor/cropperjs/cropper.min.js')
        self.assertContains(resp, 'id="coverPhotoBtn"')


class IsbnDiagnosticsTests(TestCase):
    def test_diagnostics_page_reports_sources(self):
        from unittest import mock
        from library import book_services as bs
        admin = User.objects.create_superuser('admin_test', 'a@example.com', 'Haslo-Testowe-123!')
        self.client.force_login(admin)
        fake = [('e-ISBN (Biblioteka Narodowa)', lambda i: {'title': 'Wiedźmin T.10', 'covers': ['https://example.org/c.jpg']}),
                ('Google Books', lambda i: {})]
        with mock.patch.object(bs, 'SOURCES', fake), \
             mock.patch.object(bs, 'explain_cover', lambda url: (None, 'za mały obraz (90×120px)')), \
             mock.patch.object(bs, 'find_cover_in_openlibrary_search', lambda t, a=None: []):
            resp = self.client.get(reverse('book_isbn_diagnostics'), {'isbn': '9788328169739'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Wiedźmin T.10')
        self.assertContains(resp, 'brak rekordu dla tego ISBN')
        self.assertContains(resp, 'za mały obraz')
