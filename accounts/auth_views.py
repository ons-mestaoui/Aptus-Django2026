import secrets
import time
import urllib.error

from django.conf import settings
from django.core.cache import cache
from django.contrib import messages
from django.contrib.auth.hashers import make_password
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import auth_advanced as adv
from .auth_helpers import get_current_user, login_user
from .two_factor import verify_code
from .models import Utilisateur


SIGNUP_URLS = {'Candidat': 'signup_candidat', 'Entreprise': 'signup_entreprise', 'Tuteur': 'signup_tuteur'}
MAX_2FA_ATTEMPTS = 5
PENDING_2FA_TTL = 300
LOCKOUT_2FA = 300  # blocage après MAX_2FA_ATTEMPTS codes faux (s)


def login_code_error(user, code):
    """Code 2FA saisi sur la page de connexion : message d'erreur, ou None si la connexion peut continuer."""
    if not (user.two_factor_enabled and user.two_factor_secret):
        return None
    key = f'2fa_fails:{user.pk}'
    # shortcut: cache locmem = compteur par processus ; utiliser un cache partagé (Redis) en production
    if cache.get(key, 0) >= MAX_2FA_ATTEMPTS:
        return "Trop de codes 2FA invalides : réessayez dans 5 minutes."
    if not code:
        return "Ce compte est protégé par la double authentification : saisissez aussi le code de votre application."
    if not verify_code(user.two_factor_secret, code):
        cache.set(key, cache.get(key, 0) + 1, LOCKOUT_2FA)
        return "Code 2FA invalide."
    cache.delete(key)
    return None


def complete_login(request, user, remember=None, next_url=None):
    """Ouvre la session ; si la 2FA est activée, revient sur la page de connexion où le popup demande le code.
    Redirige ensuite vers next_url, sinon l'interface du rôle."""
    if user.two_factor_enabled and user.two_factor_secret:
        request.session['pending_2fa'] = {'id': user.id_utilisateur, 'remember': remember, 'ts': time.time(),
                                          'next': next_url}
        return redirect('login')
    login_user(request, user, remember=remember)
    return redirect(next_url) if next_url else redirect_for_role(user)


def pending_2fa_user(request):
    """Utilisateur qui a passé le mot de passe (ou Google/GitHub) et doit saisir son code 2FA, sinon None."""
    p = request.session.get('pending_2fa')
    if p and time.time() - p['ts'] <= PENDING_2FA_TTL:
        return Utilisateur.objects.filter(pk=p['id']).first()
    request.session.pop('pending_2fa', None)
    return None


@require_POST
def two_factor_verify(request):
    """Code saisi dans le popup 2FA de la page de connexion."""
    user = pending_2fa_user(request)
    if not user:
        messages.error(request, "Vérification expirée : reconnectez-vous.")
        return redirect('login')
    error = login_code_error(user, (request.POST.get('code') or '').strip())  # 5 codes faux -> blocage 5 min
    if error:
        messages.error(request, error, extra_tags='twofa')
        return redirect('login')  # le popup se rouvre tant que la vérification est en cours
    p = request.session.pop('pending_2fa')
    adv.link_pending_social(request, user)  # liaison Google/GitHub seulement après le code
    login_user(request, user, remember=p['remember'])
    messages.success(request, f"Connexion réussie ! Bienvenue, {user.prenom}.")
    return redirect(p['next']) if p.get('next') else redirect_for_role(user)


def two_factor_setup(request):
    """La 2FA se gère dans Paramètres > Sécurité (anciens liens conservés)."""
    return redirect(f"{reverse('account_settings')}?tab=security#twofa")


def redirect_for_role(user):
    return redirect({'Admin': 'backoffice', 'Entreprise': 'entreprise_posts',
                     'Tuteur': 'training:formation_my'}.get(user.role, 'jobs:offre_list'))


def verify_email(request, token):
    """Lien de l'email : vérifie, connecte directement et ouvre le Profil pour finaliser le compte."""
    user, expired = adv.user_from_verification_token(token)
    if not user:
        messages.error(request, "Ce lien a expiré (48 h) : connectez-vous pour recevoir un nouveau lien." if expired
                       else "Lien de vérification invalide ou déjà utilisé.")
        return redirect('login')
    user.est_verifie, user.token_verification = True, None
    user.save(update_fields=['est_verifie', 'token_verification'])
    request.session.pop('verify_email', None)
    messages.success(request, f"Email vérifié, bienvenue {user.prenom or user.nom} ! Complétez votre profil pour bien démarrer.")
    return complete_login(request, user, next_url='profile')


