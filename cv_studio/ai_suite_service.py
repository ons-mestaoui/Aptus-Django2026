"""
Aptus CV Studio — Module 1 (CV Analysis / Audit Stratégique IA)
                & Module 2 (CV Sur Mesure / Job Tailoring & Application Suite).

Reuses the shared AIClient (retries, backoff, fallback, strict JSON validation)
from cv_studio.ai_service.
"""
import json
import logging
import math
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings

from .ai_service import (
    AIClient,
    TIMEOUT_SHORT,
    TIMEOUT_TRANSLATE,
    _extract_json_object,
    _http_post_json,
    sanitize_text,
)

logger = logging.getLogger(__name__)

# ── Synonym Normalization for Deterministic & Fallback Semantic Matching ──
SYNONYM_MAP = {
    'js': 'javascript',
    'reactjs': 'react',
    'react.js': 'react',
    'vuejs': 'vue',
    'vue.js': 'vue',
    'nodejs': 'node',
    'node.js': 'node',
    'ts': 'typescript',
    'py': 'python',
    'ml': 'machine learning',
    'dl': 'deep learning',
    'ai': 'intelligence artificielle',
    'ia': 'intelligence artificielle',
    'nlp': 'natural language processing',
    'postgres': 'postgresql',
    'mongo': 'mongodb',
    'k8s': 'kubernetes',
    'ci/cd': 'cicd',
    'ci-cd': 'cicd',
    'css3': 'css',
    'html5': 'html',
    'gcp': 'google cloud',
    'bi': 'business intelligence',
}

WEAK_PHRASES_FR_EN = [
    'participé à', 'responsable de', 'bonnes connaissances', 'chargé de',
    'travaillé sur', 'aidé à', 'diverses tâches', 'dynamique et motivé',
    'esprit d\'équipe', 'responsible for', 'worked on', 'helped with',
    'good knowledge', 'familiar with', 'participated in',
]

ACTION_VERBS = [
    'développé', 'conçu', 'optimisé', 'réduit', 'augmenté', 'piloté', 'créé',
    'automatisé', 'déployé', 'architecturé', 'dirigé', 'lancé', 'amélioré',
    'industrialisé', 'migré', 'négocié', 'géré', 'encadré', 'livré',
    'built', 'developed', 'designed', 'optimized', 'reduced', 'increased',
    'led', 'automated', 'deployed', 'launched', 'improved', 'migrated', 'delivered',
]

CURRENCY_BY_COUNTRY_HINT = {
    'tunisie': ('Tunisie', 'TND'),
    'tunis': ('Tunisie', 'TND'),
    'sfax': ('Tunisie', 'TND'),
    'sousse': ('Tunisie', 'TND'),
    'ariana': ('Tunisie', 'TND'),
    'france': ('France', 'EUR'),
    'paris': ('France', 'EUR'),
    'lyon': ('France', 'EUR'),
    'belgique': ('Belgique', 'EUR'),
    'bruxelles': ('Belgique', 'EUR'),
    'allemagne': ('Allemagne', 'EUR'),
    'espagne': ('Espagne', 'EUR'),
    'italie': ('Italie', 'EUR'),
    'maroc': ('Maroc', 'MAD'),
    'casablanca': ('Maroc', 'MAD'),
    'canada': ('Canada', 'CAD'),
    'montréal': ('Canada', 'CAD'),
    'usa': ('États-Unis', 'USD'),
    'united states': ('États-Unis', 'USD'),
    'remote': ('International', 'USD'),
}


def normalize_token(tok: str) -> str:
    t = re.sub(r'[^\w+#.\-/]', '', (tok or '').strip().lower())
    return SYNONYM_MAP.get(t, t)


def detect_market_from_text(text: str, default_country: str = 'Tunisie', default_currency: str = 'TND') -> Tuple[str, str]:
    low = (text or '').lower()
    if '€' in text or 'eur' in low or 'k€' in low:
        for hint, (c, cur) in CURRENCY_BY_COUNTRY_HINT.items():
            if cur == 'EUR' and hint in low:
                return c, 'EUR'
        return 'Europe', 'EUR'
    if '$' in text or 'usd' in low:
        return 'International', 'USD'
    if 'tnd' in low or 'dt ' in low or 'dinar' in low:
        return 'Tunisie', 'TND'
    for hint, (c, cur) in CURRENCY_BY_COUNTRY_HINT.items():
        if hint in low:
            return c, cur
    return default_country, default_currency


def build_cv_plain_text(cv) -> str:
    """Serialize a CV model instance into clean text for auditing & matching."""
    parts = [
        f"Nom: {cv.nom_complet or ''}",
        f"Titre: {cv.titre_poste or ''}",
        f"Contact: {cv.info_contact or ''}",
        f"Résumé: {cv.resume or ''}",
        f"Expérience:\n{cv.experience or ''}",
        f"Formation:\n{cv.formation or ''}",
        f"Compétences: {cv.competences or ''}",
        f"Langues: {cv.langues or ''}",
    ]
    return "\n".join(parts).strip()


# ── Module 1A: Deterministic Backend Audit ──────────────────────

