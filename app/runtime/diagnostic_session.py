"""Opt-in translation observations, written in batches without chat or images."""
from collections import Counter, OrderedDict, deque
from pathlib import Path
from urllib.parse import urlsplit
import threading
import time

from app.config.providers import PRESETS
from app.presentation.reasons import LABELS
from app.runtime.diagnostics import http_status
from app.storage import store


COUNTERS = {
    'frames': '已处理的采集帧',
    'empty_frames': '未检出聊天框的帧',
    'boxes': '候选聊天框',
    'ocr_empty': '没读到正文',
    'ocr_rejected': 'OCR 候选被规则跳过',
    'source_rejected': '正文复核未通过或来源不明',
    'same_language': '同语种，只保留原文',
    'language_uncertain': '语种待确认，保留原文',
    'api_failed': '发起 API 后未得到可用译文',
    'display_failed': '译文未显示或交付超时',
    'drawn': '收到软件绘制回执',
}
STAGES = {'ocr', 'source', 'admission', 'request_started', 'api_return', 'translation_finished', 'delivery', 'display'}
REASONS = set(LABELS) | {
    'same_language', 'language_uncertain', 'source_missing', 'source_disagrees',
    'source_uncertain', 'source_no_body', 'source_model_missing', 'source_ocr_timeout',
    'source_ocr_failed', 'native_chinese', 'no_ocr', 'bad_ocr', 'uncorroborated_short',
    'expired', 'not_current', 'queued', 'tk_drawn', 'hidden', 'render_failed',
    'layout_unavailable', 'invalid_geometry', 'render_exception', 'display_expired',
    'source_changed', 'suspended', 'window_not_viewable', 'source_outside_screen',
}
LANGUAGES = {'zh-Hans', 'en', 'ru', 'ja', 'ko', 'mixed', 'unknown'}
MAX_EVENTS = 160


def path(root):
    return Path(root) / '.temp' / 'translation-diagnosis.json'


def event_fields(stage, **values):
    row = {'stage': stage}
    for name in ('at', 'elapsed_ms', 'message', 'attempts', 'source_ms', 'variants'):
        value = values.get(name)
        if type(value) is int and 0 <= value < 10**13:
            row[name] = value
    for name in ('verified', 'successful', 'owned', 'api_allowed', 'network_participated'):
        if type(values.get(name)) is bool:
            row[name] = values[name]
    for name in ('reason', 'state', 'code'):
        value = values.get(name)
        if isinstance(value, str) and value in REASONS:
            row[name] = value
    for name in ('language', 'target'):
        value = values.get(name)
        if isinstance(value, str) and value in LANGUAGES:
            row[name] = value
    provider = values.get('provider')
    if isinstance(provider, str) and provider in (*PRESETS, 'custom'):
        row['provider'] = provider
    if type(values.get('http_status')) is int and 100 <= values['http_status'] <= 599:
        row['http_status'] = values['http_status']
    return row


def read_report(root):
    file = path(root)
    try:
        if not file.is_file() or file.stat().st_size > 256 * 1024:
            return {}
    except OSError:
        return {}
    data = store.read_json(file, None)
    if not isinstance(data, dict) or data.get('version') != 1:
        return {}
    counts, events = data.get('counts'), data.get('events')
    if not isinstance(counts, dict) or not isinstance(events, list):
        return {}
    times = {key: data[key] for key in ('started_at', 'updated_at') if type(data.get(key)) is int
             and 0 < data[key] < 4_102_444_800}
    dropped = data.get('dropped_events')
    if type(dropped) is int and dropped >= 0:
        times['dropped_events'] = dropped
    return dict(**times, counts={k: v for k, v in counts.items() if k in COUNTERS and type(v) is int and v >= 0},
                events=[event_fields(**row) for row in events[-MAX_EVENTS:] if isinstance(row, dict)
                        and isinstance(row.get('stage'), str) and row['stage'] in STAGES])


def reason_lines(report):
    counts = report.get('counts', {})
    if not counts:
        return ['暂无问题诊断证据。可开启问题诊断后复现，或手工补记时间及截图。']
    lines = [f'{label} {counts[key]} 次' for key, label in COUNTERS.items() if counts.get(key, 0)]
    if report.get('dropped_events'):
        lines.append(f"较早的 {report['dropped_events']} 条事件已超出保留上限。")
    lines.append('空帧只说明该帧未检出候选。完全漏掉的聊天需结合手工时间或截图核对。')
    return lines


