import uuid

from django.db import models
from django.utils import timezone
from django.utils.text import slugify

from accounts.models import Utilisateur, Candidat
from .text_filters import normalize_key


class Domaine(models.Model):
    """
    Référentiel des domaines de formation (liste déroulante unique).

    Évite les doublons du type « IA » / « AI » / « Intelligence artificielle » :
    chaque domaine a une clé normalisée UNIQUE et une liste d'alias. Un nouveau nom
    (ou alias) qui correspond déjà à un domaine existant est refusé.
    """
    id_domaine = models.AutoField(primary_key=True)
    nom = models.CharField(max_length=100, verbose_name="Nom du domaine")
    cle = models.CharField(max_length=120, unique=True, editable=False)
    alias = models.TextField(
        blank=True, default='',
        help_text="Autres écritures reconnues, séparées par des virgules (ex: IA, AI)."
    )

    class Meta:
        db_table = 'domaine_formation'
        verbose_name = 'Domaine'
        verbose_name_plural = 'Domaines'
        ordering = ['nom']

    def save(self, *args, **kwargs):
        self.nom = ' '.join((self.nom or '').split())
        self.cle = normalize_key(self.nom)
        self.alias = ', '.join(self.alias_list)
        super().save(*args, **kwargs)

    @property
    def alias_list(self):
        seen, result = set(), []
        for part in (self.alias or '').replace('\n', ',').replace(';', ',').split(','):
            part = ' '.join(part.split())
            key = normalize_key(part)
            if part and key and key not in seen:
                seen.add(key)
                result.append(part)
        return result

    @property
    def all_keys(self):
        keys = {self.cle or normalize_key(self.nom)}
        keys.update(normalize_key(a) for a in self.alias_list)
        keys.discard('')
        return keys

    @classmethod
    def find_by_text(cls, text):
        """Retrouve un domaine à partir d'un nom ou d'un alias (« IA » -> Intelligence Artificielle)."""
        key = normalize_key(text)
        if not key:
            return None
        for dom in cls.objects.all():
            if key in dom.all_keys:
                return dom
        return None

    def __str__(self):
        return self.nom


class Formation(models.Model):
    NIVEAU_CHOICES = [
        ('Débutant', 'Débutant'),
        ('Intermédiaire', 'Intermédiaire'),
        ('Avancé', 'Avancé'),
        ('Expert', 'Expert'),
    ]
    STATUT_ACTIVE = 'active'
    STATUT_ANNULEE = 'annulee'
    STATUT_CHOICES = [
        (STATUT_ACTIVE, 'Active'),
        (STATUT_ANNULEE, 'Annulée'),
    ]

    id_formation = models.AutoField(primary_key=True)
    titre = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    domaine = models.ForeignKey(
        Domaine, on_delete=models.PROTECT, null=True, blank=True,
        related_name='formations', verbose_name="Domaine"
    )
    niveau = models.CharField(max_length=50, choices=NIVEAU_CHOICES, default='Débutant')
    duree = models.CharField(max_length=50, null=True, blank=True, default='10h', verbose_name="Durée")
    date_formation = models.DateTimeField(null=True, blank=True, verbose_name="Date de début")
    date_fin = models.DateTimeField(null=True, blank=True, verbose_name="Date de fin")
    image = models.ImageField(upload_to='formations/', null=True, blank=True, verbose_name="Image de couverture")
    image_base64 = models.TextField(null=True, blank=True)
    tuteur = models.ForeignKey(
        Utilisateur, on_delete=models.SET_NULL, null=True, blank=True,
        db_column='id_tuteur', related_name='formations_dispensees',
        verbose_name="Tuteur référent"
    )
    prerequis = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True,
        db_column='prerequis_id', related_name='formations_suivantes',
        verbose_name="Prérequis optionnel"
    )
    is_online = models.BooleanField(default=False, verbose_name="Format / En ligne")
    lien_api_room = models.CharField(max_length=255, null=True, blank=True, verbose_name="Lien Visioconférence")
    statut = models.CharField(max_length=20, choices=STATUT_CHOICES, default=STATUT_ACTIVE)

    @property
    def date_debut(self):
        return self.date_formation

    @date_debut.setter
    def date_debut(self, value):
        self.date_formation = value

    @property
    def get_image_url(self):
        if self.image:
            try:
                return self.image.url
            except Exception:
                pass
        if self.image_base64:
            return self.image_base64
        return None

    # ── Statut ──
    @property
    def is_active(self):
        return self.statut == self.STATUT_ACTIVE

    @property
    def is_cancelled(self):
        return self.statut == self.STATUT_ANNULEE

    @property
    def has_started(self):
        return not self.date_formation or self.date_formation <= timezone.now()

    @property
    def temporal_label(self):
        """Statut temporel affiché dans le catalogue (« Aujourd'hui », « Dans 3j »…)."""
        if not self.date_formation:
            return ('Date à venir', 'upcoming')
        today = timezone.localdate()
        diff = (timezone.localtime(self.date_formation).date() - today).days
        if diff == 0:
            return ("Aujourd'hui", 'urgent')
        if diff == 1:
            return ('Demain !', 'urgent')
        if diff > 1:
            return (f'Dans {diff}j', 'upcoming')
        return ('Commencée', 'past')

    # ── Prérequis / parcours ──
    def prerequis_chain(self):
        """Liste ordonnée [racine, …, parent direct] des prérequis (protégée contre les cycles)."""
        chain, seen = [], {self.pk}
        node = self.prerequis
        while node is not None and node.pk not in seen:
            seen.add(node.pk)
            chain.insert(0, node)
            node = node.prerequis
        return chain

    def descendant_ids(self):
        """IDs de toutes les formations qui dépendent (directement ou non) de celle-ci."""
        result, frontier = set(), [self.pk]
        while frontier:
            children = list(
                Formation.objects.filter(prerequis_id__in=frontier)
                .exclude(pk__in=result).values_list('pk', flat=True)
            )
            result.update(children)
            frontier = children
        return result

    def generate_jitsi_link(self):
        slug = slugify(self.titre or 'formation')[:40] or 'formation'
        return f"https://meet.jit.si/Aptus_{slug}_{uuid.uuid4().hex[:8]}"

    def save(self, *args, **kwargs):
        if self.is_online and not (self.lien_api_room or '').strip():
            self.lien_api_room = self.generate_jitsi_link()
        super().save(*args, **kwargs)

    class Meta:
        db_table = 'formation'
        verbose_name = 'Formation'
        verbose_name_plural = 'Formations'

    def __str__(self):
        return f"{self.titre} ({self.niveau})"


