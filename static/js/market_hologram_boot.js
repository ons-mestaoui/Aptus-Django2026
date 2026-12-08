// Tiny loader for the salary hologram on /marche/. Nothing heavy loads with the page: when the stage is
// about to scroll into view it fetches the light map (tunisia_holo.json, ~31 KB) and only then three.js +
// the scene (market_hologram.js). Meanwhile an SVG outline map draws itself: loading state, and a coloured
// 2D fallback when WebGL is missing.
const stage = document.getElementById('vm-holo');

const rk = s => String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').trim().toLowerCase();
const ALIASES = { 'le kef': 'el kef' }; // same alias as market/stats.py
const regionKey = s => ALIASES[rk(s)] || rk(s);
const fmt = n => Math.round(n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;

const RAMP = [[0, 229, 255], [124, 92, 255], [255, 62, 165]]; // cyan -> violet -> magenta, same as the 3D map
function rampCss(t) {
  const [a, b, f] = t < 0.5 ? [RAMP[0], RAMP[1], t * 2] : [RAMP[1], RAMP[2], (t - 0.5) * 2];
  return `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * f)).join(',')})`;
}

const SVG = 'http://www.w3.org/2000/svg';
let paths = []; // [{key, el}]

function fail(message) {
  const status = document.getElementById('vm-holo-status');
  if (status) { status.textContent = message; status.hidden = false; }
}

// tunisia_holo.json stores each ring as [x0, y0, dx, dy, dx, dy ...] in grid units of `eps` degrees
function decode(data) {
  return data.features.map(f => ({
    name: f.name,
    rings: f.rings.map(flat => {
      const pts = []; let x = flat[0], y = flat[1];
      pts.push([x * data.eps, y * data.eps]);
      for (let i = 2; i < flat.length; i += 2) { x += flat[i]; y += flat[i + 1]; pts.push([x * data.eps, y * data.eps]); }
      return pts;
    }),
  }));
}

function makeProjection(geo) {
  let x0 = 180, x1 = -180, y0 = 90, y1 = -90;
  for (const f of geo) for (const ring of f.rings) for (const [lng, lat] of ring) {
    x0 = Math.min(x0, lng); x1 = Math.max(x1, lng); y0 = Math.min(y0, lat); y1 = Math.max(y1, lat);
  }
  const cLng = (x0 + x1) / 2, cLat = (y0 + y1) / 2, kx = Math.cos(cLat * Math.PI / 180); // 1 unit = 1 deg of latitude
  return (lng, lat) => [(lng - cLng) * kx, lat - cLat];
}

function drawPoster(geo, project) {
  const pts = geo.flatMap(f => f.rings.flat().map(([x, y]) => project(x, y)));
  const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
  const pad = 0.3, x0 = Math.min(...xs) - pad, y0 = Math.min(...ys) - pad;
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('class', 'vm-poster');
  svg.setAttribute('viewBox', `${x0} ${-(Math.max(...ys) + pad)} ${Math.max(...xs) - x0 + pad} ${Math.max(...ys) - y0 + 2 * pad}`);
  svg.setAttribute('aria-hidden', 'true');
  geo.forEach((f, i) => {
    const el = document.createElementNS(SVG, 'path');
    el.setAttribute('d', f.rings.map(r => 'M' + r.map(([x, y]) => project(x, y)).map(([x, y]) => `${x.toFixed(3)} ${(-y).toFixed(3)}`).join('L') + 'Z').join(''));
    el.setAttribute('pathLength', '1'); // lets CSS draw the outline on with a 0..1 dash
    el.style.setProperty('--i', i);
    svg.append(el);
    paths.push({ key: regionKey(f.name), el });
  });
  stage.prepend(svg);
  recolor(JSON.parse(document.getElementById('region-stats-update')?.textContent || '[]'));
}

function recolor(rows) {
  const by = new Map(rows.filter(r => r.geo && r.salaire_moyen).map(r => [r.key, r.salaire_moyen]));
  const vals = [...by.values()], lo = Math.min(...vals), hi = Math.max(...vals);
  for (const { key, el } of paths) {
    const v = by.get(key);
    el.style.setProperty('--fill', v ? rampCss(hi === lo ? 0.5 : (v - lo) / (hi - lo)) : 'transparent');
  }
}
document.addEventListener('vm:stats', e => recolor(e.detail));

// A click on "Recentrer" before the scene has loaded starts the load and is replayed afterwards.
let started = false, ready = false;
const queued = [];
for (const id of ['vm-holo-reset']) {
  document.getElementById(id)?.addEventListener('click', () => { if (!ready) { queued.push(id); boot(); } });
}

async function run() {
  const geoReq = fetch(stage.dataset.geoUrl).then(r => { if (!r.ok) throw new Error('geo ' + r.status); return r.json(); });
  const sceneReq = import(stage.dataset.sceneUrl); // brings three.js with it
  const geo = decode(await geoReq);
  const project = makeProjection(geo);
  drawPoster(geo, project);
  try {
    const scene = await sceneReq;
    await scene.start({ stage, geo, project, regionKey, fmt, reduced });
  } catch (err) {
    console.error(err);
    fail(err.message === 'webgl' ? "WebGL n'est pas disponible sur cet appareil : utilisez le classement à droite."
                                 : 'Hologramme indisponible : utilisez le classement à droite.');
    return;
  }
  ready = true;
  for (const id of new Set(queued)) document.getElementById(id)?.click();
}

function boot() {
  if (started) return;
  started = true;
  run().catch(err => { console.error(err); fail('Hologramme indisponible : utilisez le classement à droite.'); });
}

if (stage) {
  new IntersectionObserver((entries, io) => {
    if (entries.some(e => e.isIntersecting)) { io.disconnect(); boot(); }
  }, { rootMargin: '300px' }).observe(stage);
}

// Shared with the phone AR page (market_hologram_marker.js). Importing this file there is harmless: it has no #vm-holo.
export { decode, makeProjection, regionKey, fmt };
