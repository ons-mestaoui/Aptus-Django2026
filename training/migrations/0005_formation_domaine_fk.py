import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Étape 3/3 : l'ancien texte libre `domaine` est remplacé par la clé étrangère."""

    dependencies = [
        ('training', '0004_migrer_domaines_existants'),
    ]

    operations = [
        migrations.RemoveField(model_name='formation', name='domaine'),
        migrations.RenameField(model_name='formation', old_name='domaine_ref', new_name='domaine'),
        migrations.AlterField(
            model_name='formation',
            name='domaine',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='formations', to='training.domaine', verbose_name='Domaine'),
        ),
    ]
