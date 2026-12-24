import json
import re
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.utils import timezone
from django.templatetags.static import static
from django.views.decorators.http import require_POST
from accounts.auth_helpers import admin_required, get_current_user
from accounts.models import Candidat, Profil
from .models import CV, Template, CVAudit, CVTailorGuide
from .forms import CVForm, TemplateForm, parse_info_contact
from . import ai_service
from . import ai_suite_service


# Valeur « couleur d'origine du modèle » (= ancien défaut) : aucun recoloriage n'est appliqué.
ORIGINAL_THEME_COLOR = '#6b34a3'

DEFAULT_CV_TEMPLATE_HTML = """<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="UTF-8">
<style>
  :root { --cv-accent: #6b34a3; }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: 'Inter', Arial, sans-serif; color: #1e293b; background: #fff; padding: 36px 40px; line-height: 1.5; font-size: 13px; }
  .cv-header { border-bottom: 3px solid var(--cv-accent); padding-bottom: 18px; margin-bottom: 20px; display: flex; align-items: center; gap: 20px; }
  .cv-photo-box { flex-shrink: 0; }
  #preview-photo { width: 82px; height: 82px; border-radius: 50%; object-fit: cover; border: 3px solid var(--cv-accent); display: none; }
  .cv-name { font-size: 26px; font-weight: 800; color: #0f172a; line-height: 1.15; }
  .cv-title { font-size: 15px; font-weight: 600; color: var(--cv-accent); margin-top: 4px; }
  .cv-contact { font-size: 12px; color: #475569; margin-top: 8px; }
  .cv-section { margin-bottom: 18px; }
  .cv-section-title { font-size: 12px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.08em; color: var(--cv-accent); border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; margin-bottom: 8px; }
  .cv-content { white-space: pre-line; color: #334155; font-size: 13px; line-height: 1.6; }
  .skill-pill { display: inline-block; background: #f1f5f9; color: #334155; padding: 3px 10px; border-radius: 999px; font-size: 11.5px; margin: 0 6px 6px 0; border: 1px solid #e2e8f0; font-weight: 600; }
</style>
</head>
<body>
  <div class="cv-header">
    <div class="cv-photo-box"><img id="preview-photo" src="" alt=""></div>
    <div>
      <h1 class="cv-name" id="preview-nomComplet">Nom Complet</h1>
      <div class="cv-title" id="preview-titrePoste">Titre du Poste</div>
      <div class="cv-contact" id="preview-infoContact">email@exemple.com</div>
    </div>
  </div>
  <div class="cv-section">
    <div class="cv-section-title">Résumé Professionnel</div>
    <div class="cv-content summary-text" id="preview-resume"></div>
  </div>
  <div class="cv-section">
    <div class="cv-section-title">Expérience Professionnelle</div>
    <div class="cv-content" id="preview-experience"></div>
  </div>
  <div class="cv-section">
    <div class="cv-section-title">Formation &amp; Diplômes</div>
    <div class="cv-content" id="preview-formation"></div>
  </div>
  <div class="cv-section">
    <div class="cv-section-title">Compétences</div>
    <div class="cv-content" id="preview-competences"></div>
  </div>
  <div class="cv-section">
    <div class="cv-section-title">Langues</div>
    <div class="cv-content" id="preview-langues"></div>
  </div>
</body>
</html>"""


def _build_cv_payload(cv):
    """Return a clean dict representing CV fields for template HTML injection."""
    email, phone, location = parse_info_contact(cv.info_contact)
    contact_str = ' | '.join([p for p in [email, phone, location] if p])
    competences_raw = (cv.competences or '').strip()
    competences_formatted = ' • '.join([c.strip() for c in competences_raw.split(',') if c.strip()])
    return {
        'nomComplet': cv.nom_complet or '',
        'titrePoste': cv.titre_poste or '',
        'infoContact': contact_str,
        'email': email,
        'telephone': phone,
        'localisation': location,
        'resume': cv.resume or '',
        'experience': cv.experience or '',
        'formation': cv.formation or '',
        'competences': competences_formatted,
        'competencesList': [c.strip() for c in competences_raw.split(',') if c.strip()],
        'langues': cv.langues or '',
        'urlPhoto': cv.url_photo or '',
        'couleurTheme': cv.couleur_theme or '#6b34a3',
    }


