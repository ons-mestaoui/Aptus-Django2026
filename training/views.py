from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.auth_helpers import get_current_user, admin_required
from accounts.models import Candidat
from .forms import FormationForm, ChapitreForm, DomaineForm
from .models import (
    Formation, Inscription, Domaine, Chapitre, BadgeFormation, NotificationFormation,
)
from . import services

PER_PAGE = 6


# ───────────────────────── Helpers ─────────────────────────

def _can_manage(user, formation):
    """Admin, ou tuteur référent de la formation."""
    if not user:
        return False
    if user.role == 'Admin':
        return True
    return user.role == 'Tuteur' and formation.tuteur_id == user.pk


def _tutor_home(user):
    """Un tuteur n'a pas accès aux vues candidat (catalogue, fiche, parcours) : il est renvoyé vers son espace."""
    if user and user.role == 'Tuteur':
        return redirect('training:formation_my')
    return None


def _login_redirect(request, message="Veuillez vous connecter pour continuer."):
    messages.warning(request, message)
    return redirect('login')


# ───────────────────────── Catalogue ─────────────────────────

def formation_list(request):
    tutor_redirect = _tutor_home(get_current_user(request))
    if tutor_redirect:
        return tutor_redirect
    domaine_id = (request.GET.get('domaine') or '').strip()
    niveau = (request.GET.get('niveau') or '').strip()
    query = (request.GET.get('q') or '').strip()
    sort = (request.GET.get('sort') or 'date_asc').strip()

    formations = Formation.objects.select_related('tuteur', 'prerequis', 'domaine').filter(
        statut=Formation.STATUT_ACTIVE
    )

    # Règle métier : masquage automatique 48h après la date de fin
    limit_time = timezone.now() - timedelta(hours=48)
    formations = formations.exclude(date_fin__isnull=False, date_fin__lt=limit_time)

    if domaine_id.isdigit():
        formations = formations.filter(domaine_id=int(domaine_id))
    else:
        domaine_id = ''
    if niveau:
        formations = formations.filter(niveau__iexact=niveau)
    if query:
        formations = formations.filter(Q(titre__icontains=query) | Q(description__icontains=query))

    # Filtrage intelligent par compétences suggérées depuis l'Audit IA / CV Sur Mesure
    suggested_mode = request.GET.get('suggested') == '1'
    competences_param = (request.GET.get('competences') or '').strip()
    suggested_skills = [c.strip() for c in competences_param.split(',') if c.strip()]
    if suggested_skills:
        skill_q = Q()
        for sk in suggested_skills:
            skill_q |= Q(titre__icontains=sk) | Q(description__icontains=sk) | Q(domaine__nom__icontains=sk)
        formations = formations.filter(skill_q).distinct()

    fmt = (request.GET.get('format') or '').strip()
    if fmt == 'online':
        formations = formations.filter(is_online=True)
    elif fmt == 'presentiel':
        formations = formations.filter(is_online=False)
    else:
        fmt = ''

    ordering = {
        'date_asc': ('date_formation', 'id_formation'),
        'date_desc': ('-date_formation', '-id_formation'),
        'titre_asc': ('titre',),
        'recent': ('-id_formation',),
    }
    sort = sort if sort in ordering else 'date_asc'
    formations = formations.order_by(*ordering[sort])

    total_count = formations.count()
    page_obj = Paginator(formations, PER_PAGE).get_page(request.GET.get('page'))

    domaines = Domaine.objects.annotate(
        nb=Count('formations', filter=Q(formations__statut=Formation.STATUT_ACTIVE))
    ).filter(nb__gt=0).order_by('nom')

    user = get_current_user(request)
    enrolled_ids = []
    if user and user.role == 'Candidat':
        enrolled_ids = list(
            Inscription.objects.filter(candidat__utilisateur=user)
            .exclude(statut=Inscription.STATUT_ANNULEE).values_list('formation_id', flat=True)
        )

    params = request.GET.copy()
    params.pop('page', None)

    return render(request, 'training/formation_list.html', {
        'formations': page_obj,
        'page_obj': page_obj,
        'domaines': domaines,
        'niveaux': [c[0] for c in Formation.NIVEAU_CHOICES],
        'selected_domaine': domaine_id,
        'selected_niveau': niveau,
        'selected_sort': sort,
        'selected_format': fmt,
        'query': query,
        'total_count': total_count,
        'enrolled_ids': enrolled_ids,
        'querystring': params.urlencode(),
        'suggested_mode': suggested_mode and bool(suggested_skills),
        'suggested_skills': suggested_skills,
    })


