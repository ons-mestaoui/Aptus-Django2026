import re
import time
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings

from accounts import auth_advanced as adv
from accounts.models import SocialAccount, Utilisateur


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class AuthAdvancedTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()  # limite de renvoi du lien

    def signup(self, email='a@test.tn', url='/inscription/', **fields):
        return self.client.post(url, {'email': email, 'nom': 'N', 'prenom': 'P', 'password': 'password1',
                                      'password_confirm': 'password1', **fields})

    def open_mailed_link(self):
        return self.client.get(re.search(r'/auth/verification/[^/\s"]+/', mail.outbox[-1].body).group(0))

    def test_signup_sends_link_and_blocks_access_until_clicked(self):
        r = self.signup('A@Test.tn')
        self.assertRedirects(r, '/auth/verification/envoyee/', fetch_redirect_response=False)
        u = Utilisateur.objects.get()
        self.assertEqual(u.email, 'a@test.tn')
        self.assertFalse(u.est_verifie)
        self.assertNotIn('user_id', self.client.session)  # pas d'accès au site
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('<b>a@test.tn</b>', self.client.get('/auth/verification/envoyee/').content.decode())
        # connexion refusée tant que le lien n'est pas cliqué
        self.assertContains(self.client.post('/connexion/', {'email': 'a@test.tn', 'password': 'password1'}), 'pas encore activé')
        self.assertNotIn('user_id', self.client.session)
        # clic sur le lien -> email vérifié, connecté sur le Profil
        self.assertRedirects(self.open_mailed_link(), '/profil/', fetch_redirect_response=False)
        u.refresh_from_db()
        self.assertTrue(u.est_verifie)
        self.assertEqual(self.client.session['user_id'], u.id_utilisateur)
        page = self.client.get('/profil/').content.decode()
        self.assertIn('finalisez votre compte', page)
        self.assertIn('/parametres/?tab=security#twofa', page)

    def test_existing_email_shows_popup_to_login(self):
        Utilisateur.objects.create(prenom='P', email='a@test.tn', mot_de_passe='x', role='Candidat')
        page = self.signup('A@test.tn', '/inscription/tuteur/', specialite='IA').content.decode()
        self.assertIn('Ce compte existe déjà', page)
        self.assertIn('/connexion/?email=a%40test.tn', page)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(Utilisateur.objects.count(), 1)
        self.assertIn('value="a@test.tn"', self.client.get('/connexion/?email=a%40test.tn').content.decode())

    def test_entreprise_and_tuteur_signup_wait_for_link(self):
        self.signup('acme@test.tn', '/inscription/entreprise/')
        self.assertFalse(Utilisateur.objects.exists())  # raison sociale obligatoire
        r = self.signup('acme@test.tn', '/inscription/entreprise/', raison_sociale='Acme')
        self.assertRedirects(r, '/auth/verification/envoyee/', fetch_redirect_response=False)
        u = Utilisateur.objects.get(email='acme@test.tn')
        self.assertEqual((u.role, u.est_verifie, u.entreprise_profile.siret), ('Entreprise', False, None))
        self.signup('tut@test.tn', '/inscription/tuteur/', specialite='IA')
        self.assertEqual(Utilisateur.objects.get(email='tut@test.tn').role, 'Tuteur')
        self.assertEqual(len(mail.outbox), 2)

    def test_old_unverified_account_link_logs_in_on_profile(self):
        u = Utilisateur.objects.create(prenom='P', email='old@test.tn', mot_de_passe='password1', role='Candidat', est_verifie=False)
        self.client.post('/auth/verification/renvoyer/', {'email': 'old@test.tn'})
        self.client.post('/auth/verification/renvoyer/', {'email': 'old@test.tn'})
        self.assertEqual(len(mail.outbox), 1)  # au plus un lien par minute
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
        self.open_mailed_link()
        self.client.post('/profil/', {'nom': 'N', 'prenom': 'P', 'email': 'a@test.tn', 'telephone': '1', 'ville': 'Tunis',
                                      'date_naissance': '2000-01-01', 'bio': 'Dev', 'niveauEtudes': 'Bac+5',
                                      'niveau': 'Junior', 'competences': 'Python'})
        u = Utilisateur.objects.get(email='a@test.tn')
        self.assertEqual(u.profil.bio, 'Dev')
        self.assertIn('Profil complété à <b>100 %</b>', self.client.get('/profil/').content.decode())

    def test_invalid_email_rejected_on_signup_profile_and_admin(self):
        bad = 'adresse email est invalide'
        self.assertContains(self.signup('pas-un-email'), bad)
        self.assertFalse(Utilisateur.objects.exists())
        self.signup()
        self.open_mailed_link()
        self.assertContains(self.client.post('/profil/', {'nom': 'N', 'prenom': 'P', 'email': 'abc@'}, follow=True), bad)
        self.assertTrue(Utilisateur.objects.filter(email='a@test.tn').exists())  # email inchangé
        Utilisateur.objects.create(prenom='A', email='admin@test.tn', mot_de_passe='password1', role='Admin')
        self.client.post('/login/', {'email': 'admin@test.tn', 'password': 'password1'})
        r = self.client.post('/utilisateurs/creer/', {'nom': 'X', 'prenom': 'Y', 'email': 'x@@test', 'password': 'password1'})
        self.assertContains(r, bad)
        self.assertFalse(Utilisateur.objects.filter(nom='X').exists())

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
            # se reconnecter avec le mot de passe ne remet pas le compteur à zéro
            self.client.post('/login/', {'email': 'f@test.tn', 'password': 'password1'})
            self.client.post('/auth/2fa/', {'code': '000000' if good != '000000' else '111111'})
        self.client.post('/login/', {'email': 'f@test.tn', 'password': 'password1'})
        r = self.client.post('/auth/2fa/', {'code': good}, follow=True)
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
        # connexion : « Se connecter » avec le mot de passe -> popup du code 2FA sur la page de connexion
        self.client.logout(); self.client.cookies.clear()
        self.assertNotIn('id="twofa-dialog"', self.client.get('/connexion/').content.decode())  # pas de popup sans mot de passe
        self.client.post('/login/', {'email': 'e@test.tn', 'password': 'wrong-pass'})
        self.assertNotIn('pending_2fa', self.client.session)  # mauvais mot de passe : pas de popup
        r = self.client.post('/login/', {'email': 'e@test.tn', 'password': 'password1'}, follow=True)
        self.assertRedirects(r, '/connexion/')
        page = r.content.decode()
        self.assertIn('name="code"', page[page.index('id="twofa-dialog"'):])
        self.assertNotIn('user_id', self.client.session)
        good = tf._code(secret, int(time.time() // 30))
        r = self.client.post('/auth/2fa/', {'code': '000000' if good != '000000' else '111111'}, follow=True)
        self.assertContains(r, 'Code 2FA invalide')  # erreur affichée dans le popup, qui reste ouvert
        self.assertContains(r, 'id="twofa-dialog"')
        self.assertNotIn('user_id', self.client.session)
        r = self.client.post('/auth/2fa/', {'code': good})
        self.assertRedirects(r, '/offres/', fetch_redirect_response=False)  # interface du rôle Candidat
        self.assertEqual(self.client.session['user_id'], u.id_utilisateur)
        # Annuler ferme le popup et oublie la vérification en cours
        self.client.logout(); self.client.cookies.clear()
        self.client.post('/login/', {'email': 'e@test.tn', 'password': 'password1'})
        self.assertNotIn('id="twofa-dialog"', self.client.get('/connexion/?annuler_2fa=1').content.decode())
        self.assertNotIn('pending_2fa', self.client.session)
        self.client.post('/login/', {'email': 'e@test.tn', 'password': 'password1'})
        self.client.post('/auth/2fa/', {'code': good})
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

    def test_login_with_google_and_2fa_asks_code_in_popup(self):
        from django.core.cache import cache
        from accounts import two_factor as tf
        cache.clear()
        secret = tf.generate_secret()
        u = Utilisateur.objects.create(prenom='P', email='new@test.tn', mot_de_passe='', role='Candidat',
                                       two_factor_enabled=True, two_factor_secret=secret)
        SocialAccount.objects.create(utilisateur=u, provider='google', uid='g-1')
        self.assertRedirects(self.callback(None), '/connexion/', fetch_redirect_response=False)
        self.assertNotIn('user_id', self.client.session)
        self.assertContains(self.client.get('/connexion/'), 'id="twofa-dialog"')
        self.client.post('/auth/2fa/', {'code': tf._code(secret, int(time.time() // 30))})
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