def run_deterministic_audit(
    cv_text: str,
    contact_info: str = '',
    target_role: str = '',
    job_description: str = '',
) -> Dict[str, Any]:
    """Reproducible backend audit run BEFORE calling the LLM."""
    text = cv_text or ''
    low = text.lower()
    words = re.findall(r'\b[\w+#.\-]{2,}\b', low)
    word_count = len(words)

    # 1. Structure score (penalize thin/empty CVs strictly — don't reward injected labels)
    has_email = bool(re.search(r'[\w.\-+]+@[\w\-]+\.[\w.\-]+', contact_info or text))
    has_phone = bool(re.search(r'\+?\d[\d\s\-().]{6,}\d', contact_info or text))
    has_loc = bool(re.search(r'(tunis|paris|lyon|sousse|sfax|ariana|maroc|canada|france|remote|adresse|localisation|\|)', (contact_info or text).lower()))
    # Check that each section actually has substantive text after its heading (not just the label)
    def _section_has_content(pattern, min_chars=25):
        m = re.search(pattern + r'\s*:?\s*([^\n]+(?:\n(?!(?:nom|titre|contact|résumé|expérience|formation|compétences|langues)\s*:)[^\n]+){0,8})', text, flags=re.IGNORECASE)
        return bool(m and len(m.group(1).strip()) >= min_chars)

    sections_found = {
        'summary': _section_has_content(r'(?:résumé|summary|profil|à propos)', 35),
        'experience': _section_has_content(r'(?:expérience|experience|parcours)', 45),
        'education': _section_has_content(r'(?:formation|diplôme|education|étude)', 20),
        'skills': _section_has_content(r'(?:compétence|skills|outils)', 12),
        'languages': _section_has_content(r'(?:langue|language)', 6),
    }
    contact_score = sum([has_email, has_phone, has_loc]) * 10  # max 30
    section_score = sum(sections_found.values()) * 10          # max 50
    length_score = 20 if word_count >= 220 else (13 if word_count >= 140 else (7 if word_count >= 80 else 2))
    structure_score = min(100, contact_score + section_score + length_score)

    # 2. Impact metrics score (ONLY real quantified business/tech results — NOT '2 ans' / '6 mois'!)
    metrics_matches = re.findall(
        r'(\b\d+(?:[.,]\d+)?\s*%|\b\d+\s*[kKmM]?\s*(?:€|eur|tnd|dt|usd|\$)|\+\s*\d+|\bx\s*\d+\b|\b\d+\s*(?:clients|utilisateurs|users|requêtes|ms|secondes|tickets|ventes|leads|projets\s+livrés|équipes|personnes))',
        low,
    )
    action_hits = sorted({v for v in ACTION_VERBS if re.search(rf'\b{re.escape(v)}\b', low)})
    impact_score = min(98, 12 + len(metrics_matches) * 18 + len(action_hits) * 7)

    # 3. Keyword relevance score (avoid self-matching CV's own title at 100%!)
    norm_cv_tokens = {normalize_token(w) for w in words}
    if job_description and job_description.strip():
        stopwords = {
            'pour', 'avec', 'dans', 'plus', 'nous', 'vous', 'être', 'avoir', 'faire',
            'poste', 'offre', 'recherchons', 'équipe', 'mission', 'entreprise', 'ans',
            'the', 'and', 'with', 'for', 'from', 'that', 'this', 'have', 'will', 'your',
            'our', 'are', 'role', 'team', 'work', 'experience', 'years',
        }
        ref_tokens = [
            normalize_token(w) for w in re.findall(r'\b[\w+#.\-]{2,}\b', f"{target_role} {job_description}".lower())
            if len(w) >= 2 and w not in stopwords
        ]
        unique_ref = list(dict.fromkeys(ref_tokens))[:40]
        matched = [t for t in unique_ref if t in norm_cv_tokens]
        keyword_score = max(15, min(95, round((len(matched) / max(1, len(unique_ref))) * 100)))
    else:
        # Without a JD, score real technical/domain skill breadth instead of echoing the title
        skills_m = re.search(r'(?:compétences|skills)\s*:?\s*([^\n]+)', text, flags=re.IGNORECASE)
        skill_items = [s.strip() for s in re.split(r'[,•;|]', skills_m.group(1)) if len(s.strip()) >= 2] if skills_m else []
        matched = skill_items[:15]
        # 10+ distinct skills + decent word count -> realistic ~78-85%; 3-4 skills -> ~45-55%
        keyword_score = min(90, 22 + len(skill_items) * 6 + (8 if word_count >= 200 else 0))

    # 4. Content quality score (penalize thin CVs, weak wording, missing dates)
    weak_found = [p for p in WEAK_PHRASES_FR_EN if p in low]
    has_dates = bool(re.search(r'\b(19|20)\d{2}\b', text))
    bullet_count = len(re.findall(r'(?:^|\n)\s*[•\-*]', text))
    freq: Dict[str, int] = {}
    for w in words:
        if len(w) >= 6:
            freq[w] = freq.get(w, 0) + 1
    repeated_words = [w for w, cnt in freq.items() if cnt >= 6][:5]
    quality_score = (
        46
        + (16 if word_count >= 200 else (8 if word_count >= 120 else -8))
        + min(20, bullet_count * 4)
        + (10 if has_dates else -14)
        - len(weak_found) * 8
        - len(repeated_words) * 5
    )
    quality_score = max(15, min(96, quality_score))

    base_ats = round(
        structure_score * 0.20
        + impact_score * 0.30
        + keyword_score * 0.25
        + quality_score * 0.25
    )

    return {
        'base_score_ats': base_ats,
        'sub_scores': {
            'structure': structure_score,
            'content_quality': quality_score,
            'keyword_relevance': keyword_score,
            'impact_metrics': impact_score,
        },
        'word_count': word_count,
        'contact': {'email': has_email, 'phone': has_phone, 'location': has_loc},
        'sections_found': sections_found,
        'metrics_count': len(metrics_matches),
        'metrics_samples': metrics_matches[:8],
        'action_verbs_found': action_hits[:10],
        'weak_phrases_found': weak_found,
        'repeated_words': repeated_words,
        'has_dates': has_dates,
    }


# ── Module 1A: Hybrid Scoring Engine ────────────────────────────

