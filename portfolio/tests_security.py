import os
import shutil
import tempfile
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import UserTwoFactor
from .security import hash_recovery_code, totp_now, verify_totp

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
PASSWORD = 'Haslo-Testowe-123!'


@override_settings(CACHES=LOCMEM)
class LoginThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_superuser('jakub', 'j@example.com', PASSWORD)

    def test_lockout_after_five_failures(self):
        for _ in range(5):
            self.client.post(reverse('login'), {'username': 'jakub', 'password': 'zle'})
        resp = self.client.post(reverse('login'), {'username': 'jakub', 'password': PASSWORD})
        self.assertEqual(resp.status_code, 429)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_success_resets_counter(self):
        for _ in range(3):
            self.client.post(reverse('login'), {'username': 'jakub', 'password': 'zle'})
        resp = self.client.post(reverse('login'), {'username': 'jakub', 'password': PASSWORD})
        self.assertEqual(resp.status_code, 302)
        self.assertIn('_auth_user_id', self.client.session)


@override_settings(CACHES=LOCMEM)
class TwoFactorTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_superuser('jakub', 'j@example.com', PASSWORD)

    def test_rfc6238_vector(self):
        # RFC 6238, dodatek B: sekret "12345678901234567890", T=59 s → 94287082 (8 cyfr) → 287082 (6 cyfr)
        secret = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'
        self.assertEqual(totp_now(secret, at=59), '287082')
        self.assertIsNotNone(verify_totp(secret, '287082', at=59))
        self.assertIsNone(verify_totp(secret, '287082', last_step=1, at=59))

    def enable_2fa(self):
        self.client.force_login(self.user)
        self.client.post(reverse('security'), {'action': 'start'})
        tf = UserTwoFactor.objects.get(user=self.user)
        resp = self.client.post(reverse('security'), {'action': 'confirm', 'code': totp_now(tf.secret)})
        self.assertContains(resp, 'Kody zapasowe')
        self.client.logout()
        tf.refresh_from_db()
        tf.last_step = None  # pozwól użyć bieżącego kodu jeszcze raz w teście logowania
        tf.save()
        return tf, resp.context['recovery_codes']

    def test_login_requires_code(self):
        tf, _ = self.enable_2fa()
        resp = self.client.post(reverse('login'), {'username': 'jakub', 'password': PASSWORD})
        self.assertRedirects(resp, reverse('login_code'), fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.client.post(reverse('login_code'), {'code': '000000'})
        self.assertNotIn('_auth_user_id', self.client.session)
        resp = self.client.post(reverse('login_code'), {'code': totp_now(tf.secret)})
        self.assertEqual(resp.status_code, 302)
        self.assertIn('_auth_user_id', self.client.session)

    def test_recovery_code_works_once(self):
        tf, codes = self.enable_2fa()
        self.client.post(reverse('login'), {'username': 'jakub', 'password': PASSWORD})
        self.client.post(reverse('login_code'), {'code': codes[0]})
        self.assertIn('_auth_user_id', self.client.session)
        tf.refresh_from_db()
        self.assertNotIn(hash_recovery_code(codes[0]), tf.recovery_hashes)
        self.assertEqual(len(tf.recovery_hashes), 7)

    def test_code_page_without_password_step_redirects(self):
        resp = self.client.get(reverse('login_code'))
        self.assertRedirects(resp, reverse('login'), fetch_redirect_response=False)


class BackupCommandTests(TestCase):
    def test_local_backup_with_rotation(self):
        tmp = tempfile.mkdtemp()
        try:
            for i in range(3):
                open(os.path.join(tmp, f'kolekcja_backup_2020010{i}_000000.zip'), 'wb').close()
            call_command('backup_nextcloud', '--local-dir', tmp, '--keep', '2', stdout=open(os.devnull, 'w'))
            files = sorted(os.listdir(tmp))
            self.assertEqual(len(files), 2)
            self.assertTrue(files[-1].startswith('kolekcja_backup_20'))
            import zipfile
            with zipfile.ZipFile(os.path.join(tmp, files[-1])) as zf:
                self.assertIn('database_dump.json', zf.namelist())
        finally:
            shutil.rmtree(tmp)

    @override_settings(NEXTCLOUD_URL='http://nc.local', NEXTCLOUD_USER='jakub', NEXTCLOUD_APP_PASSWORD='x', NEXTCLOUD_BACKUP_DIR='Kopie/Gabinet')
    def test_nextcloud_upload_and_rotation(self):
        calls = []

        class Resp:
            def __init__(self, code, content=b''):
                self.status_code, self.content = code, content

        listing = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">'
                   + ''.join(f'<d:response><d:href>/remote.php/dav/files/jakub/Kopie/Gabinet/kolekcja_backup_2020010{i}_000000.zip</d:href></d:response>' for i in range(4))
                   + '</d:multistatus>').encode()

        def request(method, url, **kw):
            calls.append((method, url))
            if method == 'MKCOL':
                return Resp(405)
            if method == 'PROPFIND':
                return Resp(207, listing)
            return Resp(201)

        with mock.patch('requests.Session.request', side_effect=request), \
             mock.patch('requests.Session.put', side_effect=lambda url, **kw: request('PUT', url, **kw)), \
             mock.patch('requests.Session.delete', side_effect=lambda url, **kw: request('DELETE', url, **kw)):
            call_command('backup_nextcloud', '--keep', '2', stdout=open(os.devnull, 'w'))
        methods = [m for m, _ in calls]
        self.assertIn('PUT', methods)
        self.assertEqual(methods.count('DELETE'), 2)
        self.assertTrue(any('Kopie/Gabinet/kolekcja_backup_' in u for m, u in calls if m == 'PUT'))


