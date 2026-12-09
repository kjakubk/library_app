"""Wycena AI — z atrapą API Anthropic (żadne prawdziwe zapytania nie wychodzą)."""
import io
import shutil
import tempfile
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from library import valuation as val
from library.models import Antique, Porcelain, Valuation


def api_response(text_json='{"rozpoznano": "Ćmielów, filiżanka Rococo, lata 60.", "wartosc": 180, "od": 120, "do": 250, "pewnosc": "srednia", "uzasadnienie": "Podobne filiżanki sprzedają się po 120–250 zł."}',
                 stop='end_turn', searches=2, extra_text=''):
    return {
        'stop_reason': stop,
        'content': [
            {'type': 'server_tool_use', 'id': 'srv1', 'name': 'web_search', 'input': {'query': 'Ćmielów Rococo filiżanka'}},
            {'type': 'web_search_tool_result', 'tool_use_id': 'srv1', 'content': [
                {'type': 'web_search_result', 'url': 'https://allegro.pl/oferta/1', 'title': 'Filiżanka Ćmielów Rococo', 'encrypted_content': 'x'},
                {'type': 'web_search_result', 'url': 'https://desa.pl/aukcja/2', 'title': 'Desa — porcelana', 'encrypted_content': 'y'},
            ]},
            {'type': 'text', 'text': 'Na Allegro podobne kosztują ok. 150 zł.',
             'citations': [{'type': 'web_search_result_location', 'url': 'https://desa.pl/aukcja/2', 'title': 'Desa — porcelana', 'cited_text': '…'}]},
            {'type': 'text', 'text': extra_text + (f'\n<wycena>{text_json}</wycena>' if text_json else '')},
        ],
        'usage': {'input_tokens': 20000, 'output_tokens': 800, 'server_tool_use': {'web_search_requests': searches}},
    }


class FakeResp:
    def __init__(self, data, status=200):
        self._data, self.status_code, self.text = data, status, str(data)

    def json(self):
        return self._data


def jpeg():
    buf = io.BytesIO()
    Image.new('RGB', (1600, 1200), (200, 210, 230)).save(buf, 'JPEG')
    return buf.getvalue()


@override_settings(ANTHROPIC_API_KEY='sk-test', AI_VALUATION_MODEL='claude-haiku-5-5',
                   AI_PRICE_INPUT_PER_MTOK=0.10, AI_PRICE_OUTPUT_PER_MTOK=0.50, AI_PRICE_PER_SEARCH=0.01)
class ValuationServiceTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.o = override_settings(MEDIA_ROOT=self.media)
        self.o.enable()
        val._tool_index = 0

    def tearDown(self):
        self.o.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def porcelain(self, **kw):
        p = Porcelain.objects.create(name='Filiżanka', signature='Ćmielów', style='Rococo', price='15', condition='dobry', **kw)
        p.signature_image.save('sygn.jpg', ContentFile(jpeg()), save=False)
        p.image_1.save('a.jpg', ContentFile(jpeg()), save=True)
        return p

    def test_success_with_photos_sources_and_cost(self):
        p = self.porcelain()
        with mock.patch('library.valuation.requests.post', return_value=FakeResp(api_response())) as post:
            v = val.value_item('porcelain', p)
        payload = post.call_args.kwargs['json']
        self.assertEqual(payload['model'], 'claude-haiku-5-5')
        self.assertEqual(payload['tools'][0]['type'], 'web_search_20260209')
        self.assertEqual(payload['tools'][0]['user_location']['country'], 'PL')
        self.assertEqual(post.call_args.kwargs['headers']['x-api-key'], 'sk-test')
        content = payload['messages'][0]['content']
        self.assertIn('sygnatury', content[0]['text'])           # najpierw zdjęcie znaku
        self.assertEqual(content[1]['type'], 'image')
        self.assertEqual(sum(1 for b in content if b['type'] == 'image'), 2)
        self.assertIn('Sygnatura / znak: Ćmielów', content[-1]['text'])
        with Image.open(io.BytesIO(__import__('base64').b64decode(content[1]['source']['data']))) as im:
            self.assertLessEqual(max(im.size), 1024)              # zdjęcia pomniejszone

        self.assertEqual(v.status, 'pending')
        self.assertEqual((v.estimate, v.estimate_low, v.estimate_high), (Decimal('180.00'), Decimal('120.00'), Decimal('250.00')))
        self.assertEqual(v.confidence, 'medium')
        self.assertIn('Ćmielów', v.identified_as)
        self.assertEqual(v.sources[0]['url'], 'https://desa.pl/aukcja/2')  # cytowane źródło pierwsze
        self.assertEqual(len(v.sources), 2)
        self.assertEqual(v.searches, 2)
        self.assertEqual(v.images_sent, 2)
        self.assertEqual(v.cost_usd, Decimal('0.0224'))  # 20k×0,10 + 800×0,50 (za mln) + 2×0,01
        self.assertEqual(p.price, '15')  # cena bez zmian do akceptacji

    def test_pause_turn_is_continued(self):
        p = Antique.objects.create(name='Lampa naftowa', material='mosiądz')
        first = api_response(text_json=None, stop='pause_turn', searches=1)
        second = {'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': '<wycena>{"wartosc": "350 zł", "od": 250, "do": 400, "pewnosc": "wysoka"}</wycena>'}],
                  'usage': {'input_tokens': 5000, 'output_tokens': 300, 'server_tool_use': {'web_search_requests': 1}}}
        with mock.patch('library.valuation.requests.post', side_effect=[FakeResp(first), FakeResp(second)]) as post:
            v = val.value_item('antique', p)
        second_messages = post.call_args_list[1].kwargs['json']['messages']
        self.assertEqual(second_messages[1]['role'], 'assistant')
        self.assertEqual(second_messages[1]['content'], first['content'])  # odesłane bez zmian
        self.assertEqual(v.estimate, Decimal('350.00'))
        self.assertEqual(v.confidence, 'high')
        self.assertEqual(v.searches, 2)
        self.assertTrue(v.sources)  # źródła sprzed pauzy zachowane

    def test_falls_back_to_basic_search_tool(self):
        p = Antique.objects.create(name='Ramka')
        err = FakeResp({'error': {'message': 'tools.0: web_search_20260209 is not supported for this model'}}, status=400)
        with mock.patch('library.valuation.requests.post', side_effect=[err, FakeResp(api_response())]) as post:
            v = val.value_item('antique', p)
        self.assertEqual(post.call_args_list[1].kwargs['json']['tools'][0]['type'], 'web_search_20250305')
        self.assertEqual(v.status, 'pending')

    def test_errors_are_recorded(self):
        p = Antique.objects.create(name='Zegar')
        with mock.patch('library.valuation.requests.post', return_value=FakeResp(api_response(text_json=None))):
            v = val.value_item('antique', p)
        self.assertEqual(v.status, 'error')
        self.assertIn('<wycena>', v.error)
        with mock.patch('library.valuation.requests.post', return_value=FakeResp({'error': {'message': 'invalid x-api-key'}}, status=401)):
            v = val.value_item('antique', p)
        self.assertIn('HTTP 401', v.error)

    def test_items_to_value_skips_valued(self):
        a = Antique.objects.create(name='A')
        b = Antique.objects.create(name='B')
        Valuation.objects.create(item=a, estimate=10)
        Valuation.objects.create(item=b, status='error')
        keys = [(k, o.pk) for k, o in val.items_to_value(['antique'])]
        self.assertEqual(keys, [('antique', b.pk)])


@override_settings(ANTHROPIC_API_KEY='sk-test', AI_PRICE_INPUT_PER_MTOK=0.10, AI_PRICE_OUTPUT_PER_MTOK=0.50, AI_PRICE_PER_SEARCH=0.01)
class ValuationCommandTests(TestCase):
    def setUp(self):
        val._tool_index = 0

    def test_budget_limit_stops_run(self):
        for i in range(4):
            Antique.objects.create(name=f'Przedmiot {i}')
        out = io.StringIO()
        with mock.patch('library.valuation.requests.post', return_value=FakeResp(api_response())) as post, \
                mock.patch('library.management.commands.wycen.time.sleep'), \
                mock.patch('library.management.commands.wycen.send_whatsapp') as send:
            call_command('wycen', '--kolekcja', 'antique', '--budzet', '0.04', stdout=out)
        self.assertEqual(post.call_count, 1)
        self.assertIn('limit', out.getvalue())
        self.assertIn('1 wycenionych', send.call_args.args[0])

    def test_bad_key_stops_immediately(self):
        for i in range(3):
            Antique.objects.create(name=f'P{i}')
        bad = FakeResp({'error': {'message': 'invalid x-api-key'}}, status=401)
        with mock.patch('library.valuation.requests.post', return_value=bad) as post, \
                mock.patch('library.management.commands.wycen.time.sleep'), \
                mock.patch('library.management.commands.wycen.send_whatsapp'):
            call_command('wycen', '--kolekcja', 'antique', stdout=io.StringIO())
        self.assertEqual(post.call_count, 1)

    def test_preview_makes_no_calls(self):
        Antique.objects.create(name='X')
        out = io.StringIO()
        with mock.patch('library.valuation.requests.post') as post:
            call_command('wycen', '--pokaz', stdout=out)
        post.assert_not_called()
        self.assertIn('Do wyceny: 1', out.getvalue())


class ValuationViewsTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_user('jakub', password='x-Haslo-123'))
        self.antique = Antique.objects.create(name='Lampa', price=Decimal('100'))
        self.porcelain = Porcelain.objects.create(name='Talerz', price='15')
        self.v1 = Valuation.objects.create(item=self.antique, estimate=Decimal('250'), estimate_low=200, estimate_high=300,
                                           confidence='medium', summary='Podobne lampy po 200–300 zł.',
                                           sources=[{'url': 'https://allegro.pl/x', 'title': 'Allegro'}])
        self.v2 = Valuation.objects.create(item=self.porcelain, estimate=Decimal('42.50'), confidence='low')

    def test_list_shows_comparison(self):
        resp = self.client.get(reverse('valuation_list'))
        self.assertContains(resp, 'Lampa')
        self.assertContains(resp, '+150%')
        self.assertContains(resp, 'allegro.pl/x')
        self.assertContains(resp, 'Brak klucza API')

    def test_accept_and_undo(self):
        self.client.post(reverse('valuation_accept', args=[self.v1.pk]))
        self.antique.refresh_from_db()
        self.assertEqual(self.antique.price, Decimal('250.00'))
        self.client.post(reverse('valuation_accept', args=[self.v2.pk]))
        self.porcelain.refresh_from_db()
        self.assertEqual(self.porcelain.price, '42')  # porcelana: cena tekstowa, pełne złote
        self.client.post(reverse('valuation_undo', args=[self.v1.pk]))
        self.antique.refresh_from_db()
        self.v1.refresh_from_db()
        self.assertEqual(self.antique.price, Decimal('100.00'))
        self.assertEqual(self.v1.status, 'pending')

    def test_bulk_reject(self):
        self.client.post(reverse('valuation_bulk'), {'ids': [self.v1.pk, self.v2.pk], 'action': 'reject'})
        self.assertEqual(Valuation.objects.filter(status='rejected').count(), 2)
        self.antique.refresh_from_db()
        self.assertEqual(self.antique.price, Decimal('100.00'))

    @override_settings(ANTHROPIC_API_KEY='sk-test')
    def test_run_spawns_background_process(self):
        with mock.patch('library.views_valuation.subprocess.Popen') as popen:
            self.client.post(reverse('valuation_run'), {'key': 'antique', 'pk': self.antique.pk})
            self.client.post(reverse('valuation_run'), {'limit': '3'})
        first, second = popen.call_args_list
        self.assertIn('antique:%d' % self.antique.pk, first.args[0])
        self.assertEqual(second.args[0][-2:], ['--limit', '3'])
        self.assertTrue(first.kwargs['start_new_session'])

    def test_run_without_key_refused(self):
        with mock.patch('library.views_valuation.subprocess.Popen') as popen:
            self.client.post(reverse('valuation_run'), {'limit': '3'})
        popen.assert_not_called()

    def test_item_page_panel(self):
        resp = self.client.get(reverse('antique_update', args=[self.antique.pk]))
        self.assertContains(resp, 'Wycena AI')
        self.assertContains(resp, 'Wyceń ponownie')
        resp = self.client.get(reverse('vinyl_create'))
        self.assertNotContains(resp, 'id="wycena"')

    def test_deleting_item_deletes_valuations(self):
        self.antique.delete()
        self.assertFalse(Valuation.objects.filter(pk=self.v1.pk).exists())
