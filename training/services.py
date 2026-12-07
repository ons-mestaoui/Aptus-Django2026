"""
Logique métier du module formation (équivalent des controllers PHP, sans IA).

Un seul endroit pour :
  - la règle de progression hybride (cas A / B / C) -> sync_progress()
  - la fin de formation (badge + notifications)      -> on_completed()
  - l'annulation d'une formation                      -> cancel_formation()
  - l'arbre des prérequis / parcours d'apprentissage  -> build_skill_tree(), learning_path()
"""
from django.db import transaction
from django.urls import reverse

from .text_filters import plain_text
from .models import (
    Formation, Inscription, Chapitre, ChapitreVu, BadgeFormation, NotificationFormation,
)


# ───────────────────────── Progression ─────────────────────────

def compute_progress(inscription):
    """
    Règle de progression hybride (port de InscriptionController::getMyFormationsPageData) :

      CAS A : la formation a des chapitres ET l'apprenant en a validé au moins un
              -> progression = chapitres vus / total chapitres
      CAS B : la formation a des chapitres mais aucun n'a été validé
              -> on conserve l'ancienne valeur, plafonnée à 99 % (100 % impossible sans chapitres)
      CAS C : aucun chapitre configuré par le tuteur -> 0 % (rien à apprendre pour l'instant)
    """
    total = Chapitre.objects.filter(formation_id=inscription.formation_id).count()
    if total == 0:
        return 0
    seen = ChapitreVu.objects.filter(
        inscription=inscription, chapitre__formation_id=inscription.formation_id
    ).count()
    if seen > 0:
        return min(100, round(seen * 100 / total))
    return min(99, max(0, inscription.progression or 0))


def sync_progress(inscription):
    """Recalcule et enregistre la progression ; déclenche la fin de formation si 100 % atteint."""
    if inscription.is_cancelled:
        return inscription.progression
    old = inscription.progression or 0
    new = compute_progress(inscription)
    if new != old or inscription.statut != _statut_for(new):
        inscription.progression = new
        inscription.save()
        if old < 100 <= new:
            on_completed(inscription)
    return inscription.progression


def _statut_for(progression):
    if progression >= 100:
        return 'Terminée'
    return 'En cours' if progression > 0 else 'En attente'


@transaction.atomic
def mark_chapter_viewed(inscription, chapitre):
    ChapitreVu.objects.get_or_create(inscription=inscription, chapitre=chapitre)
    return sync_progress(inscription)


def viewed_chapter_ids(inscription):
    if not inscription:
        return set()
    return set(inscription.chapitres_vus.values_list('chapitre_id', flat=True))


def on_completed(inscription):
    """Fin de formation : badge de niveau + notification + déblocage des formations suivantes."""
    formation = inscription.formation
    user = inscription.candidat.utilisateur

    badge, _ = BadgeFormation.objects.get_or_create(
        utilisateur=user, formation=formation, defaults={'niveau': formation.niveau}
    )
    NotificationFormation.notify(
        user,
        "Formation terminée 🎓",
        f"Félicitations ! Vous avez terminé « {formation.titre} » et obtenu le badge {badge.nom}. "
        "Votre certificat est disponible.",
        lien=reverse('training:formation_certificat', args=[formation.pk]),
        type='success',
    )
    for suivante in formation.formations_suivantes.filter(statut=Formation.STATUT_ACTIVE):
        NotificationFormation.notify(
            user,
            "Nouvelle formation débloquée 🔓",
            f"« {suivante.titre} » est maintenant accessible grâce à la validation de « {formation.titre} ».",
            lien=reverse('training:formation_detail', args=[suivante.pk]),
            type='info',
        )


# ───────────────────────── Annulation ─────────────────────────

@transaction.atomic
def cancel_formation(formation):
    """Annule la formation et ses inscriptions en cours (les formations déjà terminées restent valides)."""
    formation.statut = Formation.STATUT_ANNULEE
    formation.save(update_fields=['statut'])
    inscriptions = list(
        formation.inscriptions.select_related('candidat__utilisateur').exclude(statut='Terminée')
    )
    for insc in inscriptions:
        insc.statut = Inscription.STATUT_ANNULEE
        insc.save()
        NotificationFormation.notify(
            insc.candidat.utilisateur,
            "Formation annulée",
            f"La formation « {formation.titre} » a été annulée par l'administration.",
            lien=reverse('training:formation_my'),
            type='danger',
        )
    return len(inscriptions)


# ───────────────────────── Prérequis / parcours ─────────────────────────

def progress_map(user):
    """{id_formation: progression} pour un candidat (vide pour les autres rôles)."""
    if not user or user.role != 'Candidat':
        return {}
    return dict(
        Inscription.objects.filter(candidat__utilisateur=user)
        .exclude(statut=Inscription.STATUT_ANNULEE)
        .values_list('formation_id', 'progression')
    )