def _build_rendered_cv_srcdoc(cv):
    """Build a complete self-contained HTML preview document for a CV."""
    raw_html = (cv.template.structure_html if cv.template and cv.template.structure_html else DEFAULT_CV_TEMPLATE_HTML)
    if '<html' not in raw_html.lower():
        raw_html = (
            '<!DOCTYPE html><html lang="fr"><head><meta charset="UTF-8">'
            '<link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700;800&family=Inter:wght@400;600;700;800&family=Tajawal:wght@400;500;700&display=swap" rel="stylesheet">'
            '</head><body style="margin:0;padding:0;background:#fff;">'
            f'{raw_html}</body></html>'
        )

    is_arabic = bool(re.search(r'[\u0600-\u06FF]', f"{cv.titre_poste or ''} {cv.resume or ''}"))
    rtl_css = (
        "html,body{direction:rtl!important;text-align:right!important;font-family:'Cairo','Tajawal','Inter',sans-serif!important;}"
        if is_arabic else ""
    )
    accent = (cv.couleur_theme or '#6b34a3').strip()
    override_css = (
        '<style data-aptus-skip>'
        'html,body{overflow:hidden!important;background:#fff!important;margin:0!important;padding:0!important;}'
        '::-webkit-scrollbar{display:none!important;}'
        f'{rtl_css}'
        f':root{{--cv-accent:{accent}!important;--primary:{accent}!important;}}'
        '#cv-preview-content,.cv-render,.cv-container,.cv-page,.ats-cv{width:100%!important;min-height:100%!important;margin:0!important;box-shadow:none!important;}'
        'img[src=""],img:not([src]){display:none!important;}'
        '.skill-pill{display:inline-block;background:#f1f5f9;color:#334155;padding:3px 10px;border-radius:6px;font-size:12px;margin:0 5px 5px 0;border:1px solid #e2e8f0;}'
        '.lang-row{display:flex;justify-content:space-between;margin-bottom:6px;border-bottom:1px dashed #e2e8f0;padding-bottom:3px;font-size:13px;}'
        '</style>'
    )
    if '</head>' in raw_html.lower():
        idx = raw_html.lower().index('</head>')
        raw_html = raw_html[:idx] + override_css + raw_html[idx:]
    else:
        raw_html = override_css + raw_html

    payload_json = json.dumps(_build_cv_payload(cv)).replace('</', '<\\/')
    recolor_src = static('js/cv_recolor.js')
    injector = f"""<script src="{recolor_src}" data-aptus-skip></script>
<script>
(function(){{
  const d = {payload_json};
  const setText = (sel, val) => {{
    if (!val) return;
    document.querySelectorAll(sel).forEach(el => {{ el.innerText = val; }});
  }};
  const setHtml = (sel, val) => {{
    document.querySelectorAll(sel).forEach(el => {{ el.innerHTML = val || ''; }});
  }};
  const esc = (s) => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  const linesToHtml = (s) => esc(s).replace(/\\n/g, '<br>');
  setText('#preview-nomComplet, [data-cv-zone="nomComplet"], .cv-name, .preview-nom, .header-info h1, .cv-header h1', d.nomComplet);
  setText('#preview-titrePoste, [data-cv-zone="titrePoste"], .cv-title, .preview-titre, .cv-role, .header-info h2, .cv-header h2', d.titrePoste);
  setHtml('#preview-resume, [data-cv-zone="resume"], .summary-text, .cv-summary, .summary', linesToHtml(d.resume));
  // Les zones vides sont vidées : le texte d'exemple du modèle ne doit jamais apparaître dans un CV.
  setHtml('#preview-experience, [data-cv-zone="experience"], .cv-experience, .cv-exp, .experience-list', linesToHtml(d.experience));
  setHtml('#preview-formation, [data-cv-zone="formation"], .cv-formation, .cv-edu, .education-list', linesToHtml(d.formation));
  {{
    const pills = (d.competencesList || []).map(s => '<span class="skill-pill">' + esc(s) + '</span>').join('');
    setHtml('#preview-competences, [data-cv-zone="competences"], .cv-competences, .cv-skills, .skills-list, .skills-grid', pills);
  }}
  {{
    const langRows = d.langues.split('\\n').filter(x => x.trim()).map(line => {{
      const parts = line.split(/[—–-]/);
      const l = esc((parts[0] || '').trim());
      const lvl = esc((parts[1] || '').trim());
      return '<div class="lang-row"><strong>' + l + '</strong><span>' + lvl + '</span></div>';
    }}).join('');
    setHtml('#preview-langues, [data-cv-zone="langues"], .cv-langues, .cv-languages, .languages-list', langRows || linesToHtml(d.langues));
  }}
  {{
    const clean = (d.infoContact || '').split('|').map(x => esc(x.trim())).filter(Boolean).join(' • ');
    setHtml('#preview-infoContact, [data-cv-zone="contact"], .contact-info, .cv-contact, .contact-details', clean);
  }}
  if (d.urlPhoto) {{
    document.querySelectorAll('#preview-photo, .cv-photo img, .profile-img, #profile-pic, .photo-wrapper img, [data-cv-zone="photo"] img, img.cv-photo').forEach(img => {{
      img.src = d.urlPhoto;
      img.style.display = 'block';
      if (img.parentElement && img.parentElement.classList.contains('photo-wrapper')) {{
        img.parentElement.style.display = 'flex';
      }}
    }});
    document.querySelectorAll('#photo-text, .photo-text').forEach(t => {{ t.style.display = 'none'; }});
    const hp = document.querySelector('.header-photo');
    if (hp && !hp.querySelector('img')) {{
      hp.innerHTML = '<img src="' + d.urlPhoto + '" style="width:100%;height:100%;object-fit:cover;border-radius:8px;">';
    }}
  }} else {{
    document.querySelectorAll('#preview-photo, .cv-photo img, .profile-img, #profile-pic, .photo-wrapper img, [data-cv-zone="photo"] img, img.cv-photo').forEach(img => {{
      img.removeAttribute('src');
      img.removeAttribute('alt');
      img.style.display = 'none';
    }});
    document.querySelectorAll('#photo-wrapper, .photo-wrapper, #photo-text, .photo-text').forEach(w => {{ w.style.display = 'none'; }});
  }}
  if (window.aptusRecolor) window.aptusRecolor(document.documentElement, d.couleurTheme);
}})();
</script>"""
    if '</body>' in raw_html.lower():
        idx = raw_html.lower().rindex('</body>')
        raw_html = raw_html[:idx] + injector + raw_html[idx:]
    else:
        raw_html += injector
    return raw_html


def _prepare_print_template_html(raw_html):
    """Extract head styles/links and inner body from a full HTML template so it embeds cleanly in cv_print.html."""
    if not raw_html:
        return ''
    styles = re.findall(r'<style[^>]*>[\s\S]*?</style>', raw_html, flags=re.IGNORECASE)
    links = re.findall(r'<link[^>]+rel=["\']stylesheet["\'][^>]*>', raw_html, flags=re.IGNORECASE)
    body_match = re.search(r'<body[^>]*>([\s\S]*?)</body>', raw_html, flags=re.IGNORECASE)
    if body_match:
        body_inner = body_match.group(1)
        # Keep only styles that were in <head> (body styles stay in body_inner)
        head_match = re.search(r'<head[^>]*>([\s\S]*?)</head>', raw_html, flags=re.IGNORECASE)
        head_styles = (
            re.findall(r'<style[^>]*>[\s\S]*?</style>', head_match.group(1), flags=re.IGNORECASE)
            if head_match else styles
        )
        combined = '\n'.join(links + head_styles) + '\n' + body_inner
    else:
        combined = raw_html

    # Scope standalone 'body {' rules inside embedded template styles to '#cv-preview-content {'
    def _scope_style(match):
        css = match.group(0)
        return re.sub(r'(?<![.\-#\w])body(?=\s*[\{,])', '#cv-preview-content', css, flags=re.IGNORECASE)

    return re.sub(r'<style[^>]*>[\s\S]*?</style>', _scope_style, combined, flags=re.IGNORECASE)


def _build_templates_map_json():
    templates = Template.objects.all().order_by('-id_template')
    tmap = {}
    for t in templates:
        tmap[str(t.id_template)] = {
            'id': t.id_template,
            'nom': t.nom,
            'html': t.structure_html or DEFAULT_CV_TEMPLATE_HTML,
        }
    tmap['default'] = {
        'id': '',
        'nom': 'Standard Aptus',
        'html': DEFAULT_CV_TEMPLATE_HTML,
    }
    return templates, json.dumps(tmap).replace('</', '<\\/')


# ── Front Candidate CV Studio Views ──

