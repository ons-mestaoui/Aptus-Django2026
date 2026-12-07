import re

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from accounts.models import Utilisateur
from .models import Formation, Inscription, Domaine, Chapitre
from .text_filters import (
    normalize_key, normalize_spaces, plain_text, validate_clean_text,
)


class DomaineChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.nom


class PrerequisChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        parts = [obj.titre]
        meta = ' · '.join(p for p in [obj.domaine.nom if obj.domaine_id else '', obj.niveau] if p)
        return f"{obj.titre} — {meta}" if meta else obj.titre


# ───────────────────────── Domaine ─────────────────────────

class DomaineForm(forms.ModelForm):
    class Meta:
        model = Domaine
        fields = ['nom', 'alias']
        widgets = {
            'nom': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'ex: Intelligence Artificielle', 'maxlength': 100}),
            'alias': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'ex: IA, AI, Artificial Intelligence'}),
        }
        labels = {'nom': 'Nom officiel du domaine', 'alias': 'Alias (autres écritures reconnues)'}

    def _other_domaines(self):
        qs = Domaine.objects.all()
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        return qs

    def clean_nom(self):
        nom = normalize_spaces(self.cleaned_data.get('nom'))
        if len(nom) < 2:
            raise ValidationError("Le nom du domaine doit contenir au moins 2 caractères.")
        validate_clean_text(nom, "Le nom du domaine")
        key = normalize_key(nom)
        if not key:
            raise ValidationError("Le nom du domaine doit contenir des lettres ou des chiffres.")
        for other in self._other_domaines():
            if key in other.all_keys:
                raise ValidationError(
                    f"Ce domaine existe déjà sous le nom « {other.nom} ». "
                    "Utilisez-le au lieu d'en créer un doublon."
                )
        return nom

    def clean_alias(self):
        raw = self.cleaned_data.get('alias') or ''
        validate_clean_text(raw, "Les alias")
        tmp = Domaine(alias=raw)
        aliases = tmp.alias_list
        own_key = normalize_key(self.cleaned_data.get('nom') or '')
        for alias in aliases:
            key = normalize_key(alias)
            if key == own_key:
                continue
            for other in self._other_domaines():
                if key in other.all_keys:
                    raise ValidationError(
                        f"L'alias « {alias} » est déjà utilisé par le domaine « {other.nom} »."
                    )
        return ', '.join(aliases)


# ───────────────────────── Formation ─────────────────────────

DUREE_RE = re.compile(r'^\s*(\d{1,4})\s*(h|heures?|j|jours?|semaines?|mois)\s*$', re.IGNORECASE)


def normalize_duree(value):
    """« 10 H » -> « 10h », « 3 jours » -> « 3 jours » (None si format invalide)."""
    m = DUREE_RE.match(value or '')
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2).lower()
    if n <= 0:
        return None
    if unit.startswith('h'):
        return f"{n}h"
    if unit.startswith('j'):
        return f"{n} jour{'s' if n > 1 else ''}"
    if unit.startswith('s'):
        return f"{n} semaine{'s' if n > 1 else ''}"
    return f"{n} mois"


