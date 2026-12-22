from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('jobs', '0011_candidature_smart_grading'),
    ]

    operations = [
        migrations.AddField(
            model_name='candidature',
            name='feedback_ia',
            field=models.TextField(blank=True, null=True, verbose_name='Feedback Coach IA'),
        ),
        migrations.AddField(
            model_name='candidature',
            name='formations_recommandees',
            field=models.JSONField(blank=True, default=list, verbose_name='Formations recommandées (IA)'),
        ),
    ]