def formation_detail(request, pk):
    formation = get_object_or_404(Formation.objects.select_related('tuteur', 'domaine', 'prerequis'), pk=pk)
    user = get_current_user(request)
    tutor_redirect = _tutor_home(user)
    if tutor_redirect:
        return tutor_redirect
    inscription = None
    prereq_manquant = None
    if user and user.role == 'Candidat':
        inscription = Inscription.objects.filter(candidat__utilisateur=user, formation=formation).first()
        if inscription is None:
            candidat = Candidat.objects.filter(utilisateur=user).first()
            if candidat:
                prereq_manquant = services.missing_prerequisite(formation, candidat)
            elif formation.prerequis:
                prereq_manquant = formation.prerequis
        elif not inscription.is_cancelled:
            services.sync_progress(inscription)

    return render(request, 'training/formation_detail.html', {
        'formation': formation,
        'nb_inscrits': formation.inscriptions.exclude(statut=Inscription.STATUT_ANNULEE).count(),
        'nb_chapitres': formation.chapitres.count(),
        'is_enrolled': bool(inscription and not inscription.is_cancelled),
        'user_progression': inscription.progression if inscription else 0,
        'prereq_manquant': prereq_manquant,
        'parcours': services.learning_path(formation, user) if formation.prerequis_id else None,
        'suites': formation.formations_suivantes.filter(statut=Formation.STATUT_ACTIVE).select_related('domaine'),
        'can_manage': _can_manage(user, formation),
    })


# ───────────────────────── Inscription ─────────────────────────

@require_POST
def formation_sinscrire(request, pk):
    formation = get_object_or_404(Formation, pk=pk)
    user = get_current_user(request)
    if not user:
        return _login_redirect(request, "Veuillez vous connecter pour vous inscrire à cette formation.")

    if user.role != 'Candidat':
        messages.warning(request, "L'inscription aux formations est réservée aux candidats.")
        return redirect('training:formation_detail', pk=formation.pk)

    if formation.is_cancelled:
        messages.error(request, "Cette formation a été annulée : les inscriptions sont fermées.")
        return redirect('training:formation_detail', pk=formation.pk)

    candidat, _ = Candidat.objects.get_or_create(utilisateur=user)

    # Règle Métier Prérequis : le prérequis doit être validé à 100 %
    manquant = services.missing_prerequisite(formation, candidat)
    if manquant:
        messages.error(
            request,
            f"Prérequis requis : vous devez d'abord valider à 100% la formation « {manquant.titre} » avant de vous inscrire."
        )
        return redirect('training:formation_detail', pk=formation.pk)

    insc, created = Inscription.objects.get_or_create(
        candidat=candidat,
        formation=formation,
        defaults={'statut': 'En attente', 'progression': 0}
    )
    if created:
        NotificationFormation.notify(
            user, "Inscription confirmée",
            f"Vous êtes inscrit à « {formation.titre} ». Bon apprentissage !",
            lien=reverse('training:formation_viewer', args=[formation.pk]), type='success',
        )
        messages.success(request, f"Félicitations ! Vous êtes inscrit à la formation « {formation.titre} ». Bienvenue dans votre espace cours !")
    else:
        messages.info(request, f"Vous participez déjà à la formation « {formation.titre} ». Accès direct au cours.")

    return redirect('training:formation_viewer', pk=formation.pk)


@require_POST
def formation_desinscrire(request, pk):
    user = get_current_user(request)
    if not user:
        return _login_redirect(request)
    insc = get_object_or_404(Inscription, pk=pk, candidat__utilisateur=user)

    # Contrainte Métier 1 : bloquer si la formation a déjà commencé
    if insc.formation.date_formation and insc.formation.date_formation <= timezone.now():
        messages.error(request, "Impossible de se désinscrire : la session de formation a déjà débuté ou est passée.")
        return redirect('training:formation_my')

    # Contrainte Métier 2 : bloquer si la formation est terminée
    if insc.statut == 'Terminée' or insc.progression >= 100:
        messages.error(request, "Impossible de se désinscrire d'un programme de formation déjà validé et terminé.")
        return redirect('training:formation_my')

    insc.delete()
    messages.success(request, "Vous vous êtes désinscrit de la formation avec succès.")
    return redirect('training:formation_my')