@override_settings(CACHES=LOCMEM, IMMICH_URL='http://immich.local', IMMICH_API_KEY='k', IMMICH_ALBUMS=['11111111-1111-1111-1111-111111111111'])
class ImmichTests(TestCase):
    ALBUM = '11111111-1111-1111-1111-111111111111'
    OTHER = '22222222-2222-2222-2222-222222222222'
    ASSET = '33333333-3333-3333-3333-333333333333'

    def setUp(self):
        cache.clear()
        self.client.force_login(User.objects.create_superuser('jakub', 'j@example.com', PASSWORD))

    def fake(self, method, url, **kw):
        class R:
            status_code = 200
            headers = {'Content-Type': 'image/jpeg'}
            content = b'\xff\xd8jpeg'
            def __init__(s, data=None): s._data = data
            def json(s): return s._data
        if url.endswith('/api/albums'):
            return R([{'id': self.ALBUM, 'albumName': 'Wakacje', 'assetCount': 1, 'albumThumbnailAssetId': self.ASSET},
                      {'id': self.OTHER, 'albumName': 'Prywatny', 'assetCount': 5}])
        if url.endswith(f'/api/albums/{self.ALBUM}'):
            return R({'albumName': 'Wakacje', 'assets': [{'id': self.ASSET, 'type': 'IMAGE', 'fileCreatedAt': '2025-07-01T10:00:00Z'}]})
        return R()

    def test_albums_and_assets(self):
        with mock.patch('requests.request', side_effect=self.fake):
            resp = self.client.get(reverse('immich_albums'))
            self.assertContains(resp, 'Wakacje')
            self.assertNotContains(resp, 'Prywatny')
            resp = self.client.get(reverse('immich_album', args=[self.ALBUM]))
            self.assertContains(resp, self.ASSET)
            resp = self.client.get(reverse('immich_asset', args=[self.ASSET, 'thumbnail']))
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['Content-Type'], 'image/jpeg')
            self.assertEqual(self.client.get(reverse('immich_album', args=[self.OTHER])).status_code, 200)
            self.assertEqual(self.client.get(reverse('immich_asset', args=['44444444-4444-4444-4444-444444444444', 'thumbnail'])).status_code, 404)

    @override_settings(IMMICH_URL='', IMMICH_API_KEY='')
    def test_not_configured_shows_instructions(self):
        resp = self.client.get(reverse('immich_albums'))
        self.assertContains(resp, 'IMMICH_API_KEY')
