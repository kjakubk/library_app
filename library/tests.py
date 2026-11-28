"""
Testy dymne (smoke tests) i testy bezpieczeństwa.
Uruchomienie:  python manage.py test
"""
import json

from django.contrib.auth.models import User
from django.test import TestCase, Client, RequestFactory
from django.urls import reverse

from budget.importer import match_category, clean_amount_str
from budget.models import Category
from core.net_utils import is_safe_external_url, safe_next_url, safe_int
from library.models import DigitalGame, Porcelain, VideoGame


LIST_URLS = [
    'home', 'porcelain_list', 'vinyl_list', 'video_game_list', 'board_game_list',
    'book_list', 'console_list', 'antique_list', 'digital_game_list',
    'budget_dashboard', 'transaction_list', 'account_list', 'budget_settings',
    'planned_expense_list', 'planned_income_list', 'portfolio_gallery', 'cv_view',
]

FORM_URLS = [
    'porcelain_create', 'vinyl_create', 'video_game_create', 'board_game_create',
    'book_create', 'console_create', 'antique_create', 'digital_game_create',
    'transaction_create', 'account_create',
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

    def test_budget_bad_params_do_not_crash(self):
        resp = self.client.get(reverse('budget_dashboard'), {'year': 'abc', 'month': '99'})
        self.assertEqual(resp.status_code, 200)
        resp = self.client.get(reverse('budget_settings'), {'year': '0', 'month': 'x'})
        self.assertEqual(resp.status_code, 200)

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
        self.assertEqual(safe_next_url(rf.get('/', {'next': '/budzet/'}), '/'), '/budzet/')
        self.assertEqual(safe_next_url(rf.get('/', {'next': 'https://evil.example/'}), '/'), '/')
        self.assertEqual(safe_next_url(rf.get('/', {'next': '//evil.example/'}), '/'), '/')

    def test_safe_int(self):
        self.assertEqual(safe_int('5', 1, 1, 12), 5)
        self.assertEqual(safe_int('13', 1, 1, 12), 1)
        self.assertEqual(safe_int('abc', 7), 7)

    def test_amount_parsing(self):
        from decimal import Decimal
        self.assertEqual(clean_amount_str('-1 234,56 PLN'), Decimal('-1234.56'))
        self.assertEqual(clean_amount_str('1,234.56'), Decimal('1234.56'))

    def test_category_rules_use_word_boundaries(self):
        cats = [Category(name='Rozrywka & Wyjścia', category_type='expense'),
                Category(name='Inne wydatki', category_type='expense')]
        self.assertEqual(match_category('BAR Pod Lipą', 'expense', cats).name, 'Rozrywka & Wyjścia')
        self.assertEqual(match_category('Przelew dla Barbara', 'expense', cats).name, 'Inne wydatki')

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

    def test_progress_width_not_localized(self):
        from budget.models import Category, MonthlyBudget, Transaction, Account
        from decimal import Decimal
        from django.utils import timezone
        self.client.get(reverse('budget_dashboard'))  # tworzy domyślne konta
        cat = Category.objects.filter(category_type='expense').first()
        today = timezone.now().date()
        MonthlyBudget.objects.create(category=cat, year=today.year, month=today.month, amount_limit=Decimal('300'))
        Transaction.objects.create(account=Account.objects.first(), category=cat, transaction_type='expense',
                                   amount=Decimal('100'), date=today, title='Test')
        resp = self.client.get(reverse('budget_dashboard'))
        self.assertContains(resp, 'width: 33.33%')
