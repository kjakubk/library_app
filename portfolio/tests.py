import json
from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .cv_utils import bullet_lines, format_months, safe_url, total_experience_months
from .models import CVProfile, CVVersion, Experience, Project, Skill


class CVUtilsTests(TestCase):
    def test_safe_url(self):
        self.assertEqual(safe_url('github.com/jan'), 'https://github.com/jan')
        self.assertEqual(safe_url('https://x.pl/a'), 'https://x.pl/a')
        self.assertEqual(safe_url('javascript:alert(1)'), '')
        self.assertEqual(safe_url('data:text/html,x'), '')
        self.assertEqual(safe_url(''), '')

    def test_bullets(self):
        blocks = bullet_lines('Wstęp\n- jeden\n- dwa\nKoniec')
        self.assertEqual(blocks, [('p', 'Wstęp'), ('ul', ['jeden', 'dwa']), ('p', 'Koniec')])

    def test_durations(self):
        self.assertEqual(format_months(14), '1 rok 2 mies.')
        self.assertEqual(format_months(36), '3 lata')
        self.assertEqual(format_months(60), '5 lat')
        self.assertEqual(format_months(14, 'en'), '1 yr 2 mo')

    def test_overlapping_jobs_not_double_counted(self):
        a = Experience(job_title='A', company='X', start_date=date(2020, 1, 1), end_date=date(2020, 12, 1))
        b = Experience(job_title='B', company='Y', start_date=date(2020, 7, 1), end_date=date(2021, 6, 1))
        self.assertEqual(total_experience_months([a, b]), 18)


class CVViewsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin_test', 'a@example.com', 'Haslo-Testowe-123!')
        self.client.force_login(self.admin)

    def make_profile(self):
        return CVProfile.objects.create(full_name='Jan Test', title='Analityk', email='jan@example.com')

    def test_empty_cv_does_not_create_profile(self):
        resp = self.client.get(reverse('cv_view'))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(CVProfile.objects.exists())
        self.assertContains(resp, 'Uzupełnij profil')

    def test_profile_rejects_javascript_links(self):
        self.client.post(reverse('cv_profile_update'), {'full_name': 'Jan', 'linkedin': 'javascript:alert(1)', 'github': 'github.com/jan'})
        p = CVProfile.objects.get()
        self.assertEqual(p.linkedin, '')
        self.assertEqual(p.github, 'https://github.com/jan')

    def test_pdf(self):
        self.make_profile()
        Experience.objects.create(job_title='Dev', company='Firma', start_date=date(2020, 1, 1), is_current=True, description='- punkt')
        resp = self.client.get(reverse('cv_pdf'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertTrue(resp.content.startswith(b'%PDF'))

    def test_public_link_requires_active_version(self):
        self.make_profile()
        v = CVVersion.objects.create(name='Ogólna', is_public=False)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('cv_public', args=[v.public_token])).status_code, 404)
        v.is_public = True
        v.save()
        resp = self.client.get(reverse('cv_public', args=[v.public_token]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['X-Robots-Tag'], 'noindex, nofollow')
        self.assertNotContains(resp, 'cv-add-btn')
        self.assertEqual(self.client.get(reverse('cv_public_pdf', args=[v.public_token])).status_code, 200)
        # Reszta aplikacji dalej wymaga logowania
        self.assertEqual(self.client.get(reverse('cv_view')).status_code, 302)

    def test_new_link_invalidates_old(self):
        self.make_profile()
        v = CVVersion.objects.create(name='Ogólna', is_public=True)
        old = v.public_token
        self.client.post(reverse('cv_version_new_link', args=[v.pk]))
        v.refresh_from_db()
        self.assertNotEqual(v.public_token, old)
        self.assertEqual(self.client.get(reverse('cv_public', args=[old])).status_code, 404)

    def test_version_with_selected_items(self):
        self.make_profile()
        a = Skill.objects.create(name='Python')
        Skill.objects.create(name='Excel')
        self.client.post(reverse('cv_version_add'), {'name': 'Tylko Python', 'is_public': 'on', 'select_items': 'on', 'skills': [a.pk], 'language': 'en'})
        v = CVVersion.objects.get(name='Tylko Python')
        resp = self.client.get(reverse('cv_public', args=[v.public_token]))
        self.assertContains(resp, 'Python')
        self.assertNotContains(resp, 'Excel')
        self.assertContains(resp, 'Skills')

    def test_reorder(self):
        a = Project.objects.create(title='A')
        b = Project.objects.create(title='B')
        resp = self.client.post(reverse('cv_reorder'), data=json.dumps({'kind': 'project', 'ids': [b.pk, a.pk]}), content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(list(Project.objects.values_list('title', flat=True)), ['B', 'A'])

    def test_delete_item(self):
        a = Project.objects.create(title='A')
        self.client.post(reverse('cv_item_delete', args=['project', a.pk]))
        self.assertFalse(Project.objects.exists())