def analyze_cv_hybrid(
    cv_text: str,
    target_role: str = '',
    seniority: str = 'mid',
    country: str = '',
    currency: str = '',
    contact_info: str = '',
    job_description: str = '',
) -> Dict[str, Any]:
    clean_cv = sanitize_text(cv_text, 12000)
    if not clean_cv:
        return {'success': False, 'error': 'Le contenu du CV est vide.'}

    det_country, det_currency = detect_market_from_text(
        f"{country} {currency} {contact_info} {job_description}",
        default_country=country or 'Tunisie',
        default_currency=currency or 'TND',
    )
    market_country = sanitize_text(country, 80) or det_country
    market_currency = sanitize_text(currency, 10).upper() or det_currency
    clean_role = sanitize_text(target_role, 180)
    clean_seniority = seniority if seniority in ('junior', 'mid', 'senior') else 'mid'

    deterministic = run_deterministic_audit(clean_cv, contact_info, clean_role, job_description)

    system_prompt = (
        "Tu es un auditeur ATS & RH senior. Tu reçois un CV et un audit déterministe pré-calculé.\n"
        "Ta mission : produire une analyse stratégique hybride, reproductible et actionnable en français.\n"
        "RÈGLES STRICTES :\n"
        "1. Base tes scores sur les signaux déterministes fournis (ajustement max ±12 pts par critère).\n"
        "2. Pour les profils techniques (IT, Ingénierie, Data, Science), priorise les COMPÉTENCES TECHNIQUES "
        "manquantes (frameworks, langages, outils, cloud) plutôt que les soft skills.\n"
        f"3. Marché cible : {market_country} | Devise obligatoire : {market_currency} (jamais EUR/France si Tunisie/TND).\n"
        "4. Pour `suggested_fix` : écris UNIQUEMENT le texte brut final prêt à être collé dans le CV. "
        "INTERDICTION d'écrire 'Remplacer le résumé par :', 'Modifier la ligne :', 'Compétences :', 'Résumé :' ou des instructions méta. "
        "Pour `section = \"skills\"`, `suggested_fix` doit être UNIQUEMENT une liste de compétences séparées par des virgules (ex: 'AWS, Kubernetes, pytest').\n"
        "5. Renvoie UNIQUEMENT un objet JSON strict avec EXACTEMENT cette structure :\n"
        "{\n"
        "  \"score_ats\": 78,\n"
        "  \"sub_scores\": { \"structure\": 85, \"content_quality\": 74, \"keyword_relevance\": 72, \"impact_metrics\": 65 },\n"
        "  \"market_positioning\": { \"percentile\": 72, \"demand_level\": \"Élevée\", \"salary_estimate\": \"...\", \"currency\": \"" + market_currency + "\", \"market\": \"" + market_country + "\" },\n"
        "  \"score_explanation\": \"...\",\n"
        "  \"points_forts\": [\"...\"],\n"
        "  \"points_faibles\": [\"...\"],\n"
        "  \"detailed_recommendations\": [\n"
        "    {\n"
        "      \"type\": \"structure|content|keywords|impact\",\n"
        "      \"impact\": \"high|medium|low\",\n"
        "      \"section\": \"summary|experience|skills|education\",\n"
        "      \"target_index\": 0,\n"
        "      \"finding\": \"...\",\n"
        "      \"correction\": \"...\",\n"
        "      \"suggested_fix\": \"...\"\n"
        "    }\n"
        "  ],\n"
        "  \"keywords\": [\"...\"],\n"
        "  \"missing_skills\": [\"...\"],\n"
        "  \"suggested_training_domains\": [\"...\"],\n"
        "  \"market_benchmark\": {\n"
        "    \"subtitle\": \"Basé sur les standards mondiaux du recrutement pour un poste de ...\",\n"
        "    \"skills\": [{ \"skill\": \"Docker\", \"boost_pct\": 6 }],\n"
        "    \"expert_advice\": \"Conseil stratégique orienté impact business (2 phrases max)\"\n"
        "  }\n"
        "}"
    )

    user_content = (
        f"POSTE CIBLE : {clean_role or 'Déduit du CV'} | SÉNIORITÉ : {clean_seniority}\n"
        f"MARCHÉ : {market_country} ({market_currency})\n\n"
        f"SIGNAUX DÉTERMINISTES :\n{json.dumps(deterministic, ensure_ascii=False)}\n\n"
        f"TEXTE DU CV :\n{clean_cv[:8000]}"
    )

    client = AIClient()
    ok, raw, provider, err = client.complete_with_fallback(
        system_prompt=system_prompt,
        user_content=user_content,
        chain=['groq_70b', 'gemini', 'groq_8b', 'openrouter'],
        temperature=0.25,
        json_mode=True,
        timeout=TIMEOUT_TRANSLATE,
    )
    if not ok:
        return {'success': False, 'error': err}

    parsed = _extract_json_object(raw)
    if not parsed or 'score_ats' not in parsed:
        return {'success': False, 'error': "Format de réponse d'audit invalide."}

    # Clamp numeric scores strictly within ±8 pts of deterministic baseline so weak CVs cannot score 95+
    def _clamp_near(v, baseline, delta=8):
        try:
            raw_i = int(round(float(v)))
        except Exception:
            raw_i = baseline
        return max(0, min(98, max(baseline - delta, min(baseline + delta, raw_i))))

    base_sub = deterministic['sub_scores']
    ai_sub = parsed.get('sub_scores') or {}
    sub_scores = {
        'structure': _clamp_near(ai_sub.get('structure'), base_sub['structure'], 8),
        'content_quality': _clamp_near(ai_sub.get('content_quality'), base_sub['content_quality'], 8),
        'keyword_relevance': _clamp_near(ai_sub.get('keyword_relevance'), base_sub['keyword_relevance'], 8),
        'impact_metrics': _clamp_near(ai_sub.get('impact_metrics'), base_sub['impact_metrics'], 8),
    }
    weighted_ats = round(
        sub_scores['structure'] * 0.20
        + sub_scores['content_quality'] * 0.25
        + sub_scores['keyword_relevance'] * 0.25
        + sub_scores['impact_metrics'] * 0.30
    )
    score_ats = _clamp_near(weighted_ats, deterministic['base_score_ats'], 8)
    mp = parsed.get('market_positioning') or {}
    mp.setdefault('currency', market_currency)
    mp.setdefault('market', market_country)

    return {
        'success': True,
        'score_ats': score_ats,
        'sub_scores': sub_scores,
        'deterministic_signals': deterministic,
        'market_positioning': mp,
        'market_benchmark': parsed.get('market_benchmark') or {
            'subtitle': f"Basé sur les standards du recrutement pour un poste de {clean_role or 'ce profil'}.",
            'skills': [{'skill': s, 'boost_pct': 4 + (idx % 5)} for idx, s in enumerate((parsed.get('missing_skills') or [])[:4])],
            'expert_advice': "Concentrez-vous sur la démonstration de résultats quantifiables dans vos expériences clés.",
        },
        'score_explanation': str(parsed.get('score_explanation') or '').strip(),
        'points_forts': list(parsed.get('points_forts') or [])[:8],
        'points_faibles': list(parsed.get('points_faibles') or [])[:8],
        'detailed_recommendations': list(parsed.get('detailed_recommendations') or [])[:8],
        'keywords': list(parsed.get('keywords') or [])[:20],
        'missing_skills': list(parsed.get('missing_skills') or [])[:12],
        'suggested_training_domains': list(parsed.get('suggested_training_domains') or [])[:6],
        'provider_used': provider,
    }


# ── Module 1D: Semantic Job Matching (Embeddings + Fallback) ────

