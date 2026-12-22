from datetime import date
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q, Count, Min, Max
from .models import OffreEmploi, Candidature, Notification
from .forms import OffreEmploiForm, CandidatureForm
from accounts.models import Utilisateur, Candidat, Entreprise
from accounts.auth_helpers import get_current_user, login_user

def update_offres_status():
    """Règle métier PHP: Mise à jour automatique des expirations basées sur la date courante."""
    today = date.today()
    # On met à jour les dates expirées
    OffreEmploi.objects.filter(date_expir__lt=today).exclude(date_expir__isnull=True)

# ── Frontoffice Offres (Catalogue & Détails) ──

def offre_list(request):
    update_offres_status()
    domaine = (request.GET.get('domaine') or '').strip()
    query = (request.GET.get('q') or '').strip()
    type_poste = (request.GET.get('type_poste') or '').strip()
    tri = (request.GET.get('tri') or '').strip()
    favoris = request.GET.get('favoris') == '1'
    page_number = request.GET.get('page')
    
    # US 1.9 : Seules les offres actives (non expirées) doivent s'afficher dans le catalogue public
    today = date.today()
    base_offres = OffreEmploi.objects.filter(
        Q(date_expir__isnull=True) | Q(date_expir__gte=today)
    )
    salary_bounds = base_offres.aggregate(min_s=Min('salaire'), max_s=Max('salaire'))
    bound_min = int(salary_bounds['min_s']) if salary_bounds['min_s'] is not None else 0
    bound_max = int(salary_bounds['max_s']) if salary_bounds['max_s'] is not None else 10000
    if bound_max <= bound_min:
        bound_max = bound_min + 1000

    salaire_min_raw = (request.GET.get('salaire_min') or '').strip()
    salaire_max_raw = (request.GET.get('salaire_max') or '').strip()
    try:
        salaire_min = int(float(salaire_min_raw)) if salaire_min_raw else bound_min
    except ValueError:
        salaire_min = bound_min
    try:
        salaire_max = int(float(salaire_max_raw)) if salaire_max_raw else bound_max
    except ValueError:
        salaire_max = bound_max

    offres = base_offres.select_related('entreprise__utilisateur').annotate(
        nb_candidats=Count('candidatures')
    )

    if salaire_min_raw and salaire_min > bound_min:
        offres = offres.filter(salaire__gte=salaire_min)
    if salaire_max_raw and salaire_max < bound_max:
        offres = offres.filter(salaire__lte=salaire_max)

    if domaine:
        offres = offres.filter(domaine__icontains=domaine)
    if query:
        offres = offres.filter(
            Q(titre__icontains=query) |
            Q(entreprise__raison_sociale__icontains=query) |
            Q(entreprise__utilisateur__nom__icontains=query)
        )
    if type_poste and type_poste.lower() != 'tout':
        offres = offres.filter(type_poste__iexact=type_poste)

    if tri == 'ancien':
        offres = offres.order_by('date_publication', 'id_offre')
    else:
        offres = offres.order_by('-date_publication', '-id_offre')

    paginator = Paginator(offres, 9)
    page_obj = paginator.get_page(page_number)

    DEFAULT_IMAGES = [
        "https://images.unsplash.com/photo-1498050108023-c5249f4df085?auto=format&fit=crop&w=600&q=80",  # laptop code
        "https://images.unsplash.com/photo-1558494949-ef010cbdcc31?auto=format&fit=crop&w=600&q=80",  # database drawers/servers
        "https://images.unsplash.com/photo-1507238691740-187a5b1d37b8?auto=format&fit=crop&w=600&q=80",  # desk with book and phone
        "https://images.unsplash.com/photo-1526374965328-7f61d4dc18c5?auto=format&fit=crop&w=600&q=80",  # matrix code
        "https://images.unsplash.com/photo-1551288049-bebda4e38f71?auto=format&fit=crop&w=600&q=80",  # analytics screen
        "https://images.unsplash.com/photo-1512941937669-90a1b58e7e9c?auto=format&fit=crop&w=600&q=80",  # smartphone app
        "https://images.unsplash.com/photo-1522071820081-009f0129c71c?auto=format&fit=crop&w=600&q=80",  # office team
        "https://images.unsplash.com/photo-1518770660439-4636190af475?auto=format&fit=crop&w=600&q=80",  # technology chip
    ]
    MODES = ['Sur site', 'À distance', 'Hybride']

    for o in page_obj:
        if o.image:
            o.card_image = o.image.url
        else:
            o.card_image = DEFAULT_IMAGES[o.id_offre % len(DEFAULT_IMAGES)]
        o.mode_travail = o.type_poste or 'Sur site'
        
    return render(request, 'jobs/offre_list.html', {
        'offres': page_obj,
        'page_obj': page_obj,
        'total_offres': paginator.count,
        'domaine': domaine,
        'query': query,
        'type_poste': type_poste,
        'tri': tri,
        'favoris': favoris,
        'salaire_min': salaire_min,
        'salaire_max': salaire_max,
        'bound_min': bound_min,
        'bound_max': bound_max,
        'has_salary_filter': bool(salaire_min_raw or salaire_max_raw),
    })

