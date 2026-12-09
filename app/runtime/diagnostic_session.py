"""Rolling, redacted translation observations written in batches."""
from collections import Counter, OrderedDict, deque
from pathlib import Path
from urllib.parse import urlsplit
import threading
import time

from app.config.providers import PRESETS
from app.presentation.reasons import LABELS
from app.runtime.diagnostics import RETENTION, http_status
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
MESSAGE_IDS = 160
EVENTS_PER_STAGE_PER_MINUTE = 16
MAX_REPORT_BYTES = 4 * 1024 * 1024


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


def _read_window(file, now):
    try:
        if not file.is_file() or file.stat().st_size > MAX_REPORT_BYTES:
            return {}, [], None
        report = store.read_json(file, None)
    except OSError:
        return {}, [], None
    if not isinstance(report, dict) or report.get('version') not in (1, 2):
        return {}, [], None
    cutoff = now - RETENTION
    counts = {}
    buckets = report.get('minutes')
    if isinstance(buckets, dict):
        for key, row in buckets.items():
            if key.isascii() and key.isdigit() and len(key) <= 12 and isinstance(row, dict):
                minute = int(key)
                if cutoff // 60 <= minute <= now // 60:
                    counts[minute] = Counter({name: val for name, val in row.items()
                        if (name in COUNTERS or name == 'discarded') and type(val) is int and val >= 0})
    events = report.get('events')
    events = [event_fields(**row) for row in events if isinstance(row, dict)
              and isinstance(row.get('stage'), str) and row['stage'] in STAGES
              and type(row.get('at')) is int and cutoff <= row['at'] <= now] if isinstance(events, list) else []
    updated = report.get('updated_at')
    return counts, events, updated if type(updated) is int and cutoff <= updated <= now else None


def read_report(root, *, now=None):
    now = int(time.time()) if now is None else int(now)
    minutes, events, updated = _read_window(path(root), now)
    if updated is None:
        return {}
    counts = sum(minutes.values(), Counter())
    dropped = counts.pop('discarded', 0)
    starts = [event['at'] for event in events] + [minute * 60 for minute in minutes]
    return dict(started_at=max(now - RETENTION, min(starts, default=updated)), updated_at=updated,
                counts=dict(counts), events=events, dropped_events=dropped, minutes=minutes)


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
        self._counts = {}
        self._events = {}
        self._messages = OrderedDict()
        self._display_seen = OrderedDict()
        self._dirty = False
        self._thread = None
        self._start = time.monotonic()
        self.enabled = False
        self.recent_api = None
        self.writes = 0
        self.failures = 0
        self.set_enabled(enabled)

    def set_enabled(self, value):
        with self._lock:
            if value and not self.enabled:
                self._start = time.monotonic()
                self._counts, events, _ = _read_window(self.file, int(time.time()))
                self._events.clear()
                for event in events:
                    self._append_window_event(event)
                self._messages.clear()
                self._display_seen.clear()
                self._sequence = max((event.get('message', 0) for event in events), default=0)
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
                counts = self._counts.setdefault(int(time.time()) // 60, Counter())
                counts.update(frames=1, boxes=boxes, empty_frames=int(not boxes))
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
                    if len(self._display_seen) > MESSAGE_IDS:
                        self._display_seen.popitem(last=False)
                if key not in self._messages:
                    self._sequence += 1
                    self._messages[key] = self._sequence
                fields['message'] = self._messages[key]
                self._messages.move_to_end(key)
                if len(self._messages) > MESSAGE_IDS:
                    self._messages.popitem(last=False)
            now = int(time.time())
            if count:
                self._counts.setdefault(now // 60, Counter())[count] += 1
            event = event_fields(stage, at=now, elapsed_ms=round((time.monotonic()-self._start)*1000), **fields)
            self._append_window_event(event)
            self._dirty = True

    def _append_window_event(self, event):
        minute = event['at'] // 60
        queue = self._events.setdefault((minute, event['stage']), deque(maxlen=EVENTS_PER_STAGE_PER_MINUTE))
        if len(queue) == queue.maxlen:
            self._counts.setdefault(minute, Counter())['discarded'] += 1
        queue.append(event)

    def snapshot(self):
        with self._lock:
            return dict(enabled=self.enabled, writes=self.writes, failures=self.failures,
                        recent_api=self.recent_api, dropped_events=sum(counts.get('discarded', 0) for counts in self._counts.values()))

    def _write(self):
        with self._lock:
            now = int(time.time())
            cutoff = now - RETENTION
            old_minutes = [minute for minute in self._counts if minute < cutoff // 60 or minute > now // 60]
            for minute in old_minutes:
                del self._counts[minute]
            expired = False
            for key, queue in list(self._events.items()):
                while queue and not cutoff <= queue[0]['at'] <= now:
                    queue.popleft()
                    expired = True
                if not queue:
                    del self._events[key]
            if not (self._dirty or old_minutes or expired):
                return
            events = sorted((event for queue in self._events.values() for event in queue), key=lambda row: row['at'])
            payload = dict(version=2, updated_at=now, minutes={key: dict(value) for key, value in self._counts.items()},
                           events=events)
            self._dirty = False
        if store.atomic_write_json(self.file, payload):
            self.writes += 1
        else:
            self.failures += 1
            with self._lock:
                self._dirty = True

    def _writer(self):
        while not self._stop.wait(5):
            self._write()
        self._write()

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1)
