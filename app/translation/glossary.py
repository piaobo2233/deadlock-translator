"""Read-only glossary projection; does not initialize desktop or migrate data."""

from app.storage import store
from app.translation.builtins import DEFAULT_GLOSSARY, obsolete_builtin
from app.translation.terms import exact_terms


def merge_glossary(entries, *, builtins_enabled=True, official_terms=None):
    merged = dict(DEFAULT_GLOSSARY) if builtins_enabled else {}
    if builtins_enabled:
        merged.update(exact_terms() if official_terms is None else official_terms)
    eligible = {key: entry for key, entry in entries.items()
                if entry.get('source') != 'api' and not obsolete_builtin(key, entry)}
    user = store.glossary_flat(eligible)
    if not builtins_enabled:
        user = {key: value for key, value in user.items() if entries.get(key, {}).get('source') != 'builtin'}
    merged.update({str(key).strip().lower(): str(value) for key, value in user.items() if value})
    for name in store.glossary_inactive(entries):
        merged.pop(name, None)
    return merged
