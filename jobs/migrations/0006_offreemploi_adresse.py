# Generated manually for OffreEmploi adresse

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('jobs', '0005_offreemploi_type_poste'),
    ]

    operations = [
        migrations.AddField(
            model_name='offreemploi',
            name='adresse',
            field=models.CharField(blank=True, max_length=255, null=True, verbose_name="Adresse de l'entreprise"),
        ),
    ]
