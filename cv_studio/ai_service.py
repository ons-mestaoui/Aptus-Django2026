"""
Aptus CV Studio — Multi-Provider AI Client & Services (MVT Service Layer).

Features:
  - Feature A/B: polish_text() — Summary & Experience AI Polish (persona, gender, section, mode)
  - Feature C:   generate_roi() — 3 ranked, hallucination-free ROI impact options
  - Feature D:   suggest_skills() — ESCO-grounded, cached (48h) categorized skill suggestions
  - Feature E:   translate_cv() — Smart routing (DeepL Free for EU prose / Gemini 2.5 Flash for AR & JSON)

Reliability & Security Safeguards:
  - Explicit HTTP status checking (429, 5xx, timeouts, URLError)
  - Retry with exponential backoff (0.5s, 1.5s)
  - Automatic provider/model fallback chain
  - Strict JSON extraction & schema validation
  - Input sanitization & length caps
  - Per-user rate limiting via Django cache
  - Never hardcodes or exposes API keys to the frontend
"""
import hashlib
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

# ── Constants & Limits ──────────────────────────────────────────
TIMEOUT_SHORT = 20          # Polish / ROI / Skills (seconds)
TIMEOUT_TRANSLATE = 45      # Full CV translation (seconds)
TIMEOUT_ESCO = 8            # ESCO public REST API lookup (seconds)
RETRY_DELAYS = (0.5, 1.5)   # Exponential backoff on 429 / 5xx
SKILLS_CACHE_TTL = 48 * 3600  # 48h (within 24-72h spec)

MAX_LEN_SUMMARY = 2500
MAX_LEN_MISSION = 1200
MAX_LEN_SHORT = 200
MAX_LEN_CV_JSON = 25000

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL_TPL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
DEEPL_FREE_URL = "https://api-free.deepl.com/v2/translate"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
ESCO_SEARCH_URL = "https://ec.europa.eu/esco/api/search"

DEEPL_LANG_MAP = {
    'Anglais': 'EN-GB',
    'Français': 'FR',
    'Espagnol': 'ES',
    'Allemand': 'DE',
    'Italien': 'IT',
}

ALLOWED_TARGET_LANGS = {'Anglais', 'Espagnol', 'Allemand', 'Italien', 'Arabe', 'Français'}

ISO_LANG_MAP = {
    'fr': 'fr',
    'en': 'en',
    'es': 'es',
    'de': 'de',
    'it': 'it',
    'ar': 'ar',
}

# ── Security Helpers ────────────────────────────────────────────

def sanitize_text(value: Any, max_len: int = 1000) -> str:
    """Strip control characters (keeping newlines/tabs) and cap length."""
    if value is None:
        return ''
    text = str(value)
    # Remove null bytes and dangerous ASCII control chars (keep \n, \r, \t)
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)
    text = text.strip()
    if len(text) > max_len:
        text = text[:max_len]
    return text


