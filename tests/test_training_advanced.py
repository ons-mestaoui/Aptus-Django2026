"""Tests du module formation : domaines, filtre de gros mots, prérequis, progression, annulation."""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Utilisateur, Candidat
from training import services
from training.forms import DomaineForm, FormationForm, ChapitreForm, normalize_duree
from training.models import (
    Formation, Inscription, Domaine, Chapitre, ChapitreVu, BadgeFormation, NotificationFormation,
)
from training.text_filters import find_bad_words, normalize_key, sanitize_html, validate_clean_text


def login(client, user):
    session = client.session
    session['user_id'] = user.id_utilisateur
    session['id_utilisateur'] = user.id_utilisateur
    session['role'] = user.role
    session.save()


class BaseTrainingTest(TestCase):
    def setUp(self):
        self.admin = Utilisateur.objects.create(nom='Admin', prenom='Root', email='a@t.tn', mot_de_passe='x', role='Admin')
        self.tuteur = Utilisateur.objects.create(nom='Tut', prenom='Eur', email='t@t.tn', mot_de_passe='x', role='Tuteur')
        self.tuteur2 = Utilisateur.objects.create(nom='Autre', prenom='Tut', email='t2@t.tn', mot_de_passe='x', role='Tuteur')
        self.user = Utilisateur.objects.create(nom='Cand', prenom='Idat', email='c@t.tn', mot_de_passe='x', role='Candidat')
        self.candidat = Candidat.objects.create(utilisateur=self.user)
        self.ia, _ = Domaine.objects.get_or_create(nom='Intelligence Artificielle', defaults={'alias': 'IA, AI'})  # déjà créé par la migration 0004
        self.web = Domaine.objects.create(nom='Développement Web')

    def make_formation(self, titre='Formation de test', **kw):
        kw.setdefault('domaine', self.web)
        kw.setdefault('tuteur', self.tuteur)
        kw.setdefault('description', 'Description suffisamment longue')
        return Formation.objects.create(titre=titre, **kw)

    def form_data(self, **over):
        data = {
            'titre': 'Une belle formation', 'description': '<p>Description du programme complet</p>',
            'domaine': self.web.pk, 'niveau': 'Débutant', 'duree': '10h',
            'date_formation': (timezone.localtime(timezone.now()) + timedelta(days=3)).strftime('%Y-%m-%dT%H:%M'),
            'tuteur': self.tuteur.pk, 'is_online': 'False',
        }
        data.update(over)
        return data


class TextFilterTests(TestCase):
    def test_detects_obfuscated_bad_words(self):
        for txt in ['quelle merde', 'm3rde', 'meeerde', 'f.u.c.k', 'f u c k', 'Putain!', 'fils de pute', 'ENCULÉ']:
            self.assertTrue(find_bad_words(txt), txt)

    def test_whole_words_only_no_false_positive(self):
        for txt in ['La classe de Python', 'analyse des données', 'pros and cons', 'Assistant IA', 'Scunthorpe', 'cocktail']:
            self.assertEqual(find_bad_words(txt), [], txt)

    def test_html_is_stripped_before_check(self):
        self.assertTrue(find_bad_words('<p>du <strong>shit</strong></p>'))
        with self.assertRaises(ValidationError):
            validate_clean_text('<p>bullshit</p>', 'Le texte')

    def test_normalize_key(self):
        self.assertEqual(normalize_key('  Intelligence  ARTIFICIELLE '), 'intelligence artificielle')
        self.assertEqual(normalize_key('Développement Web'), 'developpement web')

    def test_sanitize_html_removes_scripts(self):
        out = sanitize_html('<p onclick="x()">ok</p><script>alert(1)</script><a href="javascript:evil()">x</a>')
        self.assertNotIn('script', out)
        self.assertNotIn('onclick', out)
        self.assertNotIn('javascript:', out)
        self.assertIn('<p>ok</p>', out)

    def test_normalize_duree(self):
        self.assertEqual(normalize_duree('10 H'), '10h')
        self.assertEqual(normalize_duree('3 jours'), '3 jours')
        self.assertEqual(normalize_duree('1 semaines'), '1 semaine')
        self.assertIsNone(normalize_duree('beaucoup'))
        self.assertIsNone(normalize_duree('0h'))


