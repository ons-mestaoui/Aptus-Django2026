import time
from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect


class IdleTimeoutMiddleware:
    """Déconnecte l'utilisateur après SESSION_IDLE_TIMEOUT secondes d'inactivité."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.session.get('user_id'):
            now = time.time()
            if now - request.session.get('last_activity', now) > settings.SESSION_IDLE_TIMEOUT:
                request.session.flush()
                messages.warning(request, "Session expirée par inactivité. Veuillez vous reconnecter.")
                return redirect('login')
            request.session['last_activity'] = now
        return self.get_response(request)