def template_list(request):
    """Catalogue public des modèles de CV (port fidèle de cv_templates.php)."""
    templates = Template.objects.all().order_by('-id_template')
    return render(request, 'cv_studio/template_list.html', {
        'templates': templates
    })


def cv_list(request):
    """Espace personnel du candidat listant ses CVs créés (port fidèle de cv_my.php)."""
    user = get_current_user(request)
    if not user:
        messages.warning(request, "Veuillez vous connecter pour accéder à votre espace CV.")
        return redirect('login')
    if user.role != 'Candidat':
        messages.info(request, "L'espace CV Studio est réservé aux candidats.")
        return redirect('jobs:offre_list')

    candidat = Candidat.objects.filter(utilisateur=user).first()
    cvs = (
        CV.objects.filter(candidat=candidat).select_related('template').order_by('-date_mise_a_jour')
        if candidat else CV.objects.none()
    )

    cv_cards = []
    ready_count = 0
    last_edit = None
    today = timezone.localdate()

    for cv in cvs:
        if last_edit is None or (cv.date_mise_a_jour and cv.date_mise_a_jour > last_edit):
            last_edit = cv.date_mise_a_jour
        latest_audit = CVAudit.objects.filter(cv=cv).order_by('-created_at').first()
        has_audit = latest_audit is not None
        ats_score = latest_audit.score_ats if latest_audit else None
        # Badge "Prêt à l'envoi" uniquement si audité avec score ATS >= 80 %
        is_ready = bool(has_audit and ats_score >= 80)
        if is_ready:
            ready_count += 1
        has_guide = CVTailorGuide.objects.filter(cv=cv).exists() if cv.is_tailored else False
        cv_cards.append({
            'cv': cv,
            'is_ready': is_ready,
            'has_audit': has_audit,
            'ats_score': ats_score,
            'has_guide': has_guide,
            'theme': cv.couleur_theme or '#6b34a3',
            'preview_srcdoc': _build_rendered_cv_srcdoc(cv),
        })

    if last_edit:
        local_dt = timezone.localtime(last_edit) if timezone.is_aware(last_edit) else last_edit
        formatted_last_edit = "Aujourd'hui" if local_dt.date() == today else local_dt.strftime('%d/%m/%Y')
    else:
        formatted_last_edit = '—'

    return render(request, 'cv_studio/cv_list.html', {
        'cvs': cvs,
        'cv_cards': cv_cards,
        'first_cv': cvs.first() if cvs else None,
        'stats': {
            'total': len(cv_cards),
            'ready': ready_count,
            'last_edit': formatted_last_edit,
        },
    })


def cv_detail(request, pk):
    cv = get_object_or_404(CV.objects.select_related('candidat__utilisateur', 'template'), pk=pk)
    user = get_current_user(request)
    if not user:
        messages.warning(request, "Veuillez vous connecter pour consulter ce CV.")
        return redirect('login')
    if user.role == 'Candidat' and cv.candidat.utilisateur != user:
        messages.error(request, "Accès refusé : vous ne pouvez consulter que vos propres CVs.")
        return redirect('cv_studio:cv_list')

    email, phone, location = parse_info_contact(cv.info_contact)
    skills_list = [s.strip() for s in (cv.competences or '').split(',') if s.strip()]
    languages_list = []
    for line in (cv.langues or '').splitlines():
        line = line.strip()
        if not line:
            continue
        if '-' in line or '—' in line or '–' in line:
            sep = '—' if '—' in line else ('–' if '–' in line else '-')
            parts = [p.strip() for p in line.split(sep, 1)]
            languages_list.append({'lang': parts[0], 'level': parts[1] if len(parts) > 1 else ''})
        else:
            languages_list.append({'lang': line, 'level': ''})

    return render(request, 'cv_studio/cv_detail.html', {
        'cv': cv,
        'contact': {
            'email': email,
            'telephone': phone,
            'localisation': location,
        },
        'skills_list': skills_list,
        'languages_list': languages_list,
        'preview_srcdoc': _build_rendered_cv_srcdoc(cv),
    })


def cv_print(request, pk):
    """Vue dédiée à l'impression et export propre du CV."""
    cv = get_object_or_404(CV.objects.select_related('candidat__utilisateur', 'template'), pk=pk)
    user = get_current_user(request)
    if not user:
        messages.warning(request, "Veuillez vous connecter pour exporter ce CV.")
        return redirect('login')
    if user.role == 'Candidat' and cv.candidat.utilisateur != user:
        messages.error(request, "Accès refusé : vous ne pouvez exporter que vos propres CVs.")
        return redirect('cv_studio:cv_list')

    email, phone, location = parse_info_contact(cv.info_contact)
    payload_json = json.dumps(_build_cv_payload(cv)).replace('</', '<\\/')
    print_template_html = (
        _prepare_print_template_html(cv.template.structure_html)
        if cv.template and cv.template.structure_html else ''
    )
    return render(request, 'cv_studio/cv_print.html', {
        'cv': cv,
        'template': cv.template,
        'print_template_html': print_template_html,
        'contact': {
            'email': email,
            'telephone': phone,
            'localisation': location,
        },
        'cv_payload_json': payload_json,
    })


def cv_create(request):
    """Création d'un CV dans le Studio 3 colonnes 6 étapes (CRUD-only)."""
    user = get_current_user(request)
    if not user:
        messages.warning(request, "Veuillez vous connecter pour créer un CV.")
        return redirect('login')
    if user.role != 'Candidat':
        messages.info(request, "La création de CV est réservée aux candidats.")
        return redirect('jobs:offre_list')

    candidat, _ = Candidat.objects.get_or_create(utilisateur=user)
    templates, templates_map_json = _build_templates_map_json()

    template_id = request.GET.get('template_id') or request.POST.get('template')
    selected_template = Template.objects.filter(pk=template_id).first() if template_id else templates.first()

    # Un nouveau CV démarre vide : aucun champ n'est pré-rempli depuis le compte ou le profil.
    initial = {'couleur_theme': ORIGINAL_THEME_COLOR}
    if selected_template:
        initial['template'] = selected_template

    if request.method == 'POST':
        form = CVForm(request.POST)
        if form.is_valid():
            cv = form.save(commit=False)
            cv.candidat = candidat  # Enforced server-side (anti-IDOR)
            if not cv.template_id and selected_template:
                cv.template = selected_template
            cv.statut = cv.statut or 'Actif'
            cv.save()

            messages.success(
                request,
                f"CV « {cv.nom_document} » créé avec succès ({cv.template.nom if cv.template else 'Standard'}) !"
            )
            return redirect(f"/cv-studio/{cv.pk}/?saved=1&prompt_audit=1")
    else:
        form = CVForm(initial=initial)

    return render(request, 'cv_studio/cv_form.html', {
        'form': form,
        'cv': None,
        'is_edit': False,
        'selected_template': selected_template,
        'templates': templates,
        'templates_map_json': templates_map_json,
        'title': f"Créer un CV ({selected_template.nom})" if selected_template else 'Créer un Curriculum Vitae',
    })


