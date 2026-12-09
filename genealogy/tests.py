import json
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from . import dates as gdates
from . import gedcom, services
from .models import ChildLink, Event, Family, Media, Person, Place, TreeSettings
from .views import link_relative

SAMPLE = (Path(__file__).parent / 'test_fixtures' / 'myheritage_sample.ged').read_text(encoding='utf-8')


def by_name(given):
    return Person.objects.get(given_names__startswith=given)


class DatesTests(TestCase):
    def test_parse_and_display(self):
        self.assertEqual(gdates.parse('12 JAN 1900')['display'], '12 stycznia 1900')
        self.assertEqual(gdates.parse('ABT 1900')['display'], 'ok. 1900')
        self.assertEqual(gdates.parse('BET 1890 AND 1900')['year'], 1890)
        self.assertIsNone(gdates.parse('')['sort'])

    def test_from_user(self):
        self.assertEqual(gdates.from_user('12.01.1900'), '12 JAN 1900')
        self.assertEqual(gdates.from_user('ok. 1900'), 'ABT 1900')
        self.assertEqual(gdates.from_user('marzec 1945'), 'MAR 1945')
        self.assertEqual(gdates.from_user('3 marca 1921'), '3 MAR 1921')


class GedcomTests(TestCase):
    def test_import_structure(self):
        result = gedcom.import_gedcom(SAMPLE)
        self.assertEqual(result.people_new, 9)
        self.assertEqual(result.families, 4)
        stan = by_name('Stanisław')
        self.assertFalse(stan.is_living)
        self.assertEqual(stan.birth_year, 1921)
        self.assertIsNotNone(stan.birth_place.lat)
        helena = by_name('Helena')
        self.assertEqual(helena.surname, 'Kowalska')
        self.assertEqual(helena.birth_surname, 'Wiśniewska')
        self.assertFalse(helena.is_living)  # DEAT Y bez daty
        jakub = by_name('Jakub')
        self.assertTrue(jakub.is_living)
        self.assertEqual(jakub.nickname, 'Kuba')
        self.assertEqual(ChildLink.objects.get(child=by_name('Zosia')).relation, 'adopted')
        self.assertFalse(by_name('Piotr').is_living)  # urodzony ponad 110 lat temu
        self.assertIn('linki do 1 zdjęć', ' '.join(result.warnings))

    def test_reimport_is_idempotent_and_keeps_manual_events(self):
        gedcom.import_gedcom(SAMPLE)
        stan = by_name('Stanisław')
        Event.objects.create(person=stan, type='EVEN', title='Ręczne')
        events_before = Event.objects.count()
        result = gedcom.import_gedcom(SAMPLE)
        self.assertEqual((result.people_new, result.people_updated), (0, 9))
        self.assertEqual(Person.objects.count(), 9)
        self.assertEqual(Family.objects.count(), 4)
        self.assertEqual(Event.objects.count(), events_before)
        self.assertTrue(stan.events.filter(title='Ręczne').exists())

    def test_export_roundtrip(self):
        gedcom.import_gedcom(SAMPLE)
        text = gedcom.export_gedcom()
        self.assertTrue(text.startswith('0 HEAD'))
        self.assertIn('_MARNM Kowalska', text)
        Person.objects.all().delete()
        Family.objects.all().delete()
        result = gedcom.import_gedcom(text)
        self.assertEqual(result.people_new, 9)
        self.assertEqual(by_name('Helena').birth_surname, 'Wiśniewska')
        self.assertEqual(len(by_name('Jakub').parents()), 2)

    def test_decode_cp1250(self):
        self.assertIn('Łódź', gedcom.decode('0 HEAD\n1 PLAC Łódź'.encode('cp1250')))

    def test_photo_download(self):
        with mock.patch('core.net_utils.safe_download_image', return_value=b'\xff\xd8\xff' + b'0' * 100), \
                mock.patch('core.net_utils.guess_image_extension', return_value='jpg'):
            result = gedcom.import_gedcom(SAMPLE, download_photos=True)
        self.assertEqual(result.photos, 1)
        self.assertEqual(Media.objects.count(), 1)
        self.assertTrue(Media.objects.first().person.photo)


