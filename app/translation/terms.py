"""Match game names once for model hints and literal name protection."""
from collections import defaultdict
from functools import lru_cache
import re
from app.game_data.service import catalogue
from app.translation.community_terms import COMMUNITY_TERMS
from app.recognition.languages import contains_han

# These names also have ordinary meanings. Let sentence context decide.
AMBIGUOUS=frozenset(('seven','lash','mirage','warden','grey','ivy','inferno','haze','paradox','pocket','dynamo','vindicta'))
TERM_CATEGORIES = ('英雄', '装备', '技能', '地图与目标', '社区口语', '自定义')
_CATEGORY_RANK = {name: index for index, name in enumerate(TERM_CATEGORIES)}
_WORD = re.compile(r'[a-z0-9_]+')


def _term_key(name):
    key = name.casefold()
    return 'mid boss' if key == 'midboss' else key
def records(root=None):
    try:
        rows = (catalogue('terms') if root is None else catalogue('terms', root))['terms']
        if not isinstance(rows, list) or any(
                not isinstance(row, dict) or not isinstance(row.get('english'), str)
                or not row['english'].strip() or not isinstance(row.get('chinese'), str)
                or not row['chinese'].strip() for row in rows):
            raise ValueError('Invalid game term records')
        return rows
    except (OSError, ValueError, KeyError, TypeError):
        # Optional game data must never prevent importing the built-in dictionary.
        return []


def _clear():
    from app.game_data.service import _activated
    _activated.cache_clear()
    _index.cache_clear()


records.cache_clear = _clear

def exact_terms(root=None, *, rows=None):
    return {row['english'].casefold():row['chinese'] for row in (records(root) if rows is None else rows)
            if not row.get('skill_context') and row['english'].casefold() not in AMBIGUOUS and len(row['english'])>2}


def community_references():
    return ({'english': alias or chinese, 'chinese': chinese if alias else english,
             'aliases': [chinese, english, alias] if alias else [chinese, english],
             'category': '社区口语', 'source': 'community', 'canonical': english}
            for english, chinese, alias, _ in COMMUNITY_TERMS)


def glossary_reference_groups(official_records, *, custom=None):
    """Browse one row per term, including its official name and community aliases."""
    groups = {}
    for entry in official_records:
        canonical = entry['english']
        category = entry.get('category') or '自定义'
        key = _term_key(canonical)
        groups[key] = dict(
            key=key, original=canonical, official_name=canonical,
            translation=entry['chinese'], source='official',
            cat='装备' if category == '物品' else category, aliases=[])
    for entry in community_references():
        canonical = entry['canonical']
        key = _term_key(canonical)
        group = groups.setdefault(key, dict(
            key=key, original=canonical, official_name=canonical,
            translation='', source='community', cat='社区口语', aliases=[]))
        group['aliases'].extend(name for name in entry['aliases']
                                if name and name.casefold() != canonical.casefold()
                                and name != group['translation'] and name not in group['aliases'])
    for key, row in (custom or {}).items():
        group = groups.get(key, {})
        aliases = dict.fromkeys([*group.get('aliases', ()), group.get('original'), group.get('translation'),
                                 *row['aliases']])
        groups[key] = dict(key=key, original=row['english'], official_name=group.get('official_name', ''),
                           translation=row['chinese'], source='custom', cat=group.get('cat', '自定义'),
                           aliases=[name for name in aliases if name and name not in (row['english'], row['chinese'])])
    for group in sorted(groups.values(), key=lambda row: (
            _CATEGORY_RANK.get(row['cat'], len(TERM_CATEGORIES)), row['original'].casefold())):
        if not group['translation']:
            group['translation'] = ' / '.join(group['aliases'])
        yield group


def _latin_spans(name, sentence):
    pattern = r'(?<![a-z0-9_])' + re.escape(name) + r'(?![a-z0-9_])'
    if name.casefold() == 'seven':
        pattern += r'(?![ -]+(?:secs?|seconds?|mins?|minutes?|players?|people|times?|souls?)\b)'
    elif name.casefold() == 'pocket':
        pattern = r'(?<!your )(?<!my )(?<!his )(?<!her )(?<!the )(?<!a )' + pattern
    return re.finditer(pattern, sentence, re.I)


@lru_cache(maxsize=4)
def _index(pairs):
    by_word, by_prefix = defaultdict(list), defaultdict(list)
    for english, chinese, skill_context in pairs:
        word = _WORD.search(english.casefold())
        if word:
            by_word[word.group()].append((english, chinese, skill_context))
        by_prefix[chinese[:2]].append((english, chinese, skill_context))
    names = {_term_key(english): chinese for english, chinese, _ in pairs}
    return dict(by_word), dict(by_prefix), names


def official_index(official_records=None):
    if official_records is None:
        official_records = records()
    return _index(tuple((row['english'], row['chinese'], bool(row.get('skill_context'))) for row in official_records))


