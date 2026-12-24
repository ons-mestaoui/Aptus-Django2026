from django.urls import path
from . import views

app_name = 'cv_studio'

urlpatterns = [
    path('', views.cv_list, name='cv_list'),
    path('templates/', views.template_list, name='template_list'),
    path('creer/', views.cv_create, name='cv_create'),
    path('<int:pk>/', views.cv_detail, name='cv_detail'),
    path('<int:pk>/imprimer/', views.cv_print, name='cv_print'),
    path('<int:pk>/modifier/', views.cv_update, name='cv_update'),
    path('<int:pk>/supprimer/', views.cv_delete, name='cv_delete'),
    path('<int:pk>/audit/', views.cv_audit, name='cv_audit'),
    path('<int:pk>/sur-mesure/', views.cv_tailor, name='cv_tailor'),
    path('<int:pk>/guide/', views.cv_guide_review, name='cv_guide_review'),
    # AI CV Builder API endpoints
    path('api/ai-polish/', views.api_ai_polish, name='api_ai_polish'),
    path('api/ai-roi/', views.api_ai_roi, name='api_ai_roi'),
    path('api/ai-suggest-skills/', views.api_ai_suggest_skills, name='api_ai_suggest_skills'),
    path('api/ai-translate/', views.api_ai_translate, name='api_ai_translate'),
]