class TreeServiceTests(TestCase):
    def setUp(self):
        gedcom.import_gedcom(SAMPLE)
        self.jakub = by_name('Jakub')

    def test_tree_data_private(self):
        data = services.tree_data(self.jakub, services.Viewer.private())
        self.assertEqual(data['focus']['given'], 'Jakub')
        self.assertEqual(data['focus']['father']['given'], 'Andrzej')
        self.assertEqual(data['focus']['father']['father']['given'], 'Stanisław')
        self.assertEqual(data['focus']['father']['father']['father']['given'], 'Piotr')
        self.assertTrue(data['siblings'])
        self.assertTrue(data['families'][0]['children'])

    def test_public_viewer_hides_living(self):
        settings_obj = TreeSettings.get()
        viewer = services.Viewer.for_token(settings_obj)
        data = services.tree_data(self.jakub, viewer)
        self.assertTrue(data['focus']['hidden'])
        self.assertEqual(data['focus']['name'], 'Osoba żyjąca')
        self.assertNotIn('father', data['focus'])  # przodkowie ukrytej osoby nie są rozwijani
        self.assertEqual(data['families'], [])
        stan = services.tree_data(by_name('Stanisław'), viewer)
        self.assertFalse(stan['focus']['hidden'])
        self.assertIn('/drzewo-publiczne/', stan['focus']['url'])

    def test_timeline(self):
        items = services.timeline(by_name('Stanisław'), services.Viewer.private())
        kinds = [i['kind'] for i in items]
        self.assertEqual(kinds[0], 'birth')
        self.assertIn('death', kinds)
        self.assertIn('child', kinds)


class LinkRelativeTests(TestCase):
    def test_parents_children_partner_siblings(self):
        me = Person.objects.create(given_names='Ja', surname='Test', sex='M')
        dad = Person.objects.create(given_names='Tata', surname='Test')
        mom = Person.objects.create(given_names='Mama', surname='Test')
        self.assertTrue(link_relative(me, 'ojciec', dad)[0])
        self.assertTrue(link_relative(me, 'matka', mom)[0])
        dad.refresh_from_db()
        self.assertEqual(dad.sex, 'M')
        self.assertEqual({p.pk for p in me.parents()}, {dad.pk, mom.pk})
        self.assertEqual(Family.objects.count(), 1)
        other_dad = Person.objects.create(given_names='Drugi', sex='M')
        ok, msg = link_relative(me, 'ojciec', other_dad)
        self.assertFalse(ok)
        sis = Person.objects.create(given_names='Siostra', sex='F')
        link_relative(me, 'rodzenstwo', sis)
        self.assertEqual(me.siblings(), [sis])
        wife = Person.objects.create(given_names='Żona', sex='F')
        link_relative(me, 'partner', wife)
        kid = Person.objects.create(given_names='Dziecko')
        link_relative(me, 'dziecko', kid)
        self.assertEqual(set(kid.parents()), {me, wife})
        self.assertFalse(link_relative(me, 'partner', me)[0])


class ViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('jan', password='x')
        self.client.force_login(self.user)
        gedcom.import_gedcom(SAMPLE)
        self.stan = by_name('Stanisław')

    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('genealogy_tree')).status_code, 302)

    def test_pages_render(self):
        urls = [
            reverse('genealogy_tree'), reverse('genealogy_tree') + f'?osoba={self.stan.pk}&widok=wachlarz',
            reverse('genealogy_people'), reverse('genealogy_people') + '?q=kowal', reverse('genealogy_people') + '?litera=K',
            reverse('genealogy_person', args=[self.stan.pk]), reverse('genealogy_person_edit', args=[self.stan.pk]),
            reverse('genealogy_person_create'), reverse('genealogy_relative_add', args=[self.stan.pk, 'dziecko']),
            reverse('genealogy_event_add', args=[self.stan.pk]), reverse('genealogy_map'), reverse('genealogy_import'),
            reverse('genealogy_settings'), reverse('genealogy_family_edit', args=[Family.objects.first().pk]),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_empty_tree(self):
        Person.objects.all().delete()
        response = self.client.get(reverse('genealogy_tree'))
        self.assertContains(response, 'Zacznij swoje drzewo')

    def test_api(self):
        data = self.client.get(reverse('genealogy_api', args=[self.stan.pk])).json()
        self.assertEqual(data['focus']['id'], self.stan.pk)
        self.assertEqual(data['focus']['father']['given'], 'Piotr')

    def test_profile_contents(self):
        response = self.client.get(reverse('genealogy_person', args=[self.stan.pk]))
        self.assertContains(response, 'Oś życia')
        self.assertContains(response, 'Emigracja')
        self.assertContains(response, 'mapPoints')

    def test_edit_person_converts_dates(self):
        response = self.client.post(reverse('genealogy_person_edit', args=[self.stan.pk]), {
            'given_names': 'Stanisław', 'surname': 'Kowalski', 'sex': 'M', 'birth_date': '3.03.1921',
            'birth_place_name': 'Nowe Miejsce', 'death_date': 'ok. 1989', 'notes': '',
        })
        self.assertEqual(response.status_code, 302)
        self.stan.refresh_from_db()
        self.assertEqual(self.stan.birth_date, '3 MAR 1921')
        self.assertEqual(self.stan.death_date, 'ABT 1989')
        self.assertEqual(self.stan.birth_place.name, 'Nowe Miejsce')
        self.assertFalse(self.stan.is_living)

    def test_add_new_and_existing_relative(self):
        jakub = by_name('Jakub')
        url = reverse('genealogy_relative_add', args=[jakub.pk, 'dziecko'])
        fam = jakub.own_families[0]
        response = self.client.post(url, {'given_names': 'Nowy', 'surname': 'Kowalski', 'sex': 'M', 'is_living': 'on', 'rodzina': fam.pk})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ChildLink.objects.filter(family=fam, child__given_names='Nowy').exists())
        # istniejąca osoba jako partner
        other = Person.objects.create(given_names='Inna', surname='Osoba', sex='F')
        self.client.post(reverse('genealogy_relative_add', args=[jakub.pk, 'partner']), {'existing': other.pk, 'sex': 'U'})
        self.assertIn(other, jakub.partners())
        # brak danych → błąd formularza, nic nie powstaje
        count = Person.objects.count()
        response = self.client.post(url, {'sex': 'U'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Person.objects.count(), count)

    def test_second_father_is_refused(self):
        jakub = by_name('Jakub')
        count = Person.objects.count()
        response = self.client.post(reverse('genealogy_relative_add', args=[jakub.pk, 'ojciec']),
                                    {'given_names': 'Drugi', 'surname': 'Ojciec', 'sex': 'M'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'ma już ojca')
        self.assertEqual(Person.objects.count(), count)  # wycofane

    def test_event_add_edit_delete(self):
        url = reverse('genealogy_event_add', args=[self.stan.pk])
        self.client.post(url, {'type': 'MILI', 'title': 'Wojsko', 'date': '1939', 'place_name': 'Lwów', 'description': ''})
        event = self.stan.events.get(type='MILI')
        self.assertFalse(event.from_gedcom)
        self.client.post(reverse('genealogy_event_edit', args=[event.pk]), {'usun': '1'})
        self.assertFalse(Event.objects.filter(pk=event.pk).exists())

    def test_media_upload_and_portrait(self):
        from io import BytesIO
        from PIL import Image
        buf = BytesIO()
        Image.new('RGB', (40, 40), 'red').save(buf, 'JPEG')
        upload = SimpleUploadedFile('foto.jpg', buf.getvalue(), content_type='image/jpeg')
        self.client.post(reverse('genealogy_media_add', args=[self.stan.pk]), {'file': upload, 'kind': 'photo', 'title': 'Ślub', 'portret': '1'})
        media = self.stan.media.get()
        self.stan.refresh_from_db()
        self.assertEqual(self.stan.photo.name, media.file.name)
        bad = SimpleUploadedFile('x.exe', b'MZ', content_type='application/octet-stream')
        self.client.post(reverse('genealogy_media_add', args=[self.stan.pk]), {'file': bad, 'kind': 'photo'})
        self.assertEqual(self.stan.media.count(), 1)
        self.client.post(reverse('genealogy_media_delete', args=[media.pk]))
        self.stan.refresh_from_db()
        self.assertFalse(self.stan.photo)

    def test_delete_person_cleans_empty_families(self):
        piotr = by_name('Piotr')
        families = Family.objects.count()
        self.client.post(reverse('genealogy_person_delete', args=[piotr.pk]))
        self.assertFalse(Person.objects.filter(pk=piotr.pk).exists())
        self.assertEqual(Family.objects.count(), families)  # rodzina zostaje, bo ma dziecko (Stanisława)

    def test_import_page_spawns_background_job(self):
        upload = SimpleUploadedFile('drzewo.ged', SAMPLE.encode('utf-8'))
        with mock.patch('genealogy.views.subprocess.Popen') as popen:
            response = self.client.post(reverse('genealogy_import'), {'file': upload, 'download_photos': 'on'})
        self.assertEqual(response.status_code, 302)
        args = popen.call_args.args[0]
        self.assertIn('import_gedcom', args)
        self.assertIn('--zdjecia', args)
        bad = SimpleUploadedFile('x.ged', b'hello world')
        response = self.client.post(reverse('genealogy_import'), {'file': bad})
        self.assertContains(response, 'GEDCOM')

    def test_import_command(self):
        from django.core.management import call_command
        from core.notify import read_status
        path = Path(self.id().replace('.', '_') + '.ged')
        tmp = Path(__import__('tempfile').mkdtemp()) / path
        tmp.write_text(SAMPLE, encoding='utf-8')
        call_command('import_gedcom', str(tmp), stdout=open('/dev/null', 'w'))
        status = read_status('genealogy_import')
        self.assertTrue(status['ok'])
        self.assertIn('9 zaktualizowanych', status['message'])

    def test_export(self):
        response = self.client.get(reverse('genealogy_export'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertIn(b'0 TRLR', response.content)


class PublicTests(TestCase):
    def setUp(self):
        gedcom.import_gedcom(SAMPLE)
        self.settings_obj = TreeSettings.get()
        self.token = self.settings_obj.public_token

    def test_disabled_by_default(self):
        self.assertEqual(self.client.get(reverse('genealogy_public_tree', args=[self.token])).status_code, 404)

    def test_public_link(self):
        self.settings_obj.is_public = True
        self.settings_obj.save()
        jakub, stan = by_name('Jakub'), by_name('Stanisław')
        response = self.client.get(reverse('genealogy_public_tree', args=[self.token]) + f'?osoba={jakub.pk}')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'noindex')
        self.assertNotContains(response, 'Jakub')
        self.assertNotContains(response, 'Kuba')
        self.assertEqual(self.client.get(reverse('genealogy_public_tree', args=['zly-token'])).status_code, 404)
        # profil zmarłego — tak; żyjącego — nie
        response = self.client.get(reverse('genealogy_public_person', args=[self.token, stan.pk]))
        self.assertContains(response, 'Stanisław')
        self.assertNotContains(response, 'Jakub')  # wnuk żyje → anonimowy
        self.assertNotContains(response, 'Edytuj')
        self.assertEqual(self.client.get(reverse('genealogy_public_person', args=[self.token, jakub.pk])).status_code, 404)
        api = self.client.get(reverse('genealogy_public_api', args=[self.token, jakub.pk])).json()
        self.assertEqual(api['focus']['name'], 'Osoba żyjąca')
        self.assertNotIn('Jakub', json.dumps(api, ensure_ascii=False))

    def test_new_token_invalidates_old(self):
        self.settings_obj.is_public = True
        self.settings_obj.save()
        old = self.token
        self.settings_obj.regenerate_token()
        self.assertEqual(self.client.get(reverse('genealogy_public_tree', args=[old])).status_code, 404)

    def test_show_living_option(self):
        self.settings_obj.is_public = True
        self.settings_obj.show_living = True
        self.settings_obj.save()
        jakub = by_name('Jakub')
        response = self.client.get(reverse('genealogy_public_person', args=[self.token, jakub.pk]))
        self.assertContains(response, 'Jakub')


class PlaceTests(TestCase):
    def test_place_get(self):
        self.assertIsNone(Place.get('  '))
        self.assertEqual(Place.get('Słupsk, Polska'), Place.get('Słupsk, Polska'))
        self.assertEqual(Place.get('Słupsk, Polska').short, 'Słupsk')


class PolishCharactersTests(TestCase):
    def test_conc_split_inside_letter(self):
        """MyHeritage zawija linie w środku litery UTF-8 — po sklejeniu CONC litera ma być cała."""
        name = 'Kopińska'.encode('utf-8')
        cut = name.index(b'\xc5') + 1
        raw = (b'0 HEAD\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME Anna /' + name[:cut] + b'\n2 CONC ' + name[cut:] + b'/\n'
               b'1 BIRT\n2 PLAC \xc5\x81\xc3\xb3d\xc5\xba\n0 TRLR\n')
        gedcom.import_gedcom(gedcom.decode(raw))
        person = Person.objects.get()
        self.assertEqual(person.surname, 'Kopińska')
        self.assertEqual(person.birth_place.name, 'Łódź')

    def test_utf8_without_header_and_cp1250(self):
        self.assertIn('Kulińska', gedcom.decode('0 HEAD\n1 NAME Ewa /Kulińska/\n'.encode('utf-8') + b'\xc5'))
        self.assertIn('Łódź', gedcom.decode('0 HEAD\n1 CHAR ANSI\n1 PLAC Łódź'.encode('cp1250')))

    def test_repair_existing_garbled_data(self):
        from django.apps import apps
        from .repair import repair
        bad = 'Kopińska'.encode('utf-8').decode('latin-1')
        good_place = Place.objects.create(name='Łódź')
        bad_place = Place.objects.create(name='Łódź'.encode('utf-8').decode('latin-1'), lat=51.7, lon=19.4)
        p = Person.objects.create(given_names='Józef', surname=bad, birth_place=bad_place)
        ok = Person.objects.create(given_names='Łucja', surname='Kowalska')
        repair(apps.get_model)
        p.refresh_from_db()
        ok.refresh_from_db()
        self.assertEqual(p.surname, 'Kopińska')
        self.assertEqual(p.given_names, 'Józef')  # poprawne „ó” zostaje nietknięte
        self.assertEqual(ok.given_names, 'Łucja')
        self.assertEqual(p.birth_place, good_place)  # zepsute miejsce scalone z poprawnym
        self.assertFalse(Place.objects.filter(pk=bad_place.pk).exists())
        good_place.refresh_from_db()
        self.assertEqual(good_place.lat, 51.7)


class HomePersonTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_user('jan', password='x'))
        gedcom.import_gedcom(SAMPLE)

    def test_set_home_from_tree_and_profile(self):
        stan = by_name('Stanisław')
        r = self.client.post(reverse('genealogy_set_home', args=[stan.pk]), HTTP_X_REQUESTED_WITH='fetch')
        self.assertEqual(r.json(), {'ok': True, 'home': stan.pk})
        self.assertEqual(TreeSettings.get().home_person, stan)
        r = self.client.get(reverse('genealogy_tree'))
        self.assertEqual(json.loads(r.context['tree'] and json.dumps(r.context['tree']))['focus']['id'], stan.pk)
        self.assertContains(r, f'data-home-id="{stan.pk}"')
        jakub = by_name('Jakub')
        r = self.client.post(reverse('genealogy_set_home', args=[jakub.pk]), {'next': 'https://evil.example/'})
        self.assertEqual(r['Location'], reverse('genealogy_tree'))  # obcy adres odrzucony
        self.assertContains(self.client.get(reverse('genealogy_person', args=[jakub.pk])), 'Osoba startowa')
        self.assertEqual(self.client.get(reverse('genealogy_set_home', args=[jakub.pk])).status_code, 405)

    def test_search(self):
        r = self.client.get(reverse('genealogy_search'), {'q': 'wiśniew'}).json()
        self.assertEqual([n['given'] for n in r['results']], ['Helena'])
        self.assertEqual(self.client.get(reverse('genealogy_search')).json(), {'results': []})
        self.client.logout()
        self.assertEqual(self.client.get(reverse('genealogy_search'), {'q': 'a'}).status_code, 302)


class AllGenerationsTests(TestCase):
    def make_line(self, n):
        """Linia prosta: osoba, ojciec, dziadek… n pokoleń w górę (każdy z żoną)."""
        child = me = Person.objects.create(given_names='Gen0', sex='M')
        for g in range(1, n + 1):
            dad = Person.objects.create(given_names=f'Gen{g}', sex='M')
            mom = Person.objects.create(given_names=f'Mama{g}', sex='F')
            fam = Family.objects.create(partner1=mom, partner2=dad)  # celowo odwrotnie — kolejność po płci
            ChildLink.objects.create(family=fam, child=child)
            child = dad
        return me

    def test_all_generations_with_few_queries(self):
        me = self.make_line(12)
        with self.assertNumQueries(3):
            data = services.ancestors(me, services.ANCESTOR_DEPTH, services.Viewer.private())
        depth, n = 0, data
        while n.get('father'):
            self.assertEqual(n['mother']['given'], f'Mama{depth + 1}')
            n, depth = n['father'], depth + 1
        self.assertEqual(depth, 12)
        self.assertEqual(n['given'], 'Gen12')

    def test_loop_in_data_does_not_hang(self):
        a = Person.objects.create(given_names='A', sex='M')
        b = Person.objects.create(given_names='B', sex='M')
        f1 = Family.objects.create(partner1=b)
        ChildLink.objects.create(family=f1, child=a)
        f2 = Family.objects.create(partner1=a)
        ChildLink.objects.create(family=f2, child=b)  # błąd w danych: A jest ojcem B i B ojcem A
        data = services.ancestors(a, services.ANCESTOR_DEPTH, services.Viewer.private())
        self.assertEqual(data['father']['given'], 'B')
        self.assertIsNone(data['father']['father'])

    def test_api_sends_everything(self):
        self.client.force_login(User.objects.create_user('jan', password='x'))
        me = self.make_line(9)
        data = self.client.get(reverse('genealogy_api', args=[me.pk])).json()
        n, depth = data['focus'], 0
        while n.get('father'):
            n, depth = n['father'], depth + 1
        self.assertEqual(depth, 9)

    def test_public_stops_at_hidden_person(self):
        me = self.make_line(4)  # wszyscy „żyją” (brak dat) → w publicznym widoku ukryci
        data = services.ancestors(me, services.ANCESTOR_DEPTH, services.Viewer.for_token(TreeSettings.get()))
        self.assertTrue(data['hidden'])
        self.assertNotIn('father', data)


class ImportCleanupTests(TestCase):
    def test_letter_a_ogonek_is_not_a_line_break(self):
        raw = '0 HEAD\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME Maksymilian /Wąsik/\n0 TRLR\n'.encode('utf-8')
        gedcom.import_gedcom(gedcom.decode(raw))
        self.assertEqual(Person.objects.get().surname, 'Wąsik')
        # tekst zawierający \x85 /   nie jest dzielony na linie
        nodes = gedcom.parse('0 @I1@ INDI\n1 NOTE a\x85b c\n')
        self.assertEqual(nodes[0].first('NOTE').value, 'a\x85b c')

    def test_orphan_places_removed_and_truncated_warning(self):
        Place.objects.create(name='Stare ÅšmieÄ')
        Person.objects.create(given_names='Gertruda', surname='WÄ')
        self.client.force_login(User.objects.create_user('jan', password='x'))
        self.assertContains(self.client.get(reverse('genealogy_tree')), 'Importuj ponownie')
        gedcom.import_gedcom(SAMPLE)
        self.assertFalse(Place.objects.filter(name='Stare ÅšmieÄ').exists())
        self.assertTrue(Place.objects.filter(name__startswith='Słupsk').exists())