class DomaineTests(BaseTrainingTest):
    def test_duplicates_by_name_and_alias_are_rejected(self):
        for nom in ['intelligence artificielle', 'INTELLIGENCE   ARTIFICIELLE', 'IA', 'ai']:
            form = DomaineForm({'nom': nom, 'alias': ''})
            self.assertFalse(form.is_valid(), nom)
            self.assertIn('nom', form.errors)

    def test_alias_collision_is_rejected(self):
        form = DomaineForm({'nom': 'Data Science', 'alias': 'AI'})
        self.assertFalse(form.is_valid())
        self.assertIn('alias', form.errors)

    def test_new_domaine_and_edit_self(self):
        form = DomaineForm({'nom': 'Cybersécurité', 'alias': 'cyber, sécurité informatique'})
        self.assertTrue(form.is_valid(), form.errors)
        dom = form.save()
        edit = DomaineForm({'nom': 'Cybersécurité', 'alias': 'cyber'}, instance=dom)
        self.assertTrue(edit.is_valid(), edit.errors)

    def test_bad_word_domaine_rejected(self):
        self.assertFalse(DomaineForm({'nom': 'Merde totale', 'alias': ''}).is_valid())

    def test_find_by_text_resolves_alias(self):
        self.assertEqual(Domaine.find_by_text('ia'), self.ia)
        self.assertEqual(Domaine.find_by_text('Intelligence Artificielle'), self.ia)

    def test_domaine_in_use_cannot_be_deleted(self):
        self.make_formation()
        login(self.client, self.admin)
        res = self.client.post(reverse('training:domaine_delete', args=[self.web.pk]))
        self.assertEqual(res.status_code, 302)
        self.assertTrue(Domaine.objects.filter(pk=self.web.pk).exists())
        res = self.client.post(reverse('training:domaine_delete', args=[self.ia.pk]))
        self.assertFalse(Domaine.objects.filter(pk=self.ia.pk).exists())

    def test_domaine_admin_page_requires_admin(self):
        login(self.client, self.user)
        self.assertEqual(self.client.get(reverse('training:domaine_list')).status_code, 302)
        login(self.client, self.admin)
        self.assertEqual(self.client.get(reverse('training:domaine_list')).status_code, 200)


class FormationFormTests(BaseTrainingTest):
    def test_valid_form_and_domaine_is_select(self):
        form = FormationForm(self.form_data())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIn('<select', str(form['domaine']))
        self.assertNotIn('Informatique', [c[1] for c in form.fields['domaine'].choices])

    def test_domaine_required_and_free_text_rejected(self):
        self.assertFalse(FormationForm(self.form_data(domaine='')).is_valid())
        form = FormationForm(self.form_data(domaine='IA'))
        self.assertFalse(form.is_valid())
        self.assertIn('domaine', form.errors)

    def test_bad_words_rejected_in_title_and_description(self):
        form = FormationForm(self.form_data(titre='Formation de merde', description='<p>Un super programme complet</p>'))
        self.assertFalse(form.is_valid())
        self.assertIn('titre', form.errors)
        form = FormationForm(self.form_data(description='<p>Ce cours est de la <b>bullshit</b> totale</p>'))
        self.assertFalse(form.is_valid())
        self.assertIn('description', form.errors)

    def test_title_length_and_duree_rules(self):
        self.assertIn('titre', FormationForm(self.form_data(titre='abc')).errors)
        self.assertIn('duree', FormationForm(self.form_data(duree='long')).errors)
        form = FormationForm(self.form_data(duree='12 H'))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['duree'], '12h')

    def test_duplicate_title_same_date_rejected(self):
        data = self.form_data()
        first = FormationForm(data)
        self.assertTrue(first.is_valid(), first.errors)
        first.save()
        second = FormationForm(data)
        self.assertFalse(second.is_valid())
        self.assertIn('titre', second.errors)

    def test_prerequis_cycle_is_impossible(self):
        a = self.make_formation('Formation A')
        b = self.make_formation('Formation B', prerequis=a)
        c = self.make_formation('Formation C', prerequis=b)
        self.assertEqual(a.descendant_ids(), {b.pk, c.pk})
        form = FormationForm(instance=a)
        allowed = set(form.fields['prerequis'].queryset.values_list('pk', flat=True))
        self.assertNotIn(a.pk, allowed)
        self.assertNotIn(b.pk, allowed)
        self.assertNotIn(c.pk, allowed)
        data = self.form_data(titre='Formation A', prerequis=c.pk)
        bad = FormationForm(data, instance=a)
        self.assertFalse(bad.is_valid())
        self.assertIn('prerequis', bad.errors)

    def test_cancelled_formation_not_selectable_as_prerequis(self):
        x = self.make_formation('Formation X', statut=Formation.STATUT_ANNULEE)
        form = FormationForm(self.form_data(prerequis=x.pk))
        self.assertFalse(form.is_valid())

    def test_online_formation_gets_jitsi_link(self):
        form = FormationForm(self.form_data(is_online='True'))
        self.assertTrue(form.is_valid(), form.errors)
        f = form.save()
        self.assertTrue(f.lien_api_room.startswith('https://meet.jit.si/Aptus_'))

    def test_prerequis_chain(self):
        a = self.make_formation('Formation A')
        b = self.make_formation('Formation B', prerequis=a)
        c = self.make_formation('Formation C', prerequis=b)
        self.assertEqual([f.pk for f in c.prerequis_chain()], [a.pk, b.pk])