class FormationForm(forms.ModelForm):
    domaine = DomaineChoiceField(
        queryset=Domaine.objects.all(),
        empty_label="Sélectionnez un domaine…",
        required=True,
        widget=forms.Select(attrs={'class': 'form-select'}),
        label="Domaine",
    )
    prerequis = PrerequisChoiceField(
        queryset=Formation.objects.none(),
        empty_label="Aucun prérequis",
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
        label="Prérequis optionnel",
    )
    is_online = forms.ChoiceField(
        choices=[(False, '📍 Présentiel'), (True, '🌐 En ligne / Distanciel')],
        widget=forms.Select(attrs={'class': 'form-select', 'id': 'id_is_online'}),
        required=False,
        label="Format / Lieu"
    )

    class Meta:
        model = Formation
        fields = [
            'titre', 'description', 'domaine', 'niveau', 'duree',
            'date_formation', 'date_fin', 'tuteur', 'prerequis',
            'image', 'is_online', 'lien_api_room'
        ]
        widgets = {
            'titre': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Titre de la formation', 'maxlength': 100}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 5, 'id': 'hidden-description', 'style': 'display:none;', 'placeholder': 'Description détaillée en contenu riche...'}),
            'niveau': forms.Select(attrs={'class': 'form-select'}),
            'duree': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'ex: 10h', 'id': 'id_duree'}),
            'date_formation': forms.DateTimeInput(
                format='%Y-%m-%dT%H:%M',
                attrs={'class': 'form-control', 'type': 'datetime-local'}
            ),
            'date_fin': forms.DateTimeInput(
                format='%Y-%m-%dT%H:%M',
                attrs={'class': 'form-control', 'type': 'datetime-local'}
            ),
            'tuteur': forms.Select(attrs={'class': 'form-select'}),
            'image': forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': 'image/*'}),
            'lien_api_room': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Laissez vide : un lien Jitsi sera généré automatiquement'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        dt_formats = [
            '%Y-%m-%dT%H:%M',
            '%Y-%m-%d %H:%M:%S',
            '%Y-%m-%d %H:%M',
            '%d/%m/%Y %H:%M',
            '%d/%m/%Y %H:%M:%S',
        ]
        self.fields['date_formation'].input_formats = dt_formats
        self.fields['date_fin'].input_formats = dt_formats
        self.fields['date_formation'].required = True
        self.fields['duree'].required = True

        now_local = timezone.localtime(timezone.now())
        if self.instance and self.instance.pk and self.instance.date_formation:
            existing_dt = self.instance.date_formation
            if timezone.is_aware(existing_dt):
                existing_dt = timezone.localtime(existing_dt)
            else:
                existing_dt = timezone.make_aware(existing_dt)
            min_dt = min(existing_dt, now_local)
        else:
            min_dt = now_local
        self.fields['date_formation'].widget.attrs['min'] = min_dt.strftime('%Y-%m-%dT%H:%M')

        # Tuteurs disponibles (Tuteurs ou Admins) — obligatoire comme dans le PHP
        self.fields['tuteur'].queryset = Utilisateur.objects.filter(role__in=['Tuteur', 'Admin']).order_by('nom')
        self.fields['tuteur'].empty_label = "Sélectionnez un tuteur référent..."
        self.fields['tuteur'].required = True
        self.fields['domaine'].queryset = Domaine.objects.order_by('nom')

        # Prérequis : jamais soi-même, jamais un descendant (sinon boucle), jamais une formation annulée
        prereq_qs = Formation.objects.filter(statut=Formation.STATUT_ACTIVE).select_related('domaine')
        if self.instance and self.instance.pk:
            excluded = {self.instance.pk} | self.instance.descendant_ids()
            prereq_qs = prereq_qs.exclude(pk__in=excluded)
            self.initial['is_online'] = bool(self.instance.is_online)
        self.fields['prerequis'].queryset = prereq_qs.order_by('titre')

    # ── Champs simples ──
    def clean_is_online(self):
        val = self.cleaned_data.get('is_online')
        return val in [True, 'True', '1', 1]

    def clean_titre(self):
        titre = normalize_spaces(self.cleaned_data.get('titre'))
        if len(titre) < 5 or len(titre) > 100:
            raise ValidationError("Le titre doit contenir entre 5 et 100 caractères.")
        validate_clean_text(titre, "Le titre")
        return titre

    def clean_description(self):
        description = (self.cleaned_data.get('description') or '').strip()
        text = plain_text(description).strip()
        if len(text) < 10:
            raise ValidationError("La description doit contenir au moins 10 caractères.")
        validate_clean_text(description, "La description")
        return description

    def clean_duree(self):
        duree = normalize_duree(self.cleaned_data.get('duree'))
        if not duree:
            raise ValidationError("La durée doit être un nombre suivi d'une unité (ex: 10h, 3 jours, 2 semaines).")
        return duree

    def clean_lien_api_room(self):
        lien = (self.cleaned_data.get('lien_api_room') or '').strip()
        if lien:
            if not re.match(r'^https?://\S+$', lien, re.IGNORECASE):
                raise ValidationError("Le lien de visioconférence doit commencer par http:// ou https://.")
            validate_clean_text(lien, "Le lien")
        return lien

    def clean_prerequis(self):
        prerequis = self.cleaned_data.get('prerequis')
        if prerequis and self.instance and self.instance.pk:
            if prerequis.pk == self.instance.pk or prerequis.pk in self.instance.descendant_ids():
                raise ValidationError("Ce prérequis créerait une boucle dans le parcours d'apprentissage.")
        if prerequis and prerequis.is_cancelled:
            raise ValidationError("Une formation annulée ne peut pas servir de prérequis.")
        return prerequis

    # ── Dates ──
    @staticmethod
    def _same_minute(dt_a, dt_b):
        """Compare two datetimes at minute precision in the active local timezone."""
        a = timezone.localtime(dt_a) if timezone.is_aware(dt_a) else timezone.make_aware(dt_a)
        b = timezone.localtime(dt_b) if timezone.is_aware(dt_b) else timezone.make_aware(dt_b)
        return a.replace(second=0, microsecond=0) == b.replace(second=0, microsecond=0)

    def clean_date_formation(self):
        date_formation = self.cleaned_data.get('date_formation')
        if date_formation:
            if (
                self.instance
                and self.instance.pk
                and self.instance.date_formation
                and self._same_minute(date_formation, self.instance.date_formation)
            ):
                return self.instance.date_formation
            if date_formation < timezone.now():
                raise ValidationError("La date de la formation ne peut pas être planifiée dans le passé.")
        return date_formation

    def clean_date_fin(self):
        date_formation = self.cleaned_data.get('date_formation')
        date_fin = self.cleaned_data.get('date_fin')
        if date_fin:
            if (
                self.instance
                and self.instance.pk
                and self.instance.date_fin
                and self._same_minute(date_fin, self.instance.date_fin)
            ):
                date_fin = self.instance.date_fin
            if date_formation and date_fin <= date_formation:
                raise ValidationError("La date de fin doit être postérieure à la date de début de formation.")
        return date_fin

    def clean_image(self):
        image = self.cleaned_data.get('image')
        if image and hasattr(image, 'size'):
            if image.size > 5 * 1024 * 1024:
                raise ValidationError("L'image de couverture ne doit pas dépasser 5 Mo.")
            # Validation du format d'image
            ext = (image.name or '').split('.')[-1].lower()
            if ext not in ['jpg', 'jpeg', 'png', 'webp', 'avif']:
                raise ValidationError("Format d'image non supporté (formats acceptés : JPG, PNG, WEBP, AVIF).")
        return image

    def clean(self):
        cleaned = super().clean()
        titre, date_formation = cleaned.get('titre'), cleaned.get('date_formation')
        if titre and date_formation:
            doublons = Formation.objects.filter(titre__iexact=titre, date_formation=date_formation)
            if self.instance and self.instance.pk:
                doublons = doublons.exclude(pk=self.instance.pk)
            if doublons.exists():
                self.add_error('titre', "Une formation avec ce titre et cette date existe déjà.")
        return cleaned


# ───────────────────────── Chapitres (contenu du tuteur) ─────────────────────────

class ChapitreForm(forms.ModelForm):
    class Meta:
        model = Chapitre
        fields = ['titre', 'type', 'url', 'fichier', 'contenu']
        widgets = {
            'titre': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Titre du chapitre', 'maxlength': 150}),
            'type': forms.Select(attrs={'class': 'form-select'}),
            'url': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'https://…'}),
            'fichier': forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': 'application/pdf'}),
            'contenu': forms.Textarea(attrs={'class': 'form-control', 'rows': 5, 'placeholder': 'Texte de la leçon…'}),
        }

    def clean_titre(self):
        titre = normalize_spaces(self.cleaned_data.get('titre'))
        if len(titre) < 3:
            raise ValidationError("Le titre du chapitre doit contenir au moins 3 caractères.")
        validate_clean_text(titre, "Le titre du chapitre")
        return titre

    def clean_fichier(self):
        fichier = self.cleaned_data.get('fichier')
        if fichier and hasattr(fichier, 'size'):
            if not (fichier.name or '').lower().endswith('.pdf'):
                raise ValidationError("Seuls les fichiers PDF sont acceptés.")
            if fichier.size > 10 * 1024 * 1024:
                raise ValidationError("Le PDF ne doit pas dépasser 10 Mo.")
        return fichier

    def clean(self):
        cleaned = super().clean()
        type_ = cleaned.get('type')
        url = (cleaned.get('url') or '').strip()
        contenu = (cleaned.get('contenu') or '').strip()
        fichier = cleaned.get('fichier')
        has_existing_file = bool(self.instance and self.instance.pk and self.instance.fichier)

        if url:
            if not re.match(r'^https?://\S+$', url, re.IGNORECASE):
                self.add_error('url', "Le lien doit commencer par http:// ou https://.")
            else:
                try:
                    validate_clean_text(url, "Le lien")
                except ValidationError as exc:
                    self.add_error('url', exc)
        if contenu:
            try:
                validate_clean_text(contenu, "Le contenu")
            except ValidationError as exc:
                self.add_error('contenu', exc)

        if type_ in (Chapitre.TYPE_VIDEO, Chapitre.TYPE_LIEN) and not url:
            self.add_error('url', "Un lien est obligatoire pour ce type de chapitre.")
        elif type_ == Chapitre.TYPE_PDF and not (fichier or url or has_existing_file):
            self.add_error('fichier', "Ajoutez un fichier PDF (ou un lien vers le PDF).")
        elif type_ == Chapitre.TYPE_TEXTE and len(contenu) < 10:
            self.add_error('contenu', "Rédigez le contenu de la leçon (10 caractères minimum).")

        cleaned['url'] = url
        cleaned['contenu'] = contenu
        return cleaned


class InscriptionForm(forms.ModelForm):
    class Meta:
        model = Inscription
        fields = ['candidat', 'formation', 'statut', 'progression']
        widgets = {
            'candidat': forms.Select(attrs={'class': 'form-select'}),
            'formation': forms.Select(attrs={'class': 'form-select'}),
            'statut': forms.Select(attrs={'class': 'form-select'}),
            'progression': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'max': 100}),
        }
