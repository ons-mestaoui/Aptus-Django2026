"""Fonctions avancées d'authentification : vérification email, reset mot de passe, OAuth Google/GitHub."""
import hmac
import json
import logging
import secrets
import time
import urllib.parse
import urllib.request
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.core import signing
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .models import SocialAccount, Utilisateur

RESET_VALIDITY = timedelta(hours=1)
VERIFY_MAX_AGE = 48 * 3600  # validité du lien de vérification (s)
_verify_signer = signing.TimestampSigner(salt='aptus-verify')
logger = logging.getLogger(__name__)

OAUTH = {
    'google': {
        'auth_url': 'https://accounts.google.com/o/oauth2/v2/auth',
        'token_url': 'https://oauth2.googleapis.com/token',
        'user_url': 'https://openidconnect.googleapis.com/v1/userinfo',
        'scope': 'openid email profile',
    },
    'github': {
        'auth_url': 'https://github.com/login/oauth/authorize',
        'token_url': 'https://github.com/login/oauth/access_token',
        'user_url': 'https://api.github.com/user',
        'scope': 'read:user user:email',
    },
}


def _send(request, to, subject, text, html_message=None, dev_hint=''):
    """Envoie l'email ; False (et message d'erreur) si le SMTP échoue."""
    try:
        send_mail(subject, f"{text}\n\nÉquipe Aptus", settings.DEFAULT_FROM_EMAIL, [to], html_message=html_message)
    except Exception:  # SMTP indisponible : on prévient au lieu d'échouer en silence
        logger.exception("Envoi d'email impossible vers %s", to)
        messages.error(request, "L'email n'a pas pu être envoyé. Réessayez dans un instant.")
        return False
    # En développement (backend console) l'email n'est pas lisible : on l'affiche sur la page.
    if settings.DEBUG and 'console' in settings.EMAIL_BACKEND and dev_hint:
        messages.info(request, f"[DEV] {dev_hint}")
    return True