class ProgressTests(BaseTrainingTest):
    def setUp(self):
        super().setUp()
        self.f = self.make_formation('Cours avec chapitres')
        self.chaps = [Chapitre.objects.create(formation=self.f, ordre=i, titre=f'Chapitre {i}', type='texte', contenu='Contenu de la leçon') for i in range(1, 5)]
        self.insc = Inscription.objects.create(candidat=self.candidat, formation=self.f)

    def test_case_c_no_chapters_means_zero(self):
        empty = self.make_formation('Cours vide')
        insc = Inscription.objects.create(candidat=self.candidat, formation=empty, progression=80)
        self.assertEqual(services.sync_progress(insc), 0)

    def test_case_b_legacy_value_is_capped_at_99(self):
        self.insc.progression = 100
        self.insc.save()
        self.assertEqual(services.sync_progress(self.insc), 99)
        self.insc.refresh_from_db()
        self.assertEqual(self.insc.statut, 'En cours')

    def test_case_a_progress_from_viewed_chapters_and_completion(self):
        self.assertEqual(services.mark_chapter_viewed(self.insc, self.chaps[0]), 25)
        self.assertEqual(services.mark_chapter_viewed(self.insc, self.chaps[0]), 25)  # idempotent
        services.mark_chapter_viewed(self.insc, self.chaps[1])
        services.mark_chapter_viewed(self.insc, self.chaps[2])
        self.assertFalse(BadgeFormation.objects.exists())
        self.assertEqual(services.mark_chapter_viewed(self.insc, self.chaps[3]), 100)
        self.insc.refresh_from_db()
        self.assertEqual(self.insc.statut, 'Terminée')
        self.assertTrue(BadgeFormation.objects.filter(utilisateur=self.user, formation=self.f).exists())
        self.assertTrue(NotificationFormation.objects.filter(utilisateur=self.user, titre__icontains='terminée').exists())

    def test_completion_unlocks_next_formation_notification(self):
        nxt = self.make_formation('Suite du cours', prerequis=self.f)
        for c in self.chaps:
            services.mark_chapter_viewed(self.insc, c)
        notif = NotificationFormation.objects.filter(utilisateur=self.user, titre__icontains='débloquée')
        self.assertEqual(notif.count(), 1)
        self.assertIn(nxt.titre, notif.first().message)

    def test_deleting_chapter_recomputes_without_stale_ids(self):
        services.mark_chapter_viewed(self.insc, self.chaps[0])
        services.mark_chapter_viewed(self.insc, self.chaps[1])
        self.chaps[3].delete()
        self.assertEqual(services.sync_progress(self.insc), 67)  # 2/3

    def test_viewer_has_no_free_finish_button_and_validates_chapter(self):
        login(self.client, self.user)
        res = self.client.get(reverse('training:formation_viewer', args=[self.f.pk]))
        self.assertEqual(res.status_code, 200)
        self.assertNotIn('finish_course', res.content.decode())
        res = self.client.post(reverse('training:formation_viewer', args=[self.f.pk]), {'chapitre_id': self.chaps[0].pk})
        self.assertEqual(res.status_code, 302)
        self.assertTrue(ChapitreVu.objects.filter(inscription=self.insc, chapitre=self.chaps[0]).exists())
        self.insc.refresh_from_db()
        self.assertEqual(self.insc.progression, 25)

    def test_viewer_locked_before_start_date(self):
        future = self.make_formation('Cours futur', date_formation=timezone.now() + timedelta(days=5))
        chap = Chapitre.objects.create(formation=future, titre='Intro', type='texte', contenu='Contenu de la leçon')
        Inscription.objects.create(candidat=self.candidat, formation=future)
        login(self.client, self.user)
        res = self.client.post(reverse('training:formation_viewer', args=[future.pk]), {'chapitre_id': chap.pk})
        self.assertFalse(ChapitreVu.objects.filter(chapitre=chap).exists())

    def test_certificate_only_when_completed(self):
        login(self.client, self.user)
        res = self.client.get(reverse('training:formation_certificat', args=[self.f.pk]))
        self.assertEqual(res.status_code, 302)
        for c in self.chaps:
            services.mark_chapter_viewed(self.insc, c)
        res = self.client.get(reverse('training:formation_certificat', args=[self.f.pk]))
        self.assertEqual(res.status_code, 200)
        self.assertIn('Certificat de réussite', res.content.decode())