# ───────────────────────── Mes formations ─────────────────────────

def formation_my(request):
    user = get_current_user(request)
    if not user:
        return redirect('login')

    if user.role == 'Tuteur':
        formations_tuteur = (
            Formation.objects.filter(tuteur=user).select_related('domaine')
            .annotate(
                nb_inscrits=Count('inscriptions', filter=~Q(inscriptions__statut=Inscription.STATUT_ANNULEE), distinct=True),
                nb_chapitres=Count('chapitres', distinct=True),
            )
            .order_by('-id_formation')
        )
        # Espace formateur : dépôt des cours + calendrier de ses formations (rien d'autre)
        events = []
        for f in formations_tuteur:
            if not f.date_formation:
                continue
            start = timezone.localtime(f.date_formation) if timezone.is_aware(f.date_formation) else f.date_formation
            end_raw = f.date_fin or f.date_formation
            end = timezone.localtime(end_raw) if timezone.is_aware(end_raw) else end_raw
            events.append({
                'id': f.pk,
                'titre': f.titre,
                'start': start.isoformat(),
                'end': end.isoformat(),
                'heure': start.strftime('%H:%M'),
                'online': bool(f.is_online),
                'visio': f.lien_api_room if f.is_online and f.lien_api_room else '',
                'annulee': f.is_cancelled,
                'gerer': reverse('training:formation_gerer', args=[f.pk]),
            })
        return render(request, 'training/tuteur_espace.html', {
            'formations_tuteur': formations_tuteur,
            'events': events,
        })

    if user.role == 'Candidat':
        inscriptions = list(
            Inscription.objects.filter(candidat__utilisateur=user)
            .select_related('formation__tuteur', 'formation__domaine', 'candidat__utilisateur')
            .order_by('-date_inscription')
        )
    else:
        inscriptions = list(
            Inscription.objects.select_related('formation__tuteur', 'formation__domaine', 'candidat__utilisateur')
            .order_by('-date_inscription')
        )

    # Progression recalculée par la règle unique (chapitres vus)
    for insc in inscriptions:
        services.sync_progress(insc)

    actives = [i for i in inscriptions if not i.is_cancelled]
    total_cours = len(actives)
    completed = sum(1 for i in actives if i.progression >= 100)
    en_cours = sum(1 for i in actives if 0 < i.progression < 100)
    en_attente = sum(1 for i in actives if i.progression == 0)
    annulees = len(inscriptions) - total_cours
    global_progress = round(sum(i.progression for i in actives) / total_cours) if total_cours else 0

    badges = BadgeFormation.objects.filter(utilisateur=user).select_related('formation') if user.role == 'Candidat' else []

    return render(request, 'training/formation_my.html', {
        'is_tuteur_view': False,
        'inscriptions': inscriptions,
        'total_cours': total_cours,
        'completed_cours': completed,
        'en_cours_cours': en_cours,
        'en_attente_cours': en_attente,
        'annulees_cours': annulees,
        'global_progress': global_progress,
        'is_candidat_view': user.role == 'Candidat',
        'badges': badges,
        'now': timezone.now(),
    })


# ───────────────────────── Visionneuse de cours ─────────────────────────

