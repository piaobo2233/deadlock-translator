import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from app.config.defaults import default_config
from app.config.providers import DEEPSEEK, PRESETS, draft_config, test_connection as check_connection
from app.config.repository import ConfigRepository
from app.storage import store
from app.storage.quality_cases import QualityCases
from app.translation.builtins import DEFAULT_GLOSSARY
from app.translation.client import ApiResponse
from app.translation.desktop_engine import Translator
from app.translation.glossary_ops import upsert
from app.translation.learning import LearnedGlossary
from app.translation.query import message_scope
from app.translation.client import ChatCompletionClient, free_request
from app.translation.manual import retranslate_case
from app.runtime.messages import DisplayMessage
from app.runtime.session_view import SessionView


class QualityIterationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.glossary = self.root / 'data/glossary.json'

    def test_default_free_connection_and_zero_cost_receipt(self):
        reply = MagicMock()
        reply.__enter__.return_value.read.return_value = json.dumps({
            'responseStatus': 200, 'responseData': {'translatedText': '请在商店附近等我。'}
        }).encode()
        with patch('urllib.request.urlopen', return_value=reply) as http:
            ok, reason = check_connection(default_config(), root=self.root)
        self.assertTrue(ok, reason)
        req = http.call_args.args[0]
        self.assertIsNone(req.get_header('Authorization'))
        self.assertEqual(parse_qs(urlsplit(req.full_url).query)['langpair'], ['en|zh-CN'])
        record = json.loads(next((self.root/'data/requests').glob('*.json')).read_text('utf8'))
        self.assertEqual(record['attempts'][0]['estimated_cost'], 0)

    def test_free_receiving_uses_source_script_and_sending_uses_chinese(self):
        endpoint = PRESETS['mymemory']['endpoint']
        for original, target, source, pair in (
                ('Hold the left lane', 'ja', 'auto', 'en|ja'),
                ('左を守ってください', 'zh-Hans', 'auto', 'ja|zh-CN'),
                ('держись рядом со мной', 'en', 'auto', 'ru|en'),
                ('대기해 주세요', 'zh-Hans', 'auto', 'ko|zh-CN'),
                ('我从中路 push', 'en', 'zh-Hans', 'zh-CN|en')):
            req = free_request(endpoint, original, target, source)
            self.assertEqual(parse_qs(urlsplit(req.full_url).query), {'q': [original], 'langpair': [pair]})

    def test_free_transport_reports_quota_or_network_outage(self):
        endpoint = PRESETS['mymemory']['endpoint']
        engine = Translator('', endpoint, 'MyMemory', False, budget_daily=1, allow_popup=False)
        for failure, expected in (
                (HTTPError(endpoint, 429, 'limit', {}, None), 'HTTP 429'),
                (URLError(TimeoutError()), '响应超时')):
            with patch('urllib.request.urlopen', side_effect=failure):
                result = engine.translate_result(f'Please wait near point {expected}')
            self.assertIn(expected, result.reason)
            self.assertFalse(result.successful)

    def test_free_engine_can_translate_with_paid_budget_enabled(self):
        engine = Translator('', PRESETS['mymemory']['endpoint'], 'MyMemory', False, budget_daily=1)
        engine.client.request = Mock(return_value=ApiResponse(text='请等我。', finish_reason='stop'))
        result = engine.translate_result('Please wait for me')
        self.assertTrue(result.successful)
        self.assertEqual(result.trace['terms'], ())
        self.assertEqual(result.trace['service'], 'api.mymemory.translated.net')
        self.assertEqual(result.api_attempts, 1)

    def test_switching_destinations_does_not_forward_old_keys(self):
        repo = ConfigRepository(self.root/'config.json')
        env = {'DEEPSEEK_API_KEY': 'fixture-environment'}
        repo.save_api_profile(dict(provider='deepseek', **DEEPSEEK), 'fixture-disk')
        old = repo.load(environment=env)
        target = PRESETS['openrouter']
        self.assertEqual(draft_config(old, target['endpoint'], target['model'], '')['api_key'], '')
        repo.save_api_profile(dict(provider='openrouter', **target), '')
        self.assertEqual(repo.load(environment=env)['api_key'], '')
        repo.save_api_profile(dict(provider='openrouter', **target), 'fixture-router')
        self.assertEqual(repo.load(environment=env)['api_key'], 'fixture-router')

    def test_explicit_draft_and_saved_key_take_priority_for_the_same_endpoint(self):
        repo = ConfigRepository(self.root/'data/config.json')
        env = {'DEEPSEEK_API_KEY': 'fixture-obsolete'}
        repo.save(dict(provider='deepseek', **DEEPSEEK))
        active = repo.load(environment=env)
        self.assertEqual(active.key_source, 'environment')
        draft = draft_config(active, active['endpoint'], active['model'], 'fixture-new')
        self.assertEqual(draft['api_key'], 'fixture-new')
        self.assertEqual(draft['_test_key_source'], 'draft')
        self.assertEqual(repo.load(environment=env)['api_key'], 'fixture-obsolete')
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(dict(
            choices=[dict(finish_reason='stop', message=dict(content='OK'))],
            usage=dict(prompt_tokens=2, completion_tokens=1, total_tokens=3))).encode()
        with patch('urllib.request.urlopen', return_value=response) as http:
            ok, reason = check_connection(draft, root=self.root)
            self.assertTrue(ok, reason)
            self.assertEqual(http.call_args.args[0].get_header('Authorization'), 'Bearer fixture-new')
        self.assertTrue(repo.save_api_profile(dict(provider='deepseek', **DEEPSEEK), 'fixture-new'))
        self.assertEqual(repo.load(environment=env).key_source, 'config')
        self.assertEqual(repo.load(environment=env)['api_key'], 'fixture-new')

    def test_automatic_history_is_not_a_formal_hit_and_human_correction_wins(self):
        original = "don't push mid until I respawn"
        store.save_glossary_file(str(self.glossary), {original: store.glossary_entry('推中路', source='api')})
        engine = Translator('fixture', 'https://fixture.invalid', 'fixture', False,
                            learning=LearnedGlossary(str(self.glossary), DEFAULT_GLOSSARY), allow_popup=False)
        engine.client.request = Mock(return_value=ApiResponse(text='等我复活再推中路', finish_reason='stop'))
        engine.offline = True
        builtin = engine.translate_result('push mid')
        self.assertEqual((builtin.text, builtin.trace['route']), ('推中路', 'builtin_exact'))
        engine.offline = False
        with message_scope('bubble-1'):
            self.assertEqual(engine.translate_result(original).text, '等我复活再推中路')
        engine.client.request.assert_called_once()
        self.assertEqual(engine.client.request.call_args.kwargs['text'], original)
        self.assertEqual(store.load_glossary_file(str(self.glossary))[original]['zh'], '推中路')
        self.assertTrue(upsert(str(self.glossary), original, '等我复活再推中', source='user_corrected')[0])
        with message_scope('bubble-2'):
            corrected = engine.translate_result(original)
            self.assertEqual((corrected.text, corrected.trace['route']), ('等我复活再推中', 'personal_exact'))
        engine.client.request.assert_called_once()

    def test_runtime_without_personal_glossary_ignores_overrides_and_tombstones(self):
        original = "don't push mid until I respawn"
        store.save_glossary_file(self.glossary, {
            original: store.glossary_entry('个人覆盖', source='user_corrected'),
            'not rdy': store.glossary_entry('自定义短语', source='user'),
            'push mid': store.glossary_entry('个人停用', source='user', enabled=False),
        })
        before = self.glossary.read_bytes()
        engine = Translator('fixture', 'https://fixture.invalid', 'fixture', True, hard_offline=False,
                            learning=LearnedGlossary(self.glossary, DEFAULT_GLOSSARY, include_personal=False),
                            allow_popup=False)
        engine.client.request = Mock(return_value=ApiResponse(text='等我复活再推中路', finish_reason='stop'))
        self.assertEqual(engine.translate_result('not rdy').trace['route'], 'builtin_exact')
        self.assertEqual(engine.translate_result('not rdy').text, '还没就绪')
        self.assertEqual(engine.translate_result('push mid').text, '推中路')
        engine.client.request.assert_not_called()

        engine.offline = False
        translated = engine.translate_result(original)
        self.assertEqual(translated.text, '等我复活再推中路')
        self.assertEqual(translated.trace['route'], 'api')
        engine.client.request.assert_called_once()
        self.assertEqual(self.glossary.read_bytes(), before)

        self.glossary.write_bytes(b'{broken')
        engine.client.request.reset_mock()
        self.assertEqual(engine.translate_result('wait before pushing mid').trace['route'], 'api')
        engine.client.request.assert_called_once()
        self.assertEqual(self.glossary.read_bytes(), b'{broken')

    def test_legacy_root_glossary_is_left_in_place_on_startup_migration(self):
        retired = self.root / 'glossary.json'
        retired.write_bytes(b'legacy file bytes')
        (self.root / 'translations.json').write_bytes(b'{}')

        moved = store.migrate_root_data(self.root, preserve_glossary=True)
        self.assertIn('translations.json', moved)
        self.assertEqual(retired.read_bytes(), b'legacy file bytes')
        self.assertFalse(self.glossary.exists())

    def test_diagnostics_does_not_initialize_or_migrate_retired_glossary(self):
        from app.platform import diagnostics

        retired = self.root / 'glossary.json'
        retired.write_bytes(b'legacy file bytes')
        with patch('app.recognition.ocr.find_tesseract', return_value='fixture'), \
                patch('app.platform.game_fonts.resolve_game_dir', return_value=''), \
                patch('app.platform.desktop.translator_is_running', return_value=False):
            checks = diagnostics.run_checks({}, str(self.root))
        self.assertTrue(next(result for result in checks if result.name == '内置词库').ok)
        self.assertEqual(retired.read_bytes(), b'legacy file bytes')
        self.assertFalse(self.glossary.exists())

    def test_online_builtin_phrase_and_official_name_are_sent_as_full_text(self):
        engine = Translator('fixture', 'https://fixture.invalid', 'fixture', False,
                            learning=LearnedGlossary(str(self.glossary), DEFAULT_GLOSSARY), allow_popup=False)
        engine.client.request = Mock(side_effect=[
            ApiResponse(text='推进中路', finish_reason='stop'),
            ApiResponse(text='营救光束', finish_reason='stop'),
        ])
        official = [{'english': 'Rescue Beam', 'chinese': '营救光束', 'category': '物品'}]
        with patch('app.translation.terms.records', return_value=official):
            engine.translate_result('push mid')
            result = engine.translate_result('Rescue Beam')
        self.assertEqual(result.trace['terms'], (('Rescue Beam', '营救光束'),))
        self.assertEqual([call.kwargs['text'] for call in engine.client.request.call_args_list],
                         ['push mid', 'Rescue Beam'])
        self.assertFalse(self.glossary.exists())

    def test_review_trace_uses_the_terms_in_the_actual_request(self):
        engine = Translator('fixture', 'https://fixture.invalid', 'fixture', False, allow_popup=False)
        replies = [ApiResponse(text='七号在中路', finish_reason='stop'),
                   ApiResponse(text='七秒后回来', finish_reason='stop')]
        engine.client.request = Mock(side_effect=replies)
        with patch('app.translation.terms.records', return_value=[dict(english='Seven', chinese='七号')]):
            for index, original in enumerate(('Seven is mid', 'back in seven seconds')):
                result = engine.translate_result(original)
                self.assertTrue(result.successful, result.reason)
                expected = (('Seven', '七号'),) if index == 0 else ()
                prompt = engine.client.request.call_args.kwargs['system_prompt']
                self.assertEqual('Seven = 七号' in prompt, bool(expected))
                self.assertEqual(result.trace['terms'], expected)
                message = DisplayMessage('', original, result.text, 'all', 1., None, index, trace=result.trace)
                view = SessionView(self.root, 'fixture')
                self.assertTrue(view.incoming(message))
                row = store.read_json(view.path, {})['rows'][0]
                self.assertEqual(row['trace']['terms'], [list(pair) for pair in expected])

    def test_switch_from_mymemory_retranslates_with_deepseek_terms(self):
        from app.config.providers import DEEPSEEK
        from app.translation.manual import ManualEngine, ManualTranslator
        from app.translation.terms import matching_terms

        text = '对面有老七，买个天锤'
        config = dict(PRESETS['mymemory'], api_key='', translate_api=True, send_target='en')
        mock_free = ApiResponse(text="There's a seven across from us.", finish_reason='stop')
        mock_paid = ApiResponse(text='They have Seven. Buy Knockdown.', finish_reason='stop',
                                usage=dict(prompt_tokens=40, completion_tokens=8, total_tokens=48))
        catalogue = [dict(english='Seven', chinese='柒'), dict(english='Knockdown', chinese='天锤压顶')]
        with patch('app.translation.terms.records', return_value=catalogue), patch.object(
                ChatCompletionClient, 'request', side_effect=[mock_free, mock_paid]) as request:
            # Reproduce rc.6's persisted MyMemory response for this exact text.
            legacy = ManualEngine(self.root, config | {'builtins_enabled': False})
            self.assertEqual(legacy.translate_result(text).text, mock_free.text)
            self.assertEqual(legacy.journal.read(text)['state'], 'validated')
            config.update(DEEPSEEK, api_key='fixture')
            manual = ManualTranslator(self.root, lambda: config)

            self.assertEqual(manual.translate(text).text, mock_paid.text)
            self.assertEqual(manual.translate(text).text, mock_paid.text)
            self.assertEqual(request.call_count, 2)
            self.assertEqual(request.call_args.kwargs['text'], text)
            self.assertIn('老七 = Seven（柒）', request.call_args.kwargs['system_prompt'])
            self.assertIn('天锤 = Knockdown（天锤压顶）', request.call_args.kwargs['system_prompt'])
            self.assertEqual(legacy.journal.read(text)['result']['translation'], mock_free.text)
            config.update(PRESETS['mymemory'], api_key='')
            config['builtins_enabled'] = False
            self.assertEqual(manual.translate(text).text, mock_free.text)
            self.assertEqual(request.call_count, 2)
            self.assertFalse(matching_terms('老七岁那年看了一本天锤漫画'))
            self.assertEqual(matching_terms('买天锤压顶'), (('Knockdown', '天锤压顶'),))

    def test_mymemory_protects_terms_in_full_message_and_never_returns_broken_markers(self):
        from app.translation.custom_terms import save_custom_term
        from app.translation.manual import ManualTranslator

        cfg = dict(PRESETS['mymemory'], api_key='', translate_api=True, send_target='en')
        manual = ManualTranslator(self.root, lambda: cfg)
        save_custom_term(self.root, None, 'Glass Cannon', '玻璃炮', ['玻璃火炮'])
        requests = []

        def reply(request, **kwargs):
            requests.append(parse_qs(urlsplit(request.full_url).query))
            payloads = ["Don't fight zxq01qxz. Buy ZXQ02QXZ before fighting ZXQ03QXZ in 5 seconds.",
                        'They have ZXQ01QXZ and ZXQ01QXZ.', 'They have ZXQ01QXZ.']
            response = MagicMock()
            response.__enter__.return_value.read.return_value = json.dumps(dict(responseStatus=200,
                responseData=dict(translatedText=payloads[len(requests)-1]))).encode()
            return response

        names = [dict(english='Seven', chinese='柒'), dict(english='Knockdown', chinese='天锤压顶')]
        with patch('app.translation.terms.records', return_value=names), patch('urllib.request.urlopen', side_effect=reply):
            original = '别打赛文，买玻璃火炮，5秒后再打赛文'
            cfg['builtins_enabled'] = False
            with patch.object(ChatCompletionClient, 'request', return_value=ApiResponse(text='Old free translation.')):
                self.assertEqual(manual.translate(original).text, 'Old free translation.')
            cfg['builtins_enabled'] = True
            good = manual.translate(original)
            self.assertEqual(good.text, "Don't fight Seven. Buy Glass Cannon before fighting Seven in 5 seconds.")
            self.assertEqual(manual.translate(original).text, good.text)
            self.assertEqual(requests[0], {'q': ['别打ZXQ01QXZ，买ZXQ02QXZ，5秒后再打ZXQ03QXZ'], 'langpair': ['zh-CN|en']})
            for original in ('对面有老七，买个天锤', '他们有赛文，买天锤压顶'):
                failed = manual.translate(original)
                self.assertFalse(failed.successful)
                self.assertIn('未完整保留游戏术语', failed.reason)
            self.assertEqual(len(requests), 3)

    def test_custom_game_terms_preserve_official_records_and_reach_ai_requests(self):
        from app.config.providers import DEEPSEEK
        from app.translation.custom_terms import read_custom_terms, save_custom_term
        from app.translation.manual import ManualEngine
        from app.translation.terms import glossary_reference_groups, matching_terms

        official = [dict(english='Seven', chinese='柒')]
        save_custom_term(self.root, 'seven', 'Seven', '柒', ['放电哥'])
        save_custom_term(self.root, None, 'Glass Cannon', '玻璃炮', ['玻璃火炮'])
        custom = read_custom_terms(self.root)
        groups = {row['key']:row for row in glossary_reference_groups(official, custom=custom)}
        self.assertEqual(groups['seven']['source'], 'custom')
        self.assertIn('老七', groups['seven']['aliases'])
        self.assertIn('放电哥', groups['seven']['aliases'])
        self.assertEqual(official[0]['chinese'], '柒')
        self.assertIn(('老七', 'Seven（柒）'), matching_terms('对面有老七', official_records=official, custom=custom))
        self.assertFalse(matching_terms('seven players left', official_records=official, custom=custom))

        config = dict(DEEPSEEK, api_key='fixture', translate_api=True, send_target='en')
        engine = ManualEngine(self.root, config)
        engine.client.request = Mock(return_value=ApiResponse(text='Seven bought Glass Cannon.',
            finish_reason='stop', usage=dict(prompt_tokens=30, completion_tokens=8, total_tokens=38)))
        original = '放电哥买了玻璃火炮'
        with patch('app.translation.terms.records', return_value=official):
            self.assertEqual(engine.translate_result(original).text, 'Seven bought Glass Cannon.')
        request = engine.client.request.call_args.kwargs
        self.assertEqual(request['text'], original)
        self.assertIn('放电哥 = Seven（柒）', request['system_prompt'])
        self.assertIn('玻璃火炮 = Glass Cannon（玻璃炮）', request['system_prompt'])
        self.assertFalse(self.glossary.exists())

        save_custom_term(self.root, 'glass cannon', 'Glass Cannon', '玻璃大炮', [])
        self.assertEqual(read_custom_terms(self.root)['glass cannon']['chinese'], '玻璃大炮')

    def test_dictionary_reference_groups_and_offline_phrase_scope(self):
        from app.translation.builtins import offline_phrase
        from app.translation.terms import glossary_reference_groups, matching_terms
        from app.translation.query import message_scope

        catalogue = [dict(english='Seven', chinese='柒', category='英雄'),
                     dict(english='Pocket', chinese='口袋', category='英雄'),
                     dict(english='Knockdown', chinese='天锤压顶', category='物品')]
        groups = {row['key']: row for row in glossary_reference_groups(catalogue)}
        self.assertEqual(groups['seven']['translation'], '柒')
        self.assertIn('老七', groups['seven']['aliases'])
        self.assertIn('七爷', groups['seven']['aliases'])
        self.assertEqual(groups['seven']['source'], 'official')
        self.assertNotIn('not rdy', groups)
        self.assertIn(('Pocket', '口袋'), matching_terms('集火口袋，我的口袋空了', official_records=catalogue))
        self.assertFalse(matching_terms('我的口袋空了', official_records=catalogue))
        self.assertFalse(matching_terms('等 seven seconds', official_records=catalogue))
        self.assertTrue(matching_terms('对面有老七，买个天锤', official_records=catalogue))

        self.assertEqual(offline_phrase(' NOT  RDY '), '还没就绪')
        self.assertIsNone(offline_phrase('not rdy yet, wait 15s'))
        engine = Translator('fixture', 'https://fixture.invalid', 'fixture', True, hard_offline=False,
                            learning=LearnedGlossary(str(self.glossary), DEFAULT_GLOSSARY), allow_popup=False)
        engine.client.request = Mock(return_value=ApiResponse(text='还没准备好'))
        with message_scope('offline'):
            self.assertEqual(engine.translate_result('not rdy').text, '还没就绪')
        engine.offline = False
        with message_scope('online'):
            self.assertEqual(engine.translate_result('not rdy').text, '还没准备好')
        engine.client.request.assert_called_once()

    def test_community_aliases_are_context_hints_without_an_exact_hit(self):
        from app.translation.terms import exact_terms, matching_terms
        from app.translation.glossary_ops import is_reference, rows
        catalogue = [
            dict(english='Abrams', chinese='亚伯兰', category='英雄'),
            dict(english='Silver', chinese='西尔芙', category='英雄'),
            dict(english='Stamina Mastery', chinese='跑酷大师', category='物品'),
            dict(english='Slowing Hex', chinese='减速魔咒', category='物品'),
        ]
        with patch('app.translation.terms.records', return_value=catalogue):
            self.assertIn(('蓝牛', 'Abrams（亚伯兰）'), matching_terms('蓝牛没大招'))
            self.assertIn(('wolf girl', 'Silver（西尔芙）'), matching_terms('wolf girl is behind us'))
            self.assertIn(('跑酷', 'Stamina Mastery（跑酷大师）'), matching_terms('出个跑酷再打'))
            self.assertIn(('Slowing Hex', '减速魔咒'), matching_terms('等减速魔咒好了再进去'))
            self.assertFalse(matching_terms('我在练跑酷'))
            self.assertNotIn('蓝牛', exact_terms())
            self.assertNotIn('跑酷装', exact_terms())
        view = rows(self.glossary, entries={}, config=default_config(),
                    official_records=catalogue, include_reference=True)
        community = {row['word']: row for row in view if row['source'] == 'community'}
        self.assertIn('狼女', community['wolf girl']['aliases'])
        self.assertEqual(community['wolf girl']['official_name'], 'Silver')
        self.assertTrue(all(is_reference(row) for row in community.values()))

    def test_expanded_terms_apply_as_names_and_tactical_hints(self):
        from app.translation.builtins import offline_phrase
        from app.translation.terms import glossary_reference_groups, matching_terms, protect_terms

        installed = [dict(english='MidBoss', chinese='中区头目', category='地图与目标'),
                     dict(english='Walker', chinese='机甲', category='地图与目标'),
                     dict(english='Club', chinese='梅花', category='技能', skill_context=True)]
        _, names, _ = protect_terms('defend the Walker and wait for them at Midboss', 'zh-Hans', official_records=installed)
        self.assertEqual(list(names.values()), ['机甲', '中区头目'])
        self.assertFalse(matching_terms('the club is crowded', official_records=installed))
        self.assertFalse(matching_terms('公园里有几株梅花', official_records=installed))
        self.assertIn(('Club', '梅花'), matching_terms('cast Club', official_records=installed))
        self.assertIn(('Club', '梅花'), matching_terms('记得放梅花', official_records=installed))
        text = 'gank their lane, then peel for our carry near our power spike'
        translated = matching_terms(text, official_records=installed)
        self.assertEqual({pair[0] for pair in translated}, {'gank', 'peel for', 'power spike'})
        self.assertFalse(offline_phrase('gank'))
        groups = list(glossary_reference_groups(installed, custom={
            'mid boss': dict(english='MidBoss', chinese='中区头目', aliases=['中立大怪'])}))
        midboss = [row for row in groups if row['key'] == 'mid boss']
        self.assertEqual(len(midboss), 1)
        self.assertEqual(midboss[0]['cat'], '地图与目标')
        self.assertIn('中立大怪', midboss[0]['aliases'])

    def test_verified_receiving_keeps_originals_and_requests_only_needed_directions(self):
        from app.runtime.events import RuntimeHealth
        from app.runtime.messages import ChatCandidate
        from app.runtime.processor import TranslationProcessor
        from app.recognition.source import SourceEvidence
        from gui.receive_messages import display_label
        cases = (
            ('请守住左路', 'en', 'Please hold the left lane.'),
            ('请守住左路', 'zh-Hans', ''),
            ('Hold the left lane.', 'en', ''),
            ('左を守ってください', 'zh-Hans', '请守左路。'),
            ('先 hold 左路，15 秒后再打', 'zh-Hans', '先守左路，15 秒后再开打。'),
            ('集合', 'ja', ''),
        )
        for n, (original, target, reply) in enumerate(cases):
            with self.subTest(target=target, original=original):
                engine = Translator('', PRESETS['mymemory']['endpoint'], 'MyMemory', False,
                                    target=target, allow_popup=False)
                engine.client.request = Mock(return_value=ApiResponse(text=reply, finish_reason='stop'))
                processor = TranslationProcessor(engine, is_chinese=lambda _: False, chatlog=Mock(),
                    matchlog=Mock(), stats={}, health=RuntimeHealth(), require_evidence=True, log=lambda *_: None)
                source = SourceEvidence(True, '', reading=original, confidence=97)
                msg = ChatCandidate('', original, 'all', bubble_id=n, evidence=source)
                result = processor(msg)
                self.assertIsNone(processor(msg))
                view = SessionView(self.root, 'fixture')
                self.assertTrue(view.incoming(result))
                row = store.read_json(view.path, {})['rows'][0]
                self.assertEqual(row['original'], original)
                self.assertEqual(row['translation'], reply)
                self.assertEqual(engine.client.request.call_count, int(bool(reply)))
                if reply:
                    self.assertEqual(engine.client.request.call_args.kwargs['text'], original)
                    self.assertEqual(engine.client.request.call_args.kwargs['target_language'], target)
                else:
                    self.assertEqual(row['source'], '原文')
                    self.assertIn('原文已保留', display_label(row))

    def test_verified_mixed_ocr_keeps_the_body_after_the_number(self):
        from app.recognition.capture import recognition_rules
        from app.recognition.selection import select_candidate
        from app.recognition.source import SourceEvidence, comparable
        variant = '先 hold 左 路 , 15 秒 后 再 打'
        answer = select_candidate([('body7', variant)], {}, recognition_rules(), skip_chinese=False,
            verify_body=lambda value: SourceEvidence(True, '', reading=value, confidence=96))
        self.assertTrue(answer.accepted)
        self.assertEqual(comparable(answer.text), comparable('先 hold 左路，15 秒后再打'))

    def test_explicit_retranslation_uses_corrected_sentence_once_and_keeps_initial_case(self):
        config = dict(default_config(), endpoint='https://fixture.invalid/chat/completions',
                      model='fixture', api_key='fixture-secret', translate_api=True)
        profile = config['endpoint'], config['model'], config['receive_target']
        response = ApiResponse(text='守左路。', finish_reason='stop',
                               usage=dict(prompt_tokens=20, completion_tokens=5, total_tokens=25))
        cases = QualityCases(self.root)
        original = cases.save('case', dict(original='Hold right lane', translation='守右路。',
                             kind='原文识别错', correct_original='Hold left lane', image=''))
        with patch.object(ChatCompletionClient, 'request', return_value=response) as request:
            for _ in range(2):
                output = retranslate_case(self.root, lambda: config, 'case', 'Hold left lane',
                                          expected_profile=profile)
                self.assertEqual(output.text, '守左路。')
            request.assert_called_once()
            self.assertEqual(request.call_args.kwargs['text'], 'Hold left lane')
        self.assertEqual(cases.read()['case'], original)
        self.assertFalse(self.glossary.exists())

    def test_retranslation_respects_offline_budget_and_unknown_outcomes(self):
        config = dict(default_config(), endpoint='https://fixture.invalid/chat/completions',
                      model='fixture', api_key='fixture-secret')
        profile = config['endpoint'], config['model'], config['receive_target']
        unknown = ApiResponse(reason='timeout', outcome_unknown=True)
        with patch.object(ChatCompletionClient, 'request', return_value=unknown) as request:
            def run():
                return retranslate_case(self.root, lambda: config, 'case', "he's down", expected_profile=profile)
            self.assertIn('联网', run().reason)
            request.assert_not_called()
            config['translate_api'] = True
            with patch('app.storage.usage.UsageStats.budget_guard',
                       return_value=dict(error='', unknown_costs=1, legacy_tasks=0)):
                config['budget_daily'] = 1
                self.assertEqual(run().source, 'budget')
            request.assert_not_called()
            config['budget_daily'] = 0
            self.assertEqual(run().source, 'outcome_unknown')
            self.assertEqual(run().source, 'outcome_unknown')
            request.assert_called_once()
        self.assertFalse(self.glossary.exists())

    def test_only_explicit_reports_are_saved_and_repeat_marks_do_not_duplicate(self):
        cases = QualityCases(self.root)
        report = dict(original='defend left', translation='守右边', source='API', kind='意思译错',
                      correct_original='', suggestion='守左边', image='')
        cases.save('msg1', report)
        cases.save('msg1', dict(report, kind='游戏术语不准'), revision=1)
        self.assertEqual(len(cases.read()), 1)
        self.assertFalse(self.glossary.exists())
        with self.assertRaises(ValueError):
            cases.save('msg1', report)
        cases.save('missing', dict(report, original='', correct_original='wait for me', kind='译文没显示'))
        self.assertEqual(len(cases.read()), 2)
