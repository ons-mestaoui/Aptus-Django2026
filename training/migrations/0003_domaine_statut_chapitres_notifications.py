import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Étape 1/3 : nouvelles tables + colonne temporaire `domaine_ref` (FK nullable)."""

    dependencies = [
        ('accounts', '0002_alter_utilisateur_mot_de_passe'),
        ('training', '0002_formation_date_fin_formation_duree_formation_image_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='Domaine',
            fields=[
                ('id_domaine', models.AutoField(primary_key=True, serialize=False)),
                ('nom', models.CharField(max_length=100, verbose_name='Nom du domaine')),
                ('cle', models.CharField(editable=False, max_length=120, unique=True)),
                ('alias', models.TextField(blank=True, default='', help_text='Autres écritures reconnues, séparées par des virgules (ex: IA, AI).')),
            ],
            options={
                'verbose_name': 'Domaine',
                'verbose_name_plural': 'Domaines',
                'db_table': 'domaine_formation',
                'ordering': ['nom'],
            },
        ),
        migrations.AddField(
            model_name='formation',
            name='domaine_ref',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='training.domaine'),
        ),
        migrations.AddField(
            model_name='formation',
            name='statut',
            field=models.CharField(choices=[('active', 'Active'), ('annulee', 'Annulée')], default='active', max_length=20),
        ),
        migrations.AlterField(
            model_name='inscription',
            name='statut',
            field=models.CharField(choices=[('En attente', 'En attente'), ('En cours', 'En cours'), ('Terminée', 'Terminée'), ('Annulée', 'Annulée')], default='En attente', max_length=50),
        ),
        migrations.CreateModel(
            name='Chapitre',
            fields=[
                ('id_chapitre', models.AutoField(primary_key=True, serialize=False)),
                ('ordre', models.PositiveIntegerField(default=1)),
                ('titre', models.CharField(max_length=150)),
                ('type', models.CharField(choices=[('texte', 'Leçon (texte)'), ('video', 'Vidéo (lien YouTube / Vimeo / MP4)'), ('pdf', 'Document PDF'), ('lien', 'Lien externe / ressource')], default='texte', max_length=10)),
                ('url', models.CharField(blank=True, default='', max_length=500)),
                ('fichier', models.FileField(blank=True, null=True, upload_to='chapitres/')),
                ('contenu', models.TextField(blank=True, default='')),
                ('date_creation', models.DateTimeField(auto_now_add=True)),
                ('formation', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='chapitres', to='training.formation')),
            ],
            options={
                'verbose_name': 'Chapitre',
                'verbose_name_plural': 'Chapitres',
                'db_table': 'chapitre_formation',
                'ordering': ['ordre', 'id_chapitre'],
            },
        ),
        migrations.CreateModel(
            name='ChapitreVu',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('date_vu', models.DateTimeField(auto_now_add=True)),
                ('chapitre', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='vues', to='training.chapitre')),
                ('inscription', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='chapitres_vus', to='training.inscription')),
            ],
            options={
                'db_table': 'chapitre_vu',
                'unique_together': {('inscription', 'chapitre')},
            },
        ),
        migrations.CreateModel(
            name='BadgeFormation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('niveau', models.CharField(max_length=50)),
                ('date_obtention', models.DateTimeField(auto_now_add=True)),
                ('formation', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='badges', to='training.formation')),
                ('utilisateur', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='badges_formation', to='accounts.utilisateur')),
            ],
            options={
                'db_table': 'badge_formation',
                'ordering': ['-date_obtention'],
                'unique_together': {('utilisateur', 'formation')},
            },
        ),
        migrations.CreateModel(
            name='NotificationFormation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('type', models.CharField(choices=[('success', 'Succès'), ('info', 'Info'), ('warning', 'Alerte'), ('danger', 'Annulation')], default='info', max_length=10)),
                ('titre', models.CharField(max_length=200)),
                ('message', models.TextField()),
                ('lien', models.CharField(blank=True, max_length=255, null=True)),
                ('lu', models.BooleanField(default=False)),
                ('date_creation', models.DateTimeField(auto_now_add=True)),
                ('utilisateur', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='notifications_formation', to='accounts.utilisateur')),
            ],
            options={
                'db_table': 'notifications_formation',
                'ordering': ['-date_creation', '-id'],
            },
        ),
    ]