def formation_viewer(request, pk):
    formation = get_object_or_404(Formation.objects.select_related('tuteur', 'domaine'), pk=pk)
    user = get_current_user(request)
    if not user:
        return _login_redirect(request, "Veuillez vous connecter pour accéder à ce cours.")

    inscription = None
    can_manage = _can_manage(user, formation)

    if user.role == 'Candidat':
        candidat, _ = Candidat.objects.get_or_create(utilisateur=user)
        inscription = Inscription.objects.filter(candidat=candidat, formation=formation).first()
        if not inscription:
            messages.warning(request, f"Vous devez d'abord vous inscrire à la formation « {formation.titre} » pour y accéder.")
            return redirect('training:formation_detail', pk=formation.pk)
    elif not can_manage:
        messages.warning(request, "Vous n'avez pas accès au contenu de ce cours.")
        return redirect('training:formation_detail', pk=formation.pk)

    chapitres = list(formation.chapitres.all())
    locked = bool(inscription and not formation.has_started)
    read_only = bool(inscription is None or formation.is_cancelled or (inscription and inscription.is_cancelled))

    if request.method == 'POST':
        if not inscription or read_only or locked:
            messages.error(request, "Action impossible pour le moment.")
            return redirect('training:formation_viewer', pk=formation.pk)
        chapitre = get_object_or_404(Chapitre, pk=request.POST.get('chapitre_id') or 0, formation=formation)
        before = inscription.progression
        progression = services.mark_chapter_viewed(inscription, chapitre)
        if before < 100 <= progression:
            messages.success(request, "Félicitations ! Vous avez validé tous les chapitres : formation terminée, votre certificat est disponible !")
        else:
            messages.success(request, f"Chapitre « {chapitre.titre} » validé ({progression}% de progression).")
        # chapitre suivant
        ids = [c.pk for c in chapitres]
        idx = ids.index(chapitre.pk)
        target = ids[idx + 1] if idx + 1 < len(ids) else chapitre.pk
        return redirect(f"{request.path}?chapitre={target}")

    if inscription and not read_only:
        services.sync_progress(inscription)
    vus = services.viewed_chapter_ids(inscription)

    chapitre_actif = None
    wanted = request.GET.get('chapitre')
    if wanted and wanted.isdigit():
        chapitre_actif = next((c for c in chapitres if c.pk == int(wanted)), None)
    if chapitre_actif is None and chapitres:
        chapitre_actif = next((c for c in chapitres if c.pk not in vus), chapitres[0])

    chapter_rows = [
        {'obj': c, 'num': i, 'is_done': c.pk in vus, 'is_active': bool(chapitre_actif and c.pk == chapitre_actif.pk)}
        for i, c in enumerate(chapitres, start=1)
    ]
    progression = inscription.progression if inscription else 0

    return render(request, 'training/formation_viewer.html', {
        'formation': formation,
        'inscription': inscription,
        'current_progression': progression,
        'chapters': chapter_rows,
        'total_chapters': len(chapitres),
        'viewed_count': len(vus),
        'chapitre_actif': chapitre_actif,
        'actif_is_done': bool(chapitre_actif and chapitre_actif.pk in vus),
        'is_completed': progression >= 100,
        'locked': locked,
        'read_only': read_only,
        'can_manage': can_manage,
    })


# ───────────────────────── Certificat ─────────────────────────

def formation_certificat(request, pk):
    formation = get_object_or_404(Formation.objects.select_related('tuteur', 'domaine'), pk=pk)
    user = get_current_user(request)
    if not user:
        return _login_redirect(request)
    if user.role == 'Admin':
        inscription = formation.inscriptions.filter(progression__gte=100).select_related('candidat__utilisateur').first()
    else:
        inscription = Inscription.objects.filter(
            candidat__utilisateur=user, formation=formation
        ).select_related('candidat__utilisateur').first()
        if inscription:
            services.sync_progress(inscription)
    if not inscription or inscription.progression < 100:
        messages.warning(request, "Le certificat est disponible uniquement après validation à 100 % de la formation.")
        return redirect('training:formation_detail', pk=formation.pk)

    apprenant = inscription.candidat.utilisateur
    badge = BadgeFormation.objects.filter(utilisateur=apprenant, formation=formation).first()
    return render(request, 'training/formation_certificat.html', {
        'formation': formation,
        'inscription': inscription,
        'apprenant': apprenant,
        'badge': badge,
        'numero': f"APT-{formation.pk:04d}-{inscription.pk:05d}",
        'date_emission': (badge.date_obtention if badge else timezone.now()),
    })


# ───────────────────────── Parcours / Skill Tree ─────────────────────────

def skill_tree(request, pk=None):
    user = get_current_user(request)
    tutor_redirect = _tutor_home(user)
    if tutor_redirect:
        return tutor_redirect
    tree = services.build_skill_tree(user)
    cible = None
    parcours = None
    if pk:
        cible = get_object_or_404(Formation.objects.select_related('domaine'), pk=pk, statut=Formation.STATUT_ACTIVE)
        parcours = services.learning_path(cible, user)
    return render(request, 'training/skill_tree.html', {
        'tree': tree,
        'cible': cible,
        'parcours': parcours,
        'graph_data': services.skill_graph_data(user, cible),
    })