def cv_update(request, pk):
    cv = get_object_or_404(CV, pk=pk)
    user = get_current_user(request)
    if not user:
        messages.warning(request, "Veuillez vous connecter pour modifier ce CV.")
        return redirect('login')
    if user.role != 'Candidat' or cv.candidat.utilisateur != user:
        messages.error(request, "Accès refusé : vous ne pouvez modifier que vos propres CVs.")
        return redirect('cv_studio:cv_list')

    templates, templates_map_json = _build_templates_map_json()
    selected_template = cv.template or templates.first()
    if request.method == 'POST':
        post_tpl_id = request.POST.get('template')
        if post_tpl_id:
            selected_template = Template.objects.filter(pk=post_tpl_id).first() or selected_template
        form = CVForm(request.POST, instance=cv)
        if form.is_valid():
            updated_cv = form.save(commit=False)
            updated_cv.candidat = cv.candidat  # Enforced server-side (anti-IDOR)
            updated_cv.save()
            messages.success(request, "CV mis à jour avec succès en base de données !")
            return redirect(f"/cv-studio/{updated_cv.pk}/?saved=1")
    else:
        form = CVForm(instance=cv)

    return render(request, 'cv_studio/cv_form.html', {
        'form': form,
        'cv': cv,
        'is_edit': True,
        'selected_template': selected_template,
        'templates': templates,
        'templates_map_json': templates_map_json,
        'title': f'Modifier {cv.nom_document}',
    })


def cv_delete(request, pk):
    cv = get_object_or_404(CV, pk=pk)
    user = get_current_user(request)
    if not user:
        messages.warning(request, "Veuillez vous connecter pour supprimer ce CV.")
        return redirect('login')
    if user.role != 'Candidat' or cv.candidat.utilisateur != user:
        messages.error(request, "Accès refusé : vous ne pouvez supprimer que vos propres CVs.")
        return redirect('cv_studio:cv_list')

    if request.method == 'POST':
        nom = cv.nom_document
        cv.delete()
        messages.success(request, f"CV « {nom} » supprimé avec succès de la base de données !")
        return redirect('cv_studio:cv_list')
    return render(request, 'cv_studio/cv_confirm_delete.html', {'cv': cv})


# ── Backoffice Templates Management (Authentic PHP Port) ──

@admin_required
def template_list_admin(request):
    query = (request.GET.get('q') or '').strip()
    templates = Template.objects.all().order_by('-id_template')
    if query:
        templates = templates.filter(nom__icontains=query) | templates.filter(description__icontains=query)

    total_templates = Template.objects.count()
    gratuit_count = Template.objects.filter(est_premium=False).count()
    premium_count = Template.objects.filter(est_premium=True).count()
    total_cvs = CV.objects.count()

    return render(request, 'cv_studio/cv_admin.html', {
        'templates': templates,
        'stats': {
            'total_templates': total_templates,
            'gratuit': gratuit_count,
            'premium': premium_count,
            'total_cvs': total_cvs,
        },
        'query': query
    })


@admin_required
def template_create(request):
    if request.method == 'POST':
        nom = (request.POST.get('nom') or '').strip()
        tags = request.POST.getlist('description[]') or request.POST.get('description', '')
        if isinstance(tags, list):
            description = ', '.join([(t or '').strip() for t in tags if (t or '').strip()])
        else:
            description = str(tags or '').strip()

        structure_html = (request.POST.get('structure_html') or '').strip()
        url_miniature = (request.POST.get('url_miniature') or '').strip()
        est_premium = request.POST.get('est_premium') in ['1', 'on', 'true', True]

        data = {
            'nom': nom,
            'description': description,
            'structure_html': structure_html,
            'url_miniature': url_miniature,
            'est_premium': est_premium
        }
        form = TemplateForm(data)
        if form.is_valid():
            tpl = form.save()
            messages.success(request, f"Template '{tpl.nom}' créé avec succès dans le catalogue.")
            return redirect('backoffice_cv_templates')
        else:
            messages.error(request, "Veuillez corriger les erreurs ci-dessous.")
    else:
        form = TemplateForm()

    return render(request, 'cv_studio/template_form.html', {
        'form': form,
        'template': None,
        'action': 'add',
        'title': 'Créer un Template'
    })


@admin_required
def template_update(request, pk):
    template = get_object_or_404(Template, pk=pk)
    if request.method == 'POST':
        nom = (request.POST.get('nom') or '').strip()
        tags = request.POST.getlist('description[]') or request.POST.get('description', '')
        if isinstance(tags, list):
            description = ', '.join([(t or '').strip() for t in tags if (t or '').strip()])
        else:
            description = str(tags or '').strip()

        structure_html = (request.POST.get('structure_html') or '').strip()
        url_miniature = (request.POST.get('url_miniature') or '').strip()
        est_premium = request.POST.get('est_premium') in ['1', 'on', 'true', True]

        data = {
            'nom': nom,
            'description': description,
            'structure_html': structure_html,
            'url_miniature': url_miniature,
            'est_premium': est_premium
        }
        form = TemplateForm(data, instance=template)
        if form.is_valid():
            tpl = form.save()
            messages.success(request, f"Template '{tpl.nom}' mis à jour avec succès.")
            return redirect('backoffice_cv_templates')
        else:
            messages.error(request, "Veuillez corriger les erreurs ci-dessous.")
    else:
        form = TemplateForm(instance=template)

    return render(request, 'cv_studio/template_form.html', {
        'form': form,
        'template': template,
        'action': 'edit',
        'title': f'Modifier {template.nom}'
    })


@admin_required
def template_delete(request, pk):
    template = get_object_or_404(Template, pk=pk)
    if request.method == 'POST':
        nom = template.nom
        template.delete()
        messages.success(request, f"Template « {nom} » supprimé définitivement de la base de données avec succès !")
        return redirect('backoffice_cv_templates')
    return render(request, 'cv_studio/template_confirm_delete.html', {'template': template})


# ── AI CV Builder API Endpoints (Secured: Auth 401, CSRF, Rate Limit 429, Input Caps) ──

