"""
Crée un catalogue de formations reliées par des prérequis (pour la Neural Map / Skill Tree).

    python manage.py seed_parcours          # crée ce qui manque (idempotent : clé = titre)
    python manage.py seed_parcours --reset  # supprime d'abord les formations créées par cette commande (sans inscrit)

Ne modifie jamais les formations existantes : certaines nouvelles formations s'y rattachent
comme « suite » (prérequis = formation existante) si elle est présente.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import Utilisateur
from training.models import Chapitre, Domaine, Formation

MDN = 'https://developer.mozilla.org/fr/docs/Web'
DJ = 'https://docs.djangoproject.com/fr/5.2/'

# (titre, domaine, niveau, durée, en ligne, prérequis (titre), description, chapitres)
# chapitre = (type, titre, url, contenu)
CATALOGUE = [
    # ── Arbre 1 : Développement Web ──
    ('HTML & CSS : les fondamentaux', 'Développement Web', 'Débutant', '6h', False, None,
     "Structurer une page avec HTML5 et la mettre en forme avec CSS : balises sémantiques, boîte, flexbox et responsive.",
     [('texte', 'Structure d\'une page HTML', '', "Une page HTML se compose d'un en-tête (head) et d'un corps (body). Utilisez les balises sémantiques : header, main, section, footer."),
      ('lien', 'Référence HTML (MDN)', MDN + '/HTML', ''),
      ('lien', 'Référence CSS (MDN)', MDN + '/CSS', '')]),
    ('JavaScript moderne', 'Développement Web', 'Débutant', '8h', True, 'HTML & CSS : les fondamentaux',
     "Les bases de JavaScript ES6+ : variables, fonctions fléchées, modules, DOM et appels réseau avec fetch.",
     [('texte', 'Variables et fonctions', '', "Préférez const et let à var. Une fonction fléchée s'écrit (a, b) => a + b."),
      ('lien', 'Guide JavaScript (MDN)', MDN + '/JavaScript/Guide', ''),
      ('texte', 'Manipuler le DOM', '', "document.querySelector sélectionne un élément ; addEventListener réagit aux événements de l'utilisateur.")]),
    ('Python & Django : initiation', 'Développement Web', 'Intermédiaire', '10h', True, 'JavaScript moderne',
     "Créer une première application web avec Django : projet, vues, templates, modèles et administration.",
     [('texte', 'Un projet, des applications', '', "django-admin startproject crée le projet ; python manage.py startapp crée une application réutilisable."),
      ('lien', 'Tutoriel officiel Django', DJ + 'intro/tutorial01/', ''),
      ('texte', 'Modèles et migrations', '', "Un modèle décrit une table. makemigrations prépare les changements, migrate les applique à la base.")]),
    ('Django REST : sécurité & déploiement', 'Développement Web', 'Avancé', '12h', True, 'Masterclass Architecture Django & API REST',
     "Sécuriser une API (authentification, permissions, CSRF) puis la déployer avec une configuration de production.",
     [('texte', 'Authentification et permissions', '', "Limitez chaque vue à son public : session, jeton, puis permissions par rôle."),
      ('lien', 'Checklist de déploiement Django', DJ + 'howto/deployment/checklist/', '')]),

    # ── Arbre 2 : Données & IA ──
    ('Python pour la data', 'Intelligence Artificielle', 'Débutant', '8h', False, None,
     "Prendre en main Python pour l'analyse de données : types, boucles, fichiers CSV et premières statistiques.",
     [('texte', 'Listes et dictionnaires', '', "Une liste est ordonnée, un dictionnaire associe des clés à des valeurs. Les deux se parcourent avec for."),
      ('lien', 'Documentation Python', 'https://docs.python.org/fr/3/tutorial/', '')]),
    ('SQL & bases de données', 'Développement Web', 'Intermédiaire', '8h', True, 'Python pour la data',
     "Interroger et modéliser une base relationnelle : SELECT, jointures, agrégations et index.",
     [('texte', 'SELECT, WHERE, ORDER BY', '', "SELECT choisit les colonnes, WHERE filtre les lignes, ORDER BY les trie."),
      ('texte', 'Jointures', '', "INNER JOIN relie deux tables sur une clé commune ; LEFT JOIN conserve aussi les lignes sans correspondance.")]),
    ('Machine Learning : les bases', 'Intelligence Artificielle', 'Intermédiaire', '12h', True, 'SQL & bases de données',
     "Comprendre l'apprentissage supervisé : jeu d'entraînement, régression, classification et évaluation d'un modèle.",
     [('texte', 'Entraînement et test', '', "On sépare les données en deux : l'une pour apprendre, l'autre pour mesurer la qualité du modèle."),
      ('lien', 'Guide scikit-learn', 'https://scikit-learn.org/stable/user_guide.html', '')]),
    ('Deep Learning & réseaux de neurones', 'Intelligence Artificielle', 'Avancé', '14h', True, 'Machine Learning : les bases',
     "Réseaux de neurones, rétropropagation et architectures modernes, avec mise en pratique sur un jeu de données.",
     [('texte', 'Le neurone artificiel', '', "Un neurone calcule une somme pondérée de ses entrées puis applique une fonction d'activation."),
      ('lien', 'Cours PyTorch', 'https://pytorch.org/tutorials/', '')]),

    # ── Arbre 3 : Cloud & DevOps ──
    ('Linux & ligne de commande', 'Cloud Computing', 'Débutant', '6h', False, None,
     "Se repérer dans un système Linux : fichiers, droits, processus, tubes et scripts shell simples.",
     [('texte', 'Naviguer et manipuler les fichiers', '', "cd, ls, cp, mv et rm sont les commandes de base. Attention : rm supprime sans corbeille."),
      ('lien', 'Guide Bash', 'https://www.gnu.org/software/bash/manual/bash.html', '')]),
    ('Docker & conteneurs', 'Cloud Computing', 'Intermédiaire', '8h', True, 'Linux & ligne de commande',
     "Empaqueter une application dans un conteneur : Dockerfile, images, volumes, réseaux et docker compose.",
     [('texte', 'Image et conteneur', '', "Une image est un modèle figé ; un conteneur est une instance en cours d'exécution de cette image."),
      ('lien', 'Documentation Docker', 'https://docs.docker.com/get-started/', '')]),
    ('CI/CD & automatisation', 'Cloud Computing', 'Intermédiaire', '8h', True, 'Docker & conteneurs',
     "Automatiser les tests et le déploiement avec un pipeline d'intégration continue.",
     [('texte', 'Un pipeline en trois étapes', '', "Construire, tester, déployer : chaque étape doit réussir pour passer à la suivante."),
      ('lien', 'GitHub Actions', 'https://docs.github.com/fr/actions', '')]),
    ('Observabilité & fiabilité (SRE)', 'Cloud Computing', 'Avancé', '10h', True, 'Formation Architectures Cloud & Microservices',
     "Mesurer et fiabiliser un système distribué : métriques, journaux, traces, SLO et gestion d'incidents.",
     [('texte', 'Les trois piliers', '', "Métriques, journaux et traces se complètent pour comprendre le comportement d'un système en production."),
      ('lien', 'Livre SRE de Google', 'https://sre.google/sre-book/table-of-contents/', '')]),

    # ── Arbre 4 : Qualité logicielle ──
    ('Tests unitaires avec Python', 'Qualité Logicielle', 'Débutant', '6h', False, None,
     "Écrire des tests unitaires fiables : cas nominaux, cas limites, fixtures et lecture d'un rapport de couverture.",
     [('texte', 'Premier test', '', "Un bon test est court, indépendant et déterministe. Il vérifie un seul comportement à la fois."),
      ('lien', 'Tests avec Django', DJ + 'topics/testing/', '')]),
    ('Tests de bout en bout (E2E)', 'Qualité Logicielle', 'Intermédiaire', '8h', True, 'Tests unitaires avec Python',
     "Simuler un vrai utilisateur dans le navigateur : sélecteurs, attentes, captures d'écran et stabilité des tests.",
     [('texte', 'Sélecteurs stables', '', "Préférez les rôles et les libellés visibles aux classes CSS, qui changent souvent."),
      ('lien', 'Documentation Playwright', 'https://playwright.dev/python/docs/intro', '')]),
    ('Qualité continue & tests de performance', 'Qualité Logicielle', 'Avancé', '10h', True, 'Formation Playwright & Django E2E',
     "Intégrer qualité et performance dans le cycle de vie : seuils, tests de charge et suivi des régressions.",
     [('texte', 'Mesurer avant d\'optimiser', '', "Fixez un budget de performance, mesurez-le à chaque livraison, et traitez un dépassement comme un test qui échoue.")]),
]


class Command(BaseCommand):
    help = "Crée des formations liées par prérequis (parcours) avec chapitres. Idempotent."

    def add_arguments(self, parser):
        parser.add_argument('--reset', action='store_true',
                            help="Supprime d'abord les formations de ce catalogue qui n'ont aucun inscrit.")

    def handle(self, *args, **opts):
        tuteurs = list(Utilisateur.objects.filter(role='Tuteur').order_by('pk'))
        if not tuteurs:
            self.stderr.write("Aucun tuteur en base : créez-en un avant de lancer la commande.")
            return

        if opts['reset']:
            n = 0
            for titre, *_ in reversed(CATALOGUE):
                f = Formation.objects.filter(titre=titre).first()
                if f and not f.inscriptions.exists():
                    f.delete()
                    n += 1
            self.stdout.write(f"{n} formation(s) supprimée(s).")

        base = timezone.now().replace(minute=0, second=0, microsecond=0)
        created = linked = chapters = 0
        for i, (titre, dom, niveau, duree, online, prereq, desc, chaps) in enumerate(CATALOGUE):
            domaine = Domaine.find_by_text(dom) or Domaine.objects.create(nom=dom)
            parent = Formation.objects.filter(titre=prereq).first() if prereq else None
            if prereq and not parent:
                self.stdout.write(self.style.WARNING(f"  prérequis introuvable pour « {titre} » : {prereq}"))
            f, was_created = Formation.objects.get_or_create(
                titre=titre,
                defaults=dict(
                    description=desc, domaine=domaine, niveau=niveau, duree=duree,
                    date_formation=base + timedelta(days=3 + i * 2), tuteur=tuteurs[i % len(tuteurs)],
                    is_online=online, prerequis=parent, statut=Formation.STATUT_ACTIVE,
                ),
            )
            created += was_created
            linked += bool(was_created and parent)
            if was_created:
                for ordre, (typ, ctitre, url, contenu) in enumerate(chaps, start=1):
                    Chapitre.objects.create(formation=f, ordre=ordre, titre=ctitre, type=typ, url=url, contenu=contenu)
                    chapters += 1
            self.stdout.write(f"  {'+' if was_created else '='} {titre}" + (f"  ← {prereq}" if parent else ''))

        self.stdout.write(self.style.SUCCESS(
            f"{created} formation(s) créée(s), {linked} reliée(s) par prérequis, {chapters} chapitre(s)."))