def verify_sent(request):
    """Page « Vérifiez votre boîte mail » affichée juste après l'inscription."""
    email = request.session.get('verify_email')
    if not email:
        return redirect('login')
    return render(request, 'accounts/verify_sent.html', {'email': email})


@require_POST
def resend_verification(request):
    user = Utilisateur.objects.filter(email__iexact=(request.POST.get('email') or '').strip(), est_verifie=False).first()
    # au plus un lien par minute et par compte (anti-spam, quota d'envoi Brevo)
    if user and cache.add(f'verify_resend:{user.pk}', 1, 60):
        adv.send_verification_email(request, user)
    # Réponse identique dans tous les cas : n'indique pas si l'email existe.
    messages.info(request, "Si un compte non vérifié existe pour cet email, un nouveau lien vient d'être envoyé.")
    return redirect('auth_verify_sent' if request.session.get('verify_email') else 'login')


def forgot_password(request):
    if request.method == 'POST':
        user = Utilisateur.objects.filter(email__iexact=(request.POST.get('email') or '').strip()).first()
        if user:
            adv.send_reset_email(request, user)
        messages.info(request, "Si un compte existe pour cet email, un lien de réinitialisation vient d'être envoyé.")
        return redirect('login')
    return render(request, 'accounts/forgot_password.html')


def reset_password(request, token):
    user = adv.user_from_reset_token(token)
    if not user:
        messages.error(request, "Lien de réinitialisation invalide ou expiré.")
        return redirect('auth_forgot_password')
    if request.method == 'POST':
        pwd = request.POST.get('password') or ''
        if len(pwd) < 8:
            messages.error(request, "Le mot de passe doit contenir au moins 8 caractères.")
        elif pwd != request.POST.get('password_confirm'):
            messages.error(request, "Les mots de passe ne correspondent pas.")
        else:
            user.mot_de_passe = make_password(pwd)
            user.reset_token = user.token_expires = None
            user.save(update_fields=['mot_de_passe', 'reset_token', 'token_expires'])
            messages.success(request, "Mot de passe modifié. Connectez-vous avec le nouveau.")
            return redirect('login')
    return render(request, 'accounts/reset_password.html', {'token': token})


def oauth_start(request, provider):
    if provider not in adv.OAUTH or not adv.oauth_configured(provider):
        hint = " Ajoutez les clés dans .env (voir .env.example)." if settings.DEBUG else ""
        messages.error(request, f"La connexion {provider.title()} n'est pas configurée sur ce serveur.{hint}")
        return redirect('login')
    role = request.GET.get('role')
    request.session['oauth_role'] = role if role in SIGNUP_URLS else None  # None = venu de la page de connexion
    return redirect(adv.oauth_authorize_url(request, provider))


def oauth_callback(request, provider):
    state = request.session.pop('oauth_state', None)
    code = request.GET.get('code')
    if provider not in adv.OAUTH or not code or not state or not secrets.compare_digest(state, request.GET.get('state', '')):
        messages.error(request, "Erreur lors de la connexion sociale. Veuillez réessayer.")
        return redirect('login')
    try:
        uid, email, prenom, nom, verified = adv.oauth_fetch_profile(request, provider, code)
    except (urllib.error.URLError, KeyError, ValueError):
        messages.error(request, "Erreur lors de la connexion sociale. Veuillez réessayer.")
        return redirect('login')
    if not email or not verified:
        messages.error(request, f"Votre compte {provider.title()} n'a pas d'email vérifié.")
        return redirect('login')
    role = request.session.pop('oauth_role', None)  # rôle = inscription ; None = page de connexion
    user = adv.find_social_user(provider, uid)
    if user and not role:
        messages.success(request, f"Connexion réussie avec {provider.title()}. Bienvenue, {user.prenom}.")
        return complete_login(request, user)
    existing = user or Utilisateur.objects.filter(email__iexact=email).first()
    if existing:
        # Email déjà utilisé : popup puis connexion par mot de passe ; le compte social est lié ensuite
        adv.set_pending_link(request, provider, uid, existing.email)
        adv.flash_email_exists(request, existing.email, provider)
        return redirect(SIGNUP_URLS[role] if role else 'login')
    # Nouveau compte : on termine l'inscription sur la page du rôle (ou on laisse choisir le rôle)
    adv.set_pending_social(request, provider, uid, email, prenom, nom)
    messages.info(request, f"Aucun compte pour {email} : terminez votre inscription.")
    return redirect(SIGNUP_URLS.get(role, 'signup_choice'))


def oauth_cancel(request):
    adv.clear_pending_social(request)
    return redirect('login')
