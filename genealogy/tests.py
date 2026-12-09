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


# ======================================================================== rozbudowa (12 usprawnień)

class KinshipTests(TestCase):
    def setUp(self):
        gedcom.import_gedcom(SAMPLE)
        from .graph import Graph
        self.g = Graph()

    def rel(self, a, b):
        from .kinship import relationship
        return relationship(self.g, by_name(a).pk, by_name(b).pk)['name']

    def test_blood_and_inlaw_names(self):
        self.assertEqual(self.rel('Jakub', 'Stanisław'), 'dziadek')
        self.assertEqual(self.rel('Zosia', 'Piotr'), 'prapradziadek')
        self.assertEqual(self.rel('Stanisław', 'Zosia'), 'prawnuczka')
        self.assertEqual(self.rel('Jakub', 'Anna'), 'siostra')
        self.assertEqual(self.rel('Anna', 'Zosia'), 'bratanica')
        self.assertEqual(self.rel('Zosia', 'Anna'), 'ciotka')
        self.assertEqual(self.rel('Andrzej', 'Ola'), 'synowa')
        self.assertEqual(self.rel('Ola', 'Andrzej'), 'teść')
        self.assertEqual(self.rel('Ola', 'Anna'), 'szwagierka')
        self.assertEqual(self.rel('Jakub', 'Ola'), 'żona')

    def test_cousins_and_uncles(self):
        from .graph import Graph
        from .kinship import relationship
        dziadek = Person.objects.create(given_names='Dziadek', sex='M')
        babcia = Person.objects.create(given_names='Babcia', sex='F')
        top = Family.objects.create(partner1=dziadek, partner2=babcia)
        tata = Person.objects.create(given_names='Tata', sex='M')
        stryj = Person.objects.create(given_names='Stryj', sex='M')
        ciocia = Person.objects.create(given_names='Ciocia', sex='F')
        for c in (tata, stryj, ciocia):
            ChildLink.objects.create(family=top, child=c)
        ja = Person.objects.create(given_names='Ja', sex='M')
        ChildLink.objects.create(family=Family.objects.create(partner1=tata), child=ja)
        kuzyn = Person.objects.create(given_names='Kuzyn', sex='M')
        ChildLink.objects.create(family=Family.objects.create(partner1=stryj), child=kuzyn)
        kuzynka = Person.objects.create(given_names='Kuzynka', sex='F')
        ChildLink.objects.create(family=Family.objects.create(partner2=ciocia), child=kuzynka)
        syn_kuzyna = Person.objects.create(given_names='SynKuzyna', sex='M')
        ChildLink.objects.create(family=Family.objects.create(partner1=kuzyn), child=syn_kuzyna)
        g = Graph()
        r = lambda a, b: relationship(g, a.pk, b.pk)['name']
        self.assertEqual(r(ja, stryj), 'stryj')
        self.assertEqual(r(ja, ciocia), 'ciotka')
        self.assertEqual(r(ja, kuzyn), 'kuzyn (brat stryjeczny)')
        self.assertEqual(r(ja, kuzynka), 'kuzynka (siostra cioteczna)')
        self.assertEqual(r(ja, syn_kuzyna), 'syn kuzyna')
        self.assertEqual(r(syn_kuzyna, ja), 'kuzyn ojca')
        self.assertEqual(r(stryj, ja), 'bratanek')
        self.assertEqual(r(ciocia, ja), 'bratanek')

    def test_unrelated_and_page(self):
        stranger = Person.objects.create(given_names='Obcy', sex='M')
        self.assertEqual(self.rel('Jakub', 'Obcy'), 'brak powiązania w drzewie')
        self.client.force_login(User.objects.create_user('jan', password='x'))
        r = self.client.get(reverse('genealogy_kinship'), {'a': by_name('Ola').pk, 'b': by_name('Andrzej').pk})
        self.assertContains(r, 'teść')
        self.assertContains(r, 'synowa')  # w drugą stronę
        self.assertEqual(self.client.get(reverse('genealogy_kinship')).status_code, 200)
        self.assertTrue(stranger.pk)

    def test_profile_shows_relation_to_home_person(self):
        self.client.force_login(User.objects.create_user('jan', password='x'))
        TreeSettings.objects.filter(pk=TreeSettings.get().pk).update(home_person=by_name('Jakub'))
        self.assertContains(self.client.get(reverse('genealogy_person', args=[by_name('Piotr').pk])), 'pradziadek')


class QualityAndDuplicatesTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_user('jan', password='x'))

    def test_quality_checks(self):
        from .analysis import quality_issues
        mom = Person.objects.create(given_names='Mama', sex='F', birth_date='1900', death_date='1 JAN 1920')
        kid = Person.objects.create(given_names='Dziecko', sex='M', birth_date='5 MAY 1925', death_date='1910')
        ChildLink.objects.create(family=Family.objects.create(partner2=mom), child=kid)
        kinds = {i['kind'] for i in quality_issues()}
        self.assertIn('death_before_birth', kinds)
        self.assertIn('born_after_mother_died', kinds)
        r = self.client.get(reverse('genealogy_quality'))
        self.assertContains(r, 'Dziecko urodzone po śmierci matki')

    def test_duplicates_found_and_merged(self):
        a = Person.objects.create(given_names='Józef', surname='Nowak', sex='M', birth_date='1880', occupation='kowal')
        b = Person.objects.create(given_names='Jozef', surname='NOWAK', sex='M', birth_date='1880', death_date='1950')
        wife = Person.objects.create(given_names='Anna', surname='Nowak', sex='F')
        fam_a = Family.objects.create(partner1=a, partner2=wife)
        fam_b = Family.objects.create(partner1=b, partner2=wife, marriage_date='1905')
        k1 = Person.objects.create(given_names='Syn')
        k2 = Person.objects.create(given_names='Córka')
        ChildLink.objects.create(family=fam_a, child=k1)
        ChildLink.objects.create(family=fam_b, child=k2)
        ChildLink.objects.create(family=fam_b, child=k1)
        Event.objects.create(person=b, type='MILI', title='Wojsko')
        r = self.client.get(reverse('genealogy_duplicates'))
        self.assertContains(r, 'ten sam rok urodzenia')
        self.client.post(reverse('genealogy_duplicates_action'), {'a': a.pk, 'b': b.pk, 'akcja': 'zostaw_a'})
        self.assertFalse(Person.objects.filter(pk=b.pk).exists())
        a.refresh_from_db()
        self.assertEqual(a.death_date, '1950')        # uzupełnione z drugiego wpisu
        self.assertEqual(a.occupation, 'kowal')       # własne dane zostają
        self.assertFalse(a.is_living)
        self.assertEqual(a.events.count(), 1)
        self.assertEqual(Family.objects.filter(partner2=wife).count(), 1)  # dwie takie same rodziny → jedna
        fam = Family.objects.get(partner2=wife)
        self.assertEqual(fam.marriage_date, '1905')
        self.assertEqual(sorted(fam.child_links.values_list('child__given_names', flat=True)), ['Córka', 'Syn'])

    def test_dismissed_pair_not_shown_again(self):
        from .analysis import duplicate_candidates
        a = Person.objects.create(given_names='Jan', surname='Lis', sex='M', birth_date='1900')
        b = Person.objects.create(given_names='Jan', surname='Lis', sex='M', birth_date='1900')
        self.assertEqual(len(duplicate_candidates()), 1)
        self.client.post(reverse('genealogy_duplicates_action'), {'a': a.pk, 'b': b.pk, 'akcja': 'rozne'})
        self.assertEqual(duplicate_candidates(), [])

    def test_same_name_without_dates_is_not_a_duplicate(self):
        from .analysis import duplicate_candidates
        Person.objects.create(given_names='Jan', surname='Lis', sex='M')
        Person.objects.create(given_names='Jan', surname='Lis', sex='M')
        self.assertEqual(duplicate_candidates(), [])


