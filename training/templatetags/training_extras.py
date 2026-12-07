from django import template
from django.utils.safestring import mark_safe

from training.text_filters import sanitize_html

register = template.Library()


@register.filter
def rich(value):
    """Affiche du HTML riche (Quill) nettoyé ; le texte brut garde ses retours à la ligne."""
    return mark_safe(sanitize_html(value or ''))


@register.simple_tag(takes_context=True)
def qs_with(context, key, value=''):
    """Query-string de la page courante où `key` vaut `value` (retiré si vide) ; la pagination est remise à zéro."""
    request = context.get('request')
    params = request.GET.copy() if request is not None else {}
    params.pop('page', None)
    if value in (None, ''):
        params.pop(key, None)
    else:
        params[key] = value
    encoded = params.urlencode() if hasattr(params, 'urlencode') else ''
    return '?' + encoded if encoded else '?'


@register.filter
def initiales(value):
    return (value or '')[:2].upper()
