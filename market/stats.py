"""Aggregates behind the Veille Marché pages (list, hologram, detail, compare, CSV).

Everything is computed from RapportMarche / OffreEmploi / Formation: no external API.
"""
import re
import unicodedata
from collections import Counter, defaultdict
from statistics import median

from django.db.models import Avg, F, Q
from django.utils import timezone

from .forms import TUNISIAN_GOVERNORATES
from .models import RapportMarche

NON_GEO_REGIONS = {'national (tunisie)', 'national', 'international', 'global'}
REGION_ALIASES = {'le kef': 'el kef'}  # tunisia.json says "El Kef", the form says "Le Kef"
TENDANCES = ('hausse', 'stable', 'baisse')
SORTS = {
    'recent': (F('date_publication').desc(nulls_last=True), '-id_rapport_marche'),
    'salaire_desc': (F('salaire_moyen_global').desc(nulls_last=True),),
    'salaire_asc': (F('salaire_moyen_global').asc(nulls_last=True),),
    'demande': (F('niveau_demande_global').desc(nulls_last=True), '-id_rapport_marche'),
}

# shortcut: sector -> keywords is a manual mapping (>= 3 chars, ASCII so SQLite icontains matches
# accents), until sectors and domaines share one taxonomy.
SECTEUR_KEYWORDS = {
    'Technologies & Digital': {'offres': ['informatique', 'cloud', 'data'], 'formations': ['web', 'cloud', 'intelligence']},
    'Développement Web': {'offres': ['informatique'], 'formations': ['web']},
    'Cloud & Infrastructure': {'offres': ['cloud'], 'formations': ['cloud']},
    'Data & IA': {'offres': ['data'], 'formations': ['intelligence']},
    'Cybersécurité & Qualité': {'offres': ['informatique'], 'formations': ['qualit', 'cyber']},
    'Design & Produit': {'offres': ['design'], 'formations': ['web']},
    'Gestion de Projet': {'offres': ['projet'], 'formations': ['web']},
    'Santé & Digital': {'offres': ['informatique'], 'formations': ['sant']},
}


def norm(text):
    """Accent- and case-insensitive key ("Béja " -> "beja")."""
    text = unicodedata.normalize('NFD', str(text or '')).encode('ascii', 'ignore').decode()
    return text.strip().lower()


def region_key(region):
    k = norm(region)
    return REGION_ALIASES.get(k, k)


GEO_KEYS = {region_key(g) for g in TUNISIAN_GOVERNORATES}


def filter_rapports(qs, params, ignore=()):
    """Apply q / secteur / region / tendance / tri from a GET-like mapping."""
    q = (params.get('q') or '').strip()
    secteur = (params.get('secteur') or '').strip()
    region = (params.get('region') or '').strip()
    tendance = (params.get('tendance') or '').strip()
    if q and 'q' not in ignore:
        qs = qs.filter(
            Q(titre__icontains=q) | Q(description__icontains=q) | Q(secteur_principal__icontains=q)
            | Q(region__icontains=q) | Q(auteur__icontains=q)
        )
    if secteur and 'secteur' not in ignore:
        qs = qs.filter(secteur_principal=secteur)
    if region and 'region' not in ignore:
        qs = qs.filter(region=region)
    if tendance in TENDANCES and 'tendance' not in ignore:
        qs = qs.filter(tendance_generale__icontains=tendance)
    return qs.order_by(*SORTS.get(params.get('tri'), SORTS['recent']))


def region_stats(qs):
    """One row per region: average salary, report count, dominant sector and trend (hologram data)."""
    acc = defaultdict(lambda: {'sal': [], 'secteurs': Counter(), 'tendances': Counter(), 'n': 0})
    for r in qs.exclude(region__isnull=True).exclude(region=''):
        a = acc[r.region]
        a['n'] += 1
        if r.salaire_moyen_global is not None:
            a['sal'].append(r.salaire_moyen_global)
        if r.secteur_principal:
            a['secteurs'][r.secteur_principal] += 1
        a['tendances'][r.tendance_bucket] += 1
    rows = []
    for region, a in acc.items():
        rows.append({
            'region': region,
            'key': region_key(region),
            'geo': region_key(region) in GEO_KEYS,
            'salaire_moyen': round(sum(a['sal']) / len(a['sal'])) if a['sal'] else None,
            'nb_rapports': a['n'],
            'secteur': a['secteurs'].most_common(1)[0][0] if a['secteurs'] else '',
            'tendance': a['tendances'].most_common(1)[0][0],
        })
    return sorted(rows, key=lambda x: -(x['salaire_moyen'] or 0))