class Inscription(models.Model):
    STATUT_ANNULEE = 'Annulée'
    STATUT_CHOICES = [
        ('En attente', 'En attente'),
        ('En cours', 'En cours'),
        ('Terminée', 'Terminée'),
        (STATUT_ANNULEE, 'Annulée'),
    ]

    id_inscription = models.AutoField(primary_key=True)
    candidat = models.ForeignKey(
        Candidat, on_delete=models.CASCADE, db_column='id_candidat', related_name='inscriptions'
    )
    formation = models.ForeignKey(
        Formation, on_delete=models.CASCADE, db_column='id_formation', related_name='inscriptions'
    )
    date_inscription = models.DateTimeField(auto_now_add=True)
    statut = models.CharField(max_length=50, choices=STATUT_CHOICES, default='En attente')
    progression = models.IntegerField(default=0, help_text="Progression en % (0-100)")

    class Meta:
        db_table = 'inscription'
        verbose_name = 'Inscription'
        verbose_name_plural = 'Inscriptions'

    def save(self, *args, **kwargs):
        # Règle métier stricte (InscriptionController.php lignes 170-179):
        # progression == 0   <=> statut == 'En attente'
        # 0 < progression < 100 <=> statut == 'En cours'
        # progression == 100 <=> statut == 'Terminée'
        # Une inscription annulée (formation annulée par l'admin) garde son statut.
        if self.progression is None:
            self.progression = 0
        self.progression = max(0, min(100, int(self.progression)))

        if self.statut != self.STATUT_ANNULEE:
            if self.progression >= 100:
                self.statut = 'Terminée'
            elif self.progression > 0:
                self.statut = 'En cours'
            else:
                self.statut = 'En attente'

        super().save(*args, **kwargs)

    @property
    def is_cancelled(self):
        return self.statut == self.STATUT_ANNULEE

    def __str__(self):
        return f"Inscription de {self.candidat} à {self.formation.titre}"