def send_verification_email(request, user):
    user.token_verification = secrets.token_hex(32)
    user.save(update_fields=['token_verification'])
    # Jeton signé + horodaté : expire après VERIFY_MAX_AGE, et reste à usage unique via la base
    signed = _verify_signer.sign(user.token_verification)
    link = request.build_absolute_uri(reverse('auth_verify_email', args=[signed]))
    html = render_to_string('accounts/emails/verify_email.html',
                            {'user': user, 'link': link, 'hours': VERIFY_MAX_AGE // 3600})
    _send(request, user.email, "Aptus — Confirmez votre adresse email",
          f"Bonjour {user.prenom or user.nom}, confirmez votre adresse email (lien valable 48 h) :\n\n{link}",
          html, f"Lien email : {link}")


def user_from_verification_token(signed):
    """Retourne (utilisateur ou None, lien_expiré)."""
    try:
        token = _verify_signer.unsign(signed, max_age=VERIFY_MAX_AGE)
    except signing.SignatureExpired:
        return None, True
    except signing.BadSignature:
        return None, False
    return Utilisateur.objects.filter(token_verification=token).first(), False


def send_reset_email(request, user):
    user.reset_token = secrets.token_hex(32)
    user.token_expires = timezone.now() + RESET_VALIDITY
    user.save(update_fields=['reset_token', 'token_expires'])
    link = request.build_absolute_uri(reverse('auth_reset_password', args=[user.reset_token]))
    _send(request, user.email, "Aptus — Réinitialisation du mot de passe",
          f"Cliquez sur le lien (valable 1 heure) pour choisir un nouveau mot de passe :\n\n{link}",
          dev_hint=f"Lien email : {link}")


def user_from_reset_token(token):
    return Utilisateur.objects.filter(reset_token=token, token_expires__gt=timezone.now()).first()


# ── Code de vérification envoyé AVANT l'inscription ──
SIGNUP_CODE_TTL = 600        # validité du code (s)
SIGNUP_CODE_TRIES = 5        # essais par code
SIGNUP_RESEND_DELAY = 60     # délai avant de redemander un code (s)
SIGNUP_VERIFIED_TTL = 1800   # temps pour finir le formulaire une fois l'email vérifié (s)


def send_signup_code(request, email):
    """Envoie un nouveau code ; au plus un envoi par SIGNUP_RESEND_DELAY et par navigateur (anti-spam)."""
    # 'signup_code_sent' survit à « Changer d'email » : sinon on contournerait le délai
    wait = int(SIGNUP_RESEND_DELAY - (time.time() - request.session.get('signup_code_sent', 0)))
    if wait > 0:
        messages.error(request, f"Patientez {wait} s avant de redemander un code.")
        return False
    code = f"{secrets.randbelow(10 ** 6):06d}"
    request.session.pop('signup_verified', None)
    request.session['signup_code'] = {'email': email, 'code': code, 'ts': time.time(), 'tries': 0}
    html = render_to_string('accounts/emails/signup_code.html', {'code': code, 'minutes': SIGNUP_CODE_TTL // 60})
    if not _send(request, email, f"Aptus — Votre code de vérification : {code}",
                 f"Votre code de vérification Aptus : {code}\nIl est valable {SIGNUP_CODE_TTL // 60} minutes.",
                 html, f"Code email : {code}"):
        request.session.pop('signup_code')  # échec d'envoi : on reste sur l'étape email
        return False
    request.session['signup_code_sent'] = time.time()
    return True


def resend_signup_code(request):
    p = request.session.get('signup_code')
    if p and send_signup_code(request, p['email']):
        messages.success(request, f"Nouveau code envoyé à {p['email']}.")


def check_signup_code(request, code):
    p = request.session.get('signup_code')
    if not p or time.time() - p['ts'] > SIGNUP_CODE_TTL:
        request.session.pop('signup_code', None)
        messages.error(request, "Code expiré : saisissez à nouveau votre email pour en recevoir un nouveau.")
        return False
    if p['tries'] >= SIGNUP_CODE_TRIES:
        messages.error(request, "Trop d'essais : demandez un nouveau code.")
        return False
    p['tries'] += 1
    request.session.modified = True  # dict imbriqué modifié sur place
    if not hmac.compare_digest(p['code'], (code or '').strip()):
        messages.error(request, f"Code incorrect ({SIGNUP_CODE_TRIES - p['tries']} essai(s) restant(s)).")
        return False
    request.session.pop('signup_code')
    request.session['signup_verified'] = {'email': p['email'], 'ts': time.time()}
    return True


def get_signup_identity(request):
    """Email prouvé pour l'inscription : profil Google/GitHub en attente, ou email validé par code."""
    social = get_pending_social(request)
    if social:
        return social
    v = request.session.get('signup_verified')
    if v and time.time() - v['ts'] <= SIGNUP_VERIFIED_TTL:
        return v
    request.session.pop('signup_verified', None)
    return None


def clear_signup_email(request):
    request.session.pop('signup_code', None)
    request.session.pop('signup_verified', None)


# ── OAuth ──
def oauth_configured(provider):
    return bool(getattr(settings, f'{provider.upper()}_CLIENT_ID', '') and getattr(settings, f'{provider.upper()}_CLIENT_SECRET', ''))


def _http(url, data=None, headers=None):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data else None,
                                 headers={'Accept': 'application/json', 'User-Agent': 'Aptus', **(headers or {})})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode())


def oauth_authorize_url(request, provider):
    state = secrets.token_urlsafe(24)
    request.session['oauth_state'] = state
    cfg = OAUTH[provider]
    params = {
        'client_id': getattr(settings, f'{provider.upper()}_CLIENT_ID'),
        'redirect_uri': request.build_absolute_uri(reverse('auth_oauth_callback', args=[provider])),
        'scope': cfg['scope'], 'state': state,
        'prompt': 'select_account',  # toujours afficher le sélecteur de comptes
    }
    if provider == 'google':
        params['response_type'] = 'code'
    return f"{cfg['auth_url']}?{urllib.parse.urlencode(params)}"


def oauth_fetch_profile(request, provider, code):
    """Échange le code puis renvoie (uid, email, prenom, nom, email_verifie)."""
    cfg = OAUTH[provider]
    token = _http(cfg['token_url'], {
        'client_id': getattr(settings, f'{provider.upper()}_CLIENT_ID'),
        'client_secret': getattr(settings, f'{provider.upper()}_CLIENT_SECRET'),
        'code': code, 'grant_type': 'authorization_code',
        'redirect_uri': request.build_absolute_uri(reverse('auth_oauth_callback', args=[provider])),
    })['access_token']
    auth = {'Authorization': f'Bearer {token}'}
    info = _http(cfg['user_url'], headers=auth)
    if provider == 'google':
        return (info['sub'], info.get('email'), info.get('given_name') or '', info.get('family_name') or '',
                bool(info.get('email_verified')))
    # GitHub : l'email du profil peut être privé -> /user/emails
    email, verified = info.get('email'), False
    for e in _http('https://api.github.com/user/emails', headers=auth):
        if e.get('primary') and e.get('verified'):
            email, verified = e['email'], True
    parts = (info.get('name') or info.get('login') or '').split(' ', 1)
    return str(info['id']), email, parts[0], parts[1] if len(parts) > 1 else '', verified


PENDING_SOCIAL_TTL = 900


def link_social(user, provider, uid):
    SocialAccount.objects.get_or_create(provider=provider, uid=uid, defaults={'utilisateur': user})


def find_social_user(provider, uid):
    """Compte déjà lié à ce profil Google/GitHub (un email identique ne suffit pas : mot de passe exigé)."""
    link = SocialAccount.objects.filter(provider=provider, uid=uid).select_related('utilisateur').first()
    return link.utilisateur if link else None


def set_pending_link(request, provider, uid, email):
    """Liaison Google/GitHub en attente : appliquée après une connexion par mot de passe (+ 2FA)."""
    request.session['pending_link'] = {'provider': provider, 'uid': uid, 'email': email.lower(), 'ts': time.time()}


def link_pending_social(request, user):
    p = request.session.pop('pending_link', None)
    if not p or time.time() - p['ts'] > PENDING_SOCIAL_TTL or p['email'] != user.email.lower():
        return
    link_social(user, p['provider'], p['uid'])
    if not user.est_verifie:  # le fournisseur a prouvé la propriété de l'email
        user.est_verifie, user.token_verification = True, None
        user.save(update_fields=['est_verifie', 'token_verification'])
    messages.success(request, f"Votre compte {p['provider'].title()} est maintenant lié : "
                              f"la prochaine fois, « Continuer avec {p['provider'].title()} » suffit.")


def flash_email_exists(request, email, provider=None):
    """Popup « Ce compte existe déjà » à afficher sur la prochaine page."""
    request.session['email_exists'] = {'email': email, 'provider': provider}


def pop_email_exists(request):
    return request.session.pop('email_exists', None)


def set_pending_social(request, provider, uid, email, prenom, nom):
    request.session['pending_social'] = {'provider': provider, 'uid': uid, 'email': email.lower(),
                                         'prenom': prenom, 'nom': nom, 'ts': time.time()}


def get_pending_social(request):
    p = request.session.get('pending_social')
    if p and time.time() - p['ts'] > PENDING_SOCIAL_TTL:
        request.session.pop('pending_social')
        return None
    return p


def clear_pending_social(request):
    request.session.pop('pending_social', None)
