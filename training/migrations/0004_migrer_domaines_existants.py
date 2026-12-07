import re
import unicodedata

from django.db import migrations


def _key(value):
    value = unicodedata.normalize('NFKD', value or '')
    value = ''.join(c for c in value if not unicodedata.combining(c)).lower()
    value = re.sub(r'[^a-z0-9+#]+', ' ', value)
    return re.sub(r'\s+', ' ', value).strip()


def migrer_domaines(apps, schema_editor):
    """
    Étape 2/3 : crée un Domaine par valeur distincte (comparée sans accents / casse / ponctuation)
    et relie chaque formation. AUCUNE fusion « à l'aveugle » : « cyber » et « Cybersécurité »
    resteraient deux domaines tant que l'admin ne les a pas fusionnés dans la page Domaines.
    """
    Domaine = apps.get_model('training', 'Domaine')
    Formation = apps.get_model('training', 'Formation')

    # Référentiel de départ : le cas cité par la tutrice (IA / AI / Intelligence artificielle)
    ia, _ = Domaine.objects.get_or_create(
        cle=_key('Intelligence Artificielle'),
        defaults={'nom': 'Intelligence Artificielle',
                  'alias': 'IA, AI, Artificial Intelligence, Intelligence Artificiel'},
    )
    by_key = {ia.cle: ia}
    for dom in Domaine.objects.all():
        by_key[dom.cle] = dom

    for formation in Formation.objects.all():
        raw = ' '.join((formation.domaine or '').split())
        if not raw:
            continue
        key = _key(raw)
        if not key:
            continue
        dom = by_key.get(key)
        if dom is None:
            # alias connu d'un domaine existant (ex: « IA » -> Intelligence Artificielle)
            for candidate in Domaine.objects.all():
                aliases = {_key(a) for a in re.split(r'[,;\n]', candidate.alias or '') if a.strip()}
                if key in aliases:
                    dom = candidate
                    break
        if dom is None:
            dom = Domaine.objects.create(nom=raw, cle=key)
            by_key[key] = dom
        formation.domaine_ref_id = dom.pk
        formation.save(update_fields=['domaine_ref'])


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0003_domaine_statut_chapitres_notifications'),
    ]

    operations = [
        migrations.RunPython(migrer_domaines, noop),
    ]