def check_rate_limit(user_id: int) -> Tuple[bool, int]:
    """
    Fixed-window per-user rate limit using Django cache.
    Returns (allowed, retry_after_seconds).
    """
    max_req = int(getattr(settings, 'AI_RATE_LIMIT_MAX', 20))
    window = int(getattr(settings, 'AI_RATE_LIMIT_WINDOW', 60))
    bucket = int(time.time() // window)
    key = f"aptus:ai_rl:{user_id}:{bucket}"
    current = cache.get(key, 0)
    if current >= max_req:
        retry_after = window - int(time.time() % window)
        return False, max(1, retry_after)
    cache.set(key, current + 1, timeout=window + 5)
    return True, 0


def detect_language_hint(text: str) -> str:
    """Lightweight heuristic for metadata / fallback reporting."""
    if not text:
        return 'fr'
    if re.search(r'[\u0600-\u06FF]', text):
        return 'ar'
    lower = f" {text.lower()} "
    fr_hits = sum(1 for w in (' le ', ' la ', ' les ', ' de ', ' des ', ' et ', ' en ', ' pour ', ' avec ', ' je ', ' une ') if w in lower)
    en_hits = sum(1 for w in (' the ', ' and ', ' with ', ' for ', ' in ', ' of ', ' to ', ' led ', ' built ', ' developed ') if w in lower)
    es_hits = sum(1 for w in (' el ', ' la ', ' los ', ' las ', ' con ', ' para ', ' y ', ' en ') if w in lower)
    if en_hits > fr_hits and en_hits >= es_hits and en_hits >= 2:
        return 'en'
    if es_hits > fr_hits and es_hits > en_hits and es_hits >= 2:
        return 'es'
    return 'fr'


def _extract_json_object(raw_text: str) -> Optional[dict]:
    """Robustly parse a JSON object from LLM text output."""
    if not raw_text:
        return None
    cleaned = raw_text.strip()
    # Strip markdown code fences if present
    cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\s*```$', '', cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    # Fallback: locate outermost {...}
    match = re.search(r'\{[\s\S]*\}', cleaned)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return None


def _http_post_json(url: str, payload: dict, headers: dict, timeout: int) -> Tuple[int, str]:
    """Execute HTTP POST JSON using stdlib urllib with explicit status code return."""
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req_headers = {'Content-Type': 'application/json', 'User-Agent': 'AptusCVStudio/1.0'}
    req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode('utf-8', errors='replace')
            return int(resp.getcode() or 200), body
    except urllib.error.HTTPError as e:
        body = ''
        try:
            body = e.read().decode('utf-8', errors='replace')
        except Exception:
            pass
        return int(e.code), body
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return 0, str(e)


def _http_get(url: str, timeout: int) -> Tuple[int, str]:
    """Execute HTTP GET using stdlib urllib."""
    req = urllib.request.Request(url, headers={'User-Agent': 'AptusCVStudio/1.0', 'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.getcode() or 200), resp.read().decode('utf-8', errors='replace')
    except urllib.error.HTTPError as e:
        return int(e.code), ''
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return 0, str(e)


# ── Unified AIClient ────────────────────────────────────────────

class AIClient:
    """
    Centralized server-side AI client handling:
      - Groq (with key rotation & model fallback)
      - Google Gemini 2.5 Flash
      - DeepL API Free (European prose translation)
      - OpenRouter Free Tier (optional emergency backup)
    """

    def __init__(self):
        self.groq_keys: List[str] = list(getattr(settings, 'GROQ_API_KEYS', []))
        if not self.groq_keys:
            single = (getattr(settings, 'GROQ_API_KEY', '') or '').strip()
            if single:
                self.groq_keys = [single]
        self.groq_model = getattr(settings, 'GROQ_MODEL', 'openai/gpt-oss-120b')
        self.groq_fast_model = getattr(settings, 'GROQ_FAST_MODEL', 'openai/gpt-oss-20b')
        self.gemini_key = (getattr(settings, 'GEMINI_API_KEY', '') or '').strip()
        self.gemini_model = getattr(settings, 'GEMINI_MODEL', 'gemini-3.5-flash-lite')
        self.deepl_key = (getattr(settings, 'DEEPL_API_KEY', '') or '').strip()
        self.openrouter_key = (getattr(settings, 'OPENROUTER_API_KEY', '') or '').strip()
        self.openrouter_model = getattr(settings, 'OPENROUTER_MODEL', 'google/gemma-4-31b-it:free')

    def _call_with_retry(self, fn, provider_label: str) -> Tuple[bool, str, str]:
        """Retry up to 2 times on HTTP 429 or 5xx with exponential backoff (0.5s, 1.5s)."""
        attempts = len(RETRY_DELAYS) + 1
        last_err = ''
        for attempt in range(attempts):
            status, body = fn()
            if 200 <= status < 300:
                return True, body, ''
            if status in (429, 500, 502, 503, 504):
                last_err = f"{provider_label} HTTP {status}"
                logger.warning("AI transient error (%s), attempt %d/%d", last_err, attempt + 1, attempts)
                if attempt < len(RETRY_DELAYS):
                    time.sleep(RETRY_DELAYS[attempt])
                    continue
                return False, '', last_err
            # Non-retryable error (400, 401, 403, timeout/network=0)
            last_err = f"{provider_label} error (status={status}): {body[:200]}"
            logger.warning("AI non-retryable error: %s", last_err)
            return False, '', last_err
        return False, '', last_err

    def _call_groq(
        self,
        system_prompt: str,
        user_content: str,
        model: str,
        temperature: float = 0.3,
        json_mode: bool = False,
        timeout: int = TIMEOUT_SHORT,
    ) -> Tuple[bool, str, str]:
        if not self.groq_keys:
            return False, '', 'GROQ_API_KEY non configurée.'
        last_err = ''
        for key in self.groq_keys:
            payload: Dict[str, Any] = {
                'model': model,
                'messages': [
                    {'role': 'system', 'content': system_prompt},
                    {'role': 'user', 'content': user_content},
                ],
                'temperature': temperature,
            }
            if json_mode:
                payload['response_format'] = {'type': 'json_object'}
            ok, body, err = self._call_with_retry(
                lambda k=key, p=payload: _http_post_json(
                    GROQ_URL, p, {'Authorization': f'Bearer {k}'}, timeout
                ),
                f'Groq({model})',
            )
            if ok:
                try:
                    data = json.loads(body)
                    content = data['choices'][0]['message']['content']
                    if isinstance(content, str) and content.strip():
                        return True, content.strip(), ''
                    last_err = f'Groq({model}) réponse vide.'
                except Exception as exc:
                    last_err = f'Groq({model}) parsing error: {exc}'
            else:
                last_err = err
        return False, '', last_err

    def _call_gemini(
        self,
        system_prompt: str,
        user_content: str,
        temperature: float = 0.3,
        json_mode: bool = False,
        timeout: int = TIMEOUT_SHORT,
    ) -> Tuple[bool, str, str]:
        if not self.gemini_key:
            return False, '', 'GEMINI_API_KEY non configurée.'
        url = GEMINI_URL_TPL.format(model=self.gemini_model, key=urllib.parse.quote(self.gemini_key, safe=''))
        gen_cfg: Dict[str, Any] = {'temperature': temperature}
        if json_mode:
            gen_cfg['responseMimeType'] = 'application/json'
        payload = {
            'systemInstruction': {'parts': [{'text': system_prompt}]},
            'contents': [{'role': 'user', 'parts': [{'text': user_content}]}],
            'generationConfig': gen_cfg,
        }
        ok, body, err = self._call_with_retry(
            lambda: _http_post_json(url, payload, {}, timeout),
            f'Gemini({self.gemini_model})',
        )
        if not ok:
            return False, '', err
        try:
            data = json.loads(body)
            content = data['candidates'][0]['content']['parts'][0]['text']
            if isinstance(content, str) and content.strip():
                return True, content.strip(), ''
            return False, '', 'Gemini réponse vide.'
        except Exception as exc:
            return False, '', f'Gemini parsing error: {exc}'

    def _call_openrouter(
        self,
        system_prompt: str,
        user_content: str,
        temperature: float = 0.3,
        json_mode: bool = False,
        timeout: int = TIMEOUT_SHORT,
    ) -> Tuple[bool, str, str]:
        if not self.openrouter_key:
            return False, '', 'OPENROUTER_API_KEY non configurée.'
        payload: Dict[str, Any] = {
            'model': self.openrouter_model,
            'messages': [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': user_content},
            ],
            'temperature': temperature,
        }
        if json_mode:
            payload['response_format'] = {'type': 'json_object'}
        ok, body, err = self._call_with_retry(
            lambda: _http_post_json(
                OPENROUTER_URL,
                payload,
                {
                    'Authorization': f'Bearer {self.openrouter_key}',
                    'HTTP-Referer': 'https://aptus.tn',
                    'X-Title': 'Aptus CV Studio',
                },
                timeout,
            ),
            'OpenRouter',
        )
        if not ok:
            return False, '', err
        try:
            data = json.loads(body)
            content = data['choices'][0]['message']['content']
            if isinstance(content, str) and content.strip():
                return True, content.strip(), ''
            return False, '', 'OpenRouter réponse vide.'
        except Exception as exc:
            return False, '', f'OpenRouter parsing error: {exc}'

    def _call_deepl(self, texts: List[str], target_lang: str, timeout: int = TIMEOUT_TRANSLATE) -> Tuple[bool, List[str], str]:
        """Translate a list of prose strings via DeepL Free API."""
        deepl_code = DEEPL_LANG_MAP.get(target_lang)
        if not self.deepl_key or not deepl_code or not texts:
            return False, [], 'DeepL indisponible.'
        payload = {
            'text': texts,
            'target_lang': deepl_code,
            'tag_handling': 'html',
            'preserve_formatting': True,
        }
        ok, body, err = self._call_with_retry(
            lambda: _http_post_json(
                DEEPL_FREE_URL,
                payload,
                {'Authorization': f'DeepL-Auth-Key {self.deepl_key}'},
                timeout,
            ),
            'DeepL',
        )
        if not ok:
            return False, [], err
        try:
            data = json.loads(body)
            translations = [item.get('text', '') for item in data.get('translations', [])]
            if len(translations) == len(texts):
                return True, translations, ''
            return False, [], 'DeepL nombre de traductions invalide.'
        except Exception as exc:
            return False, [], f'DeepL parsing error: {exc}'

    def complete_with_fallback(
        self,
        system_prompt: str,
        user_content: str,
        chain: List[str],
        temperature: float = 0.3,
        json_mode: bool = False,
        timeout: int = TIMEOUT_SHORT,
    ) -> Tuple[bool, str, str, str]:
        """
        Try providers in order. Returns (success, content, provider_used, error_message).
        Supported chain items: 'groq_70b', 'groq_8b', 'gemini', 'openrouter'.
        """
        errors = []
        for provider in chain:
            if provider == 'groq_70b':
                ok, content, err = self._call_groq(
                    system_prompt, user_content, self.groq_model, temperature, json_mode, timeout
                )
                label = 'groq'
            elif provider == 'groq_8b':
                ok, content, err = self._call_groq(
                    system_prompt, user_content, self.groq_fast_model, temperature, json_mode, timeout
                )
                label = 'groq-8b'
            elif provider == 'gemini':
                ok, content, err = self._call_gemini(
                    system_prompt, user_content, temperature, json_mode, timeout
                )
                label = 'gemini'
            elif provider == 'openrouter':
                ok, content, err = self._call_openrouter(
                    system_prompt, user_content, temperature, json_mode, timeout
                )
                label = 'openrouter'
            else:
                continue

            if ok:
                return True, content, label, ''
            if err:
                errors.append(err)

        summary = "Aucun fournisseur IA disponible pour le moment."
        if not self.groq_keys and not self.gemini_key and not self.openrouter_key:
            summary = "Aucune clé API IA configurée dans .env (GROQ_API_KEY, GEMINI_API_KEY)."
        elif errors:
            logger.error("All AI providers failed: %s", " | ".join(errors))
            summary = "Service IA temporairement indisponible. Réessayez dans un instant."
        return False, '', '', summary


# ── Feature A & B: AI Polish ────────────────────────────────────

def polish_text(
    text: str,
    context: str = '',
    section: str = 'summary',
    gender: str = 'm',
    mode: str = 'polish',
    job_title: str = '',
) -> Dict[str, Any]:
    """
    Polish or linguistically correct summary/experience text.
    Injects context, section, gender, and jobTitle into the system prompt.
    """
    max_len = MAX_LEN_SUMMARY if section == 'summary' else MAX_LEN_MISSION
    clean_text = sanitize_text(text, max_len)
    if not clean_text:
        return {'success': False, 'error': 'Le texte à améliorer est vide.'}

    clean_context = sanitize_text(context, MAX_LEN_SHORT)
    clean_section = 'experience' if section == 'experience' else 'summary'
    clean_gender = 'f' if str(gender).lower().startswith('f') else 'm'
    clean_mode = 'correct' if mode == 'correct' else 'polish'
    clean_job = sanitize_text(job_title, MAX_LEN_SHORT)
    detected_lang = detect_language_hint(clean_text)

    gender_label = 'féminin' if clean_gender == 'f' else 'masculin'
    persona_hint = ''
    ctx_lower = clean_context.lower()
    if 'visionary' in ctx_lower or 'visionnaire' in ctx_lower:
        persona_hint = "Persona 'Le Visionnaire' : mets l'accent sur l'innovation, la stratégie et la transformation."
    elif 'leader' in ctx_lower:
        persona_hint = "Persona 'Le Leader' : mets l'accent sur la gestion d'équipe, le leadership et l'impact collectif."
    else:
        persona_hint = "Persona 'L'Expert' : mets l'accent sur la maîtrise technique, la rigueur et la fiabilité."

    if clean_mode == 'correct':
        system_prompt = (
            "Tu es un correcteur linguistique expert multilingue.\n"
            f"Contexte : {clean_context or clean_section} | Section : {clean_section} | "
            f"Genre grammatical : {gender_label} | Poste cible : {clean_job or 'non précisé'}.\n"
            "RÈGLES STRICTES :\n"
            "1. Détecte automatiquement la langue du texte et réponds DANS LA MÊME LANGUE exacte.\n"
            "2. Corrige UNIQUEMENT l'orthographe, la grammaire, les accords (genre/nombre) et la ponctuation.\n"
            "3. Conserve la structure et le ton d'origine. Garde tous les termes techniques intacts.\n"
            "4. AUCUNE introduction, AUCUNE conclusion, AUCUN guillemet autour de la réponse.\n"
            "5. Renvoie UNIQUEMENT un objet JSON strict : {\"polished_text\": \"...\", \"detected_language\": \"fr|en|es|de|it|ar\"}."
        )
    elif clean_section == 'experience':
        system_prompt = (
            "Tu es un expert RH senior spécialisé dans l'optimisation de CV ATS.\n"
            f"Contexte : {clean_context or 'experience'} | Section : experience | "
            f"Genre grammatical : {gender_label} | Poste cible : {clean_job or 'non précisé'}.\n"
            "RÈGLES STRICTES :\n"
            "1. Détecte la langue du texte et réponds DANS LA MÊME LANGUE exacte.\n"
            "2. Reformule en puces concises (maximum 3 puces, préfixées par '- '), commençant par un verbe d'action fort, "
            "et se terminant chacune par un point-virgule ';'.\n"
            "3. Conserve ABSOLUMENT TOUS les mots-clés techniques, frameworks et outils.\n"
            "4. N'invente AUCUN chiffre, pourcentage ou responsabilité non impliqué par le brouillon.\n"
            "5. AUCUNE introduction, AUCUNE conclusion.\n"
            "6. Renvoie UNIQUEMENT un objet JSON strict : {\"polished_text\": \"...\", \"detected_language\": \"fr|en|es|de|it|ar\"}."
        )
    else:
        system_prompt = (
            "Tu es un expert RH senior spécialisé en personal branding de CV.\n"
            f"Contexte : {clean_context or 'summary_as_expert'} | Section : summary | "
            f"Genre grammatical : {gender_label} | Poste cible : {clean_job or 'non précisé'}.\n"
            f"{persona_hint}\n"
            "RÈGLES STRICTES :\n"
            "1. Détecte automatiquement la langue du texte et réponds DANS LA MÊME LANGUE exacte.\n"
            "2. Produis un paragraphe concis et percutant (2 à 4 phrases, SANS puces forcées).\n"
            f"3. Respecte rigoureusement le genre grammatical ({gender_label}) lorsque la langue l'exige.\n"
            "4. Préserve tous les termes techniques, langages, outils et certifications.\n"
            "5. N'invente aucun fait ou chiffre absent du texte.\n"
            "6. Renvoie UNIQUEMENT un objet JSON strict : {\"polished_text\": \"...\", \"detected_language\": \"fr|en|es|de|it|ar\"}."
        )

    client = AIClient()
    ok, raw, provider, err = client.complete_with_fallback(
        system_prompt=system_prompt,
        user_content=clean_text,
        chain=['groq_70b', 'groq_8b', 'gemini', 'openrouter'],
        temperature=0.15 if clean_mode == 'correct' else 0.35,
        json_mode=True,
        timeout=TIMEOUT_SHORT,
    )
    if not ok:
        return {'success': False, 'error': err}

    parsed = _extract_json_object(raw)
    if not parsed or not isinstance(parsed.get('polished_text'), str) or not parsed['polished_text'].strip():
        return {'success': False, 'error': "La réponse de l'IA est invalide. Votre texte a été conservé."}

    return {
        'success': True,
        'polished_text': parsed['polished_text'].strip(),
        'detected_language': str(parsed.get('detected_language') or detected_lang).lower()[:5],
        'provider_used': provider,
    }


# ── Feature C: ROI Impact Calculator ────────────────────────────

def generate_roi(
    text: str,
    value: str,
    metric: str = '',
    role: str = '',
    company: str = '',
    language: str = 'auto',
) -> Dict[str, Any]:
    """Generate 3 ranked, hallucination-free ROI impact sentences."""
    clean_text = sanitize_text(text, MAX_LEN_MISSION)
    clean_value = sanitize_text(value, 120)
    clean_metric = sanitize_text(metric, 120)
    clean_role = sanitize_text(role, 150)
    clean_company = sanitize_text(company, 150)

    if not clean_text:
        return {'success': False, 'error': 'Veuillez d’abord décrire la tâche réalisée.'}
    if not clean_value:
        return {'success': False, 'error': 'Veuillez saisir une valeur ou un chiffre d’impact.'}

    lang_rule = (
        "Détecte la langue de la tâche et réponds dans cette exacte même langue."
        if not language or language == 'auto'
        else f"Réponds en {sanitize_text(language, 20)}."
    )

    system_prompt = (
        "Tu es un expert en branding personnel et optimisation de CV (Calculateur d'Impact ROI).\n"
        "Ta mission est de transformer une tâche en 3 accomplissements chiffrés percutants classés par intensité.\n"
        "RÈGLES ABSOLUES :\n"
        f"1. {lang_rule}\n"
        "2. Produis EXACTEMENT 1 phrase courte et directe par variante, commençant par un verbe d'action puissant.\n"
        "3. ANTI-HALLUCINATION STRICTE : Utilise UNIQUEMENT le chiffre/la valeur exacte fournie par l'utilisateur. "
        "N'invente JAMAIS d'autre pourcentage, taille d'équipe, montant ou délai.\n"
        "4. AUCUNE balise HTML.\n"
        "5. Renvoie UNIQUEMENT un objet JSON strict avec exactement ces 3 clés :\n"
        "{\n"
        "  \"conservative\": \"Version sobre et factuelle\",\n"
        "  \"balanced\": \"Version équilibrée et recommandée\",\n"
        "  \"punchy\": \"Version percutante orientée dirigeant\"\n"
        "}"
    )

    user_content = (
        f"Tâche : {clean_text}\n"
        f"Valeur d'impact EXACTE à utiliser (sans en inventer d'autres) : {clean_value}\n"
        f"Catégorie de métrique : {clean_metric or 'Général'}\n"
        f"Poste : {clean_role or 'Non précisé'}\n"
        f"Entreprise : {clean_company or 'Non précisée'}"
    )

    client = AIClient()
    ok, raw, provider, err = client.complete_with_fallback(
        system_prompt=system_prompt,
        user_content=user_content,
        chain=['groq_70b', 'groq_8b', 'gemini', 'openrouter'],
        temperature=0.45,
        json_mode=True,
        timeout=TIMEOUT_SHORT,
    )
    if not ok:
        return {'success': False, 'error': err}

    parsed = _extract_json_object(raw)
    if not parsed:
        return {'success': False, 'error': "Format de réponse IA invalide pour l'impact ROI."}

    cons = str(parsed.get('conservative') or '').strip()
    bal = str(parsed.get('balanced') or '').strip()
    pun = str(parsed.get('punchy') or '').strip()
    if not (cons and bal and pun):
        return {'success': False, 'error': "L'IA n'a pas renvoyé les 3 variantes ROI attendues."}

    return {
        'success': True,
        'suggestions': {
            'conservative': cons,
            'balanced': bal,
            'punchy': pun,
        },
        'provider_used': provider,
    }


# ── Feature D: ESCO-Grounded Skill Suggestions ──────────────────

def fetch_esco_skills(job_title: str, language: str = 'fr', limit: int = 18) -> List[str]:
    """Query the public ESCO REST API (no API key required) for ATS-recognized skills."""
    lang_code = ISO_LANG_MAP.get(str(language).lower()[:2], 'fr')
    params = urllib.parse.urlencode({
        'text': job_title,
        'type': 'skill',
        'language': lang_code,
        'limit': limit,
    })
    url = f"{ESCO_SEARCH_URL}?{params}"
    status, body = _http_get(url, timeout=TIMEOUT_ESCO)
    if not (200 <= status < 300) or not body:
        logger.info("ESCO lookup skipped/failed (status=%s) for '%s'", status, job_title)
        return []
    try:
        data = json.loads(body)
        results = data.get('_embedded', {}).get('results', []) or []
        names = []
        seen = set()
        for item in results:
            title = str(item.get('title') or '').strip()
            if title and len(title) <= 60:
                key = title.lower()
                if key not in seen:
                    seen.add(key)
                    names.append(title)
        return names[:limit]
    except Exception:
        return []


def _normalize_skill_list(raw_list: Any, existing_lower: set, max_items: int = 6) -> List[Dict[str, str]]:
    """Validate and deduplicate categorized skill items."""
    if not isinstance(raw_list, list):
        return []
    out: List[Dict[str, str]] = []
    seen = set(existing_lower)
    for item in raw_list:
        if isinstance(item, str):
            name = item.strip()
            priority = 'medium'
        elif isinstance(item, dict):
            name = str(item.get('name') or '').strip()
            priority = 'high' if str(item.get('priority') or '').lower() == 'high' else 'medium'
        else:
            continue
        if not name or len(name) > 65:
            continue
        low = name.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append({'name': name, 'priority': priority})
        if len(out) >= max_items:
            break
    return out


def suggest_skills(
    job_title: str,
    existing_skills: Optional[List[str]] = None,
    experience_context: str = '',
    language: str = 'fr',
) -> Dict[str, Any]:
    """
    ESCO-grounded, cached (48h) skill suggestion pipeline.
    Excludes any skill already in existing_skills.
    """
    clean_job = sanitize_text(job_title, 160)
    if not clean_job:
        return {'success': False, 'error': 'Veuillez renseigner le titre du poste (Étape 1) avant de demander des suggestions.'}

    lang = 'en' if str(language).lower().startswith('en') else 'fr'
    clean_exp = sanitize_text(experience_context, 1200)
    raw_existing = [sanitize_text(s, 80) for s in (existing_skills or []) if sanitize_text(s, 80)]
    existing_lower = {s.lower() for s in raw_existing}

    # Cache normalized (jobTitle, language) base suggestions for 48h
    norm_key = re.sub(r'\s+', ' ', clean_job.lower()).strip()
    cache_hash = hashlib.sha256(f"{norm_key}|{lang}".encode('utf-8')).hexdigest()[:24]
    cache_key = f"aptus:ai_skills:{cache_hash}"
    cached_payload = cache.get(cache_key)

    if isinstance(cached_payload, dict) and not clean_exp:
        core = _normalize_skill_list(cached_payload.get('core_skills'), existing_lower, 6)
        tools = _normalize_skill_list(cached_payload.get('tools'), existing_lower, 6)
        soft = _normalize_skill_list(cached_payload.get('soft_skills'), existing_lower, 5)
        if core or tools or soft:
            return {
                'success': True,
                'core_skills': core,
                'tools': tools,
                'soft_skills': soft,
                'esco_count': cached_payload.get('esco_count', 0),
                'cached': True,
                'provider_used': cached_payload.get('provider_used', 'cache'),
            }

    esco_candidates = fetch_esco_skills(clean_job, lang, limit=18)

    system_prompt = (
        "Tu es un expert en taxonomie de compétences ATS et recrutement.\n"
        f"Langue de sortie OBLIGATOIRE : {'Anglais' if lang == 'en' else 'Français'}.\n"
        "Suggère des compétences pertinentes, concrètes et reconnues par les ATS pour le poste donné.\n"
        "RÈGLES STRICTES :\n"
        "1. N'inclus AUCUNE compétence figurant dans la liste 'EXISTING_SKILLS' (interdiction absolue).\n"
        "2. Inspire-toi des candidats officiels ESCO fournis s'ils sont pertinents.\n"
        "3. Classe en 3 catégories (4 à 6 éléments chacune, noms courts 1 à 4 mots).\n"
        "4. Assigne priority = \"high\" aux indispensables et \"medium\" aux complémentaires.\n"
        "5. Renvoie UNIQUEMENT ce JSON strict :\n"
        "{\n"
        "  \"core_skills\": [{\"name\": \"...\", \"priority\": \"high|medium\"}],\n"
        "  \"tools\": [{\"name\": \"...\", \"priority\": \"high|medium\"}],\n"
        "  \"soft_skills\": [{\"name\": \"...\", \"priority\": \"high|medium\"}]\n"
        "}"
    )

    user_content = (
        f"JOB_TITLE: {clean_job}\n"
        f"EXPERIENCE_CONTEXT: {clean_exp or 'Non fourni'}\n"
        f"ESCO_CANDIDATES: {', '.join(esco_candidates) if esco_candidates else 'Aucun'}\n"
        f"EXISTING_SKILLS (DO NOT suggest any skill in this list): {', '.join(raw_existing) if raw_existing else 'Aucune'}"
    )

    client = AIClient()
    ok, raw, provider, err = client.complete_with_fallback(
        system_prompt=system_prompt,
        user_content=user_content,
        chain=['groq_8b', 'gemini', 'groq_70b', 'openrouter'],
        temperature=0.35,
        json_mode=True,
        timeout=TIMEOUT_SHORT,
    )
    if not ok:
        return {'success': False, 'error': err}

    parsed = _extract_json_object(raw)
    if not parsed:
        return {'success': False, 'error': "Format de suggestions IA invalide."}

    # Store raw validated result in cache for 48h (when no personalized experience context)
    base_core = _normalize_skill_list(parsed.get('core_skills'), set(), 6)
    base_tools = _normalize_skill_list(parsed.get('tools'), set(), 6)
    base_soft = _normalize_skill_list(parsed.get('soft_skills'), set(), 5)
    if not (base_core or base_tools or base_soft):
        return {'success': False, 'error': "Aucune nouvelle compétence pertinente trouvée."}

    if not clean_exp:
        cache.set(
            cache_key,
            {
                'core_skills': base_core,
                'tools': base_tools,
                'soft_skills': base_soft,
                'esco_count': len(esco_candidates),
                'provider_used': provider,
            },
            timeout=SKILLS_CACHE_TTL,
        )

    # Filter out user's existing skills from final response
    return {
        'success': True,
        'core_skills': _normalize_skill_list(base_core, existing_lower, 6),
        'tools': _normalize_skill_list(base_tools, existing_lower, 6),
        'soft_skills': _normalize_skill_list(base_soft, existing_lower, 5),
        'esco_count': len(esco_candidates),
        'cached': False,
        'provider_used': provider,
    }


# ── Feature E: Polyglot CV Translation + Arabic RTL ─────────────

def _validate_translated_structure(original: dict, translated: dict) -> bool:
    """Ensure all top-level keys from the original CV payload exist in the translated output."""
    if not isinstance(translated, dict):
        return False
    for key in original.keys():
        if key not in translated:
            return False
    return True


def _try_deepl_prose_translate(client: AIClient, cv_data: dict, target_lang: str) -> Optional[dict]:
    """
    Use DeepL Free API for European prose fields (FR/EN/ES/DE/IT) while preserving
    proper nouns, contact info, emails, numbers, and technical structure.
    """
    if not client.deepl_key or target_lang not in DEEPL_LANG_MAP:
        return None

    paths: List[Tuple[str, Optional[int], str]] = []
    texts: List[str] = []

    def _queue(key: str, idx: Optional[int], subkey: str, val: Any):
        if isinstance(val, str) and val.strip():
            paths.append((key, idx, subkey))
            texts.append(val)

    for field in ('titrePoste', 'resume'):
        _queue(field, None, '', cv_data.get(field))

    roles = cv_data.get('experience')
    if isinstance(roles, list):
        for i, r in enumerate(roles):
            if isinstance(r, dict):
                _queue('experience_role', i, 'role', r.get('role'))
                for j, a in enumerate(r.get('achievements') or []):
                    if isinstance(a, dict):
                        _queue(f'experience_ach_{i}', j, 'text', a.get('text'))

    degrees = cv_data.get('formation')
    if isinstance(degrees, list):
        for i, d in enumerate(degrees):
            if isinstance(d, dict):
                _queue('formation', i, 'degree', d.get('degree'))

    langs = cv_data.get('langues')
    if isinstance(langs, list):
        for i, l in enumerate(langs):
            if isinstance(l, dict):
                _queue('langues', i, 'lang', l.get('lang'))

    labels = cv_data.get('labels')
    if isinstance(labels, dict):
        for lk, lv in labels.items():
            _queue('labels', None, lk, lv)

    if not texts:
        return cv_data

    ok, translated_texts, _ = client._call_deepl(texts, target_lang, timeout=TIMEOUT_TRANSLATE)
    if not ok:
        return None

    out = json.loads(json.dumps(cv_data))  # deep copy
    for (key, idx, subkey), tr_val in zip(paths, translated_texts):
        if key in ('titrePoste', 'resume'):
            out[key] = tr_val
        elif key == 'labels':
            out.setdefault('labels', {})[subkey] = tr_val
        elif key == 'experience_role' and idx is not None:
            out['experience'][idx][subkey] = tr_val
        elif key.startswith('experience_ach_') and idx is not None:
            role_idx = int(key.split('_')[-1])
            out['experience'][role_idx]['achievements'][idx][subkey] = tr_val
        elif key == 'formation' and idx is not None:
            out['formation'][idx][subkey] = tr_val
        elif key == 'langues' and idx is not None:
            out['langues'][idx][subkey] = tr_val
    return out


def translate_cv(cv_data: Any, target_lang: str) -> Dict[str, Any]:
    """
    Translate a full CV JSON object + UI labels into target_lang.
    Smart routing:
      - DeepL Free for FR/EN/ES/DE/IT prose when DEEPL_API_KEY is configured
      - Gemini 2.5 Flash (fallback Groq llama-3.3-70b-versatile) for Arabic & full JSON localization
    """
    clean_lang = sanitize_text(target_lang, 30)
    if clean_lang not in ALLOWED_TARGET_LANGS:
        return {'success': False, 'error': f'Langue cible non supportée : {clean_lang}'}

    if not isinstance(cv_data, dict) or not cv_data:
        return {'success': False, 'error': 'Données CV manquantes pour la traduction.'}

    serialized = json.dumps(cv_data, ensure_ascii=False)
    if len(serialized) > MAX_LEN_CV_JSON:
        return {'success': False, 'error': 'Le CV est trop volumineux pour une traduction en une seule passe.'}

    is_rtl = (clean_lang == 'Arabe')
    client = AIClient()

    # Smart routing: try DeepL Free first for European languages
    if not is_rtl and client.deepl_key and clean_lang in DEEPL_LANG_MAP:
        deepl_result = _try_deepl_prose_translate(client, cv_data, clean_lang)
        if deepl_result and _validate_translated_structure(cv_data, deepl_result):
            return {
                'success': True,
                'data': deepl_result,
                'target_lang': clean_lang,
                'is_rtl': False,
                'provider_used': 'deepl',
            }

    # Gemini 2.5 Flash primary for Arabic & full JSON adaptation -> Groq 70B -> OpenRouter
    rtl_note = (
        "Pour l'arabe, utilise un arabe professionnel moderne et naturel (الفصحى المهنية), "
        "en gardant les acronymes techniques (React, PHP, Python, SQL, AWS, Docker) en alphabet latin."
        if is_rtl else ""
    )
    system_prompt = (
        f"Tu es un traducteur professionnel expert en CV internationaux. Traduis ce CV JSON en {clean_lang}.\n"
        f"{rtl_note}\n"
        "RÈGLES STRICTES DE PRÉSERVATION :\n"
        "1. Conserve la STRUCTURE JSON EXACTE et CHAQUE NOM DE CLÉ à l'identique.\n"
        "2. NE TRADUIS JAMAIS : les adresses email, numéros de téléphone, URLs, noms propres "
        "(personnes, entreprises, universités), acronymes/frameworks/outils techniques "
        "(React, Vue.js, Angular, PHP, Laravel, Python, Django, SQL, AWS, Docker, Git, Kubernetes, DevOps...), "
        "les dates, plages d'années et nombres.\n"
        "3. TRADUIS les soft skills et compétences générales (ex: 'Gestion du temps', 'Collaboration', 'Optimisation des performances', 'Vision d'ensemble') dans la langue cible.\n"
        "4. Préserve toutes les balises HTML inline (<strong>, <em>, <br>) si présentes.\n"
        "5. Traduis le contenu textuel du CV AINSI QUE l'objet 'labels' (en-têtes d'étapes et libellé contact).\n"
        "6. Renvoie UNIQUEMENT l'objet JSON traduit, sans aucun texte ni markdown autour."
    )

    ok, raw, provider, err = client.complete_with_fallback(
        system_prompt=system_prompt,
        user_content=serialized,
        chain=['gemini', 'groq_70b', 'openrouter'],
        temperature=0.15,
        json_mode=True,
        timeout=TIMEOUT_TRANSLATE,
    )
    if not ok:
        return {'success': False, 'error': err}

    parsed = _extract_json_object(raw)
    if not parsed or not _validate_translated_structure(cv_data, parsed):
        return {
            'success': False,
            'error': "La traduction retournée est incomplète ou invalide. Votre CV original a été préservé.",
        }

    return {
        'success': True,
        'data': parsed,
        'target_lang': clean_lang,
        'is_rtl': is_rtl,
        'provider_used': provider,
    }
