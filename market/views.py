import csv
import io
import re
import time

from django.contrib import messages
from django.db import transaction
from django.db.models import Count
from django.conf import settings
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from accounts.auth_helpers import admin_required, get_current_user
from accounts.models import Administrateur
from .forms import RapportMarcheForm, ReferenceRapportFormSet
from .models import RapportMarche
from . import stats


def _sanitize_rich_html(html):
    """Strip unsafe executable tags, inline event handlers, and javascript: URIs."""
    if not html:
        return ''
    cleaned = re.sub(
        r'<\s*(script|iframe|object|embed)[^>]*>[\s\S]*?<\s*/\s*\1\s*>',
        '',
        html,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r'<\s*(script|iframe|object|embed)[^>]*/?\s*>',
        '',
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r'\s+on\w+\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s>]+)',
        '',
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r'javascript\s*:', '', cleaned, flags=re.IGNORECASE)
    return cleaned


def _get_admin_profile(request):
    """Resolve or create the Administrateur profile for the authenticated user."""
    user = get_current_user(request)
    if user:
        admin_profile, _ = Administrateur.objects.get_or_create(utilisateur=user)
        return admin_profile
    return None


def _base_qs():
    return RapportMarche.objects.select_related('admin__utilisateur').annotate(references_count=Count('references'))


def rapport_list(request):
    rapports = stats.filter_rapports(_base_qs(), request.GET)
    # The hologram ignores the region filter, so clicking a governorate does not collapse the map.
    map_stats = stats.region_stats(stats.filter_rapports(_base_qs(), request.GET, ignore=('region',)))
    ctx = {'rapports': rapports, 'region_stats': map_stats, 'total': rapports.count(), 'f': request.GET}
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        response = render(request, 'market/_rapport_cards.html', ctx)
        response['X-Total'] = ctx['total']
        return response
    all_rapports = RapportMarche.objects.all()
    ctx.update({
        'kpis': stats.kpis(all_rapports),
        'ticker': stats.ticker_items(all_rapports.order_by('-date_publication')),
        'secteurs': sorted({s for s in all_rapports.values_list('secteur_principal', flat=True) if s}),
        'regions': sorted({r for r in all_rapports.values_list('region', flat=True) if r}),
        'querystring': request.GET.urlencode(),
    })
    return render(request, 'market/rapport_list.html', ctx)


AR_TUNNEL_FILE = settings.BASE_DIR / '.ar_tunnel_url'  # rewritten every 20 s by `manage.py ar_tunnel` while it runs


def ar_public_base():
    """https base a phone can reach: AR_PUBLIC_URL, else the live `ar_tunnel` address, else '' (the page's own)."""
    if settings.AR_PUBLIC_URL:
        return settings.AR_PUBLIC_URL
    try:
        if time.time() - AR_TUNNEL_FILE.stat().st_mtime < 60:  # older = the tunnel command is not running any more
            return AR_TUNNEL_FILE.read_text(encoding='utf-8').strip()
    except OSError:
        pass
    return ''


def rapport_ar_base(request):
    """Asked by the "Mode AR" dialog each time it opens, so a tunnel started after the page loaded is used."""
    return JsonResponse({'base': ar_public_base()})


def rapport_ar(request):
    """Phone page opened from the QR code: the hologram on the Aptus symbol, tracked by the camera (MindAR)."""
    map_stats = stats.region_stats(stats.filter_rapports(_base_qs(), request.GET, ignore=('region',)))
    return render(request, 'market/rapport_ar.html', {'region_stats': map_stats})


def rapport_ar_qr(request):
    """QR code (SVG) of the phone AR page URL given in ?u=. Only http(s) links are encoded."""
    url = request.GET.get('u', '')
    if not re.match(r'https?://[^\s]+$', url) or len(url) > 1000:
        return HttpResponseBadRequest('URL invalide')
    import segno
    buf = io.BytesIO()
    segno.make(url, error='m').save(buf, kind='svg', scale=8, border=2, xmldecl=False, svgns=True, nl=False)
    return HttpResponse(buf.getvalue(), content_type='image/svg+xml')


def rapport_detail(request, pk):
    rapport = get_object_or_404(RapportMarche.objects.select_related('admin__utilisateur'), pk=pk)
    lo, hi, moy = rapport.salaire_min_global, rapport.salaire_max_global, rapport.salaire_moyen_global
    moy_pct = round(max(0, min(100, (moy - lo) / (hi - lo) * 100))) if None not in (lo, hi, moy) and hi > lo else None
    return render(request, 'market/rapport_detail.html', {
        'rapport': rapport,
        'moy_pct': moy_pct,
        'references': rapport.references.all(),
        'contenu_sanitized': _sanitize_rich_html(rapport.contenu_detaille or ''),
        'similaires': stats.similar_rapports(rapport),
        'historique': stats.sector_history(rapport),
        'offres_liees': stats.related_offres(rapport),
        'formations_liees': stats.related_formations(rapport),
    })


