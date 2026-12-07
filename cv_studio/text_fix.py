"""Réparation du texte UTF-8 mal décodé en cp850 (ex. « Ex├®cutif » au lieu de « Exécutif »)."""
import re

_NON_ASCII_RUN = re.compile(r'[^\x00-\x7f]+')


def _repair_run(match):
    run = match.group(0)
    try:
        return run.encode('cp850').decode('utf-8')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return run


def fix_mojibake(text):
    """Répare chaque suite de caractères non ASCII ; laisse intact tout ce qui n'est pas du mojibake."""
    if not text:
        return text
    return _NON_ASCII_RUN.sub(_repair_run, text)
