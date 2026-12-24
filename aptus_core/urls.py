from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from .views import (
    landing, admin_dashboard, login_view, logout_view,
    backoffice_utilisateurs, backoffice_offres, backoffice_formations,
    backoffice_veille
)

from accounts.views import (
    utilisateur_create, utilisateur_update, utilisateur_delete, account_settings, profile_view
)

from cv_studio.views import (
    template_list_admin, template_create, template_update, template_delete,
    api_ai_polish, api_ai_roi, api_ai_suggest_skills, api_ai_translate,
    api_ai_analyze, api_ai_autofix, api_ai_six_second_scan,
    api_analyze_job, api_tailor_questions, api_tailor_cv,
    api_save_tailored_clone, api_generate_outreach, api_generate_salary_script,
)

from jobs.views import (
    candidature_list, offre_create, offre_update, offre_delete,
    entreprise_posts, entreprise_candidatures
)

from training.views import (
    formation_create, formation_update, formation_delete
)

from market.views import (
    backoffice_rapport_detail,
)

def _validate_signup_common(request, require_nom_prenom=True):
    """Validation commune aux formulaires d'inscription : données valides, ou None (message ou popup déjà préparé).
    L'email vient de Google/GitHub s'il y a une inscription sociale en cours, sinon du formulaire."""
    from django.contrib import messages
    from accounts.auth_helpers import email_format_error
    from accounts.models import Utilisateur

    social = get_pending_social(request)
    nom = (request.POST.get('nom') or '').strip()
    prenom = (request.POST.get('prenom') or '').strip()
    email = social['email'] if social else (request.POST.get('email') or '').strip().lower()
    password = (request.POST.get('password') or '').strip()
    password_confirm = (request.POST.get('password_confirm') or '').strip()

    error = None
    if (require_nom_prenom and not (nom and prenom)) or not email or not (password or social):
        error = "Veuillez remplir tous les champs obligatoires (*)."
    elif not social:
        error = (email_format_error(email)
                 or (password != password_confirm and "Les mots de passe ne correspondent pas.")
                 or (len(password) < 8 and "Le mot de passe doit contenir au moins 8 caractères."))
    if error:
        messages.error(request, error)
        return None
    if Utilisateur.objects.filter(email__iexact=email).exists():
        flash_email_exists(request, email)  # popup « Ce compte existe déjà » qui propose la connexion
        return None

    return {
        'nom': nom,
        'prenom': prenom,
        'email': email,
        'password': password,
        'social': bool(social),  # Google/GitHub ont déjà vérifié l'email
    }


from accounts.auth_advanced import (
    get_pending_social, clear_pending_social, link_social, flash_email_exists, pop_email_exists,
    send_verification_email,
)


def _signup_ctx(request, post=None):
    """Contexte des pages d'inscription : préremplissage Google/GitHub et popup « Ce compte existe déjà »."""
    social = get_pending_social(request)
    if post is None and social:
        post = {'nom': social['nom'], 'prenom': social['prenom']}
    return {'form_data': post or {}, 'social': social, 'email_exists': pop_email_exists(request)}


def _finish_signup(request, user):
    """Fin d'inscription. Google/GitHub : connecté directement sur le Profil.
    Email : aucun accès avant le clic sur le lien de vérification envoyé par mail."""
    from django.contrib import messages
    from django.shortcuts import redirect
    from accounts.auth_views import complete_login
    social = get_pending_social(request)
    if not social:
        send_verification_email(request, user)
        request.session['verify_email'] = user.email  # page « Vérifiez votre boîte mail » + renvoi du lien
        return redirect('auth_verify_sent')
    link_social(user, social['provider'], social['uid'])
    clear_pending_social(request)
    messages.success(request, f"Bienvenue {user.prenom or user.nom} ! Votre compte a été créé avec {social['provider'].title()}. Complétez votre profil.")
    return complete_login(request, user, next_url='profile')


