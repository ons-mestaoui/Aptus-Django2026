from .models import NotificationFormation


def formation_notifications(request):
    """Notifications du module formation (table indépendante de celle des candidatures).

    Calculé uniquement sur les pages du module formation pour ne pas ajouter de requêtes ailleurs.
    """
    match = getattr(request, 'resolver_match', None)
    if not match or match.app_name != 'training':
        return {}
    user_id = request.session.get('user_id') or request.session.get('id_utilisateur')
    if not user_id:
        return {}
    qs = NotificationFormation.objects.filter(utilisateur_id=user_id)
    return {
        'formation_notifs': list(qs[:8]),
        'formation_notifs_unread': qs.filter(lu=False).count(),
    }
