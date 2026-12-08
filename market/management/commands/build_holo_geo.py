"""Build static/js/tunisia_holo.json, the light map the salary hologram loads (the 2 MB tunisia.json stays
for the report form). Points are snapped to a shared grid so neighbouring governorates get the SAME border
(no double / zig-zag lines), then delta-encoded: each ring is [x0, y0, dx1, dy1, ...] in grid units."""
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

EPS = 0.015       # degrees (~1.6 km)
MIN_AREA = 0.0025  # deg2: smaller islets would extrude into thin needles
ROOT = Path(settings.BASE_DIR) / 'static' / 'js'


def snap(ring):
    out = []
    for x, y in ring:
        p = (round(x / EPS), round(y / EPS))
        if out and out[-1] == p:
            continue
        out.append(p)
        while len(out) >= 3 and out[-3] == out[-1]:  # A,B,A -> A, repeated
            out.pop(); out.pop()
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out


def area_deg2(pts):
    s = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))
    return abs(s) / 2 * EPS * EPS


def delta(pts):
    flat = list(pts[0])
    for a, b in zip(pts, pts[1:]):
        flat += [b[0] - a[0], b[1] - a[1]]
    return flat


def build(src):
    features = []
    for f in json.loads(src.read_text(encoding='utf8'))['features']:
        g = f['geometry']
        polys = [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']
        rings = []
        for poly in polys:
            if len(poly) > 1:
                raise CommandError(f"{f['properties']['shapeName']} has holes: not supported by the hologram")
            pts = snap(poly[0])
            if len(pts) >= 3 and area_deg2(pts) >= MIN_AREA:
                rings.append(delta(pts))
        features.append({'name': f['properties']['shapeName'], 'rings': rings})
    return {'eps': EPS, 'features': features}


class Command(BaseCommand):
    help = 'Regenerate static/js/tunisia_holo.json from static/js/tunisia.json'

    def add_arguments(self, parser):
        parser.add_argument('--out', default=str(ROOT / 'tunisia_holo.json'))

    def handle(self, *args, **opts):
        data = build(ROOT / 'tunisia.json')
        Path(opts['out']).write_text(json.dumps(data, separators=(',', ':'), ensure_ascii=False), encoding='utf8')
        n = sum(len(r) // 2 for f in data['features'] for r in f['rings'])
        self.stdout.write(f"{opts['out']}: {len(data['features'])} governorates, {n} points")