def inscription_choice(request):
    """Choix du profil d'inscription répliquant signup_choice.php."""
    from django.shortcuts import render
    return render(request, 'accounts/signup_choice.html', {'social': get_pending_social(request)})


def inscription_candidat(request):
    """Inscription candidat répliquant le flux authentique de signup_candidat.php"""
    from django.shortcuts import render, redirect
    from django.contrib import messages
    from django.contrib.auth.hashers import make_password
    from accounts.models import Utilisateur, Candidat, Profil
    from accounts.auth_helpers import login_user
    from datetime import datetime

    if request.method == 'POST':
        base = _validate_signup_common(request, require_nom_prenom=True)
        if not base:
            return render(request, 'accounts/signup_candidat.html', _signup_ctx(request, request.POST))

        telephone = (request.POST.get('telephone') or '').strip()
        linkedin = (request.POST.get('linkedin') or '').strip()
        competences = (request.POST.get('competences') or '').strip()
        niveau_etudes = (request.POST.get('niveauEtudes') or request.POST.get('niveau_etudes') or '').strip()
        niveau = (request.POST.get('niveau') or '').strip()
        adresse = (request.POST.get('adresse') or '').strip()
        ville = (request.POST.get('ville') or '').strip()
        pays = (request.POST.get('pays') or '').strip()
        date_naissance_str = (request.POST.get('date_naissance') or '').strip()

        date_naissance = None
        if date_naissance_str:
            try:
                date_naissance = datetime.strptime(date_naissance_str, '%Y-%m-%d').date()
            except ValueError:
                date_naissance = None

        user = Utilisateur.objects.create(
            nom=base['nom'],
            prenom=base['prenom'],
            email=base['email'],
            mot_de_passe=make_password(base['password']),
            role='Candidat',
            telephone=telephone or None,
            est_verifie=base['social'],  # email : vérifié par le lien envoyé après la création
        )
        Candidat.objects.create(
            utilisateur=user,
            competences=competences or None,
            niveau_etudes=niveau_etudes or None,
            niveau=niveau or None
        )
        Profil.objects.create(
            utilisateur=user,
            adresse=adresse or None,
            ville=ville or None,
            pays=pays or None,
            date_naissance=date_naissance,
            linkedin=linkedin or None
        )
        return _finish_signup(request, user)

    return render(request, 'accounts/signup_candidat.html', _signup_ctx(request))


def inscription_entreprise(request):
    """Inscription entreprise répliquant signup_entreprise.php sans blocage email."""
    from django.shortcuts import render, redirect
    from django.contrib import messages
    from django.contrib.auth.hashers import make_password
    from accounts.models import Utilisateur, Entreprise, Profil
    from accounts.auth_helpers import login_user

    if request.method == 'POST':
        raison_sociale = (request.POST.get('raison_sociale') or '').strip()
        siret = (request.POST.get('siret') or '').strip()  # facultatif : complété sur le profil
        if not raison_sociale:
            messages.error(request, "Veuillez renseigner la raison sociale (*).")
            return render(request, 'accounts/signup_entreprise.html', _signup_ctx(request, request.POST))

        base = _validate_signup_common(request, require_nom_prenom=False)
        if not base:
            return render(request, 'accounts/signup_entreprise.html', _signup_ctx(request, request.POST))

        secteur = (request.POST.get('secteur') or '').strip()
        telephone = (request.POST.get('telephone') or '').strip()
        site_web = (request.POST.get('site_web') or '').strip()
        linkedin = (request.POST.get('linkedin') or '').strip()
        description = (request.POST.get('description') or '').strip()
        adresse = (request.POST.get('adresse') or '').strip()
        ville = (request.POST.get('ville') or '').strip()
        pays = (request.POST.get('pays') or '').strip()

        user = Utilisateur.objects.create(
            nom=raison_sociale,
            prenom='',
            email=base['email'],
            mot_de_passe=make_password(base['password']),
            role='Entreprise',
            telephone=telephone or None,
            est_verifie=base['social'],  # email : vérifié par le lien envoyé après la création
        )
        Entreprise.objects.create(
            utilisateur=user,
            secteur=secteur or None,
            siret=siret[:14] or None,
            raison_sociale=raison_sociale,
        )
        Profil.objects.create(
            utilisateur=user,
            bio=description or None,
            adresse=adresse or None,
            ville=ville or None,
            pays=pays or None,
            linkedin=linkedin or None,
            site_web=site_web or None,
        )
        return _finish_signup(request, user)

    return render(request, 'accounts/signup_entreprise.html', _signup_ctx(request))


