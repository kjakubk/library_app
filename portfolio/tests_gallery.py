"""Portfolio zdjęć: metadane, warianty WebP, publiczne strony, dodawanie wielu plików,
edycja zbiorcza, oś czasu/mapa/statystyki i import z Immicha."""
import io
import json
import os
import shutil
import tempfile
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from portfolio import photo_media
from portfolio.models import Album, Photo, PortfolioSite


def jpeg_bytes(w=1200, h=800, color=(40, 90, 160), gps=None, model='X-T5'):
    img = Image.new('RGB', (w, h), color)
    exif = Image.Exif()
    exif[0x010F] = 'FUJIFILM'
    exif[0x0110] = model
    exif.get_ifd(0x8769)[0x9003] = '2025:07:14 06:10:00'
    if gps:
        g = exif.get_ifd(0x8825)
        g[1], g[2], g[3], g[4] = 'N', (49, 12, 36.0), 'E', (20, 3, 0.0)
    buf = io.BytesIO()
    img.save(buf, 'JPEG', exif=exif)
    return buf.getvalue()


class MediaTestCase(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media, MEDIA_URL='/media/')
        self.override.enable()
        self.user = User.objects.create_user('jakub', password='Haslo-Testowe-123!')

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def photo(self, album=None, gps=True, **kw):
        p = Photo(album=album, **kw)
        p.image.save('test.jpg', ContentFile(jpeg_bytes(gps=gps)), save=False)
        p.save()
        return p


class MetadataAndRenditionTests(MediaTestCase):
    def test_metadata_filled_on_save(self):
        p = self.photo()
        self.assertEqual((p.width, p.height), (1200, 800))
        self.assertAlmostEqual(p.ratio, 1.5)
        self.assertTrue(p.color.startswith('#'))
        self.assertAlmostEqual(p.gps_lat, 49.21, places=2)
        self.assertAlmostEqual(p.gps_lon, 20.05, places=2)
        self.assertEqual(p.camera, 'FUJIFILM X-T5')
        self.assertEqual(str(p.taken_at), '2025-07-14')

    def test_rendition_is_webp_without_exif_and_not_upscaled(self):
        p = self.photo()
        self.assertEqual(photo_media.widths_for(p), [480, 960, 1200])
        path = photo_media.ensure_rendition(p, 960)
        with Image.open(path) as im:
            self.assertEqual(im.format, 'WEBP')
            self.assertEqual(im.size, (960, 640))
            self.assertFalse(im.getexif().get_ifd(0x8825))
            self.assertNotIn('exif', im.info)
        self.assertTrue(photo_media.rendition_url(p, 960).startswith('/media/renditions/960/'))

    def test_rendition_view_respects_privacy(self):
        album = Album.objects.create(name='Prywatny')
        p = self.photo(album=album)
        url = reverse('photo_rendition', args=[p.pk, 480])
        self.assertEqual(self.client.get(url).status_code, 404)
        album.is_public = True
        album.save()
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'image/webp')
        self.assertEqual(self.client.get(reverse('photo_rendition', args=[p.pk, 777])).status_code, 404)

    def test_gallery_and_album_need_login(self):
        resp = self.client.get(reverse('portfolio_gallery'))
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/logowanie/', resp['Location'])


class PublicPortfolioTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.public = Album.objects.create(name='Tatry', is_public=True)
        self.private = Album.objects.create(name='Rodzina')
        self.p1 = self.photo(album=self.public, title='Grań', is_featured=True, location='Tatry')
        self.p2 = self.photo(album=self.private, title='Urodziny', is_featured=True)

    def test_site_hidden_until_enabled(self):
        site = PortfolioSite.get()
        url = reverse('portfolio_public_site', args=[site.public_token])
        self.assertEqual(self.client.get(url).status_code, 404)
        site.is_public = True
        site.save()
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Grań')
        self.assertNotContains(resp, 'Urodziny')
        self.assertNotContains(resp, 'Rodzina')
        self.assertEqual(resp['X-Robots-Tag'], 'noindex, nofollow')
        self.assertNotContains(resp, self.p1.image.url)  # tylko warianty, nigdy oryginał
        self.assertNotContains(resp, 'data-edit')
        self.assertNotContains(resp, str(round(self.p1.gps_lat, 2)))

    def test_album_link_and_new_token(self):
        url = reverse('portfolio_public_album', args=[self.public.public_token])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(reverse('portfolio_public_album', args=[self.private.public_token])).status_code, 404)
        self.client.force_login(self.user)
        self.client.post(reverse('portfolio_album_new_link', args=[self.public.pk]))
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_exif_and_location_can_be_hidden(self):
        site = PortfolioSite.get()
        site.show_exif = site.show_location = False
        site.save()
        resp = self.client.get(reverse('portfolio_public_album', args=[self.public.public_token]))
        self.assertNotContains(resp, 'data-camera')
        self.assertNotContains(resp, 'data-place')

    def test_share_settings_toggle_albums(self):
        self.client.force_login(self.user)
        self.client.post(reverse('portfolio_share'), {
            'title': 'Moje zdjęcia', 'intro': '', 'is_public': 'on', 'show_exif': 'on',
            'public_albums': [self.private.pk],
        })
        self.public.refresh_from_db()
        self.private.refresh_from_db()
        self.assertFalse(self.public.is_public)
        self.assertTrue(self.private.is_public)
        self.assertTrue(PortfolioSite.get().is_public)


class PrivateGalleryTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def test_multi_upload_into_album(self):
        album = Album.objects.create(name='Laponia')
        files = [SimpleUploadedFile(f'z{i}.jpg', jpeg_bytes(800 + i * 100, 600), content_type='image/jpeg') for i in range(3)]
        resp = self.client.post(reverse('add_photo'), {'images': files, 'album': album.pk, 'tags': 'zorza', 'location': 'Abisko'})
        self.assertRedirects(resp, reverse('portfolio_album', args=[album.pk]))
        photos = list(album.ordered_photos())
        self.assertEqual(len(photos), 3)
        self.assertEqual([p.sort_order for p in photos], [1, 2, 3])
        self.assertTrue(all(p.location == 'Abisko' and p.width for p in photos))

    def test_upload_rejects_non_images(self):
        bad = SimpleUploadedFile('x.jpg', b'not an image', content_type='image/jpeg')
        resp = self.client.post(reverse('add_photo'), {'images': [bad]})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Photo.objects.exists())

    def test_gallery_pages_render(self):
        album = Album.objects.create(name='Tatry', layout='story', intro='Wstęp\n\nDrugi akapit')
        p = self.photo(album=album, title='Grań', description='Opis zdjęcia')
        self.photo(gps=False)
        for name, args in (('portfolio_gallery', []), ('portfolio_albums', []), ('portfolio_album', [album.pk]),
                           ('portfolio_timeline', []), ('portfolio_map', []), ('portfolio_stats', []),
                           ('portfolio_share', []), ('add_photo', []), ('add_album', []), ('edit_album', [album.pk]),
                           ('edit_photo', [p.pk])):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200)
        resp = self.client.get(reverse('portfolio_album', args=[album.pk]))
        self.assertContains(resp, '<p>Drugi akapit</p>', html=True)
        self.assertContains(resp, 'story-item')
        resp = self.client.get(reverse('portfolio_map'))
        self.assertEqual(len(resp.context['points']), 1)
        self.assertEqual(resp.context['without_gps'], 1)
        resp = self.client.get(reverse('portfolio_stats'))
        self.assertContains(resp, 'FUJIFILM X-T5')

    def test_load_more_fragment(self):
        for _ in range(3):
            self.photo(gps=False)
        with mock.patch('portfolio.views_gallery.PAGE_SIZE', 2):
            resp = self.client.get(reverse('portfolio_gallery'))
            self.assertContains(resp, 'data-load-more')
            frag = self.client.get(reverse('portfolio_gallery'), {'page': 2, 'partial': 1})
        self.assertEqual(frag.content.decode().count('class="jitem"'), 1)
        self.assertNotContains(frag, 'gal-tabs')

    def test_bulk_move_tag_feature_delete(self):
        a = self.photo(gps=False, tags='góry')
        b = self.photo(gps=False)
        url = reverse('portfolio_bulk')
        self.client.post(url, {'ids': [a.pk, b.pk], 'action': 'album', 'album': 'nowy', 'new_album': 'Wybrane'})
        album = Album.objects.get(name='Wybrane')
        self.assertEqual(album.photos.count(), 2)
        self.client.post(url, {'ids': [a.pk, b.pk], 'action': 'tags', 'tags': 'Góry, świt'})
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(a.tags, 'góry, świt')
        self.assertEqual(b.tags, 'Góry, świt')
        self.client.post(url, {'ids': [a.pk], 'action': 'feature'})
        a.refresh_from_db()
        self.assertTrue(a.is_featured)
        path = a.image.path
        photo_media.ensure_rendition(a, 480)
        self.client.post(url, {'ids': [a.pk], 'action': 'delete'})
        self.assertFalse(Photo.objects.filter(pk=a.pk).exists())
        self.assertFalse(os.path.exists(path))
        self.assertFalse(os.path.exists(photo_media.rendition_path(a, 480)))

    def test_reorder(self):
        album = Album.objects.create(name='A')
        a, b, c = (self.photo(album=album, gps=False) for _ in range(3))
        resp = self.client.post(reverse('update_photo_order'), json.dumps({'ids': [c.pk, a.pk, b.pk]}), content_type='application/json')
        self.assertEqual(resp.json()['ok'], True)
        self.assertEqual([p.pk for p in album.ordered_photos()], [c.pk, a.pk, b.pk])

    def test_timeline_groups_by_year(self):
        self.photo(gps=False)
        resp = self.client.get(reverse('portfolio_timeline'))
        self.assertEqual(resp.context['years'][0]['year'], 2025)
        self.assertEqual(resp.context['years'][0]['months'][0]['name'], 'Lipiec')


