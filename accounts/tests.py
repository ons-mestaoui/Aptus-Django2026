import re
import time
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings

from accounts import auth_advanced as adv
from accounts.models import SocialAccount, Utilisateur


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class AuthAdvancedTests(TestCase):
    def send_code(self, email='a@test.tn', url='/inscription/'):
        return self.client.post(url, {'action': 'send_code', 'email': email})

    def mailed_code(self, n=-1):
        return re.search(r'(\d{6})', mail.outbox[n].subject).group(1)

    def verify(self, email='a@test.tn', url='/inscription/'):
        self.send_code(email, url)
        return self.client.post(url, {'action': 'verify_code', 'code': self.mailed_code()})

    def signup(self, email='a@test.tn'):
        self.verify(email)
        return self.client.post('/inscription/', {'nom': 'N', 'prenom': 'P', 'password': 'password1',
                                                  'password_confirm': 'password1'})

    def test_code_first_then_account_created_verified_and_logged_in_on_profile(self):
        r = self.send_code()
        self.assertRedirects(r, '/inscription/', fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.mailed_code(), mail.outbox[0].alternatives[0][0])  # version HTML
        self.assertFalse(Utilisateur.objects.exists())  # aucun compte avant la vérification
        self.assertIn('Un code à 6 chiffres a été envoyé à <b>a@test.tn</b>', self.client.get('/inscription/').content.decode())
        self.client.post('/inscription/', {'action': 'verify_code', 'code': self.mailed_code()})
        self.assertIn('vérifié', self.client.get('/inscription/').content.decode())
        r = self.client.post('/inscription/', {'nom': 'N', 'prenom': 'P', 'email': 'pirate@test.tn',
                                               'password': 'password1', 'password_confirm': 'password1'})
        self.assertRedirects(r, '/profil/', fetch_redirect_response=False)
        u = Utilisateur.objects.get()
        self.assertEqual(u.email, 'a@test.tn')  # l'email posté est ignoré : seul l'email vérifié compte
        self.assertTrue(u.est_verifie)
        self.assertEqual(self.client.session['user_id'], u.id_utilisateur)
        self.assertNotIn('signup_verified', self.client.session)
        page = self.client.get('/profil/').content.decode()
        self.assertIn('finalisez votre compte', page)
        self.assertIn('/parametres/?tab=security#twofa', page)

    def test_details_without_verified_code_are_refused(self):
        r = self.client.post('/inscription/', {'nom': 'N', 'prenom': 'P', 'email': 'a@test.tn',
                                               'password': 'password1', 'password_confirm': 'password1'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Utilisateur.objects.exists())

    def test_wrong_code_limited_and_expired_code_refused(self):
        self.send_code()
        for _ in range(adv.SIGNUP_CODE_TRIES):
            self.client.post('/inscription/', {'action': 'verify_code', 'code': '000000' if self.mailed_code() != '000000' else '111111'})
        r = self.client.post('/inscription/', {'action': 'verify_code', 'code': self.mailed_code()}, follow=True)
        self.assertContains(r, 'essais : demandez un nouveau code')  # bon code, mais trop tard
        self.assertNotIn('signup_verified', self.client.session)
        # renvoi limité à 1 par minute
        self.client.post('/inscription/', {'action': 'resend_code'})
        self.assertEqual(len(mail.outbox), 1)
        # code expiré
        with mock.patch('accounts.auth_advanced.time.time', return_value=time.time() + adv.SIGNUP_RESEND_DELAY + 1):
            self.client.post('/inscription/', {'action': 'resend_code'})
        self.assertEqual(len(mail.outbox), 2)
        with mock.patch('accounts.auth_advanced.time.time', return_value=time.time() + adv.SIGNUP_CODE_TTL + 120):
            r = self.client.post('/inscription/', {'action': 'verify_code', 'code': self.mailed_code()}, follow=True)
        self.assertContains(r, 'Code expiré')
        self.assertNotIn('signup_verified', self.client.session)

    def test_existing_email_shows_popup_to_login(self):
        Utilisateur.objects.create(prenom='P', email='a@test.tn', mot_de_passe='x', role='Candidat')
        page = self.send_code('A@test.tn', '/inscription/tuteur/').content.decode()
        self.assertIn('Ce compte existe déjà', page)
        self.assertIn('/connexion/?email=a%40test.tn', page)
        self.assertEqual(len(mail.outbox), 0)
        self.assertIn('value="a@test.tn"', self.client.get('/connexion/?email=a%40test.tn').content.decode())

    def test_entreprise_and_tuteur_signup_after_code(self):
        self.verify('acme@test.tn', '/inscription/entreprise/')
        self.client.post('/inscription/entreprise/', {'password': 'password1', 'password_confirm': 'password1'})
        self.assertFalse(Utilisateur.objects.exists())  # raison sociale obligatoire
        r = self.client.post('/inscription/entreprise/', {'raison_sociale': 'Acme', 'password': 'password1', 'password_confirm': 'password1'})
        self.assertRedirects(r, '/profil/', fetch_redirect_response=False)
        u = Utilisateur.objects.get(email='acme@test.tn')
        self.assertEqual((u.role, u.est_verifie, u.entreprise_profile.siret), ('Entreprise', True, None))
        self.client.get('/deconnexion/')
        self.verify('tut@test.tn', '/inscription/tuteur/')
        self.client.post('/inscription/tuteur/', {'nom': 'T', 'prenom': 'U', 'specialite': 'IA',
                                                  'password': 'password1', 'password_confirm': 'password1'})
        self.assertEqual(Utilisateur.objects.get(email='tut@test.tn').role, 'Tuteur')

    def test_change_email_resets_steps(self):
        self.verify()
        self.client.get('/inscription/?changer_email=1')
        self.assertNotIn('signup_verified', self.client.session)
        self.assertIn('Recevoir le code', self.client.get('/inscription/').content.decode())
        # changer d'email ne permet pas de contourner le délai entre deux envois
        self.send_code('autre@test.tn')
        self.assertEqual(len(mail.outbox), 1)

    def test_send_code_twice_within_delay_sends_one_email(self):
        self.send_code()
        self.send_code()
        self.assertEqual(len(mail.outbox), 1)

    def test_old_unverified_account_link_logs_in_on_profile(self):
        u = Utilisateur.objects.create(prenom='P', email='old@test.tn', mot_de_passe='password1', role='Candidat', est_verifie=False)
        self.client.post('/auth/verification/renvoyer/', {'email': 'old@test.tn'})
        link = re.search(r'/auth/verification/[^/\s"]+/', mail.outbox[0].body).group(0)
        with mock.patch('django.core.signing.time.time', return_value=time.time() + adv.VERIFY_MAX_AGE + 60):
            self.client.get(link)  # lien expiré
        self.assertNotIn('user_id', self.client.session)
        self.assertRedirects(self.client.get(link), '/profil/', fetch_redirect_response=False)
        u.refresh_from_db()
        self.assertTrue(u.est_verifie)
        self.client.get('/deconnexion/')
        self.client.get(link)  # usage unique
        self.assertNotIn('user_id', self.client.session)

    def test_profile_saves_candidate_bio_and_completion(self):
        self.signup()
        self.client.post('/profil/', {'nom': 'N', 'prenom': 'P', 'email': 'a@test.tn', 'telephone': '1', 'ville': 'Tunis',
                                      'date_naissance': '2000-01-01', 'bio': 'Dev', 'niveauEtudes': 'Bac+5',
                                      'niveau': 'Junior', 'competences': 'Python'})
        u = Utilisateur.objects.get(email='a@test.tn')
        self.assertEqual(u.profil.bio, 'Dev')
        self.assertIn('Profil complété à <b>100 %</b>', self.client.get('/profil/').content.decode())

    def test_reset_password(self):
        Utilisateur.objects.create(prenom='P', email='b@test.tn', mot_de_passe='x', role='Candidat')
        self.client.post('/auth/mot-de-passe-oublie/', {'email': 'b@test.tn'})
        token = re.search(r'/auth/reinitialiser/(\w+)/', mail.outbox[0].body).group(1)
        self.client.post(f'/auth/reinitialiser/{token}/', {'password': 'newpass123', 'password_confirm': 'newpass123'})
        self.client.post('/login/', {'email': 'b@test.tn', 'password': 'newpass123'})
        self.assertIn('user_id', self.client.session)
        # le token est à usage unique
        self.assertIsNone(adv.user_from_reset_token(token))

    def test_idle_timeout(self):
        Utilisateur.objects.create(prenom='P', email='c@test.tn', mot_de_passe='password1', role='Candidat')
        self.client.post('/login/', {'email': 'c@test.tn', 'password': 'password1'})
        s = self.client.session
        s['last_activity'] = time.time() - 3600
        s.save()
        self.client.get('/login/')
        self.assertNotIn('user_id', self.client.session)

    def test_oauth_callback_rejects_bad_state_and_unconfigured(self):
        self.client.get('/auth/oauth/google/')  # non configuré -> retour login
        r = self.client.get('/auth/oauth/google/callback/?code=x&state=bad')
        self.assertRedirects(r, '/connexion/', fetch_redirect_response=False)
        with self.settings(GOOGLE_CLIENT_ID='i', GOOGLE_CLIENT_SECRET='s'):
            self.assertIn('accounts.google.com', self.client.get('/auth/oauth/google/')['Location'])


class TwoFactorTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()  # compteur d'échecs 2FA

    def test_login_2fa_locked_after_5_wrong_codes(self):
        from accounts import two_factor as tf
        secret = tf.generate_secret()
        Utilisateur.objects.create(prenom='P', email='f@test.tn', mot_de_passe='password1', role='Candidat',
                                   two_factor_enabled=True, two_factor_secret=secret)
        good = tf._code(secret, int(time.time() // 30))
        for _ in range(5):
            self.client.post('/login/', {'email': 'f@test.tn', 'password': 'password1', 'code': '000000' if good != '000000' else '111111'})
        r = self.client.post('/login/', {'email': 'f@test.tn', 'password': 'password1', 'code': good})
        self.assertContains(r, 'réessayez dans 5 minutes')
        self.assertNotIn('user_id', self.client.session)

    def test_totp_rfc6238_vector(self):
        from accounts import two_factor as tf
        import base64
        secret = base64.b32encode(b'12345678901234567890').decode()
        self.assertEqual(tf._code(secret, 59 // 30), '287082')  # vecteur RFC 6238 (8 chiffres: 94287082)

    def test_2fa_in_settings_security_then_login_requires_code(self):
        from accounts import two_factor as tf
        u = Utilisateur.objects.create(prenom='P', email='e@test.tn', mot_de_passe='password1', role='Candidat')
        self.client.post('/login/', {'email': 'e@test.tn', 'password': 'password1'})
        # l'ancien lien renvoie vers Paramètres > Sécurité, où se trouve le QR code
        self.assertEqual(self.client.get('/auth/2fa/configurer/')['Location'], '/parametres/?tab=security#twofa')
        self.assertContains(self.client.get('/parametres/?tab=security'), 'id="twofa"')
        secret = self.client.session['2fa_setup_secret']
        self.client.post('/parametres/', {'action': 'enable_2fa', 'code': '000000' if tf._code(secret, int(time.time() // 30)) != '000000' else '111111'})
        u.refresh_from_db()
        self.assertFalse(u.two_factor_enabled)
        r = self.client.post('/parametres/', {'action': 'enable_2fa', 'code': tf._code(secret, int(time.time() // 30))})
        self.assertEqual(r['Location'], '/parametres/?tab=security#twofa')
        u.refresh_from_db()
        self.assertTrue(u.two_factor_enabled)
        # connexion : le code se saisit dans le champ « Code 2FA » de la page de connexion
        self.client.logout(); self.client.cookies.clear()
        self.assertIn('name="code"', self.client.get('/connexion/').content.decode())
        r = self.client.post('/login/', {'email': 'e@test.tn', 'password': 'password1'})
        self.assertContains(r, 'saisissez aussi le code')
        self.assertNotIn('user_id', self.client.session)
        good = tf._code(secret, int(time.time() // 30))
        self.client.post('/login/', {'email': 'e@test.tn', 'password': 'password1', 'code': '000000' if good != '000000' else '111111'})
        self.assertNotIn('user_id', self.client.session)
        self.client.post('/login/', {'email': 'e@test.tn', 'password': 'password1', 'code': good})
        self.assertEqual(self.client.session['user_id'], u.id_utilisateur)
        # désactivation depuis les paramètres
        self.client.post('/parametres/', {'action': 'disable_2fa', 'code': tf._code(secret, int(time.time() // 30))})
        u.refresh_from_db()
        self.assertFalse(u.two_factor_enabled)


class SocialSignupTests(TestCase):
    PROFILE = ('g-1', 'new@test.tn', 'Nour', 'Ben', True)

    def callback(self, role=None, profile=PROFILE, provider='google'):
        s = self.client.session
        s['oauth_state'], s['oauth_role'] = 'st', role
        s.save()
        with mock.patch.object(adv, 'oauth_fetch_profile', return_value=profile):
            return self.client.get(f'/auth/oauth/{provider}/callback/?code=c&state=st')

    def test_new_account_from_role_page_goes_back_to_that_signup(self):
        r = self.callback('Tuteur')
        self.assertRedirects(r, '/inscription/tuteur/', fetch_redirect_response=False)
        self.assertEqual(self.client.session['pending_social']['email'], 'new@test.tn')
        self.assertFalse(Utilisateur.objects.filter(email='new@test.tn').exists())  # rien créé encore
        page = self.client.get('/inscription/tuteur/').content.decode()
        self.assertIn("new@test.tn", page)  # email fourni par Google, non modifiable
        self.assertNotIn('name="email"', page)
        self.assertNotIn('name="password"', page)

    def test_new_account_from_login_goes_to_role_choice(self):
        r = self.callback(None)
        self.assertRedirects(r, '/inscription/choix/', fetch_redirect_response=False)

    def test_complete_tuteur_signup_logs_in_on_profile(self):
        self.callback('Tuteur')
        r = self.client.post('/inscription/tuteur/', {'nom': 'Ben', 'prenom': 'Nour', 'specialite': 'IA'})
        self.assertRedirects(r, '/profil/', fetch_redirect_response=False)
        u = Utilisateur.objects.get(email='new@test.tn')
        self.assertEqual((u.role, u.est_verifie), ('Tuteur', True))
        self.assertTrue(SocialAccount.objects.filter(utilisateur=u, provider='google').exists())
        self.assertEqual(self.client.session['user_id'], u.id_utilisateur)
        self.assertNotIn('pending_social', self.client.session)

    def test_entreprise_requires_raison_sociale_in_social_mode(self):
        self.callback('Entreprise')
        self.client.post('/inscription/entreprise/', {})
        self.assertFalse(Utilisateur.objects.filter(email='new@test.tn').exists())
        self.client.post('/inscription/entreprise/', {'raison_sociale': 'Acme'})
        u = Utilisateur.objects.get(email='new@test.tn')
        self.assertEqual(u.role, 'Entreprise')
        self.assertEqual(self.client.session['user_id'], u.id_utilisateur)

    def test_signup_with_existing_email_shows_popup_then_password_links_account(self):
        old = Utilisateur.objects.create(prenom='P', email='new@test.tn', mot_de_passe='password1', role='Entreprise', est_verifie=False)
        r = self.callback('Tuteur')
        self.assertRedirects(r, '/inscription/tuteur/', fetch_redirect_response=False)
        self.assertNotIn('user_id', self.client.session)  # pas de connexion sans mot de passe
        page = self.client.get('/inscription/tuteur/').content.decode()
        self.assertIn('Ce compte existe déjà', page)
        self.assertIn('/connexion/?email=new%40test.tn', page)
        self.assertIn('votre compte Google sera ensuite lié', page)
        self.assertNotIn('Ce compte existe déjà', self.client.get('/inscription/tuteur/').content.decode())  # affiché une fois
        # page de connexion : email prérempli, mot de passe -> connecté + Google lié + email vérifié
        self.assertIn('value="new@test.tn"', self.client.get('/connexion/?email=new%40test.tn').content.decode())
        self.client.post('/connexion/', {'email': 'new@test.tn', 'password': 'password1'})
        old.refresh_from_db()
        self.assertEqual(self.client.session['user_id'], old.id_utilisateur)
        self.assertTrue(old.est_verifie)
        self.assertTrue(SocialAccount.objects.filter(utilisateur=old, provider='google', uid='g-1').exists())
        self.assertEqual(Utilisateur.objects.count(), 1)

    def test_login_with_google_linked_account_is_direct(self):
        u = Utilisateur.objects.create(prenom='P', email='new@test.tn', mot_de_passe='', role='Candidat')
        SocialAccount.objects.create(utilisateur=u, provider='google', uid='g-1')
        self.callback(None)  # bouton de la page de connexion
        self.assertEqual(self.client.session['user_id'], u.id_utilisateur)

    def test_signup_with_google_linked_account_still_shows_popup(self):
        u = Utilisateur.objects.create(prenom='P', email='new@test.tn', mot_de_passe='', role='Candidat')
        SocialAccount.objects.create(utilisateur=u, provider='google', uid='g-1')
        self.callback('Candidat')
        self.assertNotIn('user_id', self.client.session)
        self.assertIn('Ce compte existe déjà', self.client.get('/inscription/').content.decode())

    def test_login_with_google_existing_unlinked_email_shows_popup_on_login(self):
        Utilisateur.objects.create(prenom='P', email='new@test.tn', mot_de_passe='password1', role='Candidat')
        r = self.callback(None)
        self.assertRedirects(r, '/connexion/', fetch_redirect_response=False)
        self.assertNotIn('user_id', self.client.session)
        page = self.client.get('/connexion/').content.decode()
        self.assertIn('Ce compte existe déjà', page)
        self.assertIn('value="new@test.tn"', page)  # email prérempli derrière le popup
        self.assertFalse(SocialAccount.objects.exists())

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_popup_forgot_password_sends_reset_email(self):
        Utilisateur.objects.create(prenom='P', email='new@test.tn', mot_de_passe='', role='Candidat')
        self.callback('Candidat')
        self.assertIn('/auth/mot-de-passe-oublie/', self.client.get('/inscription/').content.decode())
        self.client.post('/auth/mot-de-passe-oublie/', {'email': 'new@test.tn'})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('/auth/reinitialiser/', mail.outbox[0].body)

    def test_cancel_clears_pending(self):
        self.callback('Tuteur')
        self.client.get('/auth/oauth/annuler/')
        self.assertNotIn('pending_social', self.client.session)

    def test_oauth_start_stores_role(self):
        with self.settings(GOOGLE_CLIENT_ID='i', GOOGLE_CLIENT_SECRET='s'):
            self.client.get('/auth/oauth/google/?role=Tuteur')
            self.assertEqual(self.client.session['oauth_role'], 'Tuteur')
            self.client.get('/auth/oauth/google/')
            self.assertIsNone(self.client.session['oauth_role'])