def inscription_tuteur(request):
    """Inscription tuteur répliquant signup_tuteur.php sans blocage email."""
    from django.shortcuts import render, redirect
    from django.contrib import messages
    from django.contrib.auth.hashers import make_password
    from accounts.models import Utilisateur, Profil
    from accounts.auth_helpers import login_user

    if request.method == 'POST':
        base = _validate_signup_common(request, require_nom_prenom=True)
        if not base:
            return render(request, 'accounts/signup_tuteur.html', _signup_ctx(request, request.POST))

        specialite = (request.POST.get('specialite') or '').strip()
        if not specialite:
            messages.error(request, "Veuillez indiquer votre spécialité / domaine (*).")
            return render(request, 'accounts/signup_tuteur.html', _signup_ctx(request, request.POST))

        telephone = (request.POST.get('telephone') or '').strip()
        experience = (request.POST.get('experience') or '').strip()
        biographie = (request.POST.get('biographie') or '').strip()
        ville = (request.POST.get('ville') or '').strip()
        pays = (request.POST.get('pays') or '').strip()

        bio_parts = [f"Spécialité : {specialite}"]
        if experience:
            bio_parts.append(f"Expérience : {experience}")
        if biographie:
            bio_parts.append(biographie)

        user = Utilisateur.objects.create(
            nom=base['nom'],
            prenom=base['prenom'],
            email=base['email'],
            mot_de_passe=make_password(base['password']),
            role='Tuteur',
            telephone=telephone or None,
            est_verifie=base['social'],  # email : vérifié par le lien envoyé après la création
        )
        Profil.objects.create(
            utilisateur=user,
            bio="\n".join(bio_parts),
            ville=ville or None,
            pays=pays or None,
        )
        return _finish_signup(request, user)

    return render(request, 'accounts/signup_tuteur.html', _signup_ctx(request))