def get_embedding(text: str) -> Optional[List[float]]:
    """Call Gemini embedding endpoint if available; return None gracefully on fallback."""
    api_key = (getattr(settings, 'GEMINI_API_KEY', '') or '').strip()
    model = getattr(settings, 'GEMINI_EMBEDDING_MODEL', 'text-embedding-004')
    if not api_key or not text or not text.strip():
        return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent?key={urllib.parse.quote(api_key, safe='')}"
    payload = {
        'model': f'models/{model}',
        'content': {'parts': [{'text': text[:3500]}]},
    }
    status, body = _http_post_json(url, payload, {}, timeout=10)
    if not (200 <= status < 300):
        return None
    try:
        vec = json.loads(body).get('embedding', {}).get('values')
        if isinstance(vec, list) and len(vec) > 10:
            return [float(x) for x in vec]
    except Exception:
        pass
    return None


def cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    mag_a = math.sqrt(sum(a * a for a in vec_a))
    mag_b = math.sqrt(sum(b * b for b in vec_b))
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)


def _keyword_similarity(cv_text: str, job_text: str) -> float:
    """Synonym-normalized weighted keyword overlap fallback (handles JS/JavaScript, ML/Machine Learning...)."""
    cv_tokens = {normalize_token(w) for w in re.findall(r'\b[\w+#.\-]{2,}\b', (cv_text or '').lower())}
    job_raw = re.findall(r'\b[\w+#.\-]{2,}\b', (job_text or '').lower())
    stop = {
        'pour', 'avec', 'dans', 'nous', 'vous', 'être', 'avoir', 'plus', 'tout', 'sur',
        'les', 'des', 'une', 'the', 'and', 'with', 'for', 'from', 'that', 'this', 'are',
    }
    job_tokens = {normalize_token(w) for w in job_raw if len(w) >= 2 and w not in stop}
    if not job_tokens:
        return 0.0
    overlap = len(cv_tokens & job_tokens)
    return min(0.98, overlap / max(1, min(len(job_tokens), 18)))


def match_jobs_for_cv(cv, top_k: int = 5) -> List[Dict[str, Any]]:
    """Rank active OffreEmploi records against a CV using embeddings (or synonym fallback)."""
    from jobs.models import OffreEmploi

    cv_text = f"{cv.titre_poste or ''} {cv.resume or ''} {cv.competences or ''}".strip()
    if not cv_text:
        return []

    cv_vec = get_embedding(cv_text)
    used_embeddings = cv_vec is not None

    offres = list(OffreEmploi.objects.select_related('entreprise').order_by('-date_publication')[:30])
    results = []
    for offre in offres:
        job_text = f"{offre.titre} {offre.competences_requises or ''} {offre.description or ''}".strip()
        score = None
        if used_embeddings:
            job_vec = None
            if offre.embedding_json:
                try:
                    job_vec = json.loads(offre.embedding_json)
                except Exception:
                    job_vec = None
            if not job_vec:
                job_vec = get_embedding(job_text)
                if job_vec:
                    offre.embedding_json = json.dumps(job_vec)
                    offre.save(update_fields=['embedding_json'])
            if job_vec:
                score = cosine_similarity(cv_vec, job_vec)

        mode = 'embedding' if score is not None else 'semantic_keywords'
        if score is None:
            score = _keyword_similarity(cv_text, job_text)

        pct = max(5, min(99, round(score * 100)))
        if pct >= 12 or len(results) < top_k:
            results.append({
                'offre': offre,
                'id_offre': offre.id_offre,
                'titre': offre.titre,
                'entreprise': offre.entreprise.raison_sociale or 'Entreprise',
                'country': offre.country or 'Tunisie',
                'currency': offre.currency or 'TND',
                'score_pct': pct,
                'mode': mode,
                'competences': (offre.competences_requises or '')[:140],
            })

    results.sort(key=lambda x: x['score_pct'], reverse=True)
    return results[:top_k]


# ── Module 1E: Recruiter "6-Second Scan" Critique ───────────────

def six_second_scan(cv_text: str, target_role: str = '', job_description: str = '') -> Dict[str, Any]:
    clean_cv = sanitize_text(cv_text, 9000)
    if not clean_cv:
        return {'success': False, 'error': 'Le contenu du CV est vide.'}

    system_prompt = (
        "Tu es un recruteur senior très pressé qui passe EXACTEMENT 6 SECONDES à parcourir un CV.\n"
        "Réponds en français (ou dans la langue du CV si différente).\n"
        "Renvoie UNIQUEMENT un objet JSON strict :\n"
        "{\n"
        "  \"verdict\": \"GO|IMPROVE_FIRST\",\n"
        "  \"verdict_reason\": \"Une phrase courte et tranchante expliquant la décision.\",\n"
        "  \"first_impressions\": [\"Top 3 éléments/lignes qui accrochent immédiatement\"],\n"
        "  \"red_flags\": [\"Top 3 risques ou signaux négatifs instantanés\"],\n"
        "  \"quick_win\": \"La modification UNIQUE au plus fort impact avant d'envoyer\"\n"
        "}"
    )
    user_content = (
        f"POSTE CIBLE : {sanitize_text(target_role, 160) or 'Non précisé'}\n"
        f"OFFRE (optionnelle) : {sanitize_text(job_description, 2500) or 'Aucune'}\n\n"
        f"CV :\n{clean_cv[:6500]}"
    )
    client = AIClient()
    ok, raw, provider, err = client.complete_with_fallback(
        system_prompt=system_prompt,
        user_content=user_content,
        chain=['groq_70b', 'gemini', 'groq_8b', 'openrouter'],
        temperature=0.3,
        json_mode=True,
        timeout=TIMEOUT_SHORT,
    )
    if not ok:
        return {'success': False, 'error': err}

    parsed = _extract_json_object(raw)
    if not parsed or parsed.get('verdict') not in ('GO', 'IMPROVE_FIRST'):
        return {'success': False, 'error': 'Réponse 6-Second Scan invalide.'}

    return {
        'success': True,
        'verdict': parsed['verdict'],
        'verdict_reason': str(parsed.get('verdict_reason') or '').strip(),
        'first_impressions': list(parsed.get('first_impressions') or [])[:3],
        'red_flags': list(parsed.get('red_flags') or [])[:3],
        'quick_win': str(parsed.get('quick_win') or '').strip(),
        'provider_used': provider,
    }


# ── Module 2A: Dual Job Analysis (Paste JD or Firecrawl/DB URL) ─

