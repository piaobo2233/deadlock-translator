from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.config.defaults import default_config
from app.presentation.receipts import DisplayState
from app.recognition.source import SourceEvidence
from app.runtime.diagnostic_session import DiagnosticSession, path, read_report
from app.runtime.events import RuntimeHealth
from app.runtime.messages import ChatCandidate
from app.runtime.processor import TranslationProcessor
from app.storage.quality_cases import QualityCases
from app.translation.client import ApiResponse
from app.translation.desktop_engine import Translator
from app.translation.results import TranslationResult, TranslationStatus
from gui.feedback import report


class DiagnosticModeTests(unittest.TestCase):
    def compare_path(self, root, enabled):
        capture = DiagnosticSession(root, enabled=enabled)
        engine = Translator('fixture-key', 'https://fixture.invalid', 'fixture', False, allow_popup=False)
        engine.client.request = Mock(return_value=ApiResponse(text='守住左路。', finish_reason='stop'))
        stats = {}
        log = Mock()
        processor = TranslationProcessor(engine, is_chinese=lambda _: False, chatlog=log, matchlog=Mock(),
            stats=stats, health=RuntimeHealth(), evidence_log=capture, require_evidence=True,
            log=lambda *_: None, record_variants=False)
        source = SourceEvidence(True, '', 'Hold the left lane', 96, elapsed_ms=52, png=b'private-crop')
        sample = ChatCandidate('private-name', 'Hold the left lane', 'team', bubble_id=1,
                               evidence=source, variants=['private-candidate'])
        try:
            capture.frame(1)
            translated = processor(sample)
            self.assertIsNone(processor(sample))
            engine.client.request.assert_called_once()
            self.assertIsNone(log.add.call_args.kwargs['variants'])
            capture.set_enabled(False)
            processor(sample)
            engine.client.request.assert_called_once()
        finally:
            capture.close()
        return translated.translated, stats['worker_dedup'], capture.writes

    def test_default_normal_and_opt_in_diagnosis_have_same_result_and_dedup(self):
        self.assertIs(default_config()['diagnostic_mode'], False)
        with TemporaryDirectory() as directory:
            normal = Path(directory)/'normal'
            active = Path(directory)/'active'
            result1 = self.compare_path(normal, False)
            result2 = self.compare_path(active, True)
            self.assertEqual(result1[:2], result2[:2])
            self.assertEqual(result1[2], 0)
            self.assertGreaterEqual(result2[2], 1)
            self.assertFalse(path(normal).exists())
            content = path(active).read_text('utf8')
            self.assertNotIn('private-', content)
            self.assertNotIn('Hold the left lane', content)
            details = read_report(active)
            self.assertEqual(details['counts']['frames'], 1)
            self.assertIn('translation_finished', {row['stage'] for row in details['events']})

    def test_failure_summary_and_redacted_export(self):
        with TemporaryDirectory() as directory:
            capture = DiagnosticSession(directory)
            sample = ChatCandidate('sensitive-player', 'sensitive-chat', 'team', bubble_id=2)
            capture.frame(3)
            capture.set_enabled(True)
            capture.frame(0)
            capture.rejected('no_ocr', has_text=False)
            capture.event(sample, 'admission', reason='same_language', api_allowed=False)
            capture.api_result(sample, TranslationResult('', 'api_failed', TranslationStatus.FAILED,
                reason='HTTP 401 sensitive-secret', reason_code='api_failed',
                request_id='sensitive-id', network_participated=True))
            failed = SimpleNamespace(session_id='sensitive-id', bubble_id=2, text_version=1,
                state=DisplayState.FAILED, reason='layout_unavailable')
            capture.display(failed)
            capture.display(failed)
            capture.close()
            self.assertEqual(read_report(directory)['counts']['display_failed'], 1)
            self.assertIn(401, [r.get('http_status') for r in read_report(directory)['events']])
            content = report(directory)
            for item in ('未检出聊天框', '没读到正文', '同语种', 'API 后未得到可用译文', '译文未显示'):
                self.assertIn(item, content)
            self.assertNotIn('sensitive-', content)

    def test_rolling_diagnostics_keeps_a_full_match_across_restart(self):
        import json
        from app.runtime.diagnostics import RETENTION
        from gui.feedback import export_diagnostics

        start = 1_800_000_000
        with TemporaryDirectory() as directory, patch.object(DiagnosticSession, '_writer'), \
                patch('app.runtime.diagnostic_session.time.time', return_value=start) as clock:
            sample = ChatCandidate('private-player', 'private-chat', 'team', bubble_id=2)
            stages = ('ocr', 'admission', 'request_started', 'api_return', 'translation_finished', 'delivery', 'display')
            capture = DiagnosticSession(directory, enabled=True)
            for minute in range(71):
                clock.return_value = start + minute * 60
                if minute == 35:
                    capture._write()
                    capture.close()
                    capture = DiagnosticSession(directory, enabled=True)
                capture.frame(1)
                for stage in stages:
                    for _ in range(20):
                        capture.event(sample, stage)
            capture._write()
            capture.close()
            complete = read_report(directory)
            self.assertEqual(complete['counts']['frames'], 61)
            self.assertGreater(complete['dropped_events'], 0)
            self.assertEqual({row['at'] for row in complete['events']}, {start + i * 60 for i in range(10, 71)})
            self.assertEqual({row['stage'] for row in complete['events']}, set(stages))
            on_disk = json.loads(path(directory).read_text('utf-8'))
            self.assertTrue(all(row['at'] >= clock.return_value - RETENTION for row in on_disk['events']))
            with patch('gui.feedback.bundle_directory', return_value=Path(directory)/'feedback'):
                target = export_diagnostics(directory)
            import zipfile
            with zipfile.ZipFile(target) as archive:
                raw = archive.read('阶段事件.jsonl').decode()
                self.assertNotIn('private-', raw)
                self.assertEqual(len(raw.splitlines()), len(complete['events']))

    def test_manual_missed_message_can_be_recorded_with_time(self):
        with TemporaryDirectory() as directory:
            cases = QualityCases(directory)
            saved = cases.save('miss', dict(kind='译文没显示', original='', correct_original='',
                               observed_time='16:39:56'))
            self.assertEqual(saved['observed_time'], '16:39:56')
            with self.assertRaises(ValueError):
                cases.save('bad', dict(kind='译文没显示', original='', correct_original='', observed_time='25:10'))
