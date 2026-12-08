"""Shared OCR candidate selection, without image, desktop or network dependencies."""

from dataclasses import dataclass
import re
from typing import Callable

BODY_VARIANTS = {"body7", "body6", "body_jpn", "body_kor", "body_rus", "body_zh"}
SHORT_FALLBACK_MAX = 3


@dataclass(frozen=True)
class RecognitionRules:
    normalize: Callable[[str], str]
    fix_digits: Callable[[str, dict], str]
    is_chat: Callable[[str, dict], bool]
    is_garbage: Callable[[str, dict], bool]
    clean: Callable[[str, dict], str]
    word_count: Callable[[str], int]
    common_words: set


@dataclass(frozen=True)
class CandidateSelection:
    text: str = ""
    kind: str = ""
    score: tuple | None = None
    tried: tuple = ()
    variants: tuple = ()
    reason: str = ""

    @property
    def accepted(self):
        return self.score is not None

    @property
    def rejected_text(self):
        return max(self.tried, key=lambda text: sum(c.isalpha() for c in text), default="")


def select_candidate(variants, glossary, rules: RecognitionRules, *, early_known=3, verify_body=None, skip_chinese=True):
    """Keep the production ranking, first-on-tie and known-word early exit.

    Known words help rank readings; they are not evidence that an image is chat.
    Pixel geometry and temporal confirmation remain separate stages. Recorded
    variants are those actually consumed, including empty OCR responses.
    """
    tried, consumed, admitted = [], [], []
    best = None
    best_rank = None
    keep_verified_han = False
    for kind, raw in variants:
        consumed.append((kind, raw))
        if not raw:
            continue
        tried.append(raw)
        text = rules.fix_digits(raw, glossary)
        if text != raw:
            tried.append(text)
        evidence = None
        if kind in BODY_VARIANTS and verify_body is not None:
            # The preferred Latin model often rejects Chinese as gibberish.
            # Check the existing unrestricted model before trying more Latin
            # variants; otherwise the same Chinese bubble consumes them all.
            evidence = verify_body(text)
            if evidence.reason == 'native_chinese':
                if skip_chinese:
                    return CandidateSelection(reason='native_chinese', tried=tuple(tried), variants=tuple(consumed))
                from app.recognition.source import for_text
                evidence = for_text(evidence, text, allow_chinese=True)
            if kind == 'body6' and evidence.verified:
                # A paragraph border can become a standalone final pipe. Only
                # an independently verified body may remove this edge mark;
                # retain internal symbols, every word/digit and the raw variants.
                text = re.sub(r'\s+\|+\s*\Z', '', text)
        is_chat = rules.is_chat(text, glossary)
        if not skip_chinese and evidence is not None and evidence.verified:
            from app.recognition.languages import contains_han
            is_chat = is_chat or contains_han(text)
        # These calls otherwise lose to a later, unrelated script guess.
        # Only the original body plus independent verification can admit them.
        if (evidence is not None and evidence.verified and kind in ('body7', 'body6')
                and re.fullmatch(r'(?:mid|ult|[1-9]\d?s)', text.strip(), re.I)):
            is_chat = True
        if (not is_chat and evidence is not None and evidence.verified
                and text[:1].isupper() and text[1:] == text[1:].lower()
                and rules.word_count(text) >= 2):
            # Sentence-initial capitals are normal in chat. Only a matching
            # source reading may retry the same text in lowercase; retain the
            # original spelling and all remaining text/temporal gates.
            is_chat = rules.is_chat(text.lower(), glossary)
        if not is_chat or rules.is_garbage(text, glossary):
            continue
        normalized = rules.normalize(text)
        admitted.append((kind, normalized))
        tokens = normalized.split()
        score = (sum(t in glossary for t in tokens),
                 sum(t in rules.common_words for t in tokens), rules.word_count(text))
        if evidence is not None and evidence.verified:
            # Normal verified English retains its existing immediate exit.
            best = score, text, kind
            if not skip_chinese:
                from app.recognition.languages import contains_han
                keep_verified_han = contains_han(text)
            break
        from app.recognition.source import comparable
        # A complete but weak reading may rank the OCR vote; it still cannot
        # authorize a request. Avoid preferring a stray English "Do" over the
        # matching CJK body merely because the artifact is a common word.
        source_match = bool(evidence and evidence.reason == 'source_uncertain' and comparable(evidence.reading)
                            and comparable(evidence.reading) == comparable(text))
        rank = (source_match, *score)
        if best is None or rank > best_rank:
            best = score, text, kind
            best_rank = rank
        # A long English reading and a nearly matching independent Latin source
        # need fresh pixels, not seconds of unrelated script trials. This vote
        # remains UNVERIFIED: confidence, full agreement and can_emit still gate
        # every request. A CJK source can never take this scheduling shortcut.
        if evidence is not None and evidence.reason in ('source_disagrees', 'source_uncertain'):
            words, source_words = comparable(text).split(), comparable(evidence.reading).split()
            if (len(words) >= 8 and len(words) == len(source_words)
                    and all(word.isascii() for word in words + source_words)
                    and sum(word in rules.common_words for word in words) >= 6
                    and sum(a != b for a, b in zip(words, source_words)) <= 1):
                best = score, text, kind
                break
        # Familiar Latin words must not hide a later script reading when the
        # independent source has already failed to verify this body candidate.
        if evidence is None and early_known is not None and score[0] >= early_known:
            break
    details = dict(tried=tuple(tried), variants=tuple(consumed))
    if best is None:
        return CandidateSelection(reason="bad_ocr" if tried else "no_ocr", **details)
    score, text, kind = best
    # Legacy cleanup can treat isolated Han words as a separate nickname.
    # This candidate's complete body already agreed with an independent read.
    cleaned = text.strip() if keep_verified_han else rules.clean(text, glossary)
    normalized = rules.normalize(cleaned)
    if (kind not in BODY_VARIANTS and any(k in BODY_VARIANTS for k, _ in consumed)
            and normalized.isalpha() and len(normalized) <= SHORT_FALLBACK_MAX):
        # A lone fallback guess such as "ty" can be Chinese strokes or an icon.
        # A valid preferred body reading remains eligible; fallback-only short
        # readings need two different preprocessing variants to agree.
        agreeing = {k for k, reading in admitted if reading == normalized}
        if len(agreeing) < 2:
            return CandidateSelection(reason="uncorroborated_short", **details)
    return CandidateSelection(cleaned, kind, score, **details)
