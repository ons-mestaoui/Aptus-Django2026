// Phone AR page /marche/ar/, opened from the QR code of "Mode AR" on /marche/. MindAR image tracking: point the
// camera at the Aptus symbol (static/img/ar/aptus-symbole.png, on the PC screen or printed) and the live salary
// hologram (market_hologram.js, same scene as the page) stands on it, north at the top of the symbol.
// Pinch or −/+ to zoom, tap a governorate for its numbers.
// To change the symbol: recompile the .mind target from the new PNG with MindAR's compiler
// (https://hiukim.github.io/mind-ar-js-doc/tools/compile) and replace aptus-symbole.mind.
import { decode, makeProjection, regionKey, fmt } from './market_hologram_boot.js';

const $ = id => document.getElementById(id);
const root = $('vm-mar'), view = $('vm-mar-view'), startBtn = $('vm-mar-start'), msg = $('vm-mar-msg'), panel = $('vm-mar-panel');
const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
const ARROW = { hausse: '▲', baisse: '▼', stable: '▬' };

const say = text => { msg.textContent = text; msg.hidden = !text; };

async function launch() {
  if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
    say("La caméra demande une adresse HTTPS : ouvrez le lien du QR code (port VS Code en « Public »).");
    return;
  }
  startBtn.disabled = true;
  say('Chargement de la caméra et du suivi…');
  try {
    const [{ MindARThree }, scene, geoData] = await Promise.all([
      import('mindar-image-three'), // ~2.6 MB (TensorFlow.js inside): only after the tap
      import(root.dataset.sceneUrl),
      fetch(root.dataset.geoUrl).then(r => { if (!r.ok) throw new Error('geo ' + r.status); return r.json(); }),
    ]);
    const mindar = new MindARThree({ container: view, imageTargetSrc: root.dataset.targetUrl, uiScanning: 'no', uiLoading: 'no' });
    const anchor = mindar.addAnchor(0);
    const geo = decode(geoData);
    const holo = await scene.start({
      stage: view, geo, project: makeProjection(geo), regionKey, fmt, reduced,
      host: { renderer: mindar.renderer, scene: mindar.scene, camera: mindar.camera, parent: anchor.group },
    });
    anchor.onTargetFound = () => { root.classList.add('is-found'); holo.run(); };
    anchor.onTargetLost = () => root.classList.remove('is-found');
    await mindar.start(); // asks for the camera
    root.classList.add('is-running');
    say('');
    wireZoom(holo);
  } catch (e) {
    console.error(e);
    startBtn.disabled = false;
    say(e?.name === 'NotAllowedError'
      ? 'Caméra refusée : autorisez-la (Réglages › Safari › Caméra) puis réessayez.'
      : "Impossible de lancer la caméra ou le suivi sur ce téléphone. Réessayez, ou vérifiez la connexion.");
  }
}

function wireZoom(holo) {
  let zoom = 1;
  const set = z => { zoom = holo.setZoom(z); };
  $('vm-mar-in').addEventListener('click', () => set(zoom * 1.25));
  $('vm-mar-out').addEventListener('click', () => set(zoom / 1.25));
  // Pinch: two fingers on the camera view scale the hologram by their change in distance.
  const pts = new Map();
  let start = null;
  const dist = () => { const [a, b] = [...pts.values()]; return Math.hypot(a.x - b.x, a.y - b.y); };
  view.addEventListener('pointerdown', e => {
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pts.size === 2) start = { d: dist(), z: zoom };
  });
  view.addEventListener('pointermove', e => {
    if (!pts.has(e.pointerId)) return;
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pts.size === 2 && start && start.d > 0) set(start.z * dist() / start.d);
  });
  const end = e => { pts.delete(e.pointerId); if (pts.size < 2) start = null; };
  view.addEventListener('pointerup', end);
  view.addEventListener('pointercancel', end);
}

// Tap on a governorate (market_hologram.js) -> its numbers in the side panel; a tap elsewhere closes it.
document.addEventListener('hologram:region', e => {
  const row = e.detail?.row;
  if (!row) { panel.hidden = true; return; }
  const field = name => panel.querySelector(`[data-f="${name}"]`);
  field('region').textContent = row.region;
  field('salaire').textContent = row.salaire_moyen ? `${fmt(row.salaire_moyen)} TND / mois` : 'Salaire non renseigné';
  field('nb').textContent = `${row.nb_rapports} rapport${row.nb_rapports > 1 ? 's' : ''}`;
  field('tendance').textContent = `${ARROW[row.tendance] || ''} ${row.tendance}`;
  field('secteur').textContent = row.secteur || '—';
  panel.hidden = false;
});
panel.querySelector('.vm-mar__close').addEventListener('click', () => { panel.hidden = true; });
startBtn.addEventListener('click', launch);
