"""
Outils de texte du module formation (sans IA : listes de mots + règles).

  - normalize_key()      : clé de comparaison unique (minuscules, sans accents,
                           sans ponctuation) — sert à éviter les doublons de domaine.
  - find_bad_words()     : détecte les gros mots (FR/EN) en comparant des MOTS ENTIERS,
                           après normalisation (accents, leet speak, lettres répétées,
                           lettres espacées « f.u.c.k »).
  - validate_clean_text(): validateur Django qui lève une ValidationError.
  - sanitize_html()      : nettoie le HTML riche (Quill) avant affichage.

Le même module peut être réutilisé par les autres apps (offres, etc.).
"""
import html as html_lib
import re
import unicodedata
from html.parser import HTMLParser

from django.core.exceptions import ValidationError
from django.utils.html import strip_tags

# ───────────────────────── Normalisation ─────────────────────────


def strip_accents(value):
    value = unicodedata.normalize('NFKD', value or '')
    return ''.join(c for c in value if not unicodedata.combining(c))


def normalize_key(value):
    """Clé canonique : « Intelligence  Artificielle » -> « intelligence artificielle »."""
    value = strip_accents(value).lower()
    value = re.sub(r'[^a-z0-9+#]+', ' ', value)
    return re.sub(r'\s+', ' ', value).strip()


def normalize_spaces(value):
    return re.sub(r'\s+', ' ', (value or '')).strip()


def plain_text(value):
    """HTML (Quill) -> texte brut."""
    return html_lib.unescape(strip_tags(value or ''))


# ───────────────────────── Gros mots ─────────────────────────

_LEET = str.maketrans({
    '0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's', '7': 't', '@': 'a', '$': 's',
})

# Mots entiers uniquement (pas de recherche de sous-chaîne => pas de faux positifs
# du type « classe » ou « analyse »). Les formes plurielles/féminines sont listées.
_BAD_WORDS_FR = """
merde merdes merdique merdiques putain putains pute putes salope salopes salopard salopards
connard connards connasse connasses enculer encule encules enculee enculer enculees
nique niquer niques ntm fdp batard batards bordel foutre couille couilles couillon couillons
branleur branleurs branleuse branler branlette trouduc tapette tapettes pd pede pedes
negre negres bougnoule bougnoules ordure ordures pouffiasse pouffiasses debile debiles
abruti abrutis abrutie abruties
"""

_BAD_WORDS_EN = """
fuck fucks fucked fucker fuckers fucking fck fuk motherfucker motherfuckers
shit shits shitty bullshit bitch bitches bastard bastards asshole assholes
pussy pussies cunt cunts slut sluts whore whores nigger niggers nigga niggas
faggot faggots wanker wankers twat twats prick pricks dumbass jackass
"""

_BAD_PHRASES = [
    'trou du cul', 'fils de pute', 'ta gueule', 'va te faire foutre', 'va chier',
    'son of a bitch', 'piece of shit', 'go to hell', 'shut up',
]


def _collapse(token):
    """Réduit les lettres répétées : « meeerde » -> « merde »."""
    return re.sub(r'(.)\1+', r'\1', token)


def _build_sets():
    words = set()
    for raw in (_BAD_WORDS_FR + ' ' + _BAD_WORDS_EN).split():
        words.add(_collapse(normalize_key(raw)))
    phrases = set()
    for raw in _BAD_PHRASES:
        phrases.add(' '.join(_collapse(w) for w in normalize_key(raw).split()))
    return words, phrases


_BAD_SET, _BAD_PHRASE_SET = _build_sets()

_TOKEN_RE = re.compile(r"[a-z0-9@$]+")


def _tokens(text):
    """Texte -> liste de jetons normalisés (accents, leet, répétitions, lettres espacées)."""
    base = strip_accents(plain_text(text)).lower()
    raw_tokens = _TOKEN_RE.findall(base)

    tokens = []
    for tok in raw_tokens:
        # leet speak uniquement dans les jetons qui contiennent au moins une lettre
        if re.search(r'[a-z]', tok):
            tok = tok.translate(_LEET)
        tokens.append(tok)

    # « f u c k » / « f.u.c.k » : on recolle les suites de lettres isolées (>= 3)
    merged, run = [], []
    for tok in tokens + ['']:
        if len(tok) == 1 and tok.isalpha():
            run.append(tok)
            continue
        if run:
            if len(run) >= 3:
                merged.append(''.join(run))
            else:
                merged.extend(run)
            run = []
        if tok:
            merged.append(tok)
    return merged


def find_bad_words(text):
    """Retourne la liste (sans doublon) des termes interdits trouvés dans `text`."""
    toks = _tokens(text)
    collapsed = [_collapse(t) for t in toks]
    found = []

    for original, col in zip(toks, collapsed):
        if col in _BAD_SET and original not in found:
            found.append(original)

    for size in (2, 3, 4):
        for i in range(len(collapsed) - size + 1):
            phrase = ' '.join(collapsed[i:i + size])
            if phrase in _BAD_PHRASE_SET:
                label = ' '.join(toks[i:i + size])
                if label not in found:
                    found.append(label)
    return found


def _mask(word):
    if len(word) <= 2:
        return '*' * len(word)
    return word[0] + '*' * (len(word) - 2) + word[-1]


def validate_clean_text(value, label='Ce champ'):
    """Lève une ValidationError si `value` contient un terme inapproprié."""
    bad = find_bad_words(value)
    if bad:
        shown = ', '.join(f'« {_mask(w)} »' for w in bad[:3])
        raise ValidationError(
            f"{label} contient des termes inappropriés ({shown}). "
            "Merci d'utiliser un langage professionnel."
        )
    return value


# ───────────────────────── HTML riche ─────────────────────────

_ALLOWED_TAGS = {
    'p', 'br', 'strong', 'b', 'em', 'i', 'u', 's', 'ul', 'ol', 'li', 'blockquote',
    'h1', 'h2', 'h3', 'h4', 'pre', 'code', 'a', 'span',
}
_SELF_CLOSING = {'br'}
_DROP_CONTENT = {'script', 'style', 'iframe', 'object', 'embed', 'noscript', 'template'}


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self._drop_depth = 0
        self._open = []

    def handle_starttag(self, tag, attrs):
        if tag in _DROP_CONTENT:
            self._drop_depth += 1
            return
        if self._drop_depth or tag not in _ALLOWED_TAGS:
            return
        attr_txt = ''
        if tag == 'a':
            href = dict(attrs).get('href') or ''
            if re.match(r'^(https?://|mailto:)', href.strip(), re.I):
                attr_txt = f' href="{html_lib.escape(href.strip(), quote=True)}" target="_blank" rel="noopener noreferrer"'
        self.out.append(f'<{tag}{attr_txt}>')
        if tag not in _SELF_CLOSING:
            self._open.append(tag)

    def handle_endtag(self, tag):
        if tag in _DROP_CONTENT:
            self._drop_depth = max(0, self._drop_depth - 1)
            return
        if self._drop_depth or tag not in _ALLOWED_TAGS or tag in _SELF_CLOSING:
            return
        if tag in self._open:
            while self._open:
                last = self._open.pop()
                self.out.append(f'</{last}>')
                if last == tag:
                    break

    def handle_data(self, data):
        if not self._drop_depth:
            self.out.append(html_lib.escape(data))

    def result(self):
        while self._open:
            self.out.append(f'</{self._open.pop()}>')
        return ''.join(self.out)


def sanitize_html(value):
    """Nettoie le HTML riche : balises/attributs en liste blanche uniquement."""
    parser = _Sanitizer()
    parser.feed(value or '')
    parser.close()
    return parser.result()
