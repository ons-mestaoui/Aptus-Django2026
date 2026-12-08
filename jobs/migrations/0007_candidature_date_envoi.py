# Generated manually for Candidature date_envoi

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('jobs', '0006_offreemploi_adresse'),
    ]

    operations = [
        migrations.AddField(
            model_name='candidature',
            name='date_envoi',
            field=models.DateField(auto_now_add=True, null=True),
        ),
    ]
