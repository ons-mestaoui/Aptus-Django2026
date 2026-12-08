from django.contrib import admin
from .models import (
    Formation, Inscription, Domaine, Chapitre, BadgeFormation, NotificationFormation,
)


class InscriptionInline(admin.TabularInline):
    model = Inscription
    extra = 0


class ChapitreInline(admin.TabularInline):
    model = Chapitre
    extra = 0


@admin.register(Domaine)
class DomaineAdmin(admin.ModelAdmin):
    list_display = ('nom', 'alias')
    search_fields = ('nom', 'alias')


@admin.register(Formation)
class FormationAdmin(admin.ModelAdmin):
    list_display = ('id_formation', 'titre', 'domaine', 'niveau', 'tuteur', 'statut', 'is_online', 'date_formation')
    list_filter = ('niveau', 'is_online', 'statut', 'domaine')
    search_fields = ('titre', 'description', 'domaine__nom')
    inlines = [ChapitreInline, InscriptionInline]


@admin.register(Inscription)
class InscriptionAdmin(admin.ModelAdmin):
    list_display = ('id_inscription', 'candidat', 'formation', 'statut', 'progression', 'date_inscription')
    list_filter = ('statut',)
    search_fields = ('candidat__utilisateur__nom', 'candidat__utilisateur__prenom', 'formation__titre')


admin.site.register(BadgeFormation)
admin.site.register(NotificationFormation)