def rapport_compare(request):
    dim = request.GET.get('dim') if request.GET.get('dim') in ('region', 'secteur') else 'region'
    a, b = (request.GET.get('a') or '').strip(), (request.GET.get('b') or '').strip()
    field = 'region' if dim == 'region' else 'secteur_principal'
    options = sorted({v for v in RapportMarche.objects.values_list(field, flat=True) if v})
    side_a = stats.compare_side(dim, a) if a else None
    side_b = stats.compare_side(dim, b) if b else None
    ctx = {'dim': dim, 'options': options, 'a': a, 'b': b, 'side_a': side_a, 'side_b': side_b}
    if side_a and side_b:
        r = lambda v: None if v is None else round(v)
        ctx['chart'] = {'labels': [a, b], 'min': [r(side_a['salaire_min']), r(side_b['salaire_min'])],
                        'moy': [r(side_a['salaire_moyen']), r(side_b['salaire_moyen'])],
                        'max': [r(side_a['salaire_max']), r(side_b['salaire_max'])]}
        if None not in (side_a['salaire_moyen'], side_b['salaire_moyen']):
            ctx['delta'] = round(side_a['salaire_moyen'] - side_b['salaire_moyen'])
    return render(request, 'market/rapport_compare.html', ctx)


def _csv_cell(value):
    """Neutralise spreadsheet formulas (=, +, -, @) in admin-typed text."""
    text = '' if value is None else str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@') else text


def rapport_export_csv(request):
    rapports = stats.filter_rapports(_base_qs(), request.GET)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="veille-marche.csv"'
    response.write('﻿')  # BOM so Excel reads the accents
    w = csv.writer(response, delimiter=';')
    w.writerow(['Titre', 'Secteur', 'Région', 'Date', 'Salaire min (TND)', 'Salaire moyen (TND)',
                'Salaire max (TND)', 'Tendance', 'Demande (1-4)', 'Auteur', 'Références'])
    for r in rapports:
        w.writerow([_csv_cell(v) for v in (
            r.titre, r.secteur_principal, r.region, r.date_publication, r.salaire_min_global,
            r.salaire_moyen_global, r.salaire_max_global, r.tendance_generale,
            r.niveau_demande_global, r.auteur, r.references_count)])
    return response


@admin_required
def backoffice_rapport_detail(request, pk):
    rapport = get_object_or_404(RapportMarche.objects.select_related('admin__utilisateur'), pk=pk)
    references = rapport.references.all()
    contenu_sanitized = _sanitize_rich_html(rapport.contenu_detaille or '')
    return render(request, 'market/rapport_backoffice_detail.html', {
        'rapport': rapport,
        'references': references,
        'contenu_sanitized': contenu_sanitized,
    })


@admin_required
def rapport_create(request):
    if request.method == 'POST':
        form = RapportMarcheForm(request.POST)
        formset = ReferenceRapportFormSet(request.POST, prefix='references')
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                rapport = form.save(commit=False)
                admin_profile = _get_admin_profile(request)
                if admin_profile:
                    rapport.admin = admin_profile
                rapport.save()
                formset.instance = rapport
                formset.save()
            messages.success(request, f"Rapport '{rapport.titre}' créé avec succès!")
            return redirect('backoffice_veille')
    else:
        form = RapportMarcheForm()
        formset = ReferenceRapportFormSet(prefix='references')
    return render(request, 'market/rapport_form.html', {
        'form': form,
        'formset': formset,
        'title': 'Créer un Rapport de Marché',
    })


@admin_required
def rapport_update(request, pk):
    rapport = get_object_or_404(RapportMarche, pk=pk)
    if request.method == 'POST':
        form = RapportMarcheForm(request.POST, instance=rapport)
        formset = ReferenceRapportFormSet(request.POST, instance=rapport, prefix='references')
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                updated = form.save(commit=False)
                if not updated.admin:
                    admin_profile = _get_admin_profile(request)
                    if admin_profile:
                        updated.admin = admin_profile
                updated.save()
                formset.save()
            messages.success(request, "Rapport mis à jour avec succès!")
            return redirect('backoffice_veille')
    else:
        form = RapportMarcheForm(instance=rapport)
        formset = ReferenceRapportFormSet(instance=rapport, prefix='references')
    return render(request, 'market/rapport_form.html', {
        'form': form,
        'formset': formset,
        'rapport': rapport,
        'title': f'Modifier {rapport.titre}',
    })


@admin_required
def rapport_delete(request, pk):
    rapport = get_object_or_404(RapportMarche, pk=pk)
    if request.method == 'POST':
        titre = rapport.titre
        rapport.delete()
        messages.success(request, f"Rapport « {titre} » supprimé définitivement de la base de données avec succès !")
        return redirect('backoffice_veille')
    return render(request, 'market/rapport_confirm_delete.html', {'rapport': rapport})
