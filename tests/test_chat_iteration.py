"""Offline acceptance for verified messages, actual HTTP construction and queue ownership."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from app.config.providers import FREE_ENDPOINT
from app.recognition.capture import recognition_rules
from app.recognition.messages import ConfirmedMessage
from app.recognition.selection import select_candidate
from app.recognition.source import SourceEvidence
from app.runtime.channels import ChannelClosed
from app.runtime.events import RuntimeHealth
from app.runtime.messages import ChatCandidate
from app.runtime.pipeline import TranslationPipeline
from app.runtime.processor import TranslationProcessor
from app.storage.usage import UsageStats, cost_info
from app.translation.client import ApiResponse
from app.translation.desktop_engine import Translator
from app.translation.learning import LearnedGlossary
from app.translation.query import QueryKey
from app.translation.terms import matching_terms


def candidate(text, number=1):
    identity = ConfirmedMessage('a'*32, number, 1, text, QueryKey.from_text(text),
                                time.monotonic(), 'monotonic')
    return ChatCandidate('', text, 'team', bubble_id=number, identity=identity,
                         evidence=SourceEvidence(True, '', text, 98))


def processor(engine):
    return TranslationProcessor(engine, is_chinese=lambda _: False, chatlog=Mock(), matchlog=Mock(),
                                stats={}, health=RuntimeHealth(), require_evidence=True, log=lambda _: None)


class ChatIterationTests(unittest.TestCase):
    def test_paired_bottom_dots_are_not_latin_words(self):
        import numpy as np
        from app.recognition.ocr import _punctuation_pair
        mask = np.full((30, 40), 255, np.uint8)
        for x in (8, 19):
            mask[4:16, x:x+3] = 0
            mask[18:21, x:x+3] = 0
        self.assertTrue(_punctuation_pair(mask))
        self.assertFalse(_punctuation_pair(mask[::-1].copy()))  # dots above the stems
        mask[18:21] = 255
        self.assertFalse(_punctuation_pair(mask))

    def test_verified_calls_require_independent_reading(self):
        for text in ('mid', 'ult', '5s'):
            for approved in (True, False):
                decision = select_candidate([('body7', text)], {}, recognition_rules(),
                    verify_body=lambda t: SourceEvidence(approved, '' if approved else 'source_uncertain',
                                                         t, 95 if approved else 45), skip_chinese=False)
                self.assertEqual(decision.accepted, approved, text)

    def test_route_and_wire_content(self):
        cases = [('守左路', 'en', 'zh-CN|en', 'Defend left'),
                 ('守左路', 'zh-Hans', '', ''), ('defend left', 'en', '', ''),
                 ('左を守って', 'zh-Hans', 'ja|zh-CN', '守左路'),
                 ('先 hold 左路，15 秒后再打', 'zh-Hans', 'en|zh-CN', '先守左路，15 秒后再打'),
                 ('先hold左路', 'zh-Hans', 'en|zh-CN', '先守左路'),
                 ('omw', 'zh-Hans', 'en|zh-CN', '正在赶来'), ('ult', 'zh-Hans', 'en|zh-CN', '大招'),
                 ('mb', 'zh-Hans', '', ''), ('??', 'zh-Hans', '', ''), ('1', 'zh-Hans', '', ''),
                 ('my bad', 'zh-Hans', 'en|zh-CN', '我的错'), ('wait 1 sec', 'zh-Hans', 'en|zh-CN', '等一秒'),
                 ('Ждите меня', 'zh-Hans', 'ru|zh-CN', '等我'), ('같이 가자', 'zh-Hans', 'ko|zh-CN', '一起走')]
        for free in (True, False):
            for text, target, pair, reply in cases:
                with self.subTest(free=free, text=text, target=target), patch('urllib.request.urlopen') as http:
                    engine = Translator('fixture', FREE_ENDPOINT if free else 'https://invalid.example',
                                        'MyMemory' if free else 'test', False, target=target, allow_popup=False)
                    payload = (dict(responseStatus=200, responseData=dict(translatedText=reply)) if free else
                               dict(choices=[dict(finish_reason='stop', message=dict(content=reply))]))
                    http.return_value.__enter__.return_value.read.return_value = json.dumps(payload).encode()
                    proc = processor(engine)
                    msg = candidate(text)
                    result = proc(msg)
                    self.assertIsNone(proc(msg))
                    self.assertEqual(result.text, text)
                    self.assertEqual(http.call_count, int(bool(pair)))
                    if not pair:
                        self.assertFalse(result.successful)
                        self.assertEqual(result.translated, '')
                        continue
                    self.assertEqual(result.translated, reply)
                    request = http.call_args.args[0]
                    if free:
                        self.assertEqual(parse_qs(urlsplit(request.full_url).query), dict(q=[text], langpair=[pair]))
                        self.assertFalse(request.has_header('Authorization'))
                        self.assertIsNone(request.data)
                    else:
                        system, user = json.loads(request.data)['messages']
                        self.assertEqual(user, dict(role='user', content=text))
                        self.assertIn('English' if target == 'en' else '简体中文', system['content'])

    def test_hints_and_advisories_match_the_request_without_retries(self):
        rows = [dict(english='Seven', chinese='柒'), dict(english='Pocket', chinese='口袋')]
        with patch('app.translation.terms.records', return_value=rows):
            for text in ('Seven is mid', 'Seven在中路', '柒在中路'):
                self.assertEqual(matching_terms(text), (('Seven', '柒'),))
            for text in ('seven players left', 'back in seven seconds', '柒佰', 'keep it in your pocket',
                         '我在练跑酷', 'PlayerSeven', 'Seven7'):
                self.assertFalse(matching_terms(text), text)
            self.assertEqual(matching_terms('Pocket is missing'), (('Pocket', '口袋'),))
            self.assertEqual([pair[0] for pair in matching_terms('secure rejuv')], ['secure rejuv'])
            self.assertEqual(len(matching_terms('Seven在中路，电男没大')), 1)
            for enabled in (True, False):
                engine = Translator('fixture', 'https://invalid.example', 'test', False,
                                    builtins_enabled=enabled, allow_popup=False)
                engine.client.request = Mock(return_value=ApiResponse(text='柒在中路'))
                result = processor(engine)(candidate('Seven is mid'))
                self.assertEqual(bool(result.trace['terms']), enabled)
                self.assertEqual('Seven = 柒' in engine.client.request.call_args.kwargs['system_prompt'], enabled)
        for text, reply, flagged in [("don't push left", '推左路', True), ("don't push left", '先别推左路', False),
                ('defend left', '守右路', True), ('defend left', '守左边', False),
                ('wait 15 seconds', '等 5 秒', True), ('wait 15 seconds', '等十五秒', False),
                ('wait 1 min', '等60秒', False), ('two players left', '还剩两人', False),
                ('Seven is mid', '柒在中路', False), ('Player15 is mid', '玩家在中路', False),
                ("don't push mid until I respawn", '等我复活再推中', False),
                ('I have no ult', '我没大招', False), ('bait his parry', '骗他弹反', False),
                ('freeze the lane', '控线', False), ('hello there', '你好', False)]:
            with self.subTest(text=text, reply=reply):
                engine = Translator('fixture', 'https://invalid.example', 'test', False, allow_popup=False)
                engine.client.request = Mock(return_value=ApiResponse(text=reply))
                msg = processor(engine)(candidate(text))
                self.assertTrue(msg.successful, msg)
                self.assertEqual(msg.translated, reply)
                self.assertEqual(bool((msg.trace or {}).get('risks')), flagged)
                engine.client.request.assert_called_once()
                self.assertEqual(engine.client.request.call_args.kwargs['text'], text)

    def engine(self, **kwargs):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        usage = UsageStats(str(Path(folder.name)/'stats.json'))
        usage.start_session()
        return Translator('fixture', 'https://invalid.example', 'test', False, usage=usage,
                          learning=LearnedGlossary(str(Path(folder.name)/'glossary.json')),
                          price_in=1, price_out=2, allow_popup=False, **kwargs)

    def test_receive_workers_preserve_bubble_ownership_and_charges(self):
        for budget in (0, .00014):
            with self.subTest(budget=budget):
                engine = self.engine(budget_session=budget)
                started, release = threading.Event(), threading.Event()
                def request(text, **kwargs):
                    if text == 'wait here':
                        started.set()
                        release.wait(4)
                    return ApiResponse(text='等一下' if text == 'wait here' else '走',
                                       usage=dict(prompt_tokens=100, completion_tokens=20, total_tokens=120))
                engine.client.request = Mock(side_effect=request)
                def source():
                    yield candidate('wait here')
                    if started.wait(2):
                        for i in (2, 3):
                            yield candidate('go', i)
                            yield candidate('go', i)
                pipe = TranslationPipeline(source, processor(engine), network_workers=engine.receive_workers)
                pipe.start()
                try:
                    self.assertTrue(started.wait(2))
                    if not budget:
                        fast = [pipe.outbox.get(timeout=2) for _ in range(2)]
                        self.assertEqual([item.bubble_id for item in fast], [2, 3])
                        self.assertTrue(all(item.translated == '走' for item in fast))
                    release.set()
                    self.assertEqual(pipe.outbox.get(timeout=2).translated, '等一下')
                    if budget:
                        for _ in range(2):
                            self.assertEqual(pipe.outbox.get(timeout=2).reason_code, 'budget')
                    with self.assertRaises(ChannelClosed):
                        pipe.outbox.get(timeout=2)
                finally:
                    release.set()
                    self.assertTrue(pipe.stop())
                count = 1 if budget else 3
                self.assertEqual(engine.client.request.call_count, count)
                self.assertEqual(engine.usage.day()['api_attempts'], count)
                self.assertAlmostEqual(cost_info(engine.usage.day(), 1, 2)['amount'], .00014*count)

    def test_configuration_switch_drops_late_success(self):
        engine = self.engine()
        def request(**kwargs):
            engine.reconfigure(dict(model='replacement', translate_api=True))
            return ApiResponse(text='守左边')
        engine.client.request = Mock(side_effect=request)
        pipe = TranslationPipeline(lambda: [candidate('defend left')], processor(engine), network_workers=2)
        pipe.start()
        try:
            with self.assertRaises(ChannelClosed):
                pipe.outbox.get(timeout=2)
        finally:
            self.assertTrue(pipe.stop())
        engine.client.request.assert_called_once()

    def test_automatic_request_never_retries_unknown_failure_or_rate_limit(self):
        for error in (HTTPError('https://invalid.example', 401, '', {}, None),
                      HTTPError('https://invalid.example', 429, '', {}, None), TimeoutError()):
            with patch('urllib.request.urlopen', side_effect=error) as http:
                engine = self.engine()
                msg = candidate('defend left')
                self.assertFalse(processor(engine)(msg).successful)
                self.assertFalse(processor(engine)(msg).successful)
                http.assert_called_once()
