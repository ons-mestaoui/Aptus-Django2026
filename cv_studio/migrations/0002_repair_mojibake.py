from django.db import migrations

from cv_studio.text_fix import fix_mojibake

TEMPLATE_FIELDS = ('nom', 'description', 'structure_html')
CV_FIELDS = ('nom_document', 'nom_complet', 'titre_poste', 'resume', 'experience', 'formation', 'competences', 'langues')


def repair(apps, schema_editor):
    for model_name, fields in (('Template', TEMPLATE_FIELDS), ('CV', CV_FIELDS)):
        Model = apps.get_model('cv_studio', model_name)
        for obj in Model.objects.all():
            changed = []
            for name in fields:
                old = getattr(obj, name)
                new = fix_mojibake(old)
                if new != old:
                    setattr(obj, name, new)
                    changed.append(name)
            if changed:
                obj.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [('cv_studio', '0001_initial')]
    operations = [migrations.RunPython(repair, migrations.RunPython.noop)]
