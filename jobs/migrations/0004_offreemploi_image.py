# Generated manually for OffreEmploi image upload

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('jobs', '0003_alter_candidature_cv_cand'),
    ]

    operations = [
        migrations.AddField(
            model_name='offreemploi',
            name='image',
            field=models.ImageField(blank=True, null=True, upload_to='offres/', verbose_name="Image de l'offre"),
        ),
    ]