def offre_detail(request, pk):
    update_offres_status()
    offre = get_object_or_404(OffreEmploi.objects.select_related('entreprise__utilisateur'), pk=pk)
    user = get_current_user(request)
    already_applied = False
    
    if user and user.role == 'Candidat':
        candidat = Candidat.objects.filter(utilisateur=user).first()
        if candidat:
            already_applied = Candidature.objects.filter(candidat=candidat, offre=offre).exists()

    return render(request, 'jobs/offre_detail.html', {
        'offre': offre,
        'already_applied': already_applied
    })

def offre_postuler(request, pk):
    offre = get_object_or_404(OffreEmploi.objects.select_related('entreprise__utilisateur'), pk=pk)
    user = get_current_user(request)
    
    if not user:
        messages.warning(request, "Veuillez vous connecter pour postuler à cette offre.")
        return redirect('login')

    # Règle métier PHP apply.php: Seuls les candidats ont le droit de postuler
    if user.role != 'Candidat':
        messages.warning(request, "Seuls les candidats peuvent postuler aux offres d'emploi.")
        return redirect('jobs:offre_detail', pk=offre.pk)

    candidat, _ = Candidat.objects.get_or_create(utilisateur=user)

    # Règle métier PHP apply.php: Empêcher strictement les candidatures en doublon
    if Candidature.objects.filter(candidat=candidat, offre=offre).exists():
        messages.warning(request, "Vous avez déjà soumis votre candidature pour ce poste.")
        return redirect('jobs:offre_detail', pk=offre.pk)

    if request.method == 'POST':
        reponses_ques = (request.POST.get('reponses_ques') or '').strip()
        cv_cand = request.FILES.get('cv_cand')
        prenom = (request.POST.get('prenom') or '').strip()
        nom = (request.POST.get('nom') or '').strip()
        email = (request.POST.get('email') or '').strip()

        # Mise à jour des coordonnées si modifiées dans le formulaire
        user_updated = False
        if prenom and prenom != user.prenom:
            user.prenom = prenom
            user_updated = True
        if nom and nom != (user.nom or ''):
            user.nom = nom
            user_updated = True
        if email and email.lower() != user.email.lower():
            if not Utilisateur.objects.filter(email__iexact=email).exclude(pk=user.pk).exists():
                user.email = email
                user_updated = True
        if user_updated:
            user.save()

        # Validation stricte (règles PHP apply.php : texte non vide et au moins 10 caractères + CV obligatoire)
        import re
        import unicodedata
        plain_reponses = re.sub(r'<[^>]+>', '', reponses_ques).replace('&nbsp;', ' ').strip()
        norm_text = unicodedata.normalize('NFD', plain_reponses.lower())
        norm_text = ''.join(ch for ch in norm_text if unicodedata.category(ch) != 'Mn')
        tokens = set(re.findall(r'[a-z0-9-]+', norm_text))
        bad_words_server = {
            'merde', 'putain', 'pute', 'connard', 'connasse', 'salope', 'salaud',
            'encule', 'enculer', 'fdp', 'ntm', 'batard', 'enfoire', 'bordel',
            'nique', 'niquer', 'petasse', 'abruti', 'debile', 'cretin', 'ordure',
            'fumier', 'couillon', 'branleur', 'foutre', 'chier',
            'fuck', 'fucking', 'fucker', 'shit', 'bullshit', 'bitch', 'asshole',
            'bastard', 'dick', 'cock', 'pussy', 'cunt', 'whore', 'slut',
            'motherfucker', 'stfu', 'dumbass', 'jackass', 'idiot', 'moron',
            'retard', 'retarded', 'wanker', 'twat', 'douchebag', 'scumbag',
        }
        if tokens & bad_words_server:
            messages.error(request, "Votre réponse contient un langage inapproprié. Veuillez la reformuler.")
            return render(request, 'jobs/apply.html', {
                'offre': offre,
                'candidat': candidat,
                'current_user': user,
                'user_obj': user,
            })
        if not plain_reponses or len(plain_reponses) < 10:
            messages.error(request, "Votre réponse à la question de motivation est obligatoire et doit comporter au moins 10 caractères.")
            return render(request, 'jobs/apply.html', {
                'offre': offre,
                'candidat': candidat,
                'current_user': user,
                'user_obj': user,
            })

        if not cv_cand:
            messages.error(request, "Le dépôt de votre CV au format PDF est obligatoire pour postuler.")
            return render(request, 'jobs/apply.html', {
                'offre': offre,
                'candidat': candidat,
                'current_user': user,
                'user_obj': user,
            })

        # Calcul d'un score IA prédictif basé sur les compétences et la réponse
        score = 80
        if offre.competences_requises:
            comp_list = [c.strip().lower() for c in offre.competences_requises.split(',') if c.strip()]
            matches = sum(1 for c in comp_list if c in plain_reponses.lower())
            score = min(98, 70 + matches * 8 + (len(plain_reponses) // 50) * 2)

        candidature = Candidature.objects.create(
            candidat=candidat,
            offre=offre,
            reponses_ques=plain_reponses,
            cv_cand=cv_cand,
            note=score,
            statut='en_attente',
            statut_ia='en_attente',
        )
        from .services.grading import compute_compatibility_score
        compute_compatibility_score(candidature)

        from django.urls import reverse
        score_pct = int(round(candidature.note or 0))
        cand_full_name = f"{user.prenom} {user.nom or ''}".strip()
        Notification.objects.create(
            utilisateur=offre.entreprise.utilisateur,
            titre="📩 NOUVELLE CANDIDATURE REÇUE",
            message=(
                f"{cand_full_name} a postulé au poste \"{offre.titre}\" "
            ),
            lien=f"{reverse('jobs:entreprise_candidatures')}?open_cand={candidature.pk}",
        )

        messages.success(request, f"Félicitations ! Votre candidature pour '{offre.titre}' a été transmise à l'entreprise.")
        return redirect(f"{reverse('jobs:offre_list')}?applied=1")

    return render(request, 'jobs/apply.html', {
        'offre': offre,
        'candidat': candidat,
        'current_user': user,
        'user_obj': user,
    })


def offre_map(request):
    """Carte interactive des offres d'emploi disponibles."""
    import json
    from django.urls import reverse

    update_offres_status()
    today = date.today()
    offres = OffreEmploi.objects.filter(
        Q(date_expir__isnull=True) | Q(date_expir__gte=today)
    ).select_related('entreprise__utilisateur').order_by('-date_publication')

    offres_data = []
    for o in offres:
        entreprise_nom = (
            o.entreprise.raison_sociale
            or o.entreprise.utilisateur.nom
            or 'Aptus Recrutement'
        )
        offres_data.append({
            'id': o.pk,
            'titre': o.titre,
            'entreprise': entreprise_nom,
            'domaine': o.domaine or 'Général',
            'type_poste': o.type_poste or 'Sur site',
            'salaire': int(o.salaire) if o.salaire else None,
            'experience': o.experience_requise or 'Non spécifiée',
            'adresse': (o.adresse or 'Tunis').strip(),
            'description': (o.description or '').strip(),
            'detail_url': reverse('jobs:offre_detail', args=[o.pk]),
            'apply_url': reverse('jobs:offre_postuler', args=[o.pk]),
        })

    focus_offre_id = (request.GET.get('offre_id') or '').strip()
    user = get_current_user(request)
    return render(request, 'jobs/offre_map.html', {
        'offres_json': json.dumps(offres_data),
        'total_offres': len(offres_data),
        'focus_offre_id': focus_offre_id,
        'current_user': user,
        'user_obj': user,
    })


# ── Portail Entreprise : Mes Postes & Candidatures Reçues (Strict HR Views) ──

def entreprise_posts(request):
    """Portail RH : Gestion des postes de l'entreprise (équivalent hr_posts.php)."""
    user = get_current_user(request)
    if not user:
        return redirect('login')

    if user.role != 'Entreprise':
        if user.role == 'Admin':
            return redirect('backoffice_offres')
        messages.warning(request, "L'espace 'Mes Postes' est réservé aux entreprises.")
        return redirect('jobs:offre_list')

    entreprise, _ = Entreprise.objects.get_or_create(
        utilisateur=user,
        defaults={'raison_sociale': user.nom or user.prenom}
    )

    statut = (request.GET.get('statut') or '').strip()
    type_poste = (request.GET.get('type_poste') or '').strip()
    query = (request.GET.get('q') or '').strip()
    page_number = request.GET.get('page')
    today = date.today()

    offres = OffreEmploi.objects.filter(entreprise=entreprise).annotate(
        nb_candidats=Count('candidatures')
    ).order_by('-date_publication', '-id_offre')

    if statut == 'actif':
        offres = offres.filter(Q(date_expir__isnull=True) | Q(date_expir__gte=today))
    elif statut == 'expire':
        offres = offres.filter(date_expir__lt=today)

    if type_poste and type_poste.lower() != 'tout':
        offres = offres.filter(type_poste__iexact=type_poste)

    if query:
        offres = offres.filter(titre__icontains=query)

    DEFAULT_IMAGES = [
        "https://images.unsplash.com/photo-1498050108023-c5249f4df085?auto=format&fit=crop&w=600&q=80",
        "https://images.unsplash.com/photo-1558494949-ef010cbdcc31?auto=format&fit=crop&w=600&q=80",
        "https://images.unsplash.com/photo-1507238691740-187a5b1d37b8?auto=format&fit=crop&w=600&q=80",
        "https://images.unsplash.com/photo-1526374965328-7f61d4dc18c5?auto=format&fit=crop&w=600&q=80",
        "https://images.unsplash.com/photo-1551288049-bebda4e38f71?auto=format&fit=crop&w=600&q=80",
        "https://images.unsplash.com/photo-1512941937669-90a1b58e7e9c?auto=format&fit=crop&w=600&q=80",
    ]

    total_postes = offres.count()
    total_candidats = sum(o.nb_candidats for o in offres)

    paginator = Paginator(offres, 9)
    page_obj = paginator.get_page(page_number)

    for o in page_obj:
        o.is_expired = bool(o.date_expir and o.date_expir < today)
        o.card_image = o.image.url if o.image else DEFAULT_IMAGES[o.id_offre % len(DEFAULT_IMAGES)]

    return render(request, 'jobs/hr_posts.html', {
        'offres': page_obj,
        'page_obj': page_obj,
        'entreprise': entreprise,
        'total_postes': total_postes,
        'total_candidats': total_candidats,
        'statut': statut,
        'type_poste': type_poste,
        'query': query,
    })

def entreprise_candidatures(request):
    """Portail RH : Examen et tri des candidatures reçues (équivalent hr_candidatures.php)."""
    user = get_current_user(request)
    if not user:
        return redirect('login')

    if user.role != 'Entreprise':
        if user.role == 'Admin':
            return redirect('backoffice_offres')
        messages.warning(request, "L'espace 'Candidatures Reçues' est réservé aux entreprises.")
        return redirect('jobs:offre_list')

    entreprise, _ = Entreprise.objects.get_or_create(
        utilisateur=user,
        defaults={'raison_sociale': user.nom or user.prenom}
    )

    # Traitement de la ré-analyse IA (Smart Grading Groq)
    if request.method == 'POST' and 'reanalyze_ia' in request.POST:
        id_cand = request.POST.get('id_candidature')
        cand = get_object_or_404(Candidature, pk=id_cand)
        if cand.offre.entreprise != entreprise:
            messages.error(request, "Action interdite : vous ne pouvez analyser que les candidatures sur vos propres offres.")
            return redirect('jobs:entreprise_candidatures')
        from .services.grading import evaluate_candidature
        ok, err_msg = evaluate_candidature(cand)
        if ok:
            messages.success(
                request,
                f"Rapport IA généré pour {cand.candidat.utilisateur.prenom} : {int(cand.note or 0)}% ({cand.verdict_propose})."
            )
        else:
            messages.error(
                request,
                f"Impossible de générer le rapport IA : {err_msg}"
            )
        from django.urls import reverse
        return redirect(f"{reverse('jobs:entreprise_candidatures')}?open_cand={cand.pk}&tab=ia")

    # Traitement de la suppression directe d'une candidature
    if request.method == 'POST' and 'delete_candidature' in request.POST:
        id_cand = request.POST.get('id_candidature')
        cand = get_object_or_404(Candidature, pk=id_cand)
        if cand.offre.entreprise != entreprise:
            messages.error(request, "Action interdite : vous ne pouvez supprimer que les candidatures sur vos propres offres.")
            return redirect('jobs:entreprise_candidatures')
        cand_id_num = cand.pk
        cand.delete()
        messages.success(request, f"Candidature #{cand_id_num} supprimée avec succès.")
        return redirect('jobs:entreprise_candidatures')

    # Traitement du changement de statut (Accepter, Refuser, Shortlister)
    if request.method == 'POST' and 'update_statut' in request.POST:
        id_cand = request.POST.get('id_candidature')
        cand = get_object_or_404(Candidature, pk=id_cand)
        if cand.offre.entreprise != entreprise:
            messages.error(request, "Action interdite : vous ne pouvez gérer que les candidatures sur vos propres offres.")
            return redirect('jobs:entreprise_candidatures')

        if cand.statut in ('shortliste', 'accepte', 'refuse'):
            messages.warning(request, "Cette candidature a déjà été traitée et son statut ne peut plus être modifié.")
            return redirect('jobs:entreprise_candidatures')

        statut_raw = (request.POST.get('update_statut') or '').strip()
        statut_map = {
            'shortlisté': 'shortliste',
            'shortliste': 'shortliste',
            'accepté': 'accepte',
            'accepte': 'accepte',
            'refusé': 'refuse',
            'refuse': 'refuse',
            'en attente': 'en_attente',
            'en_attente': 'en_attente',
        }
        new_statut = statut_map.get(statut_raw.lower())
        if new_statut is None:
            messages.error(request, "Statut demandé invalide.")
            return redirect('jobs:entreprise_candidatures')

        update_fields = ['statut']
        if new_statut == 'shortliste':
            from datetime import datetime as dt_cls
            interview_date_str = (request.POST.get('interview_date') or '').strip()
            interview_time_str = (request.POST.get('interview_time') or '').strip()
            if not interview_date_str or not interview_time_str:
                messages.error(request, "Veuillez choisir une date et une heure pour l'entretien présentiel.")
                return redirect('jobs:entreprise_candidatures')
            try:
                interview_dt = dt_cls.strptime(f"{interview_date_str} {interview_time_str}", "%Y-%m-%d %H:%M")
            except ValueError:
                messages.error(request, "Format de date ou d'heure invalide.")
                return redirect('jobs:entreprise_candidatures')
            if interview_dt.date() <= date.today():
                messages.error(request, "La date de l'entretien présentiel doit être strictement supérieure à la date d'aujourd'hui.")
                return redirect('jobs:entreprise_candidatures')
            cand.date_entretien = interview_dt
            update_fields.append('date_entretien')

        cand.statut = new_statut
        cand.save(update_fields=update_fields)
        if new_statut == 'shortliste' and cand.date_entretien:
            from django.urls import reverse
            Notification.objects.create(
                utilisateur=cand.candidat.utilisateur,
                titre="⚡ URGENT : 💼 CANDIDATURE RETENUE",
                message=(
                    f"Bonjour {cand.candidat.utilisateur.prenom} {cand.candidat.utilisateur.nom or ''}, "
                    f"félicitations ! Votre candidature pour le poste \"{cand.offre.titre}\" a été retenue. "
                    f"Une entrevue est prévue le {cand.date_entretien.strftime('%d/%m/%Y')} à {cand.date_entretien.strftime('%H:%M')}."
                ).replace("  ", " "),
                lien=reverse('jobs:candidature_list'),
            )
            messages.success(
                request,
                f"Candidature de {cand.candidat.utilisateur.prenom} shortlistée. Entretien présentiel fixé le {cand.date_entretien.strftime('%d/%m/%Y à %H:%M')}."
            )
        elif new_statut == 'refuse':
            from django.urls import reverse
            from .services.grading import generate_candidate_feedback
            feedback, recs = generate_candidate_feedback(cand)
            rec_note = " Des formations recommandées vous attendent dans Mes Candidatures." if recs else " Consultez les conseils du Coach IA dans Mes Candidatures."
            Notification.objects.create(
                utilisateur=cand.candidat.utilisateur,
                titre="💼 CANDIDATURE NON RETENUE",
                message=(
                    f"Bonjour {cand.candidat.utilisateur.prenom} {cand.candidat.utilisateur.nom or ''}, "
                    f"nous vous remercions pour votre intérêt pour le poste \"{cand.offre.titre}\". "
                    f"Votre candidature n'a pas été retenue.{rec_note}"
                ).replace("  ", " "),
                lien=reverse('jobs:candidature_list'),
            )
            messages.success(request, f"Candidature de {cand.candidat.utilisateur.prenom} refusée. Feedback Coach IA envoyé au candidat.")
        else:
            messages.success(request, f"Statut de la candidature de {cand.candidat.utilisateur.prenom} mis à jour : {cand.get_statut_display()}.")
        return redirect('jobs:entreprise_candidatures')

    # Récupération des offres STRICTEMENT publiées par CETTE entreprise
    mes_offres = OffreEmploi.objects.filter(entreprise=entreprise).order_by('-date_publication')
    candidatures = Candidature.objects.filter(offre__entreprise=entreprise).select_related('candidat__utilisateur', 'offre')

    # Filtre par poste
    offre_id = (request.GET.get('offre_id') or '').strip()
    if offre_id:
        candidatures = candidatures.filter(offre_id=offre_id)

    # Filtre par statut (Tous, Shortlisté, En attente, Refusé)
    status_filter = (request.GET.get('status') or '').strip()
    if status_filter == 'shortliste' or status_filter == 'accepte':
        candidatures = candidatures.filter(statut__in=['shortliste', 'accepte'])
    elif status_filter == 'en_attente':
        candidatures = candidatures.filter(Q(statut='en_attente') | Q(statut__isnull=True))
    elif status_filter == 'refuse':
        candidatures = candidatures.filter(statut='refuse')

    # Recherche dynamique par nom
    q = (request.GET.get('q') or '').strip()
    if q:
        candidatures = candidatures.filter(
            Q(candidat__utilisateur__nom__istartswith=q) | 
            Q(candidat__utilisateur__prenom__istartswith=q)
        )

    tri = (request.GET.get('tri') or '').strip()
    if tri == 'score':
        candidatures = candidatures.order_by('-note', '-id_candidature')
    else:
        candidatures = candidatures.order_by('-id_candidature')

    from datetime import timedelta
    tomorrow_date = (date.today() + timedelta(days=1)).strftime('%Y-%m-%d')

    return render(request, 'jobs/hr_candidatures.html', {
        'candidatures': candidatures,
        'mes_offres': mes_offres,
        'current_offre_id': offre_id,
        'current_status': status_filter,
        'current_tri': tri,
        'query': q,
        'total_count': candidatures.count(),
        'tomorrow_date': tomorrow_date,
    })


def entreprise_candidature_analyser_ia(request, pk):
    """Endpoint AJAX pour analyser/actualiser le rapport IA sans fermer la fenêtre ni recharger la page."""
    from django.http import JsonResponse

    user = get_current_user(request)
    if not user:
        return JsonResponse({'ok': False, 'error': 'Authentification requise.'}, status=401)
    if user.role != 'Entreprise':
        return JsonResponse({'ok': False, 'error': 'Accès réservé aux entreprises.'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'Méthode POST requise.'}, status=405)

    entreprise = Entreprise.objects.filter(utilisateur=user).first()
    cand = get_object_or_404(Candidature.objects.select_related('offre'), pk=pk)
    if not entreprise or cand.offre.entreprise != entreprise:
        return JsonResponse({'ok': False, 'error': 'Action interdite sur cette candidature.'}, status=403)

    from .services.grading import evaluate_candidature
    ok, err_msg = evaluate_candidature(cand)
    if not ok:
        return JsonResponse({'ok': False, 'error': err_msg or 'Échec de l’analyse IA.'}, status=500)

    return JsonResponse({
        'ok': True,
        'id_candidature': cand.pk,
        'note': int(round(cand.note or 0)),
        'score_cv': cand.score_cv or 0,
        'score_questions': cand.score_questions or 0,
        'verdict_propose': cand.verdict_propose or '',
        'resume_ia': cand.resume_ia or '',
        'rapport_avantages': cand.rapport_avantages or [],
        'rapport_limites': cand.rapport_limites or [],
        'statut_ia': cand.statut_ia,
    })


def entreprise_comparer_top3(request, offre_id):
    """Endpoint AJAX pour comparer les Top 3 candidats d'une offre via Groq."""
    from django.http import JsonResponse

    user = get_current_user(request)
    if not user:
        return JsonResponse({'ok': False, 'error': 'Authentification requise.'}, status=401)
    if user.role != 'Entreprise':
        return JsonResponse({'ok': False, 'error': 'Accès réservé aux entreprises.'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'Méthode POST requise.'}, status=405)

    entreprise = Entreprise.objects.filter(utilisateur=user).first()
    offre = get_object_or_404(OffreEmploi, pk=offre_id)
    if not entreprise or offre.entreprise != entreprise:
        return JsonResponse({'ok': False, 'error': 'Offre introuvable ou non autorisée.'}, status=403)

    top3 = list(
        Candidature.objects.filter(offre=offre)
        .select_related('candidat__utilisateur')
        .order_by('-note', '-id_candidature')[:3]
    )

    from .services.grading import compare_top_candidates
    ok, payload = compare_top_candidates(offre, top3)
    if not ok:
        return JsonResponse({'ok': False, 'error': payload}, status=400)

    return JsonResponse({'ok': True, **payload})


# ── Administration / CRUD (Dual View: Front pour Entreprise, Back pour Admin) ──

def offre_create(request):
    user = get_current_user(request)
    is_entreprise = bool(user and user.role == 'Entreprise')

    if request.method == 'POST':
        form = OffreEmploiForm(request.POST, request.FILES)
        if form.is_valid():
            offre = form.save(commit=False)
            if is_entreprise:
                ent = Entreprise.objects.filter(utilisateur=user).first()
                if ent:
                    offre.entreprise = ent
            offre.save()
            messages.success(request, f"Offre '{offre.titre}' publiée avec succès !")
            if is_entreprise:
                return redirect('entreprise_posts')
            return redirect('backoffice_offres')
    else:
        initial = {}
        if is_entreprise:
            ent = Entreprise.objects.filter(utilisateur=user).first()
            if ent:
                initial['entreprise'] = ent.pk
        form = OffreEmploiForm(initial=initial)

    layout_template = 'layout_front.html' if is_entreprise else 'layout_back.html'
    return_url = 'entreprise_posts' if is_entreprise else 'backoffice_offres'
    return_label = "Retour à mes offres d'emploi" if is_entreprise else "Retour à la gestion des offres (Backoffice)"

    return render(request, 'jobs/offre_form.html', {
        'form': form,
        'title': "Créer une Offre d'emploi",
        'is_entreprise': is_entreprise,
        'layout_template': layout_template,
        'return_url': return_url,
        'return_label': return_label,
    })

def offre_update(request, pk):
    offre = get_object_or_404(OffreEmploi, pk=pk)
    user = get_current_user(request)
    if not user:
        messages.warning(request, "Veuillez vous connecter pour modifier cette offre.")
        return redirect('login')

    is_entreprise = bool(user.role == 'Entreprise')
    if is_entreprise and offre.entreprise.utilisateur != user:
        messages.error(request, "Accès refusé : vous ne pouvez modifier que les offres appartenant à votre entreprise.")
        return redirect('entreprise_posts')
    elif not is_entreprise and user.role != 'Admin':
        messages.error(request, "Accès refusé : espace réservé aux entreprises et administrateurs.")
        return redirect('jobs:offre_list')

    if request.method == 'POST':
        form = OffreEmploiForm(request.POST, request.FILES, instance=offre)
        if form.is_valid():
            form.save()
            messages.success(request, "Offre d'emploi mise à jour avec succès !")
            if is_entreprise:
                return redirect('entreprise_posts')
            return redirect('backoffice_offres')
    else:
        form = OffreEmploiForm(instance=offre)

    layout_template = 'layout_front.html' if is_entreprise else 'layout_back.html'
    return_url = 'entreprise_posts' if is_entreprise else 'backoffice_offres'
    return_label = "Retour à mes offres d'emploi" if is_entreprise else "Retour à la gestion des offres (Backoffice)"

    return render(request, 'jobs/offre_form.html', {
        'form': form,
        'title': f"Modifier {offre.titre}",
        'is_entreprise': is_entreprise,
        'layout_template': layout_template,
        'return_url': return_url,
        'return_label': return_label,
    })

def offre_delete(request, pk):
    offre = get_object_or_404(OffreEmploi, pk=pk)
    user = get_current_user(request)
    if not user:
        messages.warning(request, "Veuillez vous connecter pour supprimer cette offre.")
        return redirect('login')

    is_entreprise = bool(user.role == 'Entreprise')
    if is_entreprise and offre.entreprise.utilisateur != user:
        messages.error(request, "Accès refusé : vous ne pouvez supprimer que les offres appartenant à votre entreprise.")
        return redirect('entreprise_posts')
    elif not is_entreprise and user.role != 'Admin':
        messages.error(request, "Accès refusé : espace réservé aux entreprises et administrateurs.")
        return redirect('jobs:offre_list')

    if request.method == 'POST':
        titre = offre.titre
        offre.delete()
        messages.success(request, f"Offre d'emploi « {titre} » supprimée définitivement avec succès !")
        if is_entreprise:
            return redirect('entreprise_posts')
        return redirect('backoffice_offres')

    return_url = 'entreprise_posts' if is_entreprise else 'backoffice_offres'
    layout_template = 'layout_front.html' if is_entreprise else 'layout_back.html'
    return render(request, 'jobs/offre_confirm_delete.html', {
        'offre': offre,
        'is_entreprise': is_entreprise,
        'return_url': return_url,
        'layout_template': layout_template,
    })


# ── Candidat Espace : Mes Candidatures ──

def candidature_list(request):
    user = get_current_user(request)
    if not user:
        return redirect('login')

    if user.role == 'Candidat':
        candidatures = Candidature.objects.filter(candidat__utilisateur=user).select_related('candidat__utilisateur', 'offre__entreprise')
        return render(request, 'jobs/candidature_list.html', {
            'candidatures': candidatures,
            'is_candidat_view': True
        })
    elif user.role == 'Entreprise':
        return redirect('jobs:entreprise_candidatures')
    elif user.role == 'Tuteur':
        messages.info(request, "L'espace de suivi des candidatures d'emploi est réservé aux candidats.")
        return redirect('training:formation_my')
    else:
        # Admin
        candidatures = Candidature.objects.select_related('candidat__utilisateur', 'offre__entreprise').all()
        return render(request, 'jobs/candidature_list.html', {
            'candidatures': candidatures,
            'is_candidat_view': False
        })

def candidature_annuler(request, pk):
    cand = get_object_or_404(Candidature, pk=pk)
    user = get_current_user(request)
    if not user or user.role != 'Candidat' or cand.candidat.utilisateur != user:
        messages.error(request, "Action interdite : vous ne pouvez retirer que vos propres candidatures.")
        return redirect('jobs:candidature_list')

    if request.method == 'POST':
        cand.delete()
        messages.success(request, "Votre candidature a été retirée avec succès.")
        return redirect('jobs:candidature_list')

    return render(request, 'jobs/candidature_confirm_delete.html', {'cand': cand})

def candidature_create(request):
    if request.method == 'POST':
        form = CandidatureForm(request.POST, request.FILES)
        if form.is_valid():
            c = form.save()
            messages.success(request, "Candidature enregistrée avec succès!")
            return redirect('jobs:candidature_list')
    else:
        form = CandidatureForm()
    return render(request, 'jobs/candidature_form.html', {'form': form, 'title': 'Nouvelle Candidature'})

def candidature_update(request, pk):
    cand = get_object_or_404(Candidature, pk=pk)
    if request.method == 'POST':
        form = CandidatureForm(request.POST, request.FILES, instance=cand)
        if form.is_valid():
            form.save()
            messages.success(request, "Candidature mise à jour!")
            return redirect('jobs:candidature_list')
    else:
        form = CandidatureForm(instance=cand)
    return render(request, 'jobs/candidature_form.html', {'form': form, 'title': f'Modifier Candidature #{cand.pk}'})

def candidature_delete(request, pk):
    cand = get_object_or_404(Candidature, pk=pk)
    if request.method == 'POST':
        cand.delete()
        messages.success(request, "Candidature supprimée!")
        return redirect('jobs:candidature_list')
    return render(request, 'jobs/candidature_confirm_delete.html', {'cand': cand})


def mark_notifications_read(request):
    from django.http import JsonResponse
    user = get_current_user(request)
    if not user:
        return JsonResponse({'ok': False}, status=401)
    if request.method == 'POST':
        Notification.objects.filter(utilisateur=user, lu=False).update(lu=True)
    return JsonResponse({'ok': True})


def clear_notifications(request):
    from django.http import JsonResponse
    user = get_current_user(request)
    if not user:
        return JsonResponse({'ok': False}, status=401)
    if request.method == 'POST':
        Notification.objects.filter(utilisateur=user).delete()
    return JsonResponse({'ok': True})