# ───────────────────────── Espace tuteur : gestion du contenu ─────────────────────────

def formation_gerer(request, pk):
    formation = get_object_or_404(Formation.objects.select_related('domaine', 'tuteur'), pk=pk)
    user = get_current_user(request)
    if not user:
        return _login_redirect(request)
    if not _can_manage(user, formation):
        messages.error(request, "Accès refusé : vous n'êtes pas le tuteur référent de cette formation.")
        return redirect('training:formation_my')

    edit_id = request.GET.get('edit') or request.POST.get('chapitre_id')
    instance = None
    if edit_id and str(edit_id).isdigit():
        instance = formation.chapitres.filter(pk=int(edit_id)).first()

    if request.method == 'POST':
        form = ChapitreForm(request.POST, request.FILES, instance=instance)
        if form.is_valid():
            chapitre = form.save(commit=False)
            chapitre.formation = formation
            if instance is None:
                last = formation.chapitres.order_by('-ordre').first()
                chapitre.ordre = (last.ordre + 1) if last else 1
            chapitre.save()
            messages.success(request, "Chapitre enregistré." if instance is None else "Chapitre mis à jour.")
            return redirect('training:formation_gerer', pk=formation.pk)
        messages.error(request, "Le chapitre n'a pas été enregistré : corrigez les erreurs ci-dessous.")
    else:
        form = ChapitreForm(instance=instance)

    inscriptions = list(
        formation.inscriptions.select_related('candidat__utilisateur').order_by('candidat__utilisateur__nom')
    )
    for insc in inscriptions:
        services.sync_progress(insc)
    actives = [i for i in inscriptions if not i.is_cancelled]
    terminees = sum(1 for i in actives if i.progression >= 100)

    return render(request, 'training/formation_gerer.html', {
        'formation': formation,
        'chapitres': formation.chapitres.all(),
        'inscriptions': inscriptions,
        'stats': {
            'inscrits': len(actives),
            'terminees': terminees,
            'taux': round(terminees * 100 / len(actives)) if actives else 0,
            'chapitres': formation.chapitres.count(),
        },
        'form': form,
        'edit_instance': instance,
        'is_tuteur': user.role == 'Tuteur',
    })


@require_POST
def chapitre_supprimer(request, pk, chapitre_id):
    formation = get_object_or_404(Formation, pk=pk)
    user = get_current_user(request)
    if not _can_manage(user, formation):
        messages.error(request, "Accès refusé.")
        return redirect('training:formation_my')
    chapitre = get_object_or_404(Chapitre, pk=chapitre_id, formation=formation)
    chapitre.delete()
    for n, c in enumerate(formation.chapitres.all(), start=1):
        if c.ordre != n:
            c.ordre = n
            c.save(update_fields=['ordre'])
    messages.success(request, "Chapitre supprimé.")
    return redirect('training:formation_gerer', pk=formation.pk)


@require_POST
def chapitre_deplacer(request, pk, chapitre_id):
    formation = get_object_or_404(Formation, pk=pk)
    user = get_current_user(request)
    if not _can_manage(user, formation):
        messages.error(request, "Accès refusé.")
        return redirect('training:formation_my')
    ordered = list(formation.chapitres.all())
    ids = [c.pk for c in ordered]
    if chapitre_id not in ids:
        raise Http404()
    i = ids.index(chapitre_id)
    j = i - 1 if request.POST.get('sens') == 'haut' else i + 1
    if 0 <= j < len(ordered):
        ordered[i], ordered[j] = ordered[j], ordered[i]
    for n, c in enumerate(ordered, start=1):
        if c.ordre != n:
            c.ordre = n
            c.save(update_fields=['ordre'])
    return redirect('training:formation_gerer', pk=formation.pk)


# ───────────────────────── Notifications formation ─────────────────────────

@require_POST
def notifications_mark_read(request):
    user = get_current_user(request)
    if user:
        NotificationFormation.objects.filter(utilisateur=user, lu=False).update(lu=True)
    return redirect(request.META.get('HTTP_REFERER') or 'training:formation_my')


@require_POST
def notifications_clear(request):
    user = get_current_user(request)
    if user:
        NotificationFormation.objects.filter(utilisateur=user).delete()
    return redirect(request.META.get('HTTP_REFERER') or 'training:formation_my')


