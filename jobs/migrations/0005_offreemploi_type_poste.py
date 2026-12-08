# Generated manually for OffreEmploi type_poste

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('jobs', '0004_offreemploi_image'),
    ]

    operations = [
        migrations.AddField(
            model_name='offreemploi',
            name='type_poste',
            field=models.CharField(
                choices=[('Sur site', 'Sur site'), ('À distance', 'À distance'), ('Hybride', 'Hybride')],
                default='Sur site',
                max_length=50,
                verbose_name='Type de poste',
            ),
        ),
    ]
