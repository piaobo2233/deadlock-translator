"""Body-only admission for four supported receive languages and mixed messages."""
import re
import unicodedata

RECEIVE_LANGUAGES = ('eng', 'rus', 'jpn', 'kor')
LATIN_WORDS = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*", re.UNICODE)
FOREIGN_COMMON = frozenset(('hola gracias ayuda vamos juntos espera necesito atacar defender '
    'izquierda derecha ahora medio bien equipo por favor sí si no está están dónde qué '
    'olá obrigado obrigada você vocês precisamos juntos espere esquerda direita não sim '
    'bonjour merci salut aide attendez ensemble gauche droite maintenant besoin oui nous vous '
    'hallo danke bitte hilfe zusammen warten links rechts jetzt brauche nicht ja nein wir ihr '
    'el la los las un una de del al con para pero porque donde como estoy estamos puedes puede '
    'ven venir cuidado atacar defiende torre urna tengo tenemos enemigo enemigos '
    'o os as um uma é eu ele ela nós eles elas que do da dos das em com para mas porque '
    'preciso ajuda cuidado atacar defenda torre inimigo inimigos '
    'je tu il elle on ils elles le la les un une des du de au aux avec pas pour mais parce '
    'peux peut suis sommes aller venez attention attaquer défendez tour ennemi ennemis '
    'ich du er sie es die der das ein eine und oder aber mit für auf zu im am ist sind '
    'kann können habe haben heilung vorsicht angreifen verteidigen turm gegner').split())


def contains_han(text):
    return any('\u3400' <= c <= '\u9fff' or '\uf900' <= c <= '\ufaff'
               or '\U00020000' <= c <= '\U000323af' for c in text)


def latin_words(text):
    return [w for w in LATIN_WORDS.findall(text)
            if all(c in "'’" or 'LATIN' in unicodedata.name(c, '') for c in w)]


def native_chinese(text):
    # Han-only Japanese is ambiguous: keep it unchanged without inventing a language.
    return contains_han(text) and not script_model(text) and not foreign_chat(text)


def script_model(text):
    if re.search(r'[\u3041-\u3096\u30a1-\u30fa]', text):
        return 'jpn'
    if re.search(r'[\uac00-\ud7a3\u3131-\u318e]', text):
        return 'kor'
    if any('CYRILLIC' in unicodedata.name(c, '') for c in text):
        return 'rus'
    return ''


_ENGLISH_CHAT = frozenset(('i we you he she they the is are be have has need was will can '
                           'what where who please don’t don\'t not wait hold defend attack push '
                           'fall retreat back help respawn go stop thanks together regroup follow '
                           'left right mid lane').split())
_CHINESE_CHAT = frozenset('吗吧这那们边没该请让过来从还会进动尝连觉话个对别后')
_CHINESE_PHRASE = re.compile('一起|等我|大招|中路|守左|守右|左路|右路|先打|先退')


def receive_language(text):
    """Conservative same-language identification for verified chat bodies."""
    # Segment Latin chat next to Han without changing OCR admission rules.
    words = {word.casefold() for word in latin_words(re.sub(r'[\u3400-\u9fff]', ' ', text))}
    english = bool(words & _ENGLISH_CHAT) or bool(words & {'omw', 'ult'}) or bool(
        re.search(r'\bmy\s+bad\b', text, re.I))
    script = script_model(text)
    if script:
        return 'mixed' if english else {'jpn': 'ja', 'kor': 'ko', 'rus': 'ru'}[script]
    if contains_han(text):
        if english:
            return 'mixed'
        han = [char for char in text if contains_han(char)]
        if len(han) >= 2 and (set(han) & _CHINESE_CHAT or _CHINESE_PHRASE.search(text)):
            return 'zh-Hans'
    elif english:
        return 'en'
    return ''


def clean_ocr_spacing(text):
    if script_model(text) == 'jpn':
        # Japanese OCR APIs differ in inter-character spacing. Korean spaces
        # and Latin/Cyrillic word boundaries carry meaning and stay intact.
        text = re.sub(r'(?<=[\u3040-\u30ff\u3400-\u9fff])\s+'
                      r'(?=[\u3040-\u30ff\u3400-\u9fff])', '', text)
    return text.strip()


def foreign_chat(text):
    """Complement English admission without an English vocabulary requirement.

    Multiword Latin chat uses morphology; a lone foreign word needs known usage,
    just like English short messages. Geometry/source/three real frames still gate it.
    """
    letters = ''.join(c for c in text if c.isalpha())
    if not letters or (len(letters) > 3 and max(letters.casefold().count(c)
            for c in set(letters.casefold())) / len(letters) > .6):
        return False
    kana = sum('\u3041' <= c <= '\u3096' or '\u30a1' <= c <= '\u30fa' for c in text)
    hangul = sum('\uac00' <= c <= '\ud7a3' or '\u3131' <= c <= '\u318e' for c in text)
    cyrillic = sum('CYRILLIC' in unicodedata.name(c, '') for c in letters)
    if kana >= 2 or (kana and contains_han(text)) or hangul >= 2 or cyrillic >= 2:
        return True
    words = latin_words(text)
    if contains_han(text):
        # A position letter or game/hero name in Chinese is not a foreign sentence.
        meaningful = set('push wait help need come go back attack defend please thanks sorry together'.split())
        return (any(len(w) >= 2 and (w.casefold() in meaningful or w.casefold() in FOREIGN_COMMON) for w in words)
                or (len([w for w in words if len(w) >= 2]) >= 2 and any(w.islower() for w in words)))
    if not words or any(c.isalpha() and 'LATIN' not in unicodedata.name(c, '') for c in text):
        return False
    foreign = any(w.casefold() in FOREIGN_COMMON or any(ord(c) > 127 for c in w) for w in words)
    if not foreign:
        return False
    if len(words) == 1:
        return words[0].casefold() in FOREIGN_COMMON
    letters = sum(len(w) for w in words)
    return letters >= len(text.strip()) * .5 and all(
        len(w) < 4 or max(w.casefold().count(c) for c in set(w.casefold())) / len(w) <= .6
        for w in words)
