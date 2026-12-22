from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('jobs', '0010_notification'),
    ]

    operations = [
        migrations.AddField(
            model_name='candidature',
            name='rapport_avantages',
            field=models.JSONField(blank=True, default=list, verbose_name='Points forts (IA)'),
        ),
        migrations.AddField(
            model_name='candidature',
            name='rapport_limites',
            field=models.JSONField(blank=True, default=list, verbose_name="Limites / Points d'attention (IA)"),
        ),
        migrations.AddField(
            model_name='candidature',
            name='resume_ia',
            field=models.TextField(blank=True, null=True, verbose_name='Synthèse IA'),
        ),
        migrations.AddField(
            model_name='candidature',
            name='score_cv',
            field=models.IntegerField(blank=True, null=True, verbose_name='Score CV (%)'),
        ),
        migrations.AddField(
            model_name='candidature',
            name='score_questions',
            field=models.IntegerField(blank=True, null=True, verbose_name='Score Questions (%)'),
        ),
        migrations.AddField(
            model_name='candidature',
            name='statut_ia',
            field=models.CharField(
                choices=[('en_attente', 'En attente'), ('termine', 'Terminé'), ('erreur', 'Erreur')],
                default='en_attente',
                max_length=20,
                verbose_name='Statut analyse IA',
            ),
        ),
        migrations.AddField(
            model_name='candidature',
            name='verdict_propose',
            field=models.CharField(blank=True, max_length=120, null=True, verbose_name='Verdict proposé (IA)'),
        ),
    ]
