import itertools
import json
import logging
import re
import threading
import urllib.error
import urllib.request
from django.conf import settings
from django.db import close_old_connections

logger = logging.getLogger(__name__)

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"
_key_counter = itertools.count()
_counter_lock = threading.Lock()
_resolved_model_cache: str | None = None

_EXCLUDED_MODEL_TOKENS = (
    "whisper",
    "tts",
    "playai",
    "guard",
    "safeguard",
    "orpheus",
    "embed",
    "moderation",
)


def _next_start_index(total_keys: int) -> int:
    """Round-robin start index so requests distribute evenly across configured Groq keys."""
    with _counter_lock:
        return next(_key_counter) % total_keys


def extract_cv_text(file_field, max_chars: int = 12000) -> str:
    """Extract plain text from an uploaded PDF CV using pypdf/PyPDF2."""
    if not file_field:
        return ""
    try:
        path = file_field.path
    except Exception:
        return ""

    try:
        from pypdf import PdfReader
    except ImportError:
        logger.warning("pypdf is not installed; CV PDF text extraction skipped.")
        return ""

    try:
        reader = PdfReader(path)
        chunks = []
        for page in reader.pages:
            text = page.extract_text() or ""
            if text.strip():
                chunks.append(text.strip())
            if sum(len(c) for c in chunks) >= max_chars:
                break
        return "\n".join(chunks)[:max_chars]
    except Exception as exc:
        logger.warning("Failed to extract text from CV %s: %s", path, exc)
        return ""