class AnniversaryTests(TestCase):
    def test_birthdays_and_anniversaries(self):
        import datetime
        from .analysis import anniversaries
        day = datetime.date(2026, 12, 9)
        Person.objects.create(given_names='Ola', surname='Żywa', birth_date='9 DEC 1990', sex='F')
        Person.objects.create(given_names='Jutro', surname='Urodziny', birth_date='10 DEC 2000', sex='M')
        Person.objects.create(given_names='Pra', surname='Dziadek', birth_date='9 DEC 1901', death_date='3 MAR 1970', sex='M')
        Person.objects.create(given_names='Przybliżona', birth_date='ABT 1950', sex='F')
        items = anniversaries(day, days_ahead=1)
        texts = [i['text'] for i in items]
        self.assertIn('Ola Żywa kończy 36 lat', texts)
        self.assertIn('Jutro Urodziny kończy 26 lat', texts)
        self.assertIn('125. rocznica urodzin: Pra Dziadek', texts)
        self.assertFalse(any('Przybliżona' in t for t in texts))

    def test_home_panel_and_whatsapp(self):
        import datetime
        from django.utils import timezone
        from portfolio.management.commands.powiadomienia import family_birthdays
        today = timezone.localdate()
        Person.objects.create(given_names='Solenizant', surname='Test', sex='M',
                              birth_date=f'{today.day} {["JAN","FEB","MAR","APR","MAY","JUN","JUL","AUG","SEP","OCT","NOV","DEC"][today.month - 1]} {today.year - 30}')
        self.assertEqual(family_birthdays(today), ['Solenizant Test kończy 30 lat — dziś'])
        from .analysis import lat
        self.assertEqual([lat(1), lat(2), lat(5), lat(12), lat(22), lat(36)], ['1 rok', '2 lata', '5 lat', '12 lat', '22 lata', '36 lat'])
        TreeSettings.objects.update_or_create(pk=1, defaults={'notify_birthdays': False})
        self.assertEqual(family_birthdays(today), [])
        self.client.force_login(User.objects.create_user('jan', password='x'))
        self.assertContains(self.client.get('/'), 'W rodzinie')
        self.assertTrue(datetime)


class ExtraViewsTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_user('jan', password='x'))
        gedcom.import_gedcom(SAMPLE)

    def test_pages_render(self):
        stan = by_name('Stanisław')
        for url in [reverse('genealogy_stats'), reverse('genealogy_quality'), reverse('genealogy_duplicates'),
                    reverse('genealogy_poster') + f'?osoba={stan.pk}', reverse('genealogy_poster') + f'?osoba={stan.pk}&widok=potomkowie&papier=A2&orientacja=pion',
                    reverse('genealogy_poster') + '?widok=wachlarz', reverse('genealogy_immich', args=[stan.pk]),
                    reverse('genealogy_tree') + f'?osoba={stan.pk}&widok=potomkowie', reverse('genealogy_people') + '?sort=-urodzenie&strona=1']:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_people_pagination(self):
        for i in range(70):
            Person.objects.create(given_names=f'Osoba{i}', surname='Zzz')
        r = self.client.get(reverse('genealogy_people'))
        self.assertEqual(len(r.context['people']), 60)
        self.assertContains(r, 'strona 1 z 2')
        r = self.client.get(reverse('genealogy_people'), {'litera': 'Z', 'strona': 2})
        self.assertEqual(r.context['page'].number, 2)

    def test_map_query_count_does_not_grow(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        place = by_name('Stanisław').birth_place
        counts = []
        for batch in (5, 50):
            for i in range(batch):
                p = Person.objects.create(given_names=f'P{i}', birth_place=place)
                Event.objects.create(person=p, type='RESI', place=Place.get(f'Miejsce {batch}-{i}'))
            Place.objects.filter(name__startswith='Miejsce').update(lat=50, lon=20)
            with CaptureQueriesContext(connection) as ctx:
                r = self.client.get(reverse('genealogy_map'))
            counts.append(len(ctx))
        self.assertEqual(counts[0], counts[1])  # tyle samo zapytań przy 5 i przy 55 osobach
        self.assertContains(r, 'Miejsce 50-49')

    def test_global_search_includes_people(self):
        data = self.client.get(reverse('global_search'), {'q': 'Stanisław'}).json()
        family = [g for g in data['groups'] if g['key'] == 'family']
        self.assertEqual(family[0]['items'][0]['title'], 'Stanisław Kowalski')

    def test_descendants_api(self):
        piotr = by_name('Piotr')
        data = self.client.get(reverse('genealogy_api', args=[piotr.pk])).json()
        self.assertIsNone(data['descendants'])  # tylko na żądanie
        data = self.client.get(reverse('genealogy_api', args=[piotr.pk]), {'widok': 'potomkowie'}).json()
        stan = data['descendants']['unions'][0]['children'][0]
        self.assertEqual(stan['given'], 'Stanisław')
        andrzej = stan['unions'][0]['children'][0]
        self.assertEqual(andrzej['unions'][0]['partner']['given'], 'Maria')
        names = [c['given'] for c in andrzej['unions'][0]['children']]
        self.assertEqual(names, ['Anna', 'Jakub'])  # po dacie urodzenia

    def test_multiple_parent_families_and_half_siblings(self):
        zosia = by_name('Zosia')
        bio_mom = Person.objects.create(given_names='Biologiczna', surname='Matka', sex='F')
        bio = Family.objects.create(partner2=bio_mom)
        ChildLink.objects.create(family=bio, child=zosia, relation='birth')
        brother = Person.objects.create(given_names='Przyrodni', sex='M')
        ChildLink.objects.create(family=bio, child=brother)
        data = self.client.get(reverse('genealogy_api', args=[zosia.pk])).json()
        self.assertEqual(len(data['parent_families']), 2)
        self.assertEqual(data['focus']['mother']['given'], 'Biologiczna')  # biologiczni najpierw
        adoptive = ChildLink.objects.get(child=zosia, relation='adopted').family_id
        data = self.client.get(reverse('genealogy_api', args=[zosia.pk]), {'rodzina': adoptive}).json()
        self.assertEqual(data['focus']['father']['given'], 'Jakub')
        self.assertEqual(data['parent_family'], adoptive)
        half = [s for s in data['siblings'] if s['given'] == 'Przyrodni'][0]
        self.assertEqual(half['relation'], 'half')
        self.assertContains(self.client.get(reverse('genealogy_person', args=[zosia.pk])), 'przyrodnie')

    def test_tag_people_on_photo(self):
        from io import BytesIO
        from PIL import Image
        buf = BytesIO()
        Image.new('RGB', (20, 20), 'blue').save(buf, 'JPEG')
        stan, helena = by_name('Stanisław'), by_name('Helena')
        self.client.post(reverse('genealogy_media_add', args=[stan.pk]),
                         {'file': SimpleUploadedFile('slub.jpg', buf.getvalue(), content_type='image/jpeg'), 'kind': 'photo', 'title': 'Ślub'})
        media = stan.media.get()
        self.client.post(reverse('genealogy_media_people', args=[media.pk]), {'dodaj': helena.pk, 'osoba': stan.pk})
        r = self.client.get(reverse('genealogy_person', args=[helena.pk]))
        self.assertEqual([m.pk for m in r.context['photos']], [media.pk])
        self.client.post(reverse('genealogy_media_people', args=[media.pk]), {'usun': helena.pk, 'osoba': stan.pk})
        self.assertFalse(media.people.exists())

    def test_relative_form_with_picker_and_settings(self):
        jakub = by_name('Jakub')
        other = Person.objects.create(given_names='Druga', surname='Żona', sex='F')
        self.client.post(reverse('genealogy_relative_add', args=[jakub.pk, 'partner']), {'existing': other.pk, 'sex': 'U'})
        self.assertIn(other, jakub.partners())
        self.client.post(reverse('genealogy_settings'), {'title': 'Moje', 'home_person': jakub.pk, 'notify_birthdays': 'on'})
        self.assertEqual(TreeSettings.get().home_person, jakub)
        self.assertContains(self.client.get(reverse('genealogy_settings')), 'Jakub Kowalski')

    def test_immich_pick_imports_selected(self):
        stan = by_name('Stanisław')
        with mock.patch('portfolio.immich.is_configured', return_value=True), \
                mock.patch('portfolio.immich.album_assets', return_value={'id': 'al', 'name': 'Rodzina', 'assets': [{'id': 'x1', 'type': 'IMAGE', 'name': 'a.jpg', 'taken': '1950-01-01'}]}), \
                mock.patch('portfolio.immich.asset_allowed', return_value=True), \
                mock.patch('portfolio.immich.asset_info', return_value={'type': 'IMAGE', 'originalFileName': 'a.jpg', 'localDateTime': '1950-01-01T00:00:00'}), \
                mock.patch('portfolio.immich_import._image_bytes', return_value=(b'\xff\xd8\xff' + b'0' * 50, 'a.jpg')):
            r = self.client.get(reverse('genealogy_immich', args=[stan.pk]), {'album': 'al'})
            self.assertContains(r, 'x1')
            self.client.post(reverse('genealogy_immich', args=[stan.pk]), {'album': 'al', 'asset': ['x1']})
            self.client.post(reverse('genealogy_immich', args=[stan.pk]), {'album': 'al', 'asset': ['x1']})  # bez dubla
        self.assertEqual(stan.media.filter(source_url='immich:x1').count(), 1)

    def test_stats(self):
        TreeSettings.objects.filter(pk=TreeSettings.get().pk).update(home_person=by_name('Jakub'))
        r = self.client.get(reverse('genealogy_stats'))
        self.assertContains(r, 'Kowalski')
        self.assertEqual(r.context['s']['generations'][0]['found'], 2)
