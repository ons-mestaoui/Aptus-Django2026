from django.urls import path
from . import views

app_name = 'market'

urlpatterns = [
    path('', views.rapport_list, name='rapport_list'),
    path('creer/', views.rapport_create, name='rapport_create'),
    path('comparer/', views.rapport_compare, name='rapport_compare'),
    path('ar/', views.rapport_ar, name='rapport_ar'),
    path('ar/adresse/', views.rapport_ar_base, name='rapport_ar_base'),
    path('ar/qr.svg', views.rapport_ar_qr, name='rapport_ar_qr'),
    path('export.csv', views.rapport_export_csv, name='rapport_export_csv'),
    path('<int:pk>/', views.rapport_detail, name='rapport_detail'),
    path('<int:pk>/modifier/', views.rapport_update, name='rapport_update'),
    path('<int:pk>/supprimer/', views.rapport_delete, name='rapport_delete'),
]