def _scrape_job_url(url: str) -> Tuple[Optional[str], str]:
    """Fetch job text via internal DB lookup or Firecrawl API (if FIRECRAWL_API_KEY is set)."""
    clean_url = (url or '').strip()
    if not clean_url:
        return None, 'URL vide.'

    # 1. Internal Aptus OffreEmploi lookup by ID in URL
    m = re.search(r'/offres/(\d+)', clean_url)
    if m:
        try:
            from jobs.models import OffreEmploi
            offre = OffreEmploi.objects.select_related('entreprise').filter(pk=int(m.group(1))).first()
            if offre:
                txt = (
                    f"Titre: {offre.titre}\n"
                    f"Entreprise: {offre.entreprise.raison_sociale or ''}\n"
                    f"Lieu: {offre.adresse or ''} | Pays: {offre.country or 'Tunisie'} | Devise: {offre.currency or 'TND'}\n"
                    f"Salaire: {offre.salaire or ''}\n"
                    f"Compétences: {offre.competences_requises or ''}\n"
                    f"Description:\n{offre.description or ''}"
                )
                return txt, ''
        except Exception:
            pass

    # 2. Firecrawl API (optional)
    fc_key = (getattr(settings, 'FIRECRAWL_API_KEY', '') or '').strip()
    if not fc_key:
        return None, (
            "L'extraction automatique d'URL nécessite FIRECRAWL_API_KEY dans .env. "
            "Utilisez l'onglet « Coller l'offre » pour coller le texte directement."
        )

    status, body = _http_post_json(
        'https://api.firecrawl.dev/v1/scrape',
        {'url': clean_url, 'formats': ['markdown']},
        {'Authorization': f'Bearer {fc_key}'},
        timeout=25,
    )
    if not (200 <= status < 300):
        return None, "Impossible de récupérer cette page (site protégé ou invalide). Utilisez l'onglet « Coller l'offre »."
    try:
        md = json.loads(body).get('data', {}).get('markdown', '')
        if md and len(md.strip()) > 60:
            return md.strip()[:12000], ''
    except Exception:
        pass
    return None, "Contenu insuffisant extrait. Utilisez l'onglet « Coller l'offre »."


def analyze_job_posting(job_text: str = '', job_url: str = '') -> Dict[str, Any]:
    raw_text = sanitize_text(job_text, 12000)
    source_url = sanitize_text(job_url, 600)
    if not raw_text and source_url:
        scraped, err = _scrape_job_url(source_url)
        if not scraped:
            return {'success': False, 'error': err}
        raw_text = scraped
    if not raw_text or len(raw_text) < 30:
        return {'success': False, 'error': "Veuillez coller le texte de l'offre (min. 30 caractères) ou fournir un lien valide."}

    det_country, det_currency = detect_market_from_text(raw_text)

    source_logo = 'default'
    low_url = source_url.lower()
    if 'linkedin' in low_url:
        source_logo = 'linkedin'
    elif 'indeed' in low_url:
        source_logo = 'indeed'
    elif 'glassdoor' in low_url:
        source_logo = 'glassdoor'

    system_prompt = (
        "Tu es un analyste expert en offres d'emploi et marchés du travail.\n"
        "Extrait et structure les informations réelles de l'offre ci-dessous.\n"
        "RÈGLES STRICTES :\n"
        "1. Détecte le VRAI pays et la VRAIE devise de l'offre (ne mets JAMAIS France/EUR pour une offre en Tunisie/TND !).\n"
        f"   Indice détecté : country='{det_country}', currency='{det_currency}'.\n"
        "2. Réponds en français (garde les noms techniques et noms propres originaux).\n"
        "3. Renvoie UNIQUEMENT un objet JSON strict :\n"
        "{\n"
        "  \"title\": \"...\",\n"
        "  \"company\": \"...\",\n"
        "  \"country\": \"...\",\n"
        "  \"currency\": \"TND|EUR|USD\",\n"
        "  \"must_have_skills\": [\"...\"],\n"
        "  \"nice_to_have_skills\": [\"...\"],\n"
        "  \"hard_skills\": [\"...\"],\n"
        "  \"soft_skills\": [\"...\"],\n"
        "  \"culture\": \"startup|formal|hybrid\",\n"
        "  \"culture_reason\": \"...\",\n"
        "  \"salary_range\": \"...\",\n"
        "  \"salary_negotiation_tips\": \"...\",\n"
        "  \"company_summary\": \"...\",\n"
        f"  \"source_logo\": \"{source_logo}\",\n"
        "  \"template_suggestion\": \"Moderne|Professionnel|Classique\"\n"
        "}"
    )

    client = AIClient()
    ok, raw, provider, err = client.complete_with_fallback(
        system_prompt=system_prompt,
        user_content=raw_text[:10000],
        chain=['gemini', 'groq_70b', 'groq_8b', 'openrouter'],
        temperature=0.2,
        json_mode=True,
        timeout=TIMEOUT_TRANSLATE,
    )
    if not ok:
        return {'success': False, 'error': err}

    parsed = _extract_json_object(raw)
    if not parsed or not parsed.get('title'):
        return {'success': False, 'error': "Impossible d'analyser cette offre correctement."}

    parsed.setdefault('country', det_country)
    parsed.setdefault('currency', det_currency)
    parsed.setdefault('source_logo', source_logo)
    parsed['raw_text_excerpt'] = raw_text[:3000]
    parsed['source_url'] = source_url
    return {'success': True, 'jobData': parsed, 'provider_used': provider}


# ── Module 2B: JD-to-CV Tailoring Questioning ───────────────────

