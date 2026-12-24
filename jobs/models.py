from django.db import models
from accounts.models import Entreprise, Candidat, Utilisateur

class OffreEmploi(models.Model):
    TYPE_POSTE_CHOICES = [
        ('Sur site', 'Sur site'),
        ('À distance', 'À distance'),
        ('Hybride', 'Hybride'),
    ]

    id_offre = models.AutoField(primary_key=True)
    entreprise = models.ForeignKey(
        Entreprise, on_delete=models.CASCADE, db_column='id_entreprise', related_name='offres'
    )
    titre = models.CharField(max_length=255)
    description = models.TextField()
    competences_requises = models.TextField(null=True, blank=True)
    salaire = models.FloatField(null=True, blank=True)
    date_expir = models.DateField(null=True, blank=True)
    domaine = models.CharField(max_length=255, null=True, blank=True)
    experience_requise = models.CharField(max_length=255, null=True, blank=True)
    date_publication = models.DateField(auto_now_add=True)
    question = models.CharField(max_length=200, null=True, blank=True)
    type_poste = models.CharField(
        max_length=50,
        choices=TYPE_POSTE_CHOICES,
        default='Sur site',
        verbose_name="Type de poste"
    )
    adresse = models.CharField(max_length=255, null=True, blank=True, verbose_name="Adresse de l'entreprise")
    country = models.CharField(max_length=100, null=True, blank=True, default='Tunisie')
    currency = models.CharField(max_length=10, null=True, blank=True, default='TND')
    embedding_json = models.TextField(null=True, blank=True)
    image = models.ImageField(upload_to='offres/', null=True, blank=True, verbose_name="Image de l'offre")

    class Meta:
        db_table = 'offreemploi'
        verbose_name = "Offre d'emploi"
        verbose_name_plural = "Offres d'emploi"

    def __str__(self):
        return f"{self.titre} ({self.entreprise.raison_sociale or self.entreprise.utilisateur.nom})"


class Candidature(models.Model):
    STATUT_CHOICES = [
        ('en_attente', 'En attente'),
        ('shortliste', 'Shortlisté'),
        ('refuse', 'Refusé'),
    ]

    id_candidature = models.AutoField(primary_key=True)
    candidat = models.ForeignKey(
        Candidat, on_delete=models.CASCADE, db_column='id_candidat', related_name='candidatures'
    )
    offre = models.ForeignKey(
        OffreEmploi, on_delete=models.CASCADE, db_column='id_offre', related_name='candidatures'
    )
    reponses_ques = models.TextField(null=True, blank=True, verbose_name="Réponses aux questions")
    cv_cand = models.FileField(
        upload_to='candidatures_cvs/',
        db_column='cv__cand',
        null=False,
        blank=False,
        default='candidatures_cvs/default.pdf',
        verbose_name="CV joint"
    )
    note = models.FloatField(null=True, blank=True)
    score_cv = models.IntegerField(null=True, blank=True, verbose_name="Score CV (%)")
    score_questions = models.IntegerField(null=True, blank=True, verbose_name="Score Questions (%)")
    rapport_avantages = models.JSONField(default=list, blank=True, verbose_name="Points forts (IA)")
    rapport_limites = models.JSONField(default=list, blank=True, verbose_name="Limites / Points d'attention (IA)")
    verdict_propose = models.CharField(max_length=120, null=True, blank=True, verbose_name="Verdict proposé (IA)")
    resume_ia = models.TextField(null=True, blank=True, verbose_name="Synthèse IA")
    feedback_ia = models.TextField(null=True, blank=True, verbose_name="Feedback Coach IA")
    formations_recommandees = models.JSONField(default=list, blank=True, verbose_name="Formations recommandées (IA)")
    statut_ia = models.CharField(
        max_length=20,
        choices=[
            ('en_attente', 'En attente'),
            ('termine', 'Terminé'),
            ('erreur', 'Erreur'),
        ],
        default='en_attente',
        verbose_name="Statut analyse IA",
    )
    statut = models.CharField(max_length=20, choices=STATUT_CHOICES, default='en_attente')
    date_envoi = models.DateField(auto_now_add=True, null=True, blank=True)
    date_entretien = models.DateTimeField(null=True, blank=True, verbose_name="Date et heure de l'entretien")

    class Meta:
        db_table = 'candidatures'
        unique_together = (('candidat', 'offre'),)
        verbose_name = 'Candidature'
        verbose_name_plural = 'Candidatures'

    def __str__(self):
        return f"Candidature #{self.id_candidature} - {self.candidat} pour {self.offre.titre}"


class Notification(models.Model):
    utilisateur = models.ForeignKey(
        Utilisateur, on_delete=models.CASCADE, related_name='notifications'
    )
    titre = models.CharField(max_length=200)
    message = models.TextField()
    lien = models.CharField(max_length=255, null=True, blank=True)
    lu = models.BooleanField(default=False)
    date_creation = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'notifications'
        ordering = ['-date_creation']

    def __str__(self):
        return f"Notification #{self.pk} pour {self.utilisateur}"