class ImmichImportTests(MediaTestCase):
    ALBUM = '11111111-2222-3333-4444-555555555555'
    A1 = 'aaaaaaaa-0000-0000-0000-000000000001'
    A2 = 'aaaaaaaa-0000-0000-0000-000000000002'
    VID = 'aaaaaaaa-0000-0000-0000-000000000003'

    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.album_data = {'id': self.ALBUM, 'name': 'Islandia', 'description': '', 'assets': [
            {'id': self.A1, 'type': 'IMAGE', 'name': 'a.jpg', 'taken': '2025-06-01'},
            {'id': self.A2, 'type': 'IMAGE', 'name': 'b.HEIC', 'taken': '2025-06-02'},
            {'id': self.VID, 'type': 'VIDEO', 'name': 'c.mov', 'taken': '2025-06-03'},
        ]}

    def info(self, asset_id):
        return {'id': asset_id, 'type': 'IMAGE', 'originalFileName': 'a.jpg' if asset_id == self.A1 else 'b.HEIC',
                'exifInfo': {'make': 'Sony', 'model': 'ILCE-7M4', 'lensModel': 'FE 24-70mm F2.8 GM II', 'fNumber': 4.0,
                             'focalLength': 35.0, 'iso': 400, 'exposureTime': '1/320', 'dateTimeOriginal': '2025-06-01T21:14:00.000Z',
                             'city': 'Vík', 'country': 'Islandia', 'latitude': 63.42, 'longitude': -19.0}}

    def original(self, asset_id):
        if asset_id == self.A1:
            return jpeg_bytes(gps=False), 'image/jpeg'
        return b'heic-bytes', 'image/heic'

    def patches(self):
        return [
            mock.patch('portfolio.immich.album_assets', return_value=self.album_data),
            mock.patch('portfolio.immich.asset_info', side_effect=self.info),
            mock.patch('portfolio.immich.download_original', side_effect=self.original),
            mock.patch('portfolio.immich.fetch_thumbnail', return_value=(jpeg_bytes(1440, 960, gps=False), 'image/jpeg')),
        ]

    def test_import_creates_linked_album_and_skips_duplicates(self):
        ps = self.patches()
        for p in ps:
            p.start()
        try:
            resp = self.client.post(reverse('immich_import', args=[self.ALBUM]), {'target': 'linked'})
            album = Album.objects.get(immich_album_id=self.ALBUM)
            self.assertRedirects(resp, reverse('portfolio_album', args=[album.pk]))
            self.assertEqual(album.name, 'Islandia')
            photos = list(album.ordered_photos())
            self.assertEqual(len(photos), 2)  # film pominięty
            first = Photo.objects.get(immich_asset_id=self.A1)
            self.assertEqual(first.camera, 'Sony ILCE-7M4')
            self.assertEqual(first.aperture, 'f/4')
            self.assertEqual(first.shutter_speed, '1/320s')
            self.assertEqual(first.location, 'Vík, Islandia')
            self.assertAlmostEqual(first.gps_lat, 63.42)
            heic = Photo.objects.get(immich_asset_id=self.A2)
            self.assertTrue(heic.image.name.endswith('.jpg'))
            self.assertEqual(heic.width, 1440)

            # Synchronizacja nic nie dubluje.
            self.client.post(reverse('immich_sync_album', args=[album.pk]))
            self.assertEqual(Photo.objects.count(), 2)
        finally:
            for p in ps:
                p.stop()

    def test_import_selected_into_existing_album(self):
        target = Album.objects.create(name='Wybrane')
        ps = self.patches()
        for p in ps:
            p.start()
        try:
            self.client.post(reverse('immich_import', args=[self.ALBUM]), {'target': target.pk, 'assets': [self.A1]})
        finally:
            for p in ps:
                p.stop()
        self.assertEqual(list(target.photos.values_list('immich_asset_id', flat=True)), [self.A1])
        self.assertFalse(Album.objects.filter(immich_album_id=self.ALBUM).exists())