def _authorize_ai_request(request):
    """
    Validate method, session auth (401), CSRF header presence (403),
    and per-user rate limit (429). Returns (user, json_payload, error_response).
    """
    if request.method != 'POST':
        return None, None, JsonResponse({'success': False, 'error': 'Méthode non autorisée.'}, status=405)

    user = get_current_user(request)
    if not user:
        return None, None, JsonResponse({'success': False, 'error': 'Authentification requise.'}, status=401)

    csrf_hdr = (request.headers.get('X-CSRF-Token') or request.headers.get('X-CSRFToken') or '').strip()
    if not csrf_hdr:
        return None, None, JsonResponse({'success': False, 'error': 'Jeton CSRF manquant.'}, status=403)

    allowed, retry_after = ai_service.check_rate_limit(user.id_utilisateur)
    if not allowed:
        resp = JsonResponse(
            {'success': False, 'error': f'Limite de requêtes IA atteinte. Réessayez dans {retry_after}s.'},
            status=429,
        )
        resp['Retry-After'] = str(retry_after)
        return None, None, resp

    try:
        payload = json.loads((request.body or b'{}').decode('utf-8'))
        if not isinstance(payload, dict):
            raise ValueError('JSON object expected')
    except Exception:
        return None, None, JsonResponse({'success': False, 'error': 'Corps JSON invalide.'}, status=400)

    return user, payload, None


def api_ai_polish(request):
    """POST /api/cv/ai-polish — Feature A & B: Summary / Experience AI Polish."""
    _, payload, err = _authorize_ai_request(request)
    if err:
        return err

    result = ai_service.polish_text(
        text=payload.get('text', ''),
        context=payload.get('context', ''),
        section=payload.get('section', 'summary'),
        gender=payload.get('gender', 'm'),
        mode=payload.get('mode', 'polish'),
        job_title=payload.get('jobTitle', ''),
    )
    status = 200 if result.get('success') else 422
    return JsonResponse(result, status=status)


def api_ai_roi(request):
    """POST /api/cv/ai-roi — Feature C: 3 Ranked ROI Impact Suggestions."""
    _, payload, err = _authorize_ai_request(request)
    if err:
        return err

    result = ai_service.generate_roi(
        text=payload.get('text', ''),
        value=payload.get('value', ''),
        metric=payload.get('metric', ''),
        role=payload.get('role', ''),
        company=payload.get('company', ''),
        language=payload.get('language', 'auto'),
    )
    status = 200 if result.get('success') else 422
    return JsonResponse(result, status=status)


def api_ai_suggest_skills(request):
    """POST /api/cv/ai-suggest-skills — Feature D: ESCO-Grounded Skill Suggestions."""
    _, payload, err = _authorize_ai_request(request)
    if err:
        return err

    existing = payload.get('existingSkills')
    if not isinstance(existing, list):
        existing = []

    result = ai_service.suggest_skills(
        job_title=payload.get('jobTitle', ''),
        existing_skills=existing,
        experience_context=payload.get('experienceContext', ''),
        language=payload.get('language', 'fr'),
    )
    status = 200 if result.get('success') else 422
    return JsonResponse(result, status=status)


def api_ai_translate(request):
    """POST /api/cv/ai-translate — Feature E: Polyglot CV Translation + Arabic RTL."""
    _, payload, err = _authorize_ai_request(request)
    if err:
        return err

    result = ai_service.translate_cv(
        cv_data=payload.get('cvData'),
        target_lang=payload.get('targetLang', 'Anglais'),
    )
    status = 200 if result.get('success') else 422
    return JsonResponse(result, status=status)


# ── Module 1: CV Analysis (Audit Stratégique IA) Views & API ──