def generate_tailor_questions(cv_text: str, job_data: dict) -> Dict[str, Any]:
    clean_cv = sanitize_text(cv_text, 7000)
    if not clean_cv or not isinstance(job_data, dict):
        return {'success': False, 'error': 'CV ou offre manquante.'}

    system_prompt = (
        "Tu es un coach carrière éthique. Avant d'adapter un CV à une offre, tu poses "
        "2 à 3 questions courtes et ciblées sur les compétences/expériences CLÉS de l'offre "
        "qui n'apparaissent pas clairement dans le CV, afin de ne RIEN inventer.\n"
        "Renvoie UNIQUEMENT un objet JSON strict :\n"
        "{\n"
        "  \"questions\": [\n"
        "    {\n"
        "      \"id\": \"q1\",\n"
        "      \"skill_or_topic\": \"Docker\",\n"
        "      \"question\": \"Avez-vous déjà utilisé Docker en production ou dans un projet ?\",\n"
        "      \"type\": \"yes_no_detail\",\n"
        "      \"placeholder\": \"Ex: Oui, déploiement de 3 microservices avec Docker Compose...\"\n"
        "    }\n"
        "  ]\n"
        "}"
    )
    user_content = (
        f"OFFRE :\n{json.dumps(job_data, ensure_ascii=False)[:3500]}\n\n"
        f"CV ORIGINAL :\n{clean_cv[:4500]}"
    )

    client = AIClient()
    ok, raw, provider, err = client.complete_with_fallback(
        system_prompt=system_prompt,
        user_content=user_content,
        chain=['groq_70b', 'gemini', 'groq_8b', 'openrouter'],
        temperature=0.3,
        json_mode=True,
        timeout=TIMEOUT_SHORT,
    )
    if not ok:
        return {'success': False, 'error': err}

    parsed = _extract_json_object(raw)
    qs = (parsed or {}).get('questions')
    if not isinstance(qs, list) or not qs:
        return {'success': False, 'error': 'Aucune question générée.'}

    return {'success': True, 'questions': qs[:3], 'provider_used': provider}


# ── Module 2C/D/E/G: Truthfulness-First Tailoring Suite ─────────

def tailor_cv_suite(cv_data: dict, job_data: dict, qa_answers: Optional[List[dict]] = None) -> Dict[str, Any]:
    if not isinstance(cv_data, dict) or not isinstance(job_data, dict):
        return {'success': False, 'error': 'Données CV ou offre manquantes.'}

    country = str(job_data.get('country') or 'Tunisie')
    currency = str(job_data.get('currency') or 'TND')
    qa_list = qa_answers if isinstance(qa_answers, list) else []

    cv_text_before = json.dumps(cv_data, ensure_ascii=False)
    jd_text = json.dumps(job_data, ensure_ascii=False)
    before_det = run_deterministic_audit(cv_text_before, '', str(job_data.get('title') or ''), jd_text)
    match_before = before_det['sub_scores']['keyword_relevance']

    system_prompt = (
        "Tu es un expert en CV Sur Mesure (ATS + Recruteur) avec une ÉTHIQUE STRICTE.\n"
        "RÈGLES ABSOLUES (TRUTHFULNESS-FIRST) :\n"
        "1. N'invente JAMAIS d'entreprise, de poste, de date, de diplôme ou de chiffre.\n"
        "2. Ne prétends JAMAIS que le candidat travaille déjà dans l'entreprise cible.\n"
        "3. N'INSÈRE JAMAIS automatiquement une compétence absente du CV ET non confirmée dans QA_ANSWERS.\n"
        "4. Classe CHAQUE compétence clé de l'offre en 3 listes :\n"
        "   - matched_skills : déjà dans le CV ou confirmée via QA_ANSWERS (à valoriser).\n"
        "   - transferable_skills : proche/connexe (reformulation subtile autorisée).\n"
        "   - missing_skills : absente et NON confirmée (NE PAS ajouter dans tailored_cv !).\n"
        f"5. Marché & devise OBLIGATOIRES pour salary_strategy et negotiation_scripts : {country} / {currency}.\n"
        "6. Renvoie UNIQUEMENT ce JSON strict :\n"
        "{\n"
        "  \"match_score_after\": 84,\n"
        "  \"matched_skills\": [\"...\"],\n"
        "  \"transferable_skills\": [\"...\"],\n"
        "  \"missing_skills\": [\"...\"],\n"
        "  \"diff\": {\n"
        "    \"title\": { \"before\": \"...\", \"after\": \"...\", \"reason\": \"...\" },\n"
        "    \"summary\": { \"before\": \"...\", \"after\": \"...\", \"reason\": \"...\" },\n"
        "    \"experience\": { \"before\": \"...\", \"after\": \"...\", \"reason\": \"...\" },\n"
        "    \"skills\": { \"before\": \"...\", \"after\": \"...\", \"reason\": \"...\" }\n"
        "  },\n"
        "  \"heatmap\": {\n"
        "    \"matched\": [\"...\"],\n"
        "    \"weak_phrases\": [\"...\"],\n"
        "    \"missing_must_have\": [\"...\"]\n"
        "  },\n"
        "  \"guide\": {\n"
        "    \"justifications\": [\"...\"],\n"
        "    \"skill_gaps\": [{ \"skill\": \"...\", \"advice\": \"...\", \"training_domain\": \"...\" }],\n"
        "    \"company_briefing\": {\n"
        "      \"mission_vision\": \"Mission et vision synthétiques de l'entreprise\",\n"
        "      \"flash_info\": [\"Fait clé 1 à placer en entretien\", \"Fait clé 2\"],\n"
        "      \"recommended_posture\": \"Posture recommandée en entretien\",\n"
        "      \"elevator_pitch\": {\n"
        "        \"who_they_are\": \"Mentionne OBLIGATOIREMENT le nom exact de l'entreprise en 2 puces courtes (PAS de long paragraphe) : • Son produit : ... \\n• Ses clients / marché : ...\",\n"
        "        \"main_challenge\": \"Leur défi #1 du moment (1-2 phrases courtes)\",\n"
        "        \"why_now\": \"Pourquoi ils recrutent CE poste maintenant (1-2 phrases courtes)\"\n"
        "      },\n"
        "      \"icebreaker\": \"Phrase d'accroche prête à dire en entretien citant un vrai détail de l'offre\",\n"
        "      \"questions_to_ask\": [\n"
        "        { \"tag\": \"Tech\", \"question\": \"Question intelligente à poser AU recruteur ?\", \"why_it_wins\": \"Pourquoi cette question marque des points\" },\n"
        "        { \"tag\": \"Produit\", \"question\": \"Question produit/impact ?\", \"why_it_wins\": \"Pourquoi elle marque des points\" },\n"
        "        { \"tag\": \"Culture\", \"question\": \"Question culture/équipe ?\", \"why_it_wins\": \"Pourquoi elle marque des points\" }\n"
        "      ],\n"
        "      \"questions_by_recruiter\": [\n"
        "        { \"tag\": \"Tech\", \"question\": \"Question clé que le recruteur va VOUS poser ?\", \"what_they_expect\": \"Ce qu'ils cherchent à évaluer\" },\n"
        "        { \"tag\": \"Expérience\", \"question\": \"Question sur un projet concret ?\", \"what_they_expect\": \"Ce qu'ils cherchent à évaluer\" },\n"
        "        { \"tag\": \"Culture\", \"question\": \"Question motivation / fit ?\", \"what_they_expect\": \"Ce qu'ils cherchent à évaluer\" }\n"
        "      ]\n"
        "    },\n"
        "    \"salary_strategy\": \"...\",\n"
        "    \"salary_strategy_data\": {\n"
        "      \"min\": 35,\n"
        "      \"max\": 50,\n"
        "      \"unit\": \"k " + currency + "\",\n"
        "      \"negotiation_power_pct\": 78,\n"
        "      \"roadmap\": [{ \"title\": \"Expertise de niche\", \"badge\": \"ANALYSE TACTIQUE\", \"tactic\": \"Argument basé sur les vraies compétences du candidat\" }]\n"
        "    },\n"
        "    \"culture_fit\": {\n"
        "      \"score_pct\": 88,\n"
        "      \"label\": \"Excellente Compatibilité\",\n"
        "      \"explanation\": \"Pourquoi le profil correspond à la culture de l'entreprise\",\n"
        "      \"emotional_intelligence\": \"Maîtrise de la communication et adaptabilité\",\n"
        "      \"expert_posture_advice\": \"Conseil de posture experte concret\"\n"
        "    },\n"
        "    \"negotiation_scripts\": [\"...\"],\n"
        "    \"interview_questions\": [\n"
        "      { \"type\": \"Technique\", \"question\": \"...\", \"tip\": \"...\" },\n"
        "      { \"type\": \"Comportementale\", \"question\": \"...\", \"tip\": \"...\" },\n"
        "      { \"type\": \"Situationnelle\", \"question\": \"...\", \"tip\": \"...\" }\n"
        "    ],\n"
        "    \"quiz_questions\": [\n"
        "      { \"question\": \"Question technique ou situationnelle courte ?\", \"options\": [\"Choix A\", \"Choix B\", \"Choix C\", \"Choix D\"], \"correct_index\": 0, \"explanation\": \"Explication concise\" }\n"
        "    ]\n"
        "  }\n"
        "}"
    )

    user_content = (
        f"CV ORIGINAL :\n{cv_text_before[:5500]}\n\n"
        f"OFFRE ANALYSÉE :\n{jd_text[:3500]}\n\n"
        f"RÉPONSES Q&A DU CANDIDAT (vérités confirmées) :\n{json.dumps(qa_list, ensure_ascii=False)[:1500]}"
    )

    client = AIClient()
    ok, raw, provider, err = client.complete_with_fallback(
        system_prompt=system_prompt,
        user_content=user_content,
        chain=['groq_70b', 'gemini', 'groq_8b', 'openrouter'],
        temperature=0.25,
        json_mode=True,
        timeout=TIMEOUT_TRANSLATE,
    )
    if not ok:
        return {'success': False, 'error': err}

    parsed = _extract_json_object(raw)
    if not parsed or not isinstance(parsed.get('diff'), dict):
        return {'success': False, 'error': "La génération du CV Sur Mesure est invalide."}

    try:
        match_after = max(match_before, min(98, int(round(float(parsed.get('match_score_after', match_before + 18))))))
    except Exception:
        match_after = min(98, match_before + 18)

    matched_clean = list(parsed.get('matched_skills') or [])[:20]
    transferable_clean = list(parsed.get('transferable_skills') or [])[:12]
    covered_lower = {str(s).strip().lower() for s in (matched_clean + transferable_clean)}
    missing_clean = [
        s for s in list(parsed.get('missing_skills') or [])[:12]
        if str(s).strip().lower() not in covered_lower
    ]

    heatmap = parsed.get('heatmap') or {}
    raw_missing_hm = list(heatmap.get('missing_must_have') or missing_clean)[:12]
    heatmap_clean = {
        'matched': list(heatmap.get('matched') or matched_clean)[:20],
        'weak_phrases': list(heatmap.get('weak_phrases') or WEAK_PHRASES_FR_EN[:6])[:12],
        'missing_must_have': [
            s for s in raw_missing_hm
            if str(s).strip().lower() not in covered_lower
        ],
    }

    guide_obj = parsed.get('guide') or {}
    # Match real trainings from the Aptus DB for the Plan de Montée en Compétences
    upskilling_plan = _match_real_trainings_for_skills(
        guide_obj.get('skill_gaps') or [{'skill': s, 'advice': ''} for s in missing_clean[:4]]
    )
    guide_obj['skill_upskilling_plan'] = upskilling_plan

    return {
        'success': True,
        'match_score_before': match_before,
        'match_score_after': match_after,
        'matched_skills': matched_clean,
        'transferable_skills': transferable_clean,
        'missing_skills': missing_clean,
        'diff': parsed['diff'],
        'heatmap': heatmap_clean,
        'guide': guide_obj,
        'provider_used': provider,
    }