urlpatterns = [
    # ── Vue Front (Frontoffice - Expérience Candidat / Public) ──
    path('', landing, name='landing'),
    path('front/', landing, name='front'),
    path('connexion/', login_view, name='login'),
    path('login/', login_view, name='login_alias'),
    path('deconnexion/', logout_view, name='logout'),
    path('logout/', logout_view, name='logout_alias'),
    path('inscription/', inscription_candidat, name='signup_candidat'),
    path('inscription/choix/', inscription_choice, name='signup_choice'),
    path('inscription/entreprise/', inscription_entreprise, name='signup_entreprise'),
    path('inscription/tuteur/', inscription_tuteur, name='signup_tuteur'),
    path('signup/', inscription_candidat, name='signup_alias'),
    path('parametres/', account_settings, name='account_settings'),
    path('settings/', account_settings, name='settings_alias'),
    path('profil/', profile_view, name='profile'),

    # ── Espace Entreprise (Portail RH authentique) ──
    path('entreprise/postes/', entreprise_posts, name='entreprise_posts'),
    path('entreprise/candidatures/', entreprise_candidatures, name='entreprise_candidatures'),

    # ── Vue Back (Backoffice - Expérience Administrateur avec Sidebar) ──
    path('backoffice/', admin_dashboard, name='backoffice'),
    path('dashboard/', admin_dashboard, name='dashboard'),
    path('dashboard/', admin_dashboard, name='admin_dashboard'),
    path('dashboard/', admin_dashboard, name='home'),
    
    # Backoffice Utilisateurs & CRUD
    path('backoffice/utilisateurs/', backoffice_utilisateurs, name='backoffice_utilisateurs'),
    path('backoffice/utilisateurs/creer/', utilisateur_create, name='backoffice_utilisateur_create'),
    path('backoffice/utilisateurs/<int:pk>/modifier/', utilisateur_update, name='backoffice_utilisateur_update'),
    path('backoffice/utilisateurs/<int:pk>/supprimer/', utilisateur_delete, name='backoffice_utilisateur_delete'),

    # Backoffice Offres d'emploi & CRUD
    path('backoffice/offres/', backoffice_offres, name='backoffice_offres'),
    path('backoffice/offres/creer/', offre_create, name='backoffice_offre_create'),
    path('backoffice/offres/<int:pk>/modifier/', offre_update, name='backoffice_offre_update'),
    path('backoffice/offres/<int:pk>/supprimer/', offre_delete, name='backoffice_offre_delete'),

    # Backoffice Formations & CRUD
    path('backoffice/formations/', backoffice_formations, name='backoffice_formations'),
    path('backoffice/formations/creer/', formation_create, name='backoffice_formation_create'),
    path('backoffice/formations/<int:pk>/modifier/', formation_update, name='backoffice_formation_update'),
    path('backoffice/formations/<int:pk>/supprimer/', formation_delete, name='backoffice_formation_delete'),

    # Backoffice Templates CV & CRUD (Authentic PHP Port)
    path('backoffice/templates/', template_list_admin, name='backoffice_cv_templates'),
    path('backoffice/templates/creer/', template_create, name='backoffice_template_create'),
    path('backoffice/templates/<int:pk>/modifier/', template_update, name='backoffice_template_update'),
    path('backoffice/templates/<int:pk>/supprimer/', template_delete, name='backoffice_template_delete'),

    # Backoffice Veille Marché
    path('backoffice/veille/', backoffice_veille, name='backoffice_veille'),
    path('backoffice/veille/<int:pk>/', backoffice_rapport_detail, name='backoffice_rapport_detail'),

    # Redirection de /admin/ vers le Backoffice Aptus authentique
    path('admin/', admin_dashboard, name='admin_home'),
    path('django-admin/', admin.site.urls),

    # ── Modules Métier Front ──
    path('utilisateurs/', include('accounts.urls')),
    path('auth/', include('accounts.auth_urls')),
    path('offres/', include('jobs.urls')),
    path('candidatures/', candidature_list, name='candidature_direct'),
    path('cv-studio/', include('cv_studio.urls')),
    path('formations/', include('training.urls')),
    path('marche/', include('market.urls')),

    # ── AI CV Builder API Endpoints (canonical /api/cv/* paths) ──
    path('api/cv/ai-polish', api_ai_polish, name='api_cv_ai_polish'),
    path('api/cv/ai-roi', api_ai_roi, name='api_cv_ai_roi'),
    path('api/cv/ai-suggest-skills', api_ai_suggest_skills, name='api_cv_ai_suggest_skills'),
    path('api/cv/ai-translate', api_ai_translate, name='api_cv_ai_translate'),
    # ── Module 1 & Module 2 AI Suite Endpoints ──
    path('api/cv/ai-analyze', api_ai_analyze, name='api_cv_ai_analyze'),
    path('api/cv/ai-autofix', api_ai_autofix, name='api_cv_ai_autofix'),
    path('api/cv/ai-six-second-scan', api_ai_six_second_scan, name='api_cv_ai_six_second_scan'),
    path('api/cv/analyze-job', api_analyze_job, name='api_cv_analyze_job'),
    path('api/cv/tailor-questions', api_tailor_questions, name='api_cv_tailor_questions'),
    path('api/cv/tailor', api_tailor_cv, name='api_cv_tailor'),
    path('api/cv/save-clone', api_save_tailored_clone, name='api_cv_save_clone'),
    path('api/cv/generate-outreach', api_generate_outreach, name='api_cv_generate_outreach'),
    path('api/cv/generate-salary-script', api_generate_salary_script, name='api_cv_generate_salary_script'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