class EnrollmentAndCancellationTests(BaseTrainingTest):
    def test_enroll_requires_post_and_prerequisite(self):
        a = self.make_formation('Formation A')
        b = self.make_formation('Formation B', prerequis=a)
        login(self.client, self.user)
        self.assertEqual(self.client.get(reverse('training:formation_sinscrire', args=[a.pk])).status_code, 405)
        self.client.post(reverse('training:formation_sinscrire', args=[b.pk]))
        self.assertFalse(Inscription.objects.filter(formation=b).exists())  # prérequis non validé
        self.client.post(reverse('training:formation_sinscrire', args=[a.pk]))
        self.assertTrue(Inscription.objects.filter(formation=a).exists())
        Inscription.objects.filter(formation=a).update(progression=100, statut='Terminée')
        self.client.post(reverse('training:formation_sinscrire', args=[b.pk]))
        self.assertTrue(Inscription.objects.filter(formation=b).exists())

    def test_unenroll_is_post_only_and_owner_only(self):
        f = self.make_formation('Cours', date_formation=timezone.now() + timedelta(days=5))
        insc = Inscription.objects.create(candidat=self.candidat, formation=f)
        other_user = Utilisateur.objects.create(nom='Z', prenom='Z', email='z@t.tn', mot_de_passe='x', role='Candidat')
        Candidat.objects.create(utilisateur=other_user)
        url = reverse('training:formation_desinscrire', args=[insc.pk])
        login(self.client, other_user)
        self.assertEqual(self.client.post(url).status_code, 404)
        login(self.client, self.user)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertFalse(Inscription.objects.filter(pk=insc.pk).exists())

    def test_cancel_formation_cascades_and_keeps_status(self):
        f = self.make_formation('A annuler')
        insc = Inscription.objects.create(candidat=self.candidat, formation=f, progression=40)
        done_user = Utilisateur.objects.create(nom='D', prenom='D', email='d@t.tn', mot_de_passe='x', role='Candidat')
        done = Inscription.objects.create(candidat=Candidat.objects.create(utilisateur=done_user), formation=f, progression=100)
        login(self.client, self.admin)
        self.assertEqual(self.client.get(reverse('training:formation_annuler', args=[f.pk])).status_code, 405)
        self.client.post(reverse('training:formation_annuler', args=[f.pk]))
        f.refresh_from_db(); insc.refresh_from_db(); done.refresh_from_db()
        self.assertTrue(f.is_cancelled)
        self.assertEqual(insc.statut, 'Annulée')
        insc.save()  # le recalcul automatique ne doit pas écraser « Annulée »
        insc.refresh_from_db()
        self.assertEqual(insc.statut, 'Annulée')
        self.assertEqual(done.statut, 'Terminée')
        self.assertTrue(NotificationFormation.objects.filter(utilisateur=self.user, type='danger').exists())

    def test_cancelled_formation_hidden_from_catalog_and_closed(self):
        f = self.make_formation('Formation fantôme', statut=Formation.STATUT_ANNULEE)
        res = self.client.get(reverse('training:formation_list'))
        self.assertNotContains(res, 'Formation fantôme')
        login(self.client, self.user)
        self.client.post(reverse('training:formation_sinscrire', args=[f.pk]))
        self.assertFalse(Inscription.objects.filter(formation=f).exists())

    def test_delete_blocked_when_inscriptions_exist(self):
        f = self.make_formation('Avec inscrits')
        Inscription.objects.create(candidat=self.candidat, formation=f)
        login(self.client, self.admin)
        self.client.post(reverse('training:formation_delete', args=[f.pk]))
        self.assertTrue(Formation.objects.filter(pk=f.pk).exists())