def _parse_json_content(raw_text: str) -> dict:
    """Parse JSON from model output, tolerating markdown code fences or extra prose."""
    text = (raw_text or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fenced:
        return json.loads(fenced.group(1))

    braces = re.search(r"(\{.*\})", text, flags=re.DOTALL)
    if braces:
        return json.loads(braces.group(1))

    raise ValueError(f"Réponse JSON invalide du modèle : {text[:200]}")


def _discover_groq_models(api_key: str, timeout: int = 15) -> list[str]:
    """Fetch active chat models available for the given Groq API key."""
    req = urllib.request.Request(
        GROQ_MODELS_URL,
        method="GET",
        headers={
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "Aptus-SmartGrading/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    candidates = []
    for item in data.get("data", []):
        model_id = str(item.get("id") or "").strip()
        if not model_id:
            continue
        low = model_id.lower()
        if any(tok in low for tok in _EXCLUDED_MODEL_TOKENS):
            continue
        candidates.append(model_id)

    preferred_order = (
        "llama-3.3-70b",
        "gpt-oss-120b",
        "llama-4",
        "qwen3-32b",
        "llama-3.1-8b-instant",
        "gpt-oss-20b",
        "gemma",
    )

    def _rank(mid: str) -> tuple[int, str]:
        low = mid.lower()
        for i, pref in enumerate(preferred_order):
            if pref in low:
                return (i, mid)
        return (len(preferred_order), mid)

    candidates.sort(key=_rank)
    return candidates


def _post_groq_chat(api_key: str, model: str, messages: list[dict], use_json_mode: bool, timeout: int) -> dict:
    body_dict = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
    }
    if use_json_mode:
        body_dict["response_format"] = {"type": "json_object"}

    payload = json.dumps(body_dict).encode("utf-8")
    req = urllib.request.Request(
        GROQ_API_URL,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "Aptus-SmartGrading/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        content = body["choices"][0]["message"]["content"]
        return _parse_json_content(content)


def _call_groq_with_rotation(messages: list[dict], timeout: int = 30) -> dict:
    """Call Groq Chat Completions API, rotating through configured keys and auto-discovering valid models on 404."""
    global _resolved_model_cache

    keys = getattr(settings, "GROQ_API_KEYS", [])
    if not keys:
        raise RuntimeError("Aucune clé GROQ_API_KEY_1/2/3 configurée dans .env.")

    configured_model = getattr(settings, "GROQ_MODEL", "llama-3.3-70b-versatile")
    model_candidates = []
    for m in [
        _resolved_model_cache,
        configured_model,
        "llama-3.1-8b-instant",
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "qwen/qwen3-32b",
    ]:
        if m and m not in model_candidates:
            model_candidates.append(m)

    start_idx = _next_start_index(len(keys))
    last_error = None
    discovered_once = False

    for offset in range(len(keys)):
        idx = (start_idx + offset) % len(keys)
        api_key = keys[idx]
        model_idx = 0

        while model_idx < len(model_candidates):
            model = model_candidates[model_idx]
            try:
                result = _post_groq_chat(api_key, model, messages, use_json_mode=True, timeout=timeout)
                _resolved_model_cache = model
                return result
            except urllib.error.HTTPError as exc:
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="ignore")
                except Exception:
                    pass
                last_error = f"HTTP {exc.code} (clé #{idx + 1}, modèle {model}): {err_body[:200]}"
                logger.warning("Groq call failed: %s", last_error)

                # If response_format is unsupported by a specific model, retry without it
                if exc.code == 400 and "response_format" in err_body.lower():
                    try:
                        result = _post_groq_chat(api_key, model, messages, use_json_mode=False, timeout=timeout)
                        _resolved_model_cache = model
                        return result
                    except Exception as retry_exc:
                        last_error = f"Erreur retry sans json_mode ({model}): {retry_exc}"

                # On model_not_found (404), auto-discover active models for this key and try next candidate
                if exc.code == 404 or "model_not_found" in err_body.lower():
                    if not discovered_once:
                        discovered_once = True
                        try:
                            live_models = _discover_groq_models(api_key, timeout=15)
                            for lm in live_models:
                                if lm not in model_candidates:
                                    model_candidates.append(lm)
                        except Exception as disc_exc:
                            logger.warning("Groq model discovery failed: %s", disc_exc)
                    model_idx += 1
                    continue

                # Rate limit (429), auth (401/403), or server error -> rotate to next API key
                break
            except Exception as exc:
                last_error = f"Erreur clé #{idx + 1}: {exc}"
                logger.warning("Groq key #%d error (%s), trying next key...", idx + 1, exc)
                break

    raise RuntimeError(f"Toutes les clés Groq ont échoué. Dernière erreur : {last_error}")


def _clamp_score(value, default: int = 50) -> int:
    try:
        num = int(round(float(value)))
        return max(0, min(100, num))
    except (TypeError, ValueError):
        return default


def _clean_bullets(items, limit: int = 4) -> list[str]:
    if not isinstance(items, list):
        return []
    return [str(x).strip() for x in items if str(x).strip()][:limit]


def compute_compatibility_score(candidature) -> int | None:
    """Compute only the compatibility percentage (note) on candidate submission without generating the HR report."""
    offre = candidature.offre
    cv_text = extract_cv_text(candidature.cv_cand)
    reponse = (candidature.reponses_ques or "").strip()

    system_prompt = (
        "Tu es un expert RH technique. Évalue uniquement le pourcentage global de compatibilité (0 à 100) "
        "d'un candidat pour une offre d'emploi à partir de son CV et de sa réponse.\n"
        'Réponds UNIQUEMENT en JSON valide : {"score_global": <entier 0-100>}'
    )

    user_prompt = (
        f"Offre : {offre.titre} | Domaine : {offre.domaine or 'Non précisé'} | "
        f"Expérience : {offre.experience_requise or 'Non précisée'} | "
        f"Compétences : {offre.competences_requises or 'Non précisées'}\n"
        f"Description : {(offre.description or '')[:2000]}\n"
        f"Question : {offre.question or 'Motivation ?'}\n"
        f"Réponse : {reponse or 'Aucune'}\n"
        f"CV : {cv_text[:8000] or 'CV non lisible'}"
    )

    try:
        result = _call_groq_with_rotation(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            timeout=20,
        )
        score = _clamp_score(result.get("score_global"), 50)
        candidature.note = float(score)
        candidature.save(update_fields=["note"])
        return score
    except Exception as exc:
        logger.warning("Score-only evaluation failed for Candidature #%s: %s", candidature.pk, exc)
        return None


def evaluate_candidature(candidature) -> tuple[bool, str]:
    """Evaluate a Candidature (CV + question response) via Groq and persist the report."""
    offre = candidature.offre
    cv_text = extract_cv_text(candidature.cv_cand)
    reponse = (candidature.reponses_ques or "").strip()

    system_prompt = (
        "Tu es un expert RH technique. Évalue objectivement la compatibilité d'un candidat "
        "pour une offre d'emploi à partir de son CV et de sa réponse à la question de sélection. "
        "Réponds UNIQUEMENT en JSON valide avec exactement ces clés :\n"
        "{\n"
        '  "score_global": <entier 0-100>,\n'
        '  "score_cv": <entier 0-100>,\n'
        '  "score_questions": <entier 0-100>,\n'
        '  "avantages": [<2 à 4 points forts précis et concis en français>],\n'
        '  "limites": [<1 à 3 limites ou points d\'attention précis en français>],\n'
        '  "verdict": <"Fortement recommandé" | "À considérer" | "Non retenu">,\n'
        '  "resume": <1 à 2 phrases de synthèse professionnelle en français>\n'
        "}"
    )

    user_prompt = (
        f"=== OFFRE D'EMPLOI ===\n"
        f"Titre : {offre.titre}\n"
        f"Domaine : {offre.domaine or 'Non précisé'}\n"
        f"Expérience requise : {offre.experience_requise or 'Non précisée'}\n"
        f"Compétences requises : {offre.competences_requises or 'Non précisées'}\n"
        f"Description : {(offre.description or '')[:3000]}\n\n"
        f"=== QUESTION DU RECRUTEUR ===\n"
        f"{offre.question or 'Motivation pour ce poste ?'}\n\n"
        f"=== RÉPONSE DU CANDIDAT ===\n"
        f"{reponse or 'Aucune réponse fournie.'}\n\n"
        f"=== CONTENU DU CV ===\n"
        f"{cv_text or 'Texte du CV indisponible (évalue principalement sur la réponse et signale le CV non lisible dans les limites).'}"
    )

    try:
        result = _call_groq_with_rotation([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ])

        score_cv = _clamp_score(result.get("score_cv"), 50)
        score_questions = _clamp_score(result.get("score_questions"), 50)
        score_global = _clamp_score(
            result.get("score_global"),
            round(score_cv * 0.65 + score_questions * 0.35),
        )

        verdict = str(result.get("verdict") or "").strip()
        if verdict not in ("Fortement recommandé", "À considérer", "Non retenu"):
            if score_global >= 75:
                verdict = "Fortement recommandé"
            elif score_global >= 50:
                verdict = "À considérer"
            else:
                verdict = "Non retenu"

        candidature.note = float(score_global)
        candidature.score_cv = score_cv
        candidature.score_questions = score_questions
        candidature.rapport_avantages = _clean_bullets(result.get("avantages"))
        candidature.rapport_limites = _clean_bullets(result.get("limites"))
        candidature.verdict_propose = verdict
        candidature.resume_ia = str(result.get("resume") or "").strip()
        candidature.statut_ia = "termine"
        candidature.save(update_fields=[
            "note",
            "score_cv",
            "score_questions",
            "rapport_avantages",
            "rapport_limites",
            "verdict_propose",
            "resume_ia",
            "statut_ia",
        ])
        return True, ""
    except Exception as exc:
        logger.error("Smart grading failed for Candidature #%s: %s", candidature.pk, exc)
        candidature.statut_ia = "erreur"
        candidature.save(update_fields=["statut_ia"])
        return False, str(exc)


def evaluate_candidature_async(candidature_id: int) -> None:
    """Run smart grading in a background daemon thread so candidate submission stays fast."""
    def _worker():
        close_old_connections()
        try:
            from jobs.models import Candidature
            cand = Candidature.objects.select_related("offre").filter(pk=candidature_id).first()
            if cand:
                evaluate_candidature(cand)
        finally:
            close_old_connections()

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()


def generate_candidate_feedback(candidature) -> tuple[str, list[dict]]:
    """Generate constructive Coach IA feedback + recommended active trainings when a candidature is refused."""
    from training.models import Formation

    offre = candidature.offre
    formations = list(
        Formation.objects.filter(statut="active")
        .select_related("domaine")
        .order_by("-id_formation")[:20]
    )
    formations_map = {f.pk: f for f in formations}
    formations_catalog = "\n".join(
        f"- ID {f.pk}: {f.titre} (Domaine: {f.domaine.nom if f.domaine else 'Général'}, Niveau: {f.niveau})"
        for f in formations
    ) or "Aucune formation disponible."

    cv_text = extract_cv_text(candidature.cv_cand, max_chars=5000)
    limites_txt = ", ".join(candidature.rapport_limites or [])

    system_prompt = (
        "Tu es un Coach Carrière bienveillant. Une candidature vient d'être refusée. "
        "Rédige un feedback constructif et encourageant (2 à 4 phrases maximum, en français) "
        "expliquant concrètement comment le candidat peut progresser pour ce type de poste, "
        "et sélectionne 1 à 2 formations pertinentes parmi le catalogue fourni (par leur ID exact).\n"
        "Réponds UNIQUEMENT en JSON valide :\n"
        "{\n"
        '  "feedback": "<message constructif en français>",\n'
        '  "formations_ids": [<entiers ID parmi le catalogue, ou []>]\n'
        "}"
    )

    user_prompt = (
        f"Offre : {offre.titre} (Compétences : {offre.competences_requises or 'Non précisées'})\n"
        f"Limites déjà identifiées : {limites_txt or 'Non analysées'}\n"
        f"Réponse du candidat : {(candidature.reponses_ques or '')[:800]}\n"
        f"Extrait du CV : {cv_text or 'Non disponible'}\n\n"
        f"=== CATALOGUE DES FORMATIONS APTUS ===\n{formations_catalog}"
    )

    try:
        result = _call_groq_with_rotation(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            timeout=25,
        )
        feedback = str(result.get("feedback") or "").strip()
        raw_ids = result.get("formations_ids") or []
        recommended = []
        if isinstance(raw_ids, list):
            for fid in raw_ids:
                try:
                    fid_int = int(fid)
                except (TypeError, ValueError):
                    continue
                if fid_int in formations_map and all(r["id"] != fid_int for r in recommended):
                    f_obj = formations_map[fid_int]
                    recommended.append({
                        "id": f_obj.pk,
                        "titre": f_obj.titre,
                        "niveau": f_obj.niveau,
                        "domaine": f_obj.domaine.nom if f_obj.domaine else "Formation",
                    })
                if len(recommended) >= 2:
                    break
    except Exception as exc:
        logger.warning("Coach IA feedback generation failed for Candidature #%s: %s", candidature.pk, exc)
        feedback = (
            f"Merci pour votre candidature au poste « {offre.titre} ». "
            "Nous vous encourageons à renforcer vos compétences techniques clés et à détailler "
            "vos réalisations concrètes pour vos prochaines opportunités."
        )
        recommended = []

    candidature.feedback_ia = feedback
    candidature.formations_recommandees = recommended
    candidature.save(update_fields=["feedback_ia", "formations_recommandees"])
    return feedback, recommended


def compare_top_candidates(offre, candidatures: list) -> tuple[bool, dict | str]:
    """Compare up to 3 top candidates for a job offer and recommend who to contact first."""
    if len(candidatures) < 2:
        return False, "Il faut au moins 2 candidatures sur cette offre pour lancer une comparaison IA."

    profiles_txt = []
    cand_lookup = {}
    for c in candidatures[:3]:
        u = c.candidat.utilisateur
        full_name = f"{u.prenom} {u.nom or ''}".strip()
        cand_lookup[c.pk] = {
            "id_candidature": c.pk,
            "nom": full_name,
            "score": int(round(c.note or 0)),
            "statut": c.get_statut_display(),
        }
        cv_excerpt = extract_cv_text(c.cv_cand, max_chars=3000)
        avantages = "; ".join(c.rapport_avantages or [])
        limites = "; ".join(c.rapport_limites or [])
        profiles_txt.append(
            f"--- CANDIDAT ID {c.pk} : {full_name} (Score actuel: {int(round(c.note or 0))}%) ---\n"
            f"Réponse question : {(c.reponses_ques or 'Aucune')[:600]}\n"
            f"Avantages connus : {avantages or 'Non analysés'}\n"
            f"Limites connues : {limites or 'Non analysées'}\n"
            f"Extrait CV : {cv_excerpt or 'CV non lisible'}"
        )

    system_prompt = (
        "Tu es un Directeur Recrutement expert. Compare objectivement ces candidats pour un même poste "
        "et recommande lequel contacter en priorité.\n"
        "Réponds UNIQUEMENT en JSON valide avec exactement ces clés :\n"
        "{\n"
        '  "recommandation_principale": "<Nom du #1 et 2 phrases expliquant pourquoi le contacter en priorité>",\n'
        '  "synthese_comparative": "<2 phrases comparant les forces et écarts entre ces profils>",\n'
        '  "classement": [\n'
        '    {\n'
        '      "id_candidature": <entier ID exact>,\n'
        '      "rang": <1, 2 ou 3>,\n'
        '      "atout_cle": "<1 phrase sur son principal avantage comparatif>",\n'
        '      "point_vigilance": "<1 phrase sur son principal point de vigilance>"\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    user_prompt = (
        f"=== OFFRE D'EMPLOI : {offre.titre} ===\n"
        f"Domaine : {offre.domaine or 'Non précisé'} | Expérience : {offre.experience_requise or 'Non précisée'}\n"
        f"Compétences requises : {offre.competences_requises or 'Non précisées'}\n"
        f"Description : {(offre.description or '')[:1500]}\n\n"
        f"=== PROFILS À COMPARER ===\n" + "\n\n".join(profiles_txt)
    )

    try:
        result = _call_groq_with_rotation(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            timeout=30,
        )
        classement = []
        for idx, item in enumerate(result.get("classement") or [], start=1):
            try:
                cid = int(item.get("id_candidature"))
            except (TypeError, ValueError):
                continue
            base = cand_lookup.get(cid)
            if not base:
                continue
            classement.append({
                "id_candidature": cid,
                "nom": base["nom"],
                "score": base["score"],
                "statut": base["statut"],
                "rang": int(item.get("rang") or idx),
                "atout_cle": str(item.get("atout_cle") or "").strip(),
                "point_vigilance": str(item.get("point_vigilance") or "").strip(),
            })

        classement.sort(key=lambda x: x["rang"])
        return True, {
            "offre_titre": offre.titre,
            "recommandation_principale": str(result.get("recommandation_principale") or "").strip(),
            "synthese_comparative": str(result.get("synthese_comparative") or "").strip(),
            "classement": classement,
        }
    except Exception as exc:
        logger.error("Top 3 comparison failed for Offre #%s: %s", offre.pk, exc)
        return False, str(exc)