def _node_state(formation, progress, tracked):
    own = progress.get(formation.pk)
    if own is not None and own >= 100:
        return 'done'
    if tracked and formation.prerequis_id:
        parent = progress.get(formation.prerequis_id, 0)
        if parent < 100:
            return 'locked'
    if own is not None and own > 0:
        return 'ongoing'
    return 'unlocked'


def build_skill_tree(user=None):
    """
    Arbre complet des parcours (récursif, à tous les niveaux — le PHP s'arrêtait aux enfants directs).
    Retourne {'roots': [...], 'total': n, 'done': n, 'percent': n, 'tracked': bool}.
    """
    formations = list(
        Formation.objects.filter(statut=Formation.STATUT_ACTIVE)
        .select_related('domaine', 'tuteur', 'prerequis')
    )
    by_id = {f.pk: f for f in formations}
    children = {}
    for f in formations:
        if f.prerequis_id in by_id:
            children.setdefault(f.prerequis_id, []).append(f)

    progress = progress_map(user)
    tracked = bool(user and user.role == 'Candidat')
    visited = set()

    def make_node(f, depth=0):
        visited.add(f.pk)
        kids = [make_node(c, depth + 1) for c in sorted(children.get(f.pk, []), key=lambda x: x.titre.lower())
                if c.pk not in visited]
        return {
            'formation': f,
            'state': _node_state(f, progress, tracked),
            'progression': progress.get(f.pk, 0),
            'enrolled': f.pk in progress,
            'children': kids,
            'depth': depth,
        }

    roots = [f for f in formations if f.prerequis_id not in by_id]
    roots.sort(key=lambda x: x.titre.lower())
    nodes = [make_node(r) for r in roots]

    done = sum(1 for f in formations if progress.get(f.pk, 0) >= 100)
    total = len(formations)
    return {
        'roots': nodes,
        'total': total,
        'done': done,
        'percent': round(done * 100 / total) if total else 0,
        'tracked': tracked,
        'with_paths': sum(1 for n in nodes if n['children']),
    }


def learning_path(formation, user=None):
    """Parcours linéaire racine -> formation cible (prérequis successifs) avec l'état de chaque étape."""
    progress = progress_map(user)
    tracked = bool(user and user.role == 'Candidat')
    steps = []
    for f in formation.prerequis_chain() + [formation]:
        steps.append({
            'formation': f,
            'state': _node_state(f, progress, tracked),
            'progression': progress.get(f.pk, 0),
            'is_target': f.pk == formation.pk,
        })
    done = sum(1 for s in steps if s['state'] == 'done')
    return {
        'steps': steps,
        'done': done,
        'total': len(steps),
        'percent': round(done * 100 / len(steps)) if steps else 0,
        'tracked': tracked,
    }


def missing_prerequisite(formation, candidat):
    """Retourne le prérequis non validé (ou None si l'accès est autorisé)."""
    prereq = formation.prerequis
    if not prereq:
        return None
    insc = Inscription.objects.filter(candidat=candidat, formation=prereq).first()
    if insc and insc.progression >= 100:
        return None
    return prereq


def skill_graph_data(user=None, target=None):
    """
    Données de la « Neural Map » (graphe force-directed, équivalent de get_skill_tree_data du PHP).
    nodes : une formation active = un neurone ; links : prérequis -> formation.
    Si `target` est fourni, les neurones de son parcours sont marqués `inPath`.
    """

    formations = list(
        Formation.objects.filter(statut=Formation.STATUT_ACTIVE).select_related('domaine', 'prerequis')
    )
    ids = {f.pk for f in formations}
    progress = progress_map(user)
    tracked = bool(user and user.role == 'Candidat')
    path_ids = {f.pk for f in target.prerequis_chain()} | {target.pk} if target else set()

    nodes, links = [], []
    for f in formations:
        state = _node_state(f, progress, tracked)
        nodes.append({
            'id': str(f.pk),
            'name': f.titre,
            'domaine': f.domaine.nom if f.domaine_id else 'Général',
            'niveau': f.niveau,
            'description': (plain_text(f.description).strip()[:110] + '…') if f.description else '',
            'color': '#0ea5e9',
            'state': state,
            'isDone': state == 'done',
            'isUnlocked': state != 'locked',
            'progression': progress.get(f.pk, 0),
            'inPath': f.pk in path_ids,
            'url': reverse('training:formation_detail', args=[f.pk]),
            'pathUrl': reverse('training:skill_tree_formation', args=[f.pk]),
        })
        if f.prerequis_id in ids:
            links.append({'source': str(f.prerequis_id), 'target': str(f.pk)})
    return {'nodes': nodes, 'links': links, 'tracked': tracked, 'hasTarget': bool(target)}
