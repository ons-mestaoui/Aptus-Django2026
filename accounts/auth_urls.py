from django.urls import path
from . import auth_views as v

urlpatterns = [
    path('verification/envoyee/', v.verify_sent, name='auth_verify_sent'),
    path('verification/renvoyer/', v.resend_verification, name='auth_resend_verification'),
    path('verification/<str:token>/', v.verify_email, name='auth_verify_email'),
    path('mot-de-passe-oublie/', v.forgot_password, name='auth_forgot_password'),
    path('reinitialiser/<str:token>/', v.reset_password, name='auth_reset_password'),
    path('2fa/', v.two_factor_verify, name='auth_two_factor'),
    path('2fa/configurer/', v.two_factor_setup, name='auth_two_factor_setup'),
    path('oauth/annuler/', v.oauth_cancel, name='auth_oauth_cancel'),
    path('oauth/<str:provider>/', v.oauth_start, name='auth_oauth_start'),
    path('oauth/<str:provider>/callback/', v.oauth_callback, name='auth_oauth_callback'),
]
