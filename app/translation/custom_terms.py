"""User overrides for game terminology, separate from whole-sentence translations."""
from functools import lru_cache
import json
from pathlib import Path

from app.paths import application_root
from app.storage import store
from app.storage.locking import config_lock


FILENAME = 'game_terms_user.json'


def _path(root):
    return Path(store.data_path(root or application_root(), FILENAME))


def _term(value):
    if not isinstance(value, str):
        raise ValueError('术语和别名必须是文字。')
    value = value.strip()
    if not value or len(value) > 80 or any(ord(char) < 32 for char in value):
        raise ValueError('术语和别名须为 1–80 字的单行文字。')
    return value


def _entry(english, chinese, aliases):
    if not isinstance(aliases, list):
        raise ValueError('别名格式不正确。')
    english, chinese = _term(english), _term(chinese)
    if not any('a' <= char.lower() <= 'z' for char in english):
        raise ValueError('英文名须包含英文字母。')
    seen = {english.casefold(), chinese.casefold()}
    cleaned = []
    for value in aliases:
        value = _term(value)
        if value.casefold() not in seen:
            seen.add(value.casefold())
            cleaned.append(value)
    return dict(english=english, chinese=chinese, aliases=cleaned)


def _read(path):
    with path.open(encoding='utf-8-sig') as stream:
        value = json.load(stream)
    entries = value.get('entries') if isinstance(value, dict) and value.get('version') == 1 else None
    if not isinstance(entries, dict):
        raise ValueError('自定义游戏术语文件格式不正确。')
    result = {}
    for key, row in entries.items():
        if not isinstance(row, dict):
            raise ValueError('自定义游戏术语文件格式不正确。')
        item = _entry(row.get('english'), row.get('chinese'), row.get('aliases'))
        if row.get('reference') is True:
            item['reference'] = True
        result[_term(key).casefold()] = item
    return result


@lru_cache(maxsize=16)
def _read_cached(path, _stamp):
    return _read(path)


def read_custom_terms(root=None):
    path = _path(root)
    try:
        stat = path.stat()
        return _read_cached(path, (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino))
    except (OSError, ValueError):
        return {}


def _write(path, entries):
    if not store.atomic_write_json(str(path), dict(version=1, entries=entries)):
        raise OSError('自定义游戏术语保存失败。')


def save_custom_term(root, key, english, chinese, aliases, *, reference=False):
    row = _entry(english, chinese, aliases)
    path = _path(root)
    with config_lock(str(path)):
        try:
            entries = _read(path)
        except FileNotFoundError:
            entries = {}
        reference = key is not None and (reference or entries.get(key, {}).get('reference', False))
        new_key = key if reference else row['english'].casefold()
        if new_key != key and new_key in entries:
            raise ValueError('同名术语已存在，请选择该条修改。')
        names = {name.casefold() for name in (row['english'], row['chinese'], *row['aliases'])}
        for other, item in entries.items():
            if other == key:
                continue
            shared = names.intersection(name.casefold() for name in
                                        (item['english'], item['chinese'], *item['aliases']))
            if shared:
                raise ValueError('名称或别名已用于其他自定义术语：' + '、'.join(sorted(shared)))
        if reference:
            row['reference'] = True
        if key != new_key:
            entries.pop(key, None)
        entries[new_key] = row
        _write(path, entries)
    return new_key


def remove_custom_term(root, key):
    path = _path(root)
    with config_lock(str(path)):
        try:
            entries = _read(path)
        except FileNotFoundError:
            entries = {}
        if key not in entries:
            raise ValueError('这条自定义术语已不存在。')
        del entries[key]
        _write(path, entries)
