"""Explicit configuration IO; imports never touch a real user's files or credentials."""

import os
from copy import deepcopy

from app.config.defaults import default_config, RETIRED_UI_KEYS
from app.config.validation import normalize_config
from app.config.credentials import is_key_placeholder
from app.config.providers import DEEPSEEK, FREE_ENDPOINT
from app.storage import store
from app.storage.locking import config_lock


class RuntimeConfig(dict):
    """A dict-compatible runtime view that remembers which fields were edited."""

    def __init__(self, values, *, key_source="none"):
        super().__init__(values)
        self.key_source = key_source
        self.mark_saved()

    def mark_saved(self):
        self.baseline = deepcopy({k: v for k, v in self.items()
                                  if not k.startswith("_") and k != "api_key"})


class ConfigRepository:
    def __init__(self, path, *, log=print):
        self.path = os.fspath(path)
        self.log = log

    def load(self, *, environment=None):
        raw = store.read_json(self.path, None)
        if not isinstance(raw, dict):
            if os.path.exists(self.path):
                self.log("[warn] config.json 无法读取，使用默认设置；原文件保持不动。")
            raw = {}
        env = os.environ if environment is None else environment
        env_key = str(env.get("DEEPSEEK_API_KEY") or "").strip()
        if 'endpoint' not in raw and (env_key or any(raw.get(k) for k in ('api_key', 'provider', 'model'))):
            raw = dict(provider='deepseek', **DEEPSEEK) | raw
        config, invalid = normalize_config(raw)
        if invalid:
            # Report field names only: invalid values may themselves be credentials.
            self.log("[warn] 配置字段无效，已使用安全值：" + ", ".join(invalid))
        bound = raw.get('_api_key_endpoint', raw.get('endpoint'))
        if config['endpoint'] == FREE_ENDPOINT or bound != config['endpoint']:
            config['api_key'] = ''
        source = "config" if config["api_key"] else "none"
        prefer_saved = bool(config['api_key'] and raw.get('_api_key_prefer_saved') is True)
        if env_key and not prefer_saved and config['endpoint'] in (
                DEEPSEEK['endpoint'], 'https://api.deepseek.com/v1/chat/completions'):
            config["api_key"] = env_key
            source = "environment"
        return RuntimeConfig(config, key_source=source)

    def _change(self, update, *, create=False):
        try:
            with config_lock(self.path):
                exists = os.path.exists(self.path)
                if create and exists:
                    return False
                if not store._guard_overwrite(self.path, None):
                    return False
                raw = store.read_json(self.path, None) if exists else {}
                if not isinstance(raw, dict):
                    self.log("[warn] 配置不是 JSON 对象，拒绝覆盖。")
                    return False
                if not update(raw):
                    return False
                return store.atomic_write_json(self.path, raw)
        except OSError as exc:
            self.log(f"[warn] 配置未保存：{type(exc).__name__}")
            return False

    def ensure_template(self):
        def update(raw):
            raw.update(default_config())
            return True
        return self._change(update, create=True)

    def save(self, config, ratios=None):
        baseline = config.baseline if isinstance(config, RuntimeConfig) else {}
        changes = {key: value for key, value in config.items()
                   if isinstance(key, str) and not key.startswith("_") and key != "api_key"
                   and key not in RETIRED_UI_KEYS and (key not in baseline or value != baseline[key])}

        def update(raw):
            if 'endpoint' in changes and raw.get('api_key'):
                raw.setdefault('_api_key_endpoint', raw.get('endpoint', DEEPSEEK['endpoint']))
            raw.update(changes)
            return True
        saved = self._change(update)
        if saved and isinstance(config, RuntimeConfig):
            config.mark_saved()
        return saved

    def save_key(self, value):
        if is_key_placeholder(value):
            self.log("[warn] API Key 未保存：不能使用掩码或占位文字。")
            return False
        def update(raw):
            raw["api_key"] = str(value or "").strip()
            raw['_api_key_endpoint'] = raw.get('endpoint', DEEPSEEK['endpoint'])
            return True
        return self._change(update)

    def save_api_profile(self, patch, key):
        """Bind the key to its destination in the same atomic write as the endpoint."""
        if is_key_placeholder(key):
            return False
        def update(raw):
            if raw.get('api_key') and '_api_key_endpoint' not in raw:
                raw['_api_key_endpoint'] = raw.get('endpoint', DEEPSEEK['endpoint'])
            if key and patch['endpoint'] != FREE_ENDPOINT:
                raw.update(api_key=key, _api_key_endpoint=patch['endpoint'], _api_key_prefer_saved=True)
            raw.update(patch)
            return True
        return self._change(update)

    def save_send_target(self, value):
        from uuid import uuid4
        from app.config.specification import BY_KEY
        if value not in BY_KEY['send_target']['options']:
            return False
        def update(raw):
            raw.update(send_target=value, send_target_confirmed=True,
                       send_target_revision=uuid4().hex)
            return True
        return self._change(update)

    def upgrade(self):
        if not os.path.exists(self.path):
            return []
        added = []

        def update(raw):
            defaults = default_config()
            if 'endpoint' not in raw and any(raw.get(k) for k in ('api_key','provider','model')):
                defaults.update(provider='deepseek', **DEEPSEEK)
            for key, value in defaults.items():
                if key not in raw:
                    raw[key] = value
                    added.append(key)
            return bool(added)
        return added if self._change(update) else []