class ManagementPermissionTests(BaseTrainingTest):
    def setUp(self):
        super().setUp()
        self.f = self.make_formation('Cours du tuteur')

    def test_only_referent_tutor_or_admin_can_manage(self):
        url = reverse('training:formation_gerer', args=[self.f.pk])
        login(self.client, self.tuteur2)
        self.assertEqual(self.client.get(url).status_code, 302)
        login(self.client, self.user)
        self.assertEqual(self.client.get(url).status_code, 302)
        login(self.client, self.tuteur)
        self.assertEqual(self.client.get(url).status_code, 200)
        login(self.client, self.admin)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_add_chapter_and_bad_word_rejected(self):
        login(self.client, self.tuteur)
        url = reverse('training:formation_gerer', args=[self.f.pk])
        res = self.client.post(url, {'titre': 'Introduction', 'type': 'texte', 'contenu': 'Bienvenue dans ce cours'})
        self.assertEqual(res.status_code, 302)
        self.assertEqual(self.f.chapitres.count(), 1)
        res = self.client.post(url, {'titre': 'Chapitre de merde', 'type': 'texte', 'contenu': 'Bienvenue dans ce cours'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.f.chapitres.count(), 1)

    def test_chapter_type_rules(self):
        self.assertFalse(ChapitreForm({'titre': 'Vidéo', 'type': 'video', 'url': ''}).is_valid())
        self.assertFalse(ChapitreForm({'titre': 'Vidéo', 'type': 'video', 'url': 'javascript:alert(1)'}).is_valid())
        self.assertTrue(ChapitreForm({'titre': 'Vidéo', 'type': 'video', 'url': 'https://youtu.be/abcdefghijk'}).is_valid())

    def test_other_tutor_cannot_delete_chapter(self):
        chap = Chapitre.objects.create(formation=self.f, titre='Intro', type='texte', contenu='Contenu de la leçon')
        login(self.client, self.tuteur2)
        self.client.post(reverse('training:chapitre_supprimer', args=[self.f.pk, chap.pk]))
        self.assertTrue(Chapitre.objects.filter(pk=chap.pk).exists())


class PagesTests(BaseTrainingTest):
    def test_skill_tree_states(self):
        a = self.make_formation('Formation A')
        b = self.make_formation('Formation B', prerequis=a)
        login(self.client, self.user)
        tree = services.build_skill_tree(self.user)
        root = next(n for n in tree['roots'] if n['formation'].pk == a.pk)
        self.assertEqual(root['state'], 'unlocked')
        self.assertEqual(root['children'][0]['state'], 'locked')
        Inscription.objects.create(candidat=self.candidat, formation=a, progression=100)
        tree = services.build_skill_tree(self.user)
        root = next(n for n in tree['roots'] if n['formation'].pk == a.pk)
        self.assertEqual(root['state'], 'done')
        self.assertEqual(root['children'][0]['state'], 'unlocked')
        self.assertEqual(self.client.get(reverse('training:skill_tree')).status_code, 200)
        res = self.client.get(reverse('training:skill_tree_formation', args=[b.pk]))
        self.assertEqual(res.status_code, 200)

    def test_neural_map_graph_data(self):
        a = self.make_formation('Formation A')
        b = self.make_formation('Formation B', prerequis=a)
        annulee = self.make_formation('Formation annulée', statut=Formation.STATUT_ANNULEE)
        Inscription.objects.create(candidat=self.candidat, formation=a, progression=100)
        data = services.skill_graph_data(self.user, target=b)
        by_name = {n['name']: n for n in data['nodes']}
        self.assertNotIn(annulee.titre, by_name)                       # une formation annulée n'apparaît pas
        self.assertEqual(data['links'], [{'source': str(a.pk), 'target': str(b.pk)}])
        self.assertTrue(by_name['Formation A']['isDone'])
        self.assertTrue(by_name['Formation B']['isUnlocked'])
        self.assertTrue(by_name['Formation A']['inPath'] and by_name['Formation B']['inPath'])
        login(self.client, self.user)
        res = self.client.get(reverse('training:skill_tree_formation', args=[b.pk]))
        self.assertContains(res, 'id="skill-graph-data"')
        self.assertContains(res, 'neural-graph')

    def test_seed_parcours_is_idempotent_and_acyclic(self):
        from io import StringIO
        from django.core.management import call_command
        from training.models import Chapitre
        call_command('seed_parcours', stdout=StringIO())
        n, c = Formation.objects.count(), Chapitre.objects.count()
        self.assertGreater(n, 10)
        call_command('seed_parcours', stdout=StringIO())
        self.assertEqual((Formation.objects.count(), Chapitre.objects.count()), (n, c))
        for f in Formation.objects.all():
            self.assertNotIn(f.pk, [p.pk for p in f.prerequis_chain()])
            self.assertTrue(f.chapitres.exists())

    def test_catalog_filters_and_pagination(self):
        for i in range(8):
            self.make_formation(f'Formation numéro {i}', domaine=self.web if i % 2 else self.ia)
        res = self.client.get(reverse('training:formation_list'))
        self.assertEqual(len(res.context['formations']), 6)
        res = self.client.get(reverse('training:formation_list') + f'?domaine={self.ia.pk}')
        self.assertEqual(res.context['total_count'], 4)
        res = self.client.get(reverse('training:formation_list') + '?page=2')
        self.assertEqual(len(res.context['formations']), 2)

    def test_backoffice_filters_by_domaine_statut(self):
        self.make_formation('Formation Web', domaine=self.web)
        self.make_formation('Formation IA', domaine=self.ia)
        self.make_formation('Formation IA annulée', domaine=self.ia, statut=Formation.STATUT_ANNULEE)
        login(self.client, self.admin)
        res = self.client.get(reverse('backoffice_formations') + f'?domaine={self.ia.pk}')
        self.assertEqual(res.status_code, 200)
        self.assertEqual({f.titre for f in res.context['formations']}, {'Formation IA', 'Formation IA annulée'})
        res = self.client.get(reverse('backoffice_formations') + f'?domaine={self.ia.pk}&statut=annulee')
        self.assertEqual([f.titre for f in res.context['formations']], ['Formation IA annulée'])
        self.assertContains(res, 'Tous les domaines')

    def test_my_formations_pages_render(self):
        f = self.make_formation('Cours', tuteur=self.tuteur)
        Inscription.objects.create(candidat=self.candidat, formation=f)
        login(self.client, self.user)
        self.assertEqual(self.client.get(reverse('training:formation_my')).status_code, 200)
        login(self.client, self.tuteur)
        res = self.client.get(reverse('training:formation_my'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Déposer le cours')
        self.assertContains(res, 'Calendrier de mes formations')
        # un tuteur n'a pas accès aux vues candidat : catalogue, fiche, parcours
        for url in (reverse('training:formation_list'), reverse('training:formation_detail', args=[f.pk]),
                    reverse('training:skill_tree')):
            self.assertRedirects(self.client.get(url), reverse('training:formation_my'))

    def test_notifications_are_independent_from_jobs(self):
        NotificationFormation.notify(self.user, 'Titre', 'Message')
        login(self.client, self.user)
        res = self.client.get(reverse('training:formation_my'))
        self.assertContains(res, 'Notifications formations')
        self.client.post(reverse('training:notifications_clear'))
        self.assertFalse(NotificationFormation.objects.filter(utilisateur=self.user).exists())