def _match_real_trainings_for_skills(skill_gaps: List[dict]) -> List[Dict[str, Any]]:
    """Lookup real active Aptus Formation records matching each skill gap."""
    from django.db.models import Q
    from training.models import Formation

    plan = []
    for item in (skill_gaps or [])[:5]:
        skill = str(item.get('skill') or '').strip() if isinstance(item, dict) else str(item).strip()
        advice = str(item.get('advice') or '').strip() if isinstance(item, dict) else ''
        if not skill:
            continue
        f = Formation.objects.select_related('domaine').filter(
            statut=Formation.STATUT_ACTIVE
        ).filter(
            Q(titre__icontains=skill) | Q(description__icontains=skill) | Q(domaine__nom__icontains=skill)
        ).first()
        if f:
            plan.append({
                'skill': skill,
                'available': True,
                'formation_id': f.id_formation,
                'titre': f.titre,
                'domaine': f.domaine.nom if f.domaine else 'Formation Aptus',
                'advice': advice or f"Formation trouvée dans notre catalogue pour maîtriser {skill}.",
            })
        else:
            plan.append({
                'skill': skill,
                'available': False,
                'formation_id': None,
                'titre': f"Auto-formation : {skill}",
                'domaine': '',
                'advice': advice or f"Montrez comment vous avez pratiqué {skill} dans vos projets personnels ou académiques.",
            })
    return plan