def _safe_json_load(raw, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _get_owned_cv(request, pk):
    """Return (cv, error_response) enforcing login + ownership."""
    user = get_current_user(request)
    if not user:
        return None, redirect('login')
    cv = get_object_or_404(CV.objects.select_related('candidat__utilisateur', 'template'), pk=pk)
    if user.role == 'Candidat' and cv.candidat.utilisateur != user:
        messages.error(request, "Accès refusé : ce CV ne vous appartient pas.")
        return None, redirect('cv_studio:cv_list')
    return cv, None


def cv_audit(request, pk):
    """Page Audit Stratégique IA (Module 1)."""
    cv, err = _get_owned_cv(request, pk)
    if err:
        return err

    audits = list(CVAudit.objects.filter(cv=cv).order_by('-created_at')[:2])
    latest = audits[0] if audits else None
    previous = audits[1] if len(audits) > 1 else None
    delta = (latest.score_ats - previous.score_ats) if (latest and previous) else None

    latest_data = None
    if latest:
        saved_ai = _safe_json_load(cv.ai_analysis, {})
        latest_data = {
            'id': latest.pk,
            'score_ats': latest.score_ats,
            'delta': delta,
            'sub_scores': _safe_json_load(latest.sub_scores_json, {}),
            'deterministic_signals': _safe_json_load(latest.deterministic_signals_json, {}),
            'market_positioning': _safe_json_load(latest.market_positioning_json, {}),
            'market_benchmark': saved_ai.get('market_benchmark') if isinstance(saved_ai, dict) else None,
            'score_explanation': latest.score_explanation or '',
            'points_forts': _safe_json_load(latest.strengths_json, []),
            'points_faibles': _safe_json_load(latest.weaknesses_json, []),
            'detailed_recommendations': _safe_json_load(latest.recommendations_json, []),
            'keywords': _safe_json_load(latest.keywords_json, []),
            'missing_skills': _safe_json_load(latest.missing_skills_json, []),
            'suggested_training_domains': _safe_json_load(latest.training_domains_json, []),
            'six_second_scan': _safe_json_load(latest.six_second_scan_json, None),
            'created_at': latest.created_at,
        }

    job_matches = ai_suite_service.match_jobs_for_cv(cv, top_k=5)
    cv_text = ai_suite_service.build_cv_plain_text(cv)
    cv_fields = {
        'summary': cv.resume or '',
        'experience': cv.experience or '',
        'skills': cv.competences or '',
        'education': cv.formation or '',
    }

    return render(request, 'cv_studio/cv_audit.html', {
        'cv': cv,
        'latest_audit': latest_data,
        'latest_audit_json': json.dumps(latest_data, default=str).replace('</', '<\\/') if latest_data else 'null',
        'cv_fields_json': json.dumps(cv_fields, ensure_ascii=False).replace('</', '<\\/'),
        'job_matches': job_matches,
        'cv_text_json': json.dumps(cv_text).replace('</', '<\\/'),
        'preview_srcdoc': _build_rendered_cv_srcdoc(cv),
    })


def api_ai_analyze(request):
    """POST /api/cv/ai-analyze — Hybrid Deterministic + AI Audit with Delta."""
    user, payload, err = _authorize_ai_request(request)
    if err:
        return err

    cv_id = payload.get('id_cv')
    cv = None
    if cv_id:
        cv = CV.objects.filter(pk=cv_id).select_related('candidat__utilisateur').first()
        if not cv or (user.role == 'Candidat' and cv.candidat.utilisateur != user):
            return JsonResponse({'success': False, 'error': 'CV introuvable ou accès refusé.'}, status=403)

    cv_text = payload.get('cvText') or (ai_suite_service.build_cv_plain_text(cv) if cv else '')
    contact_info = cv.info_contact if cv else ''
    result = ai_suite_service.analyze_cv_hybrid(
        cv_text=cv_text,
        target_role=payload.get('targetRole') or (cv.titre_poste if cv else ''),
        seniority=payload.get('seniority', 'mid'),
        country=payload.get('country', ''),
        currency=payload.get('currency', ''),
        contact_info=contact_info or '',
        job_description=payload.get('jobDescription', ''),
    )
    if not result.get('success'):
        return JsonResponse(result, status=422)

    delta = None
    if cv:
        prev = CVAudit.objects.filter(cv=cv).order_by('-created_at').first()
        audit = CVAudit.objects.create(
            cv=cv,
            score_ats=result['score_ats'],
            sub_scores_json=json.dumps(result['sub_scores'], ensure_ascii=False),
            deterministic_signals_json=json.dumps(result['deterministic_signals'], ensure_ascii=False),
            market_positioning_json=json.dumps(result['market_positioning'], ensure_ascii=False),
            score_explanation=result['score_explanation'],
            strengths_json=json.dumps(result['points_forts'], ensure_ascii=False),
            weaknesses_json=json.dumps(result['points_faibles'], ensure_ascii=False),
            recommendations_json=json.dumps(result['detailed_recommendations'], ensure_ascii=False),
            keywords_json=json.dumps(result['keywords'], ensure_ascii=False),
            missing_skills_json=json.dumps(result['missing_skills'], ensure_ascii=False),
            training_domains_json=json.dumps(result['suggested_training_domains'], ensure_ascii=False),
        )
        cv.ai_analysis = json.dumps(result, ensure_ascii=False)
        cv.save(update_fields=['ai_analysis'])
        if prev:
            delta = audit.score_ats - prev.score_ats
        result['audit_id'] = audit.pk
        result['delta'] = delta
        result['previous_weaknesses'] = _safe_json_load(prev.weaknesses_json, []) if prev else []

    return JsonResponse(result)


def _clean_autofix_text(text: str, section: str) -> str:
    """Strip meta-instructions that an LLM might accidentally prepend (e.g. 'Remplacer le résumé par :')."""
    t = (text or '').strip()
    t = re.sub(
        r'^(?:remplacer\s+[^:]{0,40}:|modifier\s+[^:]{0,50}(?:en\s+ajoutant\s*)?:?|ajouter\s+[^:]{0,40}:|résumé\s*:|compétences\s*:|proposition\s*:)\s*',
        '',
        t,
        flags=re.IGNORECASE,
    ).strip()
    t = t.strip('"\'«» ')
    if section == 'skills':
        # Keep only clean comma-separated skill names
        t = re.sub(r'^.*?(?:en ajoutant|ajouter)\s*', '', t, flags=re.IGNORECASE).strip('"\'«» .')
    return t


def api_ai_autofix(request):
    """POST /api/cv/ai-autofix — Apply a single recommendation's suggested_fix OR restore a full snapshot."""
    user, payload, err = _authorize_ai_request(request)
    if err:
        return err

    cv_id = payload.get('id_cv')
    cv = CV.objects.filter(pk=cv_id).select_related('candidat__utilisateur', 'template').first()
    if not cv or (user.role == 'Candidat' and cv.candidat.utilisateur != user):
        return JsonResponse({'success': False, 'error': 'CV introuvable ou accès refusé.'}, status=403)

    # Full snapshot restore for 1-click Undo
    if payload.get('action') == 'restore_snapshot' and isinstance(payload.get('snapshot'), dict):
        snap = payload['snapshot']
        cv.resume = str(snap.get('resume') or '')
        cv.experience = str(snap.get('experience') or '')
        cv.competences = str(snap.get('competences') or '')
        cv.formation = str(snap.get('formation') or '')
        cv.save()
        # Unmark recommendation card if rec_idx provided
        rec_idx = payload.get('rec_idx')
        if rec_idx is not None:
            latest_a = CVAudit.objects.filter(cv=cv).order_by('-created_at').first()
            if latest_a:
                recs = _safe_json_load(latest_a.recommendations_json, [])
                if isinstance(rec_idx, int) and 0 <= rec_idx < len(recs):
                    recs[rec_idx]['applied'] = False
                    latest_a.recommendations_json = json.dumps(recs, ensure_ascii=False)
                    latest_a.save(update_fields=['recommendations_json'])
        live_det = ai_suite_service.run_deterministic_audit(
            ai_suite_service.build_cv_plain_text(cv), cv.info_contact or '', cv.titre_poste or ''
        )
        return JsonResponse({
            'success': True,
            'updated_cv_text': ai_suite_service.build_cv_plain_text(cv),
            'cv_fields': {
                'summary': cv.resume or '',
                'experience': cv.experience or '',
                'skills': cv.competences or '',
                'education': cv.formation or '',
            },
            'live_metrics': {
                'score_ats': live_det['base_score_ats'],
                'sub_scores': live_det['sub_scores'],
            },
            'preview_srcdoc': _build_rendered_cv_srcdoc(cv),
        })

    section = (payload.get('section') or '').strip().lower()
    raw_fix = (payload.get('suggested_fix') or '').strip()
    fix_text = _clean_autofix_text(raw_fix, section)
    if not fix_text:
        return JsonResponse({'success': False, 'error': 'Texte de correction vide.'}, status=400)

    snapshot = {
        'resume': cv.resume or '',
        'experience': cv.experience or '',
        'competences': cv.competences or '',
        'formation': cv.formation or '',
    }

    if section == 'summary':
        cv.resume = fix_text[:2000]
    elif section == 'skills':
        existing = [s.strip() for s in (cv.competences or '').split(',') if s.strip()]
        additions = [s.strip().strip('"\'«».') for s in fix_text.split(',') if s.strip().strip('"\'«».')]
        for a in additions:
            if len(a) <= 45 and a.lower() not in {e.lower() for e in existing}:
                existing.append(a)
        cv.competences = ', '.join(existing)
    elif section == 'experience':
        cur = (cv.experience or '').strip()
        cv.experience = (cur + '\n• ' + fix_text) if cur else ('• ' + fix_text)
    elif section == 'education':
        cur = (cv.formation or '').strip()
        cv.formation = (cur + '\n' + fix_text) if cur else fix_text
    else:
        return JsonResponse({'success': False, 'error': f'Section non supportée : {section}'}, status=400)

    cv.save()

    # Persist 'applied' flag on latest CVAudit recommendation so it stays ✓ Appliquée on reload
    rec_idx = payload.get('rec_idx')
    if rec_idx is not None:
        latest_a = CVAudit.objects.filter(cv=cv).order_by('-created_at').first()
        if latest_a:
            recs = _safe_json_load(latest_a.recommendations_json, [])
            if isinstance(rec_idx, int) and 0 <= rec_idx < len(recs):
                recs[rec_idx]['applied'] = True
                latest_a.recommendations_json = json.dumps(recs, ensure_ascii=False)
                latest_a.save(update_fields=['recommendations_json'])

    # Instant deterministic recalculation for live KPI bars (0ms LLM cost!)
    live_det = ai_suite_service.run_deterministic_audit(
        ai_suite_service.build_cv_plain_text(cv), cv.info_contact or '', cv.titre_poste or ''
    )

    return JsonResponse({
        'success': True,
        'snapshot': snapshot,
        'updated_cv_text': ai_suite_service.build_cv_plain_text(cv),
        'cv_fields': {
            'summary': cv.resume or '',
            'experience': cv.experience or '',
            'skills': cv.competences or '',
            'education': cv.formation or '',
        },
        'live_metrics': {
            'score_ats': live_det['base_score_ats'],
            'sub_scores': live_det['sub_scores'],
        },
        'preview_srcdoc': _build_rendered_cv_srcdoc(cv),
    })


def api_ai_six_second_scan(request):
    """POST /api/cv/ai-six-second-scan — Recruiter 6-Second Scan Critique."""
    user, payload, err = _authorize_ai_request(request)
    if err:
        return err

    cv_id = payload.get('id_cv')
    cv = None
    if cv_id:
        cv = CV.objects.filter(pk=cv_id).select_related('candidat__utilisateur').first()
        if cv and user.role == 'Candidat' and cv.candidat.utilisateur != user:
            return JsonResponse({'success': False, 'error': 'Accès refusé.'}, status=403)

    cv_text = payload.get('cvText') or (ai_suite_service.build_cv_plain_text(cv) if cv else '')
    result = ai_suite_service.six_second_scan(
        cv_text=cv_text,
        target_role=payload.get('targetRole') or (cv.titre_poste if cv else ''),
        job_description=payload.get('jobDescription', ''),
    )
    if not result.get('success'):
        return JsonResponse(result, status=422)

    if cv:
        latest = CVAudit.objects.filter(cv=cv).order_by('-created_at').first()
        if latest:
            latest.six_second_scan_json = json.dumps(result, ensure_ascii=False)
            latest.save(update_fields=['six_second_scan_json'])

    return JsonResponse(result)


# ── Module 2: CV Sur Mesure (Job Tailoring & Application Suite) Views & API ──

def cv_guide_review(request, pk):
    """Read-only review of the saved Tailoring Guide (Immersion Entreprise, Quiz 30s, Salaire, Outreach) for a Clone CV."""
    cv, err = _get_owned_cv(request, pk)
    if err:
        return err

    guide_obj = CVTailorGuide.objects.filter(cv=cv).order_by('-created_at').first()
    if not guide_obj and cv.parent_cv_id:
        guide_obj = CVTailorGuide.objects.filter(source_cv_id=cv.parent_cv_id).order_by('-created_at').first()

    if not guide_obj:
        messages.info(request, "Aucun guide d'entretien enregistré pour ce CV.")
        return redirect('cv_studio:cv_tailor', pk=cv.pk)

    job_data = _safe_json_load(guide_obj.job_data_json, {})
    guide_data = _safe_json_load(guide_obj.guide_json, {})
    cover_letter = _safe_json_load(guide_obj.cover_letter_json, {})
    linkedin_dm = _safe_json_load(guide_obj.linkedin_dm_json, {})

    return render(request, 'cv_studio/cv_guide_review.html', {
        'cv': cv,
        'guide_record': guide_obj,
        'job_data': job_data,
        'guide_data': guide_data,
        'guide_json': json.dumps(guide_data, ensure_ascii=False).replace('</', '<\\/'),
        'job_data_json': json.dumps(job_data, ensure_ascii=False).replace('</', '<\\/'),
        'cover_letter': cover_letter,
        'linkedin_dm': linkedin_dm,
    })


def cv_tailor(request, pk):
    """Page CV Sur Mesure & Suite de Candidature (Module 2)."""
    cv, err = _get_owned_cv(request, pk)
    if err:
        return err

    from jobs.models import OffreEmploi
    internal_jobs = OffreEmploi.objects.select_related('entreprise').order_by('-date_publication')[:12]
    user_cvs = CV.objects.filter(candidat=cv.candidat).select_related('template').order_by('-date_mise_a_jour')
    user_cv_cards = []
    for ucv in user_cvs:
        la = CVAudit.objects.filter(cv=ucv).order_by('-created_at').first()
        user_cv_cards.append({
            'cv': ucv,
            'ats_score': la.score_ats if la else None,
            'preview_srcdoc': _build_rendered_cv_srcdoc(ucv),
        })
    latest_guide = CVTailorGuide.objects.filter(source_cv=cv).order_by('-created_at').first()
    cv_payload = _build_cv_payload(cv)
    clones = CV.objects.filter(parent_cv=cv).order_by('-date_mise_a_jour')

    return render(request, 'cv_studio/cv_tailor.html', {
        'cv': cv,
        'user_cvs': user_cvs,
        'user_cv_cards': user_cv_cards,
        'cv_payload_json': json.dumps(cv_payload, ensure_ascii=False).replace('</', '<\\/'),
        'cv_text_json': json.dumps(ai_suite_service.build_cv_plain_text(cv), ensure_ascii=False).replace('</', '<\\/'),
        'internal_jobs': internal_jobs,
        'clones': clones,
        'latest_guide': latest_guide,
        'preview_srcdoc': _build_rendered_cv_srcdoc(cv),
    })


def api_analyze_job(request):
    """POST /api/cv/analyze-job — Dual JD Input (Paste Text or URL/Firecrawl/DB)."""
    _, payload, err = _authorize_ai_request(request)
    if err:
        return err

    result = ai_suite_service.analyze_job_posting(
        job_text=payload.get('jobText', ''),
        job_url=payload.get('jobUrl', ''),
    )
    return JsonResponse(result, status=200 if result.get('success') else 422)


def api_tailor_questions(request):
    """POST /api/cv/tailor-questions — 2-3 Clarifying Questions Before Tailoring."""
    user, payload, err = _authorize_ai_request(request)
    if err:
        return err

    cv_id = payload.get('id_cv')
    cv_text = payload.get('cvText', '')
    if cv_id and not cv_text:
        cv = CV.objects.filter(pk=cv_id).select_related('candidat__utilisateur').first()
        if cv and (user.role != 'Candidat' or cv.candidat.utilisateur == user):
            cv_text = ai_suite_service.build_cv_plain_text(cv)

    result = ai_suite_service.generate_tailor_questions(
        cv_text=cv_text,
        job_data=payload.get('jobData') or {},
    )
    return JsonResponse(result, status=200 if result.get('success') else 422)


def api_tailor_cv(request):
    """POST /api/cv/tailor — Truthfulness-First Tailoring + Diff + Heatmap + Guide."""
    user, payload, err = _authorize_ai_request(request)
    if err:
        return err

    cv_id = payload.get('id_cv')
    cv = CV.objects.filter(pk=cv_id).select_related('candidat__utilisateur').first() if cv_id else None
    if cv and user.role == 'Candidat' and cv.candidat.utilisateur != user:
        return JsonResponse({'success': False, 'error': 'Accès refusé.'}, status=403)

    cv_data = payload.get('cvData') or (_build_cv_payload(cv) if cv else {})
    job_data = payload.get('jobData') or {}
    qa_answers = payload.get('qaAnswers') or []

    result = ai_suite_service.tailor_cv_suite(cv_data, job_data, qa_answers)
    if not result.get('success'):
        return JsonResponse(result, status=422)

    if cv:
        guide = CVTailorGuide.objects.create(
            cv=cv,
            source_cv=cv,
            job_data_json=json.dumps(job_data, ensure_ascii=False),
            qa_answers_json=json.dumps(qa_answers, ensure_ascii=False),
            diff_json=json.dumps(result['diff'], ensure_ascii=False),
            match_score_before=result['match_score_before'],
            match_score_after=result['match_score_after'],
            heatmap_json=json.dumps(result['heatmap'], ensure_ascii=False),
            guide_json=json.dumps(result['guide'], ensure_ascii=False),
        )
        result['guide_id'] = guide.pk

    return JsonResponse(result)


def api_save_tailored_clone(request):
    """POST /api/cv/save-clone — Never overwrite Master CV; save linked tailored clone."""
    user, payload, err = _authorize_ai_request(request)
    if err:
        return err

    master = CV.objects.filter(pk=payload.get('id_cv')).select_related('candidat__utilisateur', 'template').first()
    if not master or (user.role == 'Candidat' and master.candidat.utilisateur != user):
        return JsonResponse({'success': False, 'error': 'CV source introuvable ou accès refusé.'}, status=403)

    job_data = payload.get('jobData') or {}
    accepted = payload.get('acceptedFields') or {}
    title = (job_data.get('title') or 'Poste Cible').strip()[:80]
    company = (job_data.get('company') or 'Entreprise').strip()[:80]
    clone_name = f"CV — {title} @ {company}"[:250]

    clone = CV.objects.create(
        candidat=master.candidat,
        template=master.template,
        parent_cv=master,
        is_tailored=True,
        nom_document=clone_name,
        nom_complet=master.nom_complet,
        titre_poste=accepted.get('title') or master.titre_poste,
        resume=accepted.get('summary') or master.resume,
        info_contact=master.info_contact,
        experience=accepted.get('experience') or master.experience,
        formation=master.formation,
        competences=accepted.get('skills') or master.competences,
        langues=master.langues,
        url_photo=master.url_photo,
        couleur_theme=master.couleur_theme,
        statut='Actif',
        target_job_json=json.dumps(job_data, ensure_ascii=False),
        target_job_url=job_data.get('source_url') or '',
    )

    guide_id = payload.get('guide_id')
    if guide_id:
        guide = CVTailorGuide.objects.filter(pk=guide_id, source_cv=master).first()
        if guide:
            guide.cv = clone
            guide.save(update_fields=['cv'])

    return JsonResponse({
        'success': True,
        'clone_id': clone.pk,
        'clone_name': clone.nom_document,
        'detail_url': f'/cv-studio/{clone.pk}/',
    })


def api_generate_outreach(request):
    """POST /api/cv/generate-outreach — Tailored Cover Letter & LinkedIn DM."""
    _, payload, err = _authorize_ai_request(request)
    if err:
        return err

    result = ai_suite_service.generate_outreach(
        job_data=payload.get('jobData') or {},
        cv_diff=payload.get('cvDiff') or {},
        company_summary=payload.get('companySummary', ''),
        tone=payload.get('tone', 'direct'),
        language=payload.get('language', 'auto'),
    )
    if result.get('success') and payload.get('guide_id'):
        guide = CVTailorGuide.objects.filter(pk=payload.get('guide_id')).first()
        if guide:
            guide.cover_letter_json = json.dumps(result['cover_letter'], ensure_ascii=False)
            guide.linkedin_dm_json = json.dumps(result['linkedin_dm'], ensure_ascii=False)
            guide.save(update_fields=['cover_letter_json', 'linkedin_dm_json'])

    return JsonResponse(result, status=200 if result.get('success') else 422)


def api_generate_salary_script(request):
    """POST /api/cv/generate-salary-script — Spoken dialogue + counter-offer email for target salary."""
    _, payload, err = _authorize_ai_request(request)
    if err:
        return err

    result = ai_suite_service.generate_salary_script(
        job_data=payload.get('jobData') or {},
        target_salary=payload.get('targetSalary') or 0,
        period=payload.get('period', 'annual'),
        currency=payload.get('currency', 'TND'),
        match_score=int(payload.get('matchScore') or 80),
        key_strengths=payload.get('keyStrengths') or [],
    )
    return JsonResponse(result, status=200 if result.get('success') else 422)
