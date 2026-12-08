from django.urls import path
from . import views

app_name = 'training'

urlpatterns = [
    path('', views.formation_list, name='formation_list'),
    path('mes-formations/', views.formation_my, name='formation_my'),
    path('creer/', views.formation_create, name='formation_create'),

    # Parcours d'apprentissage / Skill Tree
    path('parcours/', views.skill_tree, name='skill_tree'),
    path('parcours/<int:pk>/', views.skill_tree, name='skill_tree_formation'),

    # Domaines (liste de référence, admin)
    path('domaines/', views.domaine_list, name='domaine_list'),
    path('domaines/<int:pk>/modifier/', views.domaine_update, name='domaine_update'),
    path('domaines/<int:pk>/supprimer/', views.domaine_delete, name='domaine_delete'),

    # Notifications du module formation
    path('notifications/lues/', views.notifications_mark_read, name='notifications_mark_read'),
    path('notifications/vider/', views.notifications_clear, name='notifications_clear'),

    path('<int:pk>/', views.formation_detail, name='formation_detail'),
    path('<int:pk>/cours/', views.formation_viewer, name='formation_viewer'),
    path('<int:pk>/certificat/', views.formation_certificat, name='formation_certificat'),
    path('<int:pk>/sinscrire/', views.formation_sinscrire, name='formation_sinscrire'),
    path('inscriptions/<int:pk>/desinscrire/', views.formation_desinscrire, name='formation_desinscrire'),

    # Espace tuteur
    path('<int:pk>/gerer/', views.formation_gerer, name='formation_gerer'),
    path('<int:pk>/gerer/chapitre/<int:chapitre_id>/supprimer/', views.chapitre_supprimer, name='chapitre_supprimer'),
    path('<int:pk>/gerer/chapitre/<int:chapitre_id>/deplacer/', views.chapitre_deplacer, name='chapitre_deplacer'),

    # Admin
    path('<int:pk>/modifier/', views.formation_update, name='formation_update'),
    path('<int:pk>/supprimer/', views.formation_delete, name='formation_delete'),
    path('<int:pk>/annuler/', views.formation_annuler, name='formation_annuler'),
    path('<int:pk>/reactiver/', views.formation_reactiver, name='formation_reactiver'),
]
