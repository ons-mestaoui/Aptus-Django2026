import csv
import io
import json
import os
import tempfile
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Entreprise, Utilisateur
from jobs.models import OffreEmploi
from market import stats
from market.models import RapportMarche
from training.models import Domaine, Formation

XHR = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}


def rapport(titre, region, secteur, salaire, tendance='En hausse', **kw):
    return RapportMarche.objects.create(
        titre=titre, region=region, secteur_principal=secteur, salaire_moyen_global=salaire,
        salaire_min_global=salaire * 0.7, salaire_max_global=salaire * 1.4, tendance_generale=tendance,
        niveau_demande_global=3, date_publication=kw.pop('date_publication', date(2026, 11, 1)), **kw)


class MarketAdvancedTests(TestCase):
    def setUp(self):
        rapport('Data Tunis', 'Tunis', 'Data & IA', 4000, 'Forte hausse (+7.4%)')
        rapport('Data Sfax', 'Sfax', 'Data & IA', 3000, 'Stable', date_publication=date(2026, 6, 1))
        rapport('Web Le Kef', 'Le Kef', 'Développement Web', 1800, 'En baisse')
        rapport('Panorama national', 'National (Tunisie)', 'Data & IA', 51000)  # mistyped salary on purpose

    def titles(self, **params):
        return {r.titre for r in stats.filter_rapports(RapportMarche.objects.all(), params)}

    def test_filters(self):
        self.assertEqual(self.titles(q='sfax'), {'Data Sfax'})
        self.assertEqual(self.titles(secteur='Développement Web'), {'Web Le Kef'})
        self.assertEqual(self.titles(region='Tunis'), {'Data Tunis'})
        # "Forte hausse (+7.4%)" counts as hausse
        self.assertIn('Data Tunis', self.titles(tendance='hausse'))
        self.assertEqual(self.titles(tendance='baisse'), {'Web Le Kef'})
        self.assertEqual(self.titles(q='zzz'), set())

    def test_sort_by_salary(self):
        ordered = [r.titre for r in stats.filter_rapports(RapportMarche.objects.all(), {'tri': 'salaire_asc'})]
        self.assertEqual(ordered[0], 'Web Le Kef')

    def test_list_xhr_returns_partial_and_total(self):
        res = self.client.get(reverse('market:rapport_list'), {'secteur': 'Data & IA'}, **XHR)
        self.assertEqual(res['X-Total'], '3')
        html = res.content.decode()
        self.assertIn('region-stats-update', html)
        self.assertNotIn('<html', html)  # partial, not the layout

    def test_hologram_stats_ignore_region_filter_and_alias_le_kef(self):
        res = self.client.get(reverse('market:rapport_list'), {'region': 'Tunis'})
        ctx_stats = {s['key']: s for s in res.context['region_stats']}
        self.assertIn('sfax', ctx_stats)          # other governorates stay on the map
        self.assertIn('el kef', ctx_stats)        # "Le Kef" -> "El Kef" like tunisia.json
        self.assertEqual(res.context['total'], 1)  # but the list is filtered

    def test_region_stats_values_and_geo_flag(self):
        rows = {r['region']: r for r in stats.region_stats(RapportMarche.objects.all())}
        self.assertEqual(rows['Tunis']['salaire_moyen'], 4000)
        self.assertEqual(rows['Tunis']['tendance'], 'hausse')
        self.assertTrue(rows['Tunis']['geo'])
        self.assertFalse(rows['National (Tunisie)']['geo'])

    def test_kpi_uses_median_so_one_typo_does_not_skew(self):
        k = stats.kpis(RapportMarche.objects.all())
        self.assertEqual(k['salaire_median'], 3500)  # median of 1800, 3000, 4000, 51000
        self.assertEqual(k['nb_regions'], 3)
        self.assertEqual(k['split'], {'hausse': 2, 'stable': 1, 'baisse': 1})

    def test_csv_export_bom_headers_and_filter(self):
        rapport('=HYPERLINK("x")', 'Tunis', 'Data & IA', 100)
        res = self.client.get(reverse('market:rapport_export_csv'), {'region': 'Tunis'})
        text = res.content.decode('utf-8')
        self.assertTrue(text.startswith('﻿'))
        rows = list(csv.reader(io.StringIO(text.lstrip('﻿')), delimiter=';'))
        self.assertEqual(rows[0][0], 'Titre')
        self.assertEqual({r[2] for r in rows[1:]}, {'Tunis'})
        self.assertTrue(any(r[0].startswith("'=") for r in rows[1:]))  # formula neutralised

    def test_compare(self):
        res = self.client.get(reverse('market:rapport_compare'), {'dim': 'region', 'a': 'Tunis', 'b': 'Sfax'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context['delta'], 1000)
        self.assertEqual(json.loads(json.dumps(res.context['chart']))['moy'], [4000, 3000])
        # unknown value and bad dim must not crash
        res = self.client.get(reverse('market:rapport_compare'), {'dim': 'nope', 'a': 'Atlantis', 'b': 'Tunis'})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Aucun rapport pour')

    def test_detail_related_history_and_sanitised_html(self):
        r = RapportMarche.objects.get(titre='Data Tunis')
        r.contenu_detaille = '<p>ok</p><script>alert(1)</script><b onclick="x()">b</b>'
        r.save()
        ent = Entreprise.objects.create(utilisateur=Utilisateur.objects.create(
            nom='Acme', prenom='', email='acme@x.tn', mot_de_passe='x', role='Entreprise'), raison_sociale='Acme')
        OffreEmploi.objects.create(entreprise=ent, titre='Data Analyst BI', description='d', domaine='Data & Analytics')
        dom, _ = Domaine.objects.get_or_create(nom='Intelligence Artificielle')
        Formation.objects.create(titre='Machine Learning', domaine=dom)
        res = self.client.get(reverse('market:rapport_detail', args=[r.pk]))
        html = res.content.decode()
        self.assertIn('4000 TND', html)
        self.assertIn('Data Analyst BI', html)       # related offer
        self.assertIn('Machine Learning', html)      # related formation
        self.assertIn('Data Sfax', html)             # similar report
        self.assertIn('vm-history-data', html)       # 2 months of history for the sector
        self.assertNotIn('<script>alert(1)', html)
        self.assertNotIn('onclick="x()"', html)

    def test_sector_keywords_never_use_short_tokens(self):
        for sector, kw in stats.SECTEUR_KEYWORDS.items():
            for k in kw['offres'] + kw['formations']:
                self.assertGreaterEqual(len(k), 3, sector)


class SeedRapportsTests(TestCase):
    def test_seed_is_idempotent_covers_all_governorates_and_reset_is_scoped(self):
        mine = rapport('Mon rapport', 'Tunis', 'Data & IA', 3000, auteur='Moi')
        call_command('seed_rapports', stdout=io.StringIO())
        n = RapportMarche.objects.count()
        call_command('seed_rapports', stdout=io.StringIO())
        self.assertEqual(RapportMarche.objects.count(), n)
        for r in RapportMarche.objects.exclude(pk=mine.pk):  # every seeded cover file must exist
            self.assertTrue((settings.BASE_DIR / r.image_couverture.replace('/static/', 'static/', 1)).exists(), r.titre)
        covered = {stats.region_key(r) for r in RapportMarche.objects.values_list('region', flat=True)}
        self.assertTrue(stats.GEO_KEYS <= covered)
        call_command('seed_rapports', '--reset', stdout=io.StringIO())
        self.assertEqual(RapportMarche.objects.count(), n)
        self.assertTrue(RapportMarche.objects.filter(pk=mine.pk).exists())


class HoloGeoTests(TestCase):
    """The hologram loads static/js/tunisia_holo.json (built from tunisia.json by `build_holo_geo`)."""
    PATH = settings.BASE_DIR / 'static' / 'js' / 'tunisia_holo.json'

    def test_file_is_light_complete_and_matches_the_region_keys(self):
        self.assertLess(self.PATH.stat().st_size, 60_000)  # was a 2 MB download
        data = json.loads(self.PATH.read_text(encoding='utf8'))
        self.assertEqual({stats.region_key(f['name']) for f in data['features']}, stats.GEO_KEYS)
        for f in data['features']:
            self.assertTrue(f['rings'], f['name'])
            for flat in f['rings']:
                self.assertGreaterEqual(len(flat), 6)  # x0, y0 + at least two points
                self.assertEqual(len(flat) % 2, 0)

    def test_committed_file_is_up_to_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'out.json'
            call_command('build_holo_geo', '--out', str(out), stdout=io.StringIO())
            self.assertEqual(out.read_bytes(), self.PATH.read_bytes(), 'run: manage.py build_holo_geo')


class ArPhoneTests(TestCase):
    def setUp(self):
        rapport('Data Tunis', 'Tunis', 'Data & IA', 4000)
        rapport('Web Sfax', 'Sfax', 'Développement Web', 2500)

    def test_phone_page_has_the_map_data_and_follows_the_filters(self):
        res = self.client.get(reverse('market:rapport_ar'), {'secteur': 'Data & IA'})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'id="vm-mar-start"')
        self.assertContains(res, '"mindar-image-three": "https://cdn.jsdelivr.net/npm/mind-ar@1.2.5/')
        self.assertContains(res, '"three": "/static/js/three_mindar_shim.js"')  # MindAR's three = shim (sRGBEncoding)
        self.assertContains(res, 'data-target-url="/static/img/ar/aptus-symbole.mind"')
        rows = res.context['region_stats']
        self.assertEqual({r['key'] for r in rows if r['nb_rapports']}, {'tunis'})  # Web Sfax filtered out

    def test_symbol_target_and_shim_are_shipped(self):
        static = settings.BASE_DIR / 'static'
        for f in ('img/ar/aptus-symbole.png', 'img/ar/aptus-symbole.mind', 'js/three_mindar_shim.js', 'js/market_hologram_marker.js'):
            self.assertTrue((static / f).is_file(), f)
        self.assertGreater((static / 'img/ar/aptus-symbole.mind').stat().st_size, 10_000)  # a compiled target, not a stub
        self.assertIn('sRGBEncoding', (static / 'js/three_mindar_shim.js').read_text(encoding='utf-8'))

    def test_qr_is_an_svg_and_only_http_links_are_accepted(self):
        res = self.client.get(reverse('market:rapport_ar_qr'), {'u': 'https://x.devtunnels.ms/marche/ar/?secteur=Data'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res['Content-Type'], 'image/svg+xml')
        self.assertIn(b'<svg', res.content)
        for bad in ('javascript:alert(1)', '', 'https://x/ y', 'https://x/' + 'a' * 1000):
            self.assertEqual(self.client.get(reverse('market:rapport_ar_qr'), {'u': bad}).status_code, 400, bad)


class ArTunnelAddressTests(TestCase):
    """The QR code must use the live tunnel address, never a dead one."""
    def setUp(self):
        from market import views
        self.views = views
        self.tmp = Path(tempfile.mkdtemp()) / '.ar_tunnel_url'
        self._orig, views.AR_TUNNEL_FILE = views.AR_TUNNEL_FILE, self.tmp

    def tearDown(self):
        self.views.AR_TUNNEL_FILE = self._orig

    @override_settings(AR_PUBLIC_URL='')
    def test_fresh_tunnel_is_used_and_a_stale_one_ignored(self):
        self.assertEqual(self.views.ar_public_base(), '')  # no tunnel: the page uses its own address
        self.tmp.write_text('https://abc.a.free.pinggy.link', encoding='utf-8')
        res = self.client.get(reverse('market:rapport_ar_base'))
        self.assertEqual(res.json(), {'base': 'https://abc.a.free.pinggy.link'})
        old = self.tmp.stat().st_mtime - 120  # the command stopped refreshing it 2 min ago
        os.utime(self.tmp, (old, old))
        self.assertEqual(self.views.ar_public_base(), '')

    @override_settings(AR_PUBLIC_URL='https://fixe.example.com')
    def test_setting_wins(self):
        self.tmp.write_text('https://abc.a.free.pinggy.link', encoding='utf-8')
        self.assertEqual(self.views.ar_public_base(), 'https://fixe.example.com')

    def test_pinggy_address_is_found_in_the_ssh_output(self):
        from market.management.commands.ar_tunnel import find_url
        self.assertEqual(find_url('http://rnxyz-1-2-3-4.a.free.pinggy.link'), None)  # http line ignored
        self.assertEqual(find_url('   https://rnxyz-1-2-3-4.a.free.pinggy.link   ' + chr(13) + chr(10)), 'https://rnxyz-1-2-3-4.a.free.pinggy.link')
        self.assertEqual(find_url('You are not authenticated.'), None)


class DemoLoginThroughTunnelTests(TestCase):
    @override_settings(DEBUG=True)
    def test_demo_login_works_locally_but_not_through_a_public_tunnel(self):
        from accounts.models import Utilisateur
        Utilisateur.objects.create(nom='Admin', prenom='Super', email='admin.tunnel@aptus.tn', mot_de_passe='x', role='Admin')
        local = self.client.get(reverse('login'), {'demo': 'admin'})
        self.assertEqual(local.status_code, 302)
        self.client.logout()
        self.client.session.flush()
        tunnel = self.client_class().get(reverse('login'), {'demo': 'admin'}, HTTP_X_FORWARDED_FOR='203.0.113.7')
        self.assertEqual(tunnel.status_code, 200)  # the login page, no password-less admin session
        self.assertIsNone(tunnel.wsgi_request.session.get('user_id'))