class Chapitre(models.Model):
    """Contenu pédagogique ajouté par le tuteur (remplace le JSON caché du PHP)."""
    TYPE_VIDEO = 'video'
    TYPE_PDF = 'pdf'
    TYPE_LIEN = 'lien'
    TYPE_TEXTE = 'texte'
    TYPE_CHOICES = [
        (TYPE_TEXTE, 'Leçon (texte)'),
        (TYPE_VIDEO, 'Vidéo (lien YouTube / Vimeo / MP4)'),
        (TYPE_PDF, 'Document PDF'),
        (TYPE_LIEN, 'Lien externe / ressource'),
    ]

    id_chapitre = models.AutoField(primary_key=True)
    formation = models.ForeignKey(Formation, on_delete=models.CASCADE, related_name='chapitres')
    ordre = models.PositiveIntegerField(default=1)
    titre = models.CharField(max_length=150)
    type = models.CharField(max_length=10, choices=TYPE_CHOICES, default=TYPE_TEXTE)
    url = models.CharField(max_length=500, blank=True, default='')
    fichier = models.FileField(upload_to='chapitres/', null=True, blank=True)
    contenu = models.TextField(blank=True, default='')
    date_creation = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'chapitre_formation'
        ordering = ['ordre', 'id_chapitre']
        verbose_name = 'Chapitre'
        verbose_name_plural = 'Chapitres'

    @property
    def embed_url(self):
        """URL d'intégration pour les vidéos YouTube / Vimeo (sinon None)."""
        import re
        url = (self.url or '').strip()
        m = re.search(r'(?:youtube\.com/watch\?v=|youtu\.be/|youtube\.com/embed/)([\w-]{6,})', url)
        if m:
            return f"https://www.youtube.com/embed/{m.group(1)}"
        m = re.search(r'vimeo\.com/(\d+)', url)
        if m:
            return f"https://player.vimeo.com/video/{m.group(1)}"
        return None

    @property
    def is_direct_video(self):
        return (self.url or '').lower().split('?')[0].endswith(('.mp4', '.webm', '.ogg'))

    def __str__(self):
        return f"{self.formation_id} · {self.ordre}. {self.titre}"


class ChapitreVu(models.Model):
    """Chapitre ouvert/validé par un apprenant : source de vérité de la progression."""
    inscription = models.ForeignKey(Inscription, on_delete=models.CASCADE, related_name='chapitres_vus')
    chapitre = models.ForeignKey(Chapitre, on_delete=models.CASCADE, related_name='vues')
    date_vu = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'chapitre_vu'
        unique_together = [('inscription', 'chapitre')]


class BadgeFormation(models.Model):
    """Badge de niveau décerné quand une formation est terminée à 100 %."""
    BADGE_PAR_NIVEAU = {
        'Débutant': ('Bronze', '#b45309'),
        'Intermédiaire': ('Argent', '#64748b'),
        'Avancé': ('Or', '#d97706'),
        'Expert': ('Platine', '#7c3aed'),
    }

    utilisateur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name='badges_formation')
    formation = models.ForeignKey(Formation, on_delete=models.CASCADE, related_name='badges')
    niveau = models.CharField(max_length=50)
    date_obtention = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'badge_formation'
        unique_together = [('utilisateur', 'formation')]
        ordering = ['-date_obtention']

    @property
    def nom(self):
        return self.BADGE_PAR_NIVEAU.get(self.niveau, ('Aptus', '#4f46e5'))[0]

    @property
    def couleur(self):
        return self.BADGE_PAR_NIVEAU.get(self.niveau, ('Aptus', '#4f46e5'))[1]


class NotificationFormation(models.Model):
    """Notifications du module formation (indépendantes de celles des candidatures)."""
    TYPE_CHOICES = [('success', 'Succès'), ('info', 'Info'), ('warning', 'Alerte'), ('danger', 'Annulation')]

    utilisateur = models.ForeignKey(Utilisateur, on_delete=models.CASCADE, related_name='notifications_formation')
    type = models.CharField(max_length=10, choices=TYPE_CHOICES, default='info')
    titre = models.CharField(max_length=200)
    message = models.TextField()
    lien = models.CharField(max_length=255, null=True, blank=True)
    lu = models.BooleanField(default=False)
    date_creation = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'notifications_formation'
        ordering = ['-date_creation', '-id']

    @classmethod
    def notify(cls, utilisateur, titre, message, lien=None, type='info'):
        if utilisateur is None:
            return None
        return cls.objects.create(utilisateur=utilisateur, titre=titre, message=message, lien=lien, type=type)
