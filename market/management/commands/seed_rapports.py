"""Demo reports for the Veille Marché: all 24 governorates + one National report per sector.

Idempotent (update_or_create on titre). `--reset` first deletes ONLY the rows written by this command.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from accounts.models import Administrateur
from market.models import ReferenceRapport, RapportMarche

AUTEUR = 'Équipe Veille Aptus'

# sector -> (salary multiplier, base demand level 1-4)
SECTEURS = {
    'Data & IA': (1.25, 4),
    'Cloud & Infrastructure': (1.20, 4),
    'Cybersécurité & Qualité': (1.15, 3),
    'Technologies & Digital': (1.10, 3),
    'Développement Web': (1.05, 3),
    'Gestion de Projet': (1.00, 2),
    'Design & Produit': (0.95, 2),
    'Santé & Digital': (0.90, 2),
}

# region -> (sector, salary tier 1 = best paid hub ... 4 = interior/south)
REGIONS = {
    'Tunis': ('Data & IA', 1), 'Ariana': ('Technologies & Digital', 1), 'Ben Arous': ('Cloud & Infrastructure', 1),
    'Manouba': ('Gestion de Projet', 2), 'Nabeul': ('Santé & Digital', 2), 'Zaghouan': ('Design & Produit', 3),
    'Bizerte': ('Cybersécurité & Qualité', 2), 'Béja': ('Développement Web', 3), 'Jendouba': ('Santé & Digital', 4),
    'Le Kef': ('Design & Produit', 4), 'Siliana': ('Gestion de Projet', 4), 'Sousse': ('Développement Web', 2),
    'Monastir': ('Cloud & Infrastructure', 2), 'Mahdia': ('Cybersécurité & Qualité', 3), 'Sfax': ('Data & IA', 2),
    'Kairouan': ('Développement Web', 3), 'Kasserine': ('Gestion de Projet', 4), 'Sidi Bouzid': ('Technologies & Digital', 4),
    'Gabès': ('Cybersécurité & Qualité', 3), 'Médenine': ('Design & Produit', 3), 'Tataouine': ('Technologies & Digital', 4),
    'Gafsa': ('Santé & Digital', 4), 'Tozeur': ('Technologies & Digital', 4), 'Kébili': ('Développement Web', 4),
}
TIER_BASE = {1: 3300, 2: 2700, 3: 2100, 4: 1700}
# extra (region, sector) pairs so the sector history chart has several points
EXTRAS = [('Sousse', 'Data & IA'), ('Sfax', 'Cloud & Infrastructure'), ('Tunis', 'Cybersécurité & Qualité'), ('Ariana', 'Data & IA')]
TRENDS = ['En hausse', 'Stable', 'En hausse', 'En baisse', 'Stable', 'En hausse']
DEMANDE_LABEL = {1: 'faible', 2: 'modérée', 3: 'élevée', 4: 'critique'}
SOURCES = [
    ('Institut National de la Statistique (INS)', 'https://www.ins.tn'),
    ("ANETI : Agence nationale pour l'emploi et le travail indépendant", 'https://www.emploi.nat.tn'),
    ("ITCEQ : Institut tunisien de la compétitivité et des études quantitatives", 'https://www.itceq.tn'),
]


def fmt(n):
    return f"{n:,.0f}".replace(',', ' ')


def build_rows():
    rows = [(region, sector, tier) for region, (sector, tier) in REGIONS.items()]
    rows += [(region, sector, REGIONS[region][1]) for region, sector in EXTRAS]
    rows += [('National (Tunisie)', sector, 2) for sector in SECTEURS]
    return rows


class Command(BaseCommand):
    help = "Seed demo market reports (idempotent). --reset removes only the reports written by this command."

    def add_arguments(self, parser):
        parser.add_argument('--reset', action='store_true')

    @transaction.atomic
    def handle(self, *args, **opts):
        if opts['reset']:
            deleted, _ = RapportMarche.objects.filter(auteur=AUTEUR).delete()
            self.stdout.write(f"Reset: {deleted} objets supprimés")
        admin = Administrateur.objects.first()
        today = timezone.localdate()
        created = 0
        for idx, (region, sector, tier) in enumerate(build_rows()):
            mult, demande = SECTEURS[sector]
            moyen = round(TIER_BASE[tier] * mult, -1)
            trend = 'En hausse' if mult >= 1.15 and idx % 5 else TRENDS[idx % len(TRENDS)]
            demande = max(1, demande - (1 if tier >= 3 else 0))
            titre = f"{sector} · {region} : baromètre du marché" if region != 'National (Tunisie)' \
                else f"{sector} · National : panorama {today.year}"
            if (region, sector) in EXTRAS:
                titre += ' (édition complémentaire)'
            publie = today - timedelta(days=((idx * 7) % 18) * 30 + idx % 11)
            ville = region if region != 'National (Tunisie)' else 'la Tunisie'
            refs = SOURCES[:1 + idx % 3]
            rapport, was_created = RapportMarche.objects.update_or_create(
                titre=titre,
                defaults=dict(
                    admin=admin, auteur=AUTEUR, region=region,
                    image_couverture=f"/static/img/rapports/{slugify(f'{sector}-{region}')}.jpg", secteur_principal=sector, date_publication=publie,
                    salaire_moyen_global=moyen, salaire_min_global=round(moyen * 0.68, -1), salaire_max_global=round(moyen * 1.5, -1),
                    tendance_generale=trend, niveau_demande_global=demande, nombre_donnees=len(refs),
                    description=(f"Panorama {sector} pour {ville} : salaire moyen de {fmt(moyen)} TND par mois, "
                                 f"demande {DEMANDE_LABEL[demande]}, tendance « {trend.lower()} ». Données de démonstration."),
                    contenu_detaille=(
                        f"<p><strong>Contexte.</strong> Le secteur {sector} à {ville} poursuit sa structuration : "
                        f"les recruteurs cherchent des profils opérationnels et les délais de recrutement restent {('courts' if demande >= 3 else 'stables')}.</p>"
                        f"<p><strong>Rémunérations.</strong> La fourchette observée va de {fmt(round(moyen * 0.68, -1))} à {fmt(round(moyen * 1.5, -1))} TND par mois, "
                        f"pour une moyenne de {fmt(moyen)} TND. L'écart entre juniors et profils confirmés reste le principal levier de négociation.</p>"
                        f"<p><strong>Recommandations.</strong> Candidats : valoriser les certifications et projets concrets. "
                        f"Entreprises : aligner l'offre sur la médiane du secteur pour attirer des candidatures qualifiées.</p>"
                    ),
                ),
            )
            rapport.references.all().delete()
            ReferenceRapport.objects.bulk_create(
                ReferenceRapport(rapport_marche=rapport, titre_source=t, url_source=u, note_source='Données de démonstration')
                for t, u in refs
            )
            created += was_created
        total = RapportMarche.objects.filter(auteur=AUTEUR).count()
        self.stdout.write(self.style.SUCCESS(f"{created} rapports créés, {total} rapports de démonstration au total."))