class DiagnosticSession:
    def __init__(self, root, *, enabled=False):
        self.file = path(root)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._counts = Counter()
        self._events = deque(maxlen=MAX_EVENTS)
        self._messages = OrderedDict()
        self._display_seen = OrderedDict()
        self._dirty = False
        self._thread = None
        self._start = time.monotonic()
        self.enabled = False
        self.recent_api = None
        self._dropped_events = 0
        self.writes = 0
        self.failures = 0
        self.set_enabled(enabled)

    def set_enabled(self, value):
        with self._lock:
            if value and not self.enabled:
                self._start = time.monotonic()
                self._started_at = int(time.time())
                self._counts.clear()
                self._events.clear()
                self._dropped_events = 0
                self._messages.clear()
                self._display_seen.clear()
                self._sequence = 0
                self._dirty = True
                if self._thread is None:
                    self._thread = threading.Thread(target=self._writer, name='translation-diagnosis', daemon=True)
                    self._thread.start()
            self.enabled = value

    def frame(self, boxes):
        if not self.enabled:
            return
        with self._lock:
            if self.enabled:
                self._counts.update(frames=1, boxes=boxes, empty_frames=int(not boxes))
                self._dirty = True

    def rejected(self, reason, *, has_text, evidence=None):
        if self.enabled:
            self._append('ocr', count='ocr_rejected' if has_text else 'ocr_empty', reason=reason,
                         verified=evidence.verified if evidence else None,
                         source_ms=evidence.elapsed_ms if evidence else None,
                         code=evidence.reason if evidence else '')

    def capture(self, candidate):
        if self.enabled and candidate.evidence is not None:
            evidence = candidate.evidence
            self._append('source', candidate.dedup_key, verified=evidence.verified,
                         reason=evidence.reason, source_ms=evidence.elapsed_ms,
                         variants=len(candidate.variants or ()))

    def event(self, candidate, stage, **fields):
        if not self.enabled or stage not in STAGES:
            return
        reason = fields.get('reason')
        count = None
        if stage == 'admission' and fields.get('api_allowed') is False:
            count = reason if reason in {'same_language', 'language_uncertain'} else 'source_rejected'
        if stage == 'delivery' and reason == 'expired':
            count = 'display_failed'
        self._append(stage, candidate.dedup_key, count=count, **fields)

    def api_result(self, candidate, result):
        if not result.network_participated:
            return
        status = http_status(result.reason)
        service = (result.trace or {}).get('service')
        provider = next((name for name, config in PRESETS.items() if urlsplit(config['endpoint']).hostname == service), 'custom')
        with self._lock:
            self.recent_api = event_fields('api_return', at=int(time.time()), successful=result.successful,
                                     reason=result.reason_code, http_status=status, provider=provider)
        self._append('api_return', candidate.dedup_key,
                     count=None if result.successful else 'api_failed', successful=result.successful,
                     reason=result.reason_code, attempts=result.api_attempts, http_status=status, provider=provider)

    def display(self, event):
        if self.enabled and event.session_id:
            key = (event.session_id, event.bubble_id, event.text_version)
            state = event.state.value
            if state == 'tk_drawn':
                count = 'drawn'
            elif state == 'render_failed':
                count = 'display_failed'
            else:
                count = None
            self._append('display', key, count=count, state=state, reason=event.reason)

    def _append(self, stage, key=None, *, count=None, **fields):
        with self._lock:
            if not self.enabled:
                return
            if key is not None:
                if stage == 'display':
                    signature = fields.get('state'), fields.get('reason')
                    if self._display_seen.get(key) == signature:
                        return
                    self._display_seen[key] = signature
                    if len(self._display_seen) > MAX_EVENTS:
                        self._display_seen.popitem(last=False)
                if key not in self._messages:
                    self._sequence += 1
                    self._messages[key] = self._sequence
                fields['message'] = self._messages[key]
                self._messages.move_to_end(key)
                if len(self._messages) > MAX_EVENTS:
                    self._messages.popitem(last=False)
            if count:
                self._counts[count] += 1
            event = event_fields(stage, at=int(time.time()), elapsed_ms=round((time.monotonic()-self._start)*1000), **fields)
            if len(self._events) == self._events.maxlen:
                self._dropped_events += 1
            self._events.append(event)
            self._dirty = True

    def snapshot(self):
        with self._lock:
            return dict(enabled=self.enabled, writes=self.writes, failures=self.failures,
                        recent_api=self.recent_api, dropped_events=self._dropped_events)

    def _write(self):
        with self._lock:
            if not self._dirty:
                return
            payload = dict(version=1, started_at=self._started_at, updated_at=int(time.time()),
                           counts=dict(self._counts), events=list(self._events), dropped_events=self._dropped_events)
            self._dirty = False
        if store.atomic_write_json(self.file, payload):
            self.writes += 1
        else:
            self.failures += 1
            with self._lock:
                self._dirty = True

    def _writer(self):
        while not self._stop.wait(2):
            self._write()
        self._write()

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1)