def _matches(sentence, *, official_records=None, custom=None):
    by_word, by_prefix, names = official_index(official_records)
    words = dict.fromkeys(_WORD.findall(sentence.casefold()))
    candidates = []
    for word in words:
        for english, chinese, skill_context in by_word.get(word, ()):
            for hit in _latin_spans(english, sentence):
                if skill_context and not re.search(r'\b(?:cast|use|dodge|bait|used|skill|ability)\s+(?:the\s+)?$',
                                                   sentence[:hit.start()], re.I):
                    continue
                candidates.append((hit.span(), english, (english, chinese)))
    has_han = contains_han(sentence)
    if has_han:
        for i, char in enumerate(sentence):
            prefixes = (char, sentence[i:i+2]) if i+1 < len(sentence) else (char,)
            for prefix in prefixes:
                for english, chinese, skill_context in by_prefix.get(prefix, ()):
                    if not sentence.startswith(chinese, i):
                        continue
                    if skill_context and not re.search(r'(?:放|用|躲|交|骗|等|开)(?:下|了|个)?\s*$', sentence[:i]):
                        continue
                    if len(chinese) == 1 and not re.match(
                            r'(?:在|去|守|推|没大|开大|残血|消失|来了|回城)', sentence[i+1:]):
                        continue
                    if english.casefold() == 'pocket' and chinese == '口袋':
                        prefix = sentence[max(0, i-8):i]
                        if not re.search(r'(?:集火|盯住|守住|救下|保护|对面(?:有|是)?|我方(?:有)?)\s*$', prefix):
                            continue
                    candidates.append(((i, i+len(chinese)), english, (english, chinese)))
    for canonical, chinese, alias, trigger in COMMUNITY_TERMS:
        hits = [(hit.span(), hit.group()) for hit in _latin_spans(alias, sentence)] if alias else []
        if has_han:
            hits.extend(((hit.end()-len(chinese), hit.end()), chinese)
                        for hit in re.finditer(trigger or re.escape(chinese), sentence))
        for span, matched in hits:
            label = names.get(_term_key(canonical), chinese)
            candidates.append((span, canonical, (matched, f'{canonical}（{label}）')))
    custom = custom or {}
    for key, row in custom.items():
        names_to_match = dict.fromkeys((row['english'], row['chinese'], *row['aliases']))
        for name in names_to_match:
            if key in names and (_term_key(name) == key or name == names[key]):
                continue
            if len(name) == 1 and name.casefold() != sentence.strip().casefold():
                continue
            for hit in _latin_spans(name, sentence):
                candidates.append((hit.span(), key, (name, row['chinese'])))
    # Prefer full actions to contained aliases. A concept needs only one hint.
    candidates.sort(key=lambda item: (item[0][0]-item[0][1], _term_key(item[1]) not in custom))
    selected, occupied = set(), []
    for (start, end), canonical, pair in candidates:
        if any(start < right and end > left for left, right in occupied):
            continue
        key = _term_key(canonical)
        if key not in selected and len(selected) == 10:
            continue
        occupied.append((start, end))
        row = custom.get(key)
        if row:
            pair = (sentence[start:end], f"{row['english']}（{row['chinese']}）")
        yield start, end, key, pair, row, canonical, names.get(key)
        selected.add(key)


def matching_terms(sentence, *, official_records=None, custom=None):
    selected = {}
    for _, _, key, pair, *_ in _matches(sentence, official_records=official_records, custom=custom):
        selected.setdefault(key, pair)
    return tuple(selected.values())


# These community aliases name an entity without adding a verb or an instruction.
_ENTITY_ALIASES = frozenset(('Abrams', 'Silver', 'McGinnis', 'Wraith', 'Vindicta', 'Seven',
                            'Knockdown', 'Viscous', 'Stamina Mastery', 'Mid Boss', 'Rejuvenator',
                            'Walker', 'Trooper'))
_MARKER = re.compile(r'ZXQ[0-9]+QXZ', re.I)


def protect_terms(sentence, target, *, official_records=None, custom=None):
    if target not in {'en', 'zh-Hans'} or _MARKER.search(sentence):
        return sentence, {}, ()
    spans, selected = [], {}
    for start, end, key, pair, row, canonical, chinese in _matches(
            sentence, official_records=official_records, custom=custom):
        matched = sentence[start:end]
        if row:
            replacement = row['english' if target == 'en' else 'chinese']
        elif _term_key(matched) == key or matched == chinese:
            if _term_key(matched) == key and key in AMBIGUOUS:
                continue  # A literal substitution cannot resolve ordinary uses of names like Ivy.
            replacement = canonical if target == 'en' else chinese
        elif canonical in _ENTITY_ALIASES:
            english = 'MidBoss' if key == 'mid boss' and chinese else canonical
            replacement = english if target == 'en' else chinese
        elif key == 'soul urn' and matched.casefold() in {'魂罐', 'spirit urn'}:
            replacement = 'Soul Urn' if target == 'en' else chinese
        else:
            continue
        if replacement and replacement == replacement.strip() and not _MARKER.search(replacement):
            spans.append((start, end, replacement))
            selected.setdefault(key, pair)
    parts, replacements = [], {}
    cursor = 0
    for index, (start, end, replacement) in enumerate(sorted(spans), 1):
        marker = f'ZXQ{index:02d}QXZ'
        parts.extend((sentence[cursor:start], marker))
        replacements[marker] = replacement
        cursor = end
    parts.append(sentence[cursor:])
    return ''.join(parts), replacements, tuple(selected.values())


def restore_terms(translation, replacements):
    if not replacements:
        return translation
    found = sorted(match.group().upper() for match in _MARKER.finditer(translation))
    if found != sorted(replacements):
        return None
    return _MARKER.sub(lambda match: replacements[match.group().upper()], translation)


def hint(sentence=None, *, matches=None):
    if matches is None:
        matches = matching_terms(sentence)
    if not matches:
        return ''
    return '\nDeadlock 专名与社区口语参考。按目标语言和上下文使用，保留否定、数字、方向与时间：\n'+ '\n'.join(
        english+' = '+chinese for english, chinese in matches)