# ───────────────────────── Backoffice : formations ─────────────────────────

@admin_required
def formation_create(request):
    if request.method == 'POST':
        form = FormationForm(request.POST, request.FILES)
        if form.is_valid():
            f = form.save()
            messages.success(request, f"Formation '{f.titre}' créée avec succès!")
            return redirect('backoffice_formations')
    else:
        form = FormationForm()
    return render(request, 'training/formation_form.html', {'form': form, 'title': 'Créer une Formation'})


@admin_required
def formation_update(request, pk):
    formation = get_object_or_404(Formation, pk=pk)
    if request.method == 'POST':
        form = FormationForm(request.POST, request.FILES, instance=formation)
        if form.is_valid():
            form.save()
            messages.success(request, "Formation mise à jour avec succès!")
            return redirect('backoffice_formations')
    else:
        form = FormationForm(instance=formation)
    return render(request, 'training/formation_form.html', {'form': form, 'title': f'Modifier {formation.titre}', 'formation': formation})


@admin_required
def formation_delete(request, pk):
    formation = get_object_or_404(Formation, pk=pk)
    nb = formation.inscriptions.count()
    if nb:
        messages.error(
            request,
            f"Impossible de supprimer « {formation.titre} » : {nb} inscription(s) existante(s). "
            "Annulez la formation à la place (les inscrits seront prévenus)."
        )
        return redirect('backoffice_formations')
    if formation.formations_suivantes.exists():
        messages.warning(request, "Cette formation était un prérequis : les formations suivantes deviennent des points d'entrée du parcours.")
    if request.method == 'POST':
        titre = formation.titre
        formation.delete()
        messages.success(request, f"Formation « {titre} » supprimée définitivement de la base de données avec succès !")
        return redirect('backoffice_formations')
    return render(request, 'training/formation_confirm_delete.html', {'formation': formation})


@admin_required
@require_POST
def formation_annuler(request, pk):
    formation = get_object_or_404(Formation, pk=pk)
    if formation.is_cancelled:
        messages.info(request, "Cette formation est déjà annulée.")
        return redirect('backoffice_formations')
    nb = services.cancel_formation(formation)
    messages.success(request, f"Formation « {formation.titre} » annulée ({nb} inscription(s) annulée(s) et apprenants notifiés).")
    return redirect('backoffice_formations')


@admin_required
@require_POST
def formation_reactiver(request, pk):
    formation = get_object_or_404(Formation, pk=pk)
    formation.statut = Formation.STATUT_ACTIVE
    formation.save(update_fields=['statut'])
    messages.success(request, f"Formation « {formation.titre} » réactivée. Les inscriptions annulées restent annulées.")
    return redirect('backoffice_formations')


# ───────────────────────── Backoffice : domaines ─────────────────────────

@admin_required
def domaine_list(request):
    if request.method == 'POST':
        form = DomaineForm(request.POST)
        if form.is_valid():
            dom = form.save()
            messages.success(request, f"Domaine « {dom.nom} » ajouté à la liste.")
            return redirect('training:domaine_list')
    else:
        form = DomaineForm()
    domaines = Domaine.objects.annotate(nb_formations=Count('formations')).order_by('nom')
    return render(request, 'training/domaine_admin.html', {'domaines': domaines, 'form': form})


@admin_required
def domaine_update(request, pk):
    domaine = get_object_or_404(Domaine, pk=pk)
    if request.method == 'POST':
        form = DomaineForm(request.POST, instance=domaine)
        if form.is_valid():
            form.save()
            messages.success(request, "Domaine mis à jour.")
            return redirect('training:domaine_list')
    else:
        form = DomaineForm(instance=domaine)
    return render(request, 'training/domaine_form.html', {'form': form, 'domaine': domaine})


@admin_required
@require_POST
def domaine_delete(request, pk):
    domaine = get_object_or_404(Domaine, pk=pk)
    nb = domaine.formations.count()
    if nb:
        messages.error(request, f"Impossible de supprimer « {domaine.nom} » : {nb} formation(s) l'utilisent encore.")
    else:
        nom = domaine.nom
        domaine.delete()
        messages.success(request, f"Domaine « {nom} » supprimé.")
    return redirect('training:domaine_list')
