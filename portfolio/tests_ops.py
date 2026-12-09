"""Utrzymanie: odtwarzanie kopii, powiadomienia, codzienny przegląd."""
import io
import os
import shutil
import tempfile
import time
import zipfile
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from library.models import Book, Loan
from portfolio.backup import write_backup_zip


class RestoreBackupTests(TransactionTestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.media = os.path.join(self.tmp, 'media')
        os.makedirs(self.media)
        self.override = override_settings(MEDIA_ROOT=self.media, BASE_DIR=self.tmp)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_backup(self):
        path = os.path.join(self.tmp, 'kopia.zip')
        with open(path, 'wb') as fh:
            write_backup_zip(fh, generated_by='test')
        return path

    def test_roundtrip_restores_data_and_photos(self):
        user = User.objects.create_user('jakub', password='Haslo-Testowe-123!')
        book = Book.objects.create(title='Krew elfów', authors='Sapkowski')
        book.image.save('okladka.jpg', ContentFile(b'\xff\xd8\xff' + b'x' * 2000), save=True)
        Loan.objects.create(item=book, borrower='Marek')
        image_path = book.image.path
        backup = self.make_backup()

        with zipfile.ZipFile(backup) as zf:
            self.assertTrue(any(n.startswith('media/') for n in zf.namelist()))
            self.assertFalse(any('..' in n for n in zf.namelist()))

        # Katastrofa: dane i zdjęcie znikają
        Book.objects.all().delete()
        User.objects.all().delete()
        os.remove(image_path)

        out = io.StringIO()
        call_command('przywroc_kopie', backup, '--tak', stdout=out)
        restored = Book.objects.get(title='Krew elfów')
        self.assertEqual(restored.loans.get().borrower, 'Marek')
        self.assertTrue(User.objects.get(username='jakub').check_password('Haslo-Testowe-123!'))
        self.assertTrue(os.path.exists(image_path))
        self.assertTrue(any(f.startswith('przed_przywroceniem_') for f in os.listdir(os.path.join(self.tmp, 'backups'))))
        self.assertIn('Przywrócono dane', out.getvalue())

    def test_check_only_changes_nothing(self):
        Book.objects.create(title='A')
        backup = self.make_backup()
        Book.objects.create(title='B')
        out = io.StringIO()
        call_command('przywroc_kopie', backup, '--sprawdz', stdout=out)
        self.assertIn('library.book: 1', out.getvalue())
        self.assertEqual(Book.objects.count(), 2)

    def test_rejects_bad_archives(self):
        bad = os.path.join(self.tmp, 'zly.zip')
        with zipfile.ZipFile(bad, 'w') as zf:
            zf.writestr('cos.txt', 'x')
        with self.assertRaises(CommandError):
            call_command('przywroc_kopie', bad, '--sprawdz')
        evil = os.path.join(self.tmp, 'evil.zip')
        with zipfile.ZipFile(evil, 'w') as zf:
            zf.writestr('database_dump.json', '[{"model": "library.book", "pk": 1, "fields": {"title": "X"}}]')
            zf.writestr('media/../../poza.txt', 'x')
        Book.objects.create(title='Zostaje')
        with self.assertRaises(CommandError):
            call_command('przywroc_kopie', evil, '--tak', '--bez-kopii-biezacej', stdout=io.StringIO())
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'poza.txt')))
        self.assertTrue(Book.objects.filter(title='Zostaje').exists())  # baza nietknięta
        empty = os.path.join(self.tmp, 'pusty.zip')
        with zipfile.ZipFile(empty, 'w') as zf:
            zf.writestr('database_dump.json', '[]')
        with self.assertRaises(CommandError):
            call_command('przywroc_kopie', empty, '--tak', '--bez-kopii-biezacej', stdout=io.StringIO())
        self.assertTrue(Book.objects.filter(title='Zostaje').exists())


@override_settings(CALLMEBOT_PHONE='48600100200', CALLMEBOT_APIKEY='123')
class NotificationTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.override = override_settings(STATUS_DIR=self.tmp)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_send_and_throttle(self):
        from core import notify
        with mock.patch('core.notify.requests.get') as get:
            get.return_value.status_code = 200
            get.return_value.text = 'Message queued'
            self.assertTrue(notify.send_whatsapp('a', key='k', min_interval=600))
            self.assertFalse(notify.send_whatsapp('a', key='k', min_interval=600))
            self.assertEqual(get.call_count, 1)
            self.assertEqual(get.call_args.kwargs['params']['phone'], '48600100200')

    @override_settings(CALLMEBOT_PHONE='', CALLMEBOT_APIKEY='')
    def test_not_configured_is_silent(self):
        from core import notify
        with mock.patch('core.notify.requests.get') as get:
            self.assertFalse(notify.send_whatsapp('x'))
            get.assert_not_called()

    def test_backup_failure_notifies_and_records_status(self):
        from core.notify import read_status
        with mock.patch('core.notify.send_whatsapp') as send, \
                override_settings(NEXTCLOUD_URL='', NEXTCLOUD_USER='', NEXTCLOUD_APP_PASSWORD=''):
            with self.assertRaises(CommandError):
                call_command('backup_nextcloud', stdout=io.StringIO())
        self.assertIn('NIE powiodła się', send.call_args.args[0])
        self.assertFalse(read_status('backup')['ok'])

    def test_daily_check(self):
        from core.notify import write_status
        book = Book.objects.create(title='Diuna')
        Loan.objects.create(item=book, borrower='Ola', due_on=timezone.localdate() - timedelta(days=3))
        write_status('backup', ok=True, at=time.time() - 3 * 86400)
        with mock.patch('portfolio.management.commands.powiadomienia.send_whatsapp') as send:
            call_command('powiadomienia', stdout=io.StringIO())
        text = send.call_args.args[0]
        self.assertIn('Diuna — Ola', text)
        self.assertIn('sprzed 3.0 dni', text)

        Loan.objects.all().delete()
        write_status('backup', ok=True)
        with mock.patch('portfolio.management.commands.powiadomienia.send_whatsapp') as send, \
                mock.patch('portfolio.management.commands.powiadomienia.shutil.disk_usage') as du:
            du.return_value.free = 100e9
            call_command('powiadomienia', stdout=io.StringIO())
        send.assert_not_called()

    def test_error_handler_sends_in_background(self):
        import logging
        from core.notify import WhatsAppErrorHandler
        handler = WhatsAppErrorHandler()
        with mock.patch('core.notify.send_async') as send:
            try:
                raise ValueError('zepsute')
            except ValueError:
                import sys
                record = logging.LogRecord('django.request', logging.ERROR, __file__, 1, 'Internal Server Error', None, sys.exc_info())
            handler.emit(record)
        self.assertIn('ValueError: zepsute', send.call_args.args[0])