def generate_salary_script(
    job_data: dict,
    target_salary: float,
    period: str = 'annual',
    currency: str = 'TND',
    match_score: int = 80,
    key_strengths: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Generate a tailored spoken negotiation dialogue + counter-offer email for the chosen target salary."""
    if not isinstance(job_data, dict):
        return {'success': False, 'error': "Données d'offre manquantes."}

    clean_currency = sanitize_text(currency or job_data.get('currency') or 'TND', 10).upper()
    clean_period = 'mensuel' if str(period).lower().startswith('m') else 'annuel'
    try:
        amount = int(round(float(target_salary)))
    except Exception:
        return {'success': False, 'error': 'Montant cible invalide.'}
    if amount <= 0:
        return {'success': False, 'error': 'Le montant cible doit être positif.'}

    strengths = [sanitize_text(s, 60) for s in (key_strengths or [])[:6] if sanitize_text(s, 60)]
    role_title = sanitize_text(job_data.get('title') or 'ce poste', 120)
    company = sanitize_text(job_data.get('company') or 'votre entreprise', 120)

    system_prompt = (
        "Tu es un coach expert en négociation salariale internationale.\n"
        "Rédige en français un script de négociation prêt à l'emploi autour du montant cible EXACT fourni.\n"
        "RÈGLES STRICTES :\n"
        f"1. Utilise le montant EXACT : {amount} {clean_currency} ({clean_period}).\n"
        "2. Cite au moins 1 compétence/force réelle fournie dans `KEY_STRENGTHS`.\n"
        "3. Reste courtois, confiant, factuel et zéro cliché.\n"
        "4. Renvoie UNIQUEMENT ce JSON strict :\n"
        "{\n"
        "  \"spoken_script\": \"Dialogue oral prêt à dire en entretien (4 à 6 phrases)\",\n"
        "  \"counter_offer_email\": { \"subject\": \"...\", \"body\": \"Email de contre-offre poli et ferme (120-160 mots)\" }\n"
        "}"
    )
    user_content = (
        f"POSTE : {role_title} @ {company}\n"
        f"MONTANT CIBLE : {amount} {clean_currency} ({clean_period})\n"
        f"SCORE DE MATCH CV : {match_score}%\n"
        f"KEY_STRENGTHS : {', '.join(strengths) if strengths else 'Maîtrise technique alignée avec le poste'}"
    )

    client = AIClient()
    ok, raw, provider, err = client.complete_with_fallback(
        system_prompt=system_prompt,
        user_content=user_content,
        chain=['groq_70b', 'gemini', 'groq_8b', 'openrouter'],
        temperature=0.35,
        json_mode=True,
        timeout=TIMEOUT_SHORT,
    )
    if not ok:
        return {'success': False, 'error': err}

    parsed = _extract_json_object(raw)
    if not parsed or not parsed.get('spoken_script') or not isinstance(parsed.get('counter_offer_email'), dict):
        return {'success': False, 'error': 'Format de script salarial invalide.'}

    return {
        'success': True,
        'spoken_script': str(parsed['spoken_script']).strip(),
        'counter_offer_email': {
            'subject': str(parsed['counter_offer_email'].get('subject') or '').strip(),
            'body': str(parsed['counter_offer_email'].get('body') or '').strip(),
        },
        'provider_used': provider,
    }


# ── Module 2F: One-Click Tailored Cover Letter & LinkedIn DM ────

def generate_outreach(
    job_data: dict,
    cv_diff: dict,
    company_summary: str = '',
    tone: str = 'direct',
    language: str = 'auto',
) -> Dict[str, Any]:
    if not isinstance(job_data, dict):
        return {'success': False, 'error': "Données d'offre manquantes."}

    clean_tone = tone if tone in ('direct', 'warm', 'executive') else 'direct'
    tone_desc = {
        'direct': 'Direct, concis, orienté résultats et action.',
        'warm': 'Chaleureux, authentique et humain sans familiarité.',
        'executive': 'Exécutif, stratégique, posé et orienté impact business.',
    }[clean_tone]
    lang_rule = (
        "Réponds dans la langue de l'offre d'emploi."
        if not language or language == 'auto'
        else f"Réponds obligatoirement en {'Anglais' if language == 'en' else 'Français'}."
    )

    system_prompt = (
        "Tu es un rédacteur carrière d'élite. Génère une lettre de motivation sur mesure ET un DM LinkedIn recruteur.\n"
        f"TON : {tone_desc}\n"
        f"LANGUE : {lang_rule}\n"
        "RÈGLES STRICTES :\n"
        "1. ZÉRO cliché ('dynamique et motivé', 'vivement intéressé', 'force de proposition').\n"
        "2. Cite AU MOINS 1 détail réel tiré de `company_summary` ET 1 réussite concrète tirée de `cvDiff`.\n"
        "3. `cover_letter.body` : 3 paragraphes courts et spécifiques (180 à 240 mots maximum).\n"
        "4. `linkedin_dm.message` : 3 phrases maximum (rôle ciblé, 1 match concret du CV, CTA léger).\n"
        "5. Renvoie UNIQUEMENT ce JSON strict :\n"
        "{\n"
        "  \"cover_letter\": { \"subject\": \"...\", \"body\": \"...\" },\n"
        "  \"linkedin_dm\": { \"message\": \"...\", \"char_count\": 300 }\n"
        "}"
    )

    user_content = (
        f"OFFRE : {json.dumps(job_data, ensure_ascii=False)[:2500]}\n\n"
        f"COMPANY_SUMMARY : {sanitize_text(company_summary or job_data.get('company_summary', ''), 1200)}\n\n"
        f"CV_DIFF : {json.dumps(cv_diff or {}, ensure_ascii=False)[:3000]}"
    )

    client = AIClient()
    ok, raw, provider, err = client.complete_with_fallback(
        system_prompt=system_prompt,
        user_content=user_content,
        chain=['groq_70b', 'gemini', 'groq_8b', 'openrouter'],
        temperature=0.45,
        json_mode=True,
        timeout=TIMEOUT_SHORT,
    )
    if not ok:
        return {'success': False, 'error': err}

    parsed = _extract_json_object(raw)
    cl = (parsed or {}).get('cover_letter')
    dm = (parsed or {}).get('linkedin_dm')
    if not isinstance(cl, dict) or not isinstance(dm, dict):
        return {'success': False, 'error': 'Format de réponse outreach invalide.'}

    msg = str(dm.get('message') or '').strip()
    return {
        'success': True,
        'cover_letter': {
            'subject': str(cl.get('subject') or '').strip(),
            'body': str(cl.get('body') or '').strip(),
        },
        'linkedin_dm': {
            'message': msg,
            'char_count': len(msg),
        },
        'provider_used': provider,
    }