def top_skills(limit=5):
    from jobs.models import OffreEmploi
    counts, shown = Counter(), {}
    for text in OffreEmploi.objects.exclude(competences_requises__isnull=True).values_list('competences_requises', flat=True):
        for s in re.split(r'[,;/\n]', text):
            s = s.strip()
            if s:
                counts[s.lower()] += 1
                shown.setdefault(s.lower(), s)
    return [(shown[k], n) for k, n in counts.most_common(limit)]


def kpis(qs):
    rapports = list(qs)
    sectors = Counter(r.secteur_principal for r in rapports if r.secteur_principal)
    split = Counter(r.tendance_bucket for r in rapports)
    salaires = [r.salaire_moyen_global for r in rapports if r.salaire_moyen_global is not None]
    return {
        'nb_rapports': len(rapports),
        'nb_regions': len({region_key(r.region) for r in rapports if region_key(r.region) in GEO_KEYS}),
        # median, so one mistyped salary (e.g. an annual figure) cannot skew the headline
        'salaire_median': median(salaires) if salaires else None,
        'top_secteur': sectors.most_common(1)[0][0] if sectors else None,
        'split': {t: split.get(t, 0) for t in TENDANCES},
        'competences': top_skills(),
    }


def ticker_items(qs, limit=8):
    items = []
    for r in qs.exclude(salaire_moyen_global__isnull=True)[:limit]:
        sal = f"{r.salaire_moyen_global:,.0f}".replace(',', ' ')
        items.append(f"{r.region or 'National'} · {r.secteur_principal or 'Marché'} · {sal} TND · {r.tendance_generale or 'Stable'}")
    return items


def _keywords(rapport, kind):
    known = SECTEUR_KEYWORDS.get(rapport.secteur_principal)
    if known:
        return known[kind]
    return [w for w in re.findall(r'[a-z]{3,}', norm(rapport.secteur_principal))]


def related_offres(rapport, limit=4):
    from jobs.models import OffreEmploi
    q = Q()
    for k in _keywords(rapport, 'offres'):
        q |= Q(domaine__icontains=k)
    if not q:
        return []
    today = timezone.localdate()
    return list(
        OffreEmploi.objects.select_related('entreprise__utilisateur').filter(q)
        .filter(Q(date_expir__isnull=True) | Q(date_expir__gte=today))
        .order_by('-date_publication')[:limit]
    )


def related_formations(rapport, limit=3):
    from training.models import Formation
    q = Q()
    for k in _keywords(rapport, 'formations'):
        q |= Q(domaine__nom__icontains=k)
    if not q:
        return []
    return list(Formation.objects.select_related('domaine').filter(q, statut=Formation.STATUT_ACTIVE)[:limit])


def similar_rapports(rapport, limit=3):
    q = Q()
    if rapport.secteur_principal:
        q |= Q(secteur_principal=rapport.secteur_principal)
    if rapport.region:
        q |= Q(region=rapport.region)
    if not q:
        return []
    return list(RapportMarche.objects.filter(q).exclude(pk=rapport.pk).order_by('-date_publication')[:limit])


def sector_history(rapport):
    """Monthly average salary of the report's sector: [(YYYY-MM, avg)] for the ECharts line."""
    if not rapport.secteur_principal:
        return []
    months = defaultdict(list)
    for d, s in RapportMarche.objects.filter(
        secteur_principal=rapport.secteur_principal, date_publication__isnull=False, salaire_moyen_global__isnull=False,
    ).values_list('date_publication', 'salaire_moyen_global'):
        months[d.strftime('%Y-%m')].append(s)
    return [(m, round(sum(v) / len(v))) for m, v in sorted(months.items())]


def compare_side(dim, value):
    """Aggregates for one side of the comparison (dim = 'region' | 'secteur')."""
    field = 'region' if dim == 'region' else 'secteur_principal'
    qs = RapportMarche.objects.filter(**{field: value}) if value else RapportMarche.objects.none()
    rapports = list(qs.order_by('-date_publication')[:5])
    agg = qs.aggregate(moy=Avg('salaire_moyen_global'), mn=Avg('salaire_min_global'), mx=Avg('salaire_max_global'),
                       dem=Avg('niveau_demande_global'))
    split = Counter(r.tendance_bucket for r in qs)
    return {
        'label': value, 'nb': qs.count(), 'salaire_moyen': agg['moy'], 'salaire_min': agg['mn'],
        'salaire_max': agg['mx'], 'demande': agg['dem'],
        'split': {t: split.get(t, 0) for t in TENDANCES}, 'rapports': rapports,
    }
