"""Extracted desktop engine responsibilities."""
from app.translation.engine import TranslationEngine
from app.translation.query import normalize_query, exact_glossary_key
from app.translation.rules import TranslationRules
import app.platform.desktop as desktop
import app.translation.policy as chat_policy

class Translator(TranslationEngine):
    """Compatibility constructor; desktop-specific dependencies are injected."""

    def __init__(self, *args, target='zh-Hans', **kwargs):
        self.target = target
        prompt = chat_policy.SYSTEM_PROMPT
        if target == 'zh-Hans':
            rules = TranslationRules(normalize_query, exact_glossary_key, chat_policy.clean_translation,
                                     chat_policy._translation_quality_reason, chat_policy._translation_quality_report)
        else:
            from app.translation.directions import receive_prompt, quality_for
            prompt = receive_prompt(target)
            def report(source, value, glossary):
                return quality_for(target, source, value, glossary)
            rules = TranslationRules(normalize_query, exact_glossary_key, str.strip,
                                     lambda s, v, g: report(s, v, g)['reason'], report)
        super().__init__(*args, rules=rules, system_prompt=prompt,
                         notify=desktop._notify_user, **kwargs)
        if target != 'zh-Hans' and self.journal is not None:
            self.journal.query_scope = dict(source_language='auto', target_language=target)
