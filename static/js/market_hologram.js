// Salary hologram scene for /marche/. Lazy-loaded by market_hologram_boot.js (with three.js) once the stage
// is near the viewport. Height of each governorate = average salary of its reports; follows the page filters
// via 'vm:stats'. Click a governorate -> 'hologram:region' (the search form listens).
// With `host` (the phone AR page, market_hologram_marker.js) the same hologram is drawn by MindAR's renderer,
// standing on the tracked Aptus symbol: no orbit controls, sizing or camera intro here; a tap selects a governorate.
//
// Motion: on first sight a scan beam sweeps south -> north and each governorate rises (spring, slight
// overshoot) as the beam passes while its outline draws on; the camera swoops in. Filter changes re-run a
// short scan; hover lifts a block, click sends a shockwave. All of it is skipped under prefers-reduced-motion.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

const BASE_H = 0.04, MAX_H = 1.0, LIFT = 0.10;            // world units: 1 deg of latitude = 1 unit
const SPRING_K = 110, SPRING_D = 13;                        // damping ratio ~0.62: one small overshoot
const ARROW = { hausse: '▲', baisse: '▼', stable: '▬' };
const easeOut = t => 1 - Math.pow(1 - t, 3);
const easeInOut = t => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
const clamp01 = t => Math.min(1, Math.max(0, t));

export async function start({ stage, geo, project, regionKey, fmt, reduced, host = null }) {
  const status = document.getElementById('vm-holo-status');
  const tip = document.getElementById('vm-holo-tip');
  const rank = document.getElementById('vm-rank');
  const coarse = matchMedia('(pointer: coarse)').matches;

  let renderer = host?.renderer;
  let pixelRatio = Math.min(devicePixelRatio, coarse ? 1.5 : 2); // lowered further if frames run slow
  if (!host) {
    try { renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true }); } catch (e) { throw new Error('webgl'); }
    renderer.setPixelRatio(pixelRatio);
    renderer.setClearColor(0x000000, 0);
    renderer.domElement.className = 'vm-holo__canvas';
    stage.prepend(renderer.domElement);
  }

  const scene = host ? host.scene : new THREE.Scene();
  const camera = host ? host.camera : new THREE.PerspectiveCamera(40, 1, 0.1, 100);
  const HOME = new THREE.Vector3(0, 6.2, 7.6), START = new THREE.Vector3(2.6, 12.5, 12.5);
  let controls = null;
  if (!host) {
    camera.position.copy(reduced ? HOME : START);
    controls = new OrbitControls(camera, renderer.domElement);
    controls.target.set(0, 0.4, 0);
    controls.enableDamping = true;
    controls.minDistance = 4; controls.maxDistance = 18; controls.maxPolarAngle = 1.45;
    controls.autoRotateSpeed = 0.5;
    controls.update();
  }

  // uHoloInv: world -> hologram space, so the scan beam and sweep work wherever the hologram is (identity on the page).
  const uTime = { value: 0 }, uScan = { value: 0 }, uScanZ = { value: 0 }, uHoloInv = { value: new THREE.Matrix4() };
  const holo = new THREE.Group();
  (host ? host.parent : scene).add(holo);

  // ── Regions: one extruded block each (unit height, scaled on Y) + a top outline + a depth-only twin ──
  const occluder = new THREE.MeshBasicMaterial({ colorWrite: false, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
  const meshes = [];
  let zMin = Infinity, zMax = -Infinity, xMax = 0, yMin = Infinity, yMax = -Infinity;
  for (const f of geo) {
    const shapes = [], seg = [];
    let bx0 = Infinity, bx1 = -Infinity, by0 = Infinity, by1 = -Infinity;
    for (const ring of f.rings) {
      const pts = ring.map(([lng, lat]) => project(lng, lat));
      shapes.push(new THREE.Shape(pts.map(([x, y]) => new THREE.Vector2(x, y))));
      pts.forEach(([x, y], i) => {
        const [nx, ny] = pts[(i + 1) % pts.length];
        seg.push(x, 1, -y, nx, 1, -ny); // top face only; same mapping as rotateX(-PI/2) below
        bx0 = Math.min(bx0, x); bx1 = Math.max(bx1, x); by0 = Math.min(by0, y); by1 = Math.max(by1, y);
      });
      yMin = Math.min(yMin, by0); yMax = Math.max(yMax, by1);
    }
    if (!shapes.length) continue;
    const geometry = new THREE.ExtrudeGeometry(shapes, { depth: 1, bevelEnabled: false });
    geometry.rotateX(-Math.PI / 2); // shape plane XY -> ground XZ, extrusion -> up (north = -z)
    const material = new THREE.ShaderMaterial({
      uniforms: { uTime, uScan, uScanZ, uHoloInv, uColor: { value: new THREE.Color(0x23406b) }, uHover: { value: 0 }, uData: { value: 0 } },
      vertexShader: `
        uniform mat4 uHoloInv;
        varying vec3 vN; varying vec3 vV; varying vec3 vW; varying float vY; varying float vTop;
        void main() {
          vec4 mv = modelViewMatrix * vec4(position, 1.0);
          vN = normalize(normalMatrix * normal); vV = -mv.xyz; vW = (uHoloInv * modelMatrix * vec4(position, 1.0)).xyz;
          vY = position.y;                 // 0 at the base, 1 at the top of the block (before scale.y)
          vTop = step(0.9, normal.y);      // 1 on the flat top face
          gl_Position = projectionMatrix * mv;
        }`,
      // Walls fade from base to top and the top face is a flat tint: one smooth gradient per block
      // instead of per-wall-segment shading (that made vertical streaks along the jagged coastlines).
      fragmentShader: `
        uniform float uTime; uniform float uScan; uniform float uScanZ;
        uniform vec3 uColor; uniform float uHover; uniform float uData;
        varying vec3 vN; varying vec3 vV; varying vec3 vW; varying float vY; varying float vTop;
        void main() {
          float fres = pow(1.0 - abs(dot(normalize(vN), normalize(vV))), 2.0);
          float sweep = 1.0 - abs(fract(vW.y * 0.8 - uTime * 0.12) - 0.5) * 2.0; // one slow soft scan band
          float beam = uScan * exp(-pow((vW.z - uScanZ) * 2.4, 2.0));            // glow where the scan beam passes
          float a = mix(0.05 + 0.32 * vY * vY, 0.46, vTop) + 0.07 * sweep * sweep;
          a = a * mix(0.55, 1.0, uData) + 0.3 * uHover + 0.35 * beam;
          vec3 col = uColor * 0.95 + uColor * fres * 0.5 + vec3(0.35) * uHover + vec3(0.45, 0.9, 1.0) * beam * 0.6;
          gl_FragColor = vec4(col, clamp(a, 0.0, 0.9));
        }`,
      transparent: true, depthWrite: false, side: THREE.FrontSide, blending: THREE.AdditiveBlending,
    });
    const mesh = new THREE.Mesh(geometry, material);
    // One outline on the top face only (EdgesGeometry also drew the bottom and every coastline corner, and
    // those back lines showed through the transparent blocks). Unit height: it follows mesh.scale.y.
    const outlineGeo = new THREE.BufferGeometry();
    outlineGeo.setAttribute('position', new THREE.Float32BufferAttribute(seg, 3));
    outlineGeo.setDrawRange(0, 0); // drawn on during the intro
    const outline = new THREE.LineSegments(outlineGeo,
      new THREE.LineBasicMaterial({ color: 0x7ee7ff, transparent: true, opacity: 0.5, depthWrite: false, blending: THREE.AdditiveBlending }));
    mesh.add(outline);
    // Invisible twin that only writes depth: lines, grid and rings behind a block no longer show through it
    // (no x-ray), only what is on the visible surface. polygonOffset keeps the top outline from z-fighting it.
    mesh.add(new THREE.Mesh(geometry, occluder));
    mesh.scale.y = 0.0001; mesh.visible = false;
    const cz = -(by0 + by1) / 2;
    mesh.userData = {
      key: regionKey(f.name), name: f.name, outline, outlineVerts: seg.length / 3, cz, tn: 0,
      h: 0, v: 0, cur: 0, tgt: BASE_H, wait: null, drawAt: null, draw: 0,
      hover: 0, hoverTarget: 0, color: new THREE.Color(0x23406b), colorTarget: new THREE.Color(0x23406b), row: null,
      cx: (bx0 + bx1) / 2,
    };
    zMin = Math.min(zMin, cz); zMax = Math.max(zMax, cz); xMax = Math.max(xMax, Math.abs(bx0), Math.abs(bx1));
    holo.add(mesh);
    meshes.push(mesh);
  }
  for (const m of meshes) m.userData.tn = (zMax - m.userData.cz) / (zMax - zMin || 1); // 0 = south ... 1 = north

  // ── Projector base: grid, pulsing rings, faint light cone ───────────────
  const grid = new THREE.GridHelper(14, 28, 0x00e5ff, 0x0b3a5c);
  grid.position.y = -0.01;
  for (const m of [].concat(grid.material)) { m.transparent = true; m.opacity = 0.28; m.depthWrite = false; }
  grid.visible = !host;
  holo.add(grid);
  const ringMat = () => new THREE.MeshBasicMaterial({ color: 0x00e5ff, transparent: true, opacity: 0, side: THREE.DoubleSide, blending: THREE.AdditiveBlending, depthWrite: false });
  const rings = [0, 1, 2].map(i => {
    const ring = new THREE.Mesh(new THREE.RingGeometry(0.97, 1, 96).rotateX(-Math.PI / 2), ringMat());
    ring.userData.phase = i / 3; ring.position.y = 0.005;
    holo.add(ring);
    return ring;
  });
  const cone = new THREE.Mesh(
    new THREE.CylinderGeometry(3.4, 3.8, 1.2, 64, 1, true),
    new THREE.MeshBasicMaterial({ color: 0x00b8ff, transparent: true, opacity: 0.05, side: THREE.DoubleSide, blending: THREE.AdditiveBlending, depthWrite: false }));
  cone.position.y = 0.6;
  holo.add(cone);

  // ── Scan beam: a vertical curtain of light that sweeps the map south -> north ──
  const curtain = new THREE.Mesh(new THREE.PlaneGeometry(xMax * 2.6, 1.5),
    new THREE.ShaderMaterial({
      uniforms: { uK: { value: 0 } },
      vertexShader: 'varying vec2 vUv; void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
      fragmentShader: `uniform float uK; varying vec2 vUv;
        void main() {
          float fall = pow(1.0 - vUv.y, 2.5);                      // glow fades upward
          float line = 1.0 - smoothstep(0.0, 0.035, vUv.y);        // bright line where it meets the ground
          float edge = smoothstep(0.0, 0.1, vUv.x) * smoothstep(1.0, 0.9, vUv.x);
          gl_FragColor = vec4(vec3(0.35, 0.95, 1.0), (fall * 0.5 + line * 0.6) * edge * uK);
        }`,
      transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending }));
  curtain.position.y = 0.75; curtain.visible = false;
  holo.add(curtain);
  let scan = null; // { t0, dur, strength }
  const startScan = (now, strength, dur, delay = 0) => { scan = { t0: now + delay, dur, strength }; };

  // ── Click shockwaves (two rings, reused) ────────────────────────────────
  const pulses = [0, 1].map(() => {
    const p = new THREE.Mesh(new THREE.RingGeometry(0.9, 1, 64).rotateX(-Math.PI / 2), ringMat());
    p.visible = false; p.userData.t0 = -1; p.position.y = 0.02;
    holo.add(p);
    return p;
  });
  let pulseIdx = 0;
  function pulseAt(u, now) {
    const p = pulses[pulseIdx++ % pulses.length];
    p.position.x = u.cx; p.position.z = u.cz; p.userData.t0 = now; p.visible = true;
    u.v += 2.4; // the block itself gives a little bounce
  }

  // ── Drifting particles ──────────────────────────────────────────────────
  const N = coarse ? 110 : 220, pos = new Float32Array(N * 3), speed = new Float32Array(N);
  for (let i = 0; i < N; i++) { pos[i * 3] = (Math.random() - 0.5) * 7; pos[i * 3 + 1] = Math.random() * 3; pos[i * 3 + 2] = (Math.random() - 0.5) * 9; speed[i] = 0.05 + Math.random() * 0.12; }
  const pGeo = new THREE.BufferGeometry();
  pGeo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  const pMat = new THREE.PointsMaterial({ color: 0x7ee7ff, size: 0.04, transparent: true, opacity: 0.7, blending: THREE.AdditiveBlending, depthWrite: false });
  holo.add(new THREE.Points(pGeo, pMat));

  // On the symbol: map flat on the image plane, north at the top of the symbol, heights toward the camera.
  // MindAR's anchor space: the symbol is 1 unit wide; the printed map fills 78 % of its height (gen_symbol.py).
  const FIT = host ? 0.78 / (yMax - yMin) : 1, HEIGHT_BOOST = host ? 2 : 1;
  let zoom = 1;
  function setZoom(z) {
    zoom = Math.min(3, Math.max(0.5, z));
    holo.scale.set(FIT * zoom, FIT * zoom * HEIGHT_BOOST, FIT * zoom);
    return zoom;
  }
  if (host) { holo.rotation.x = Math.PI / 2; setZoom(1); }

  // ── Legend (numbers count up to their new values) ───────────────────────
  const legend = document.createElement('div');
  legend.className = 'vm-legend';
  legend.innerHTML = '<span data-lo></span><i></i><span data-hi></span>';
  stage.appendChild(legend);
  const legLo = legend.querySelector('[data-lo]'), legHi = legend.querySelector('[data-hi]');
  const leg = { lo: 0, hi: 0, loT: 0, hiT: 0, shown: ['', ''] };

  // ── Stats -> targets (height, colour, legend) ───────────────────────────
  const LOW = new THREE.Color(0x00e5ff), MID = new THREE.Color(0x7c5cff), HIGH = new THREE.Color(0xff3ea5);
  const region = document.querySelector('#vm-form [name=region]');
  let selectedKey = '', hoveredKey = null, extHover = null, introT0 = reduced ? 0 : null, introRunning = !reduced, firstStats = true;
  const ramp = (t, out) => (t < 0.5 ? out.lerpColors(LOW, MID, t * 2) : out.lerpColors(MID, HIGH, (t - 0.5) * 2));

  function applyStats(rows) {
    const byKey = new Map(rows.filter(r => r.geo).map(r => [r.key, r]));
    const salaries = [...byKey.values()].map(r => r.salaire_moyen).filter(Boolean);
    const lo = Math.min(...salaries), hi = Math.max(...salaries);
    selectedKey = region ? regionKey(region.value) : '';
    for (const m of meshes) {
      const u = m.userData, row = byKey.get(u.key), has = !!(row && row.salaire_moyen);
      u.row = has ? row : null;
      u.tgt = has ? BASE_H + MAX_H * (row.salaire_moyen / hi) : BASE_H;
      if (has) ramp(hi === lo ? 0.5 : (row.salaire_moyen - lo) / (hi - lo), u.colorTarget); else u.colorTarget.set(0x23406b);
      m.material.uniforms.uData.value = has ? 1 : 0;
    }
    if (salaries.length) { leg.loT = lo; leg.hiT = hi; if (reduced) { leg.lo = lo; leg.hi = hi; } }
    legend.hidden = !salaries.length;
    if (status) {
      status.hidden = !!salaries.length;
      if (!salaries.length) status.textContent = 'Aucune donnée salariale pour ces filtres.';
    }
    if (!firstStats && !reduced && salaries.length) startScan(clock.elapsedTime, 0.55, 0.9); // quick re-scan on every filter change
    firstStats = false;
  }

  // ── Hover tooltip + click ───────────────────────────────────────────────
  const ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  let hovered = null, downAt = null, lastMove = null, needPick = false, tipShown = false;
  const tipPos = { x: 0, y: 0, tx: 0, ty: 0 };
  function pick(ev) {
    if (host && !host.parent.visible) return null; // symbol not tracked: the map is hidden at a stale pose, nothing to tap
    const r = renderer.domElement.getBoundingClientRect();
    ndc.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ndc, camera);
    const hit = ray.intersectObjects(meshes, false)[0];
    return hit ? hit.object : null;
  }
  const line = (cls, text) => { const d = document.createElement('div'); if (cls) d.className = cls; d.textContent = text; return d; };
  function fillTip(m) {
    const row = m.userData.row;
    tip.replaceChildren(line('vm-tip__name', m.userData.name));
    if (row) {
      tip.append(line('vm-tip__val', fmt(row.salaire_moyen) + ' TND / mois'),
        line('', `${row.nb_rapports} rapport${row.nb_rapports > 1 ? 's' : ''} • ${ARROW[row.tendance]} ${row.tendance}`),
        line('', row.secteur));
    } else tip.append(line('', 'Pas de rapport pour ces filtres'));
  }
  function setHot(key) { // light up the matching ranking row
    rank && rank.querySelectorAll('button[data-region]').forEach(b => b.classList.toggle('is-hot', !!key && regionKey(b.dataset.region) === key));
  }
  if (!host) {
    renderer.domElement.addEventListener('pointermove', ev => { lastMove = ev; needPick = true; });
    renderer.domElement.addEventListener('pointerleave', () => { lastMove = null; needPick = false; hovered = null; tip.hidden = true; tipShown = false; });
  }
  let pointers = 0, multi = false; // a pinch (two fingers) is never a tap
  const tapTarget = host ? stage : renderer.domElement; // MindAR lays a CSS3D layer over its canvas
  tapTarget.addEventListener('pointerdown', ev => { pointers++; multi = multi || pointers > 1; downAt = [ev.clientX, ev.clientY]; endCamIntro(); });
  tapTarget.addEventListener('pointercancel', () => { pointers = Math.max(0, pointers - 1); downAt = null; });
  tapTarget.addEventListener('pointerup', ev => {
    pointers = Math.max(0, pointers - 1);
    const wasMulti = multi; if (!pointers) multi = false;
    if (!downAt || wasMulti) return;
    const moved = Math.hypot(ev.clientX - downAt[0], ev.clientY - downAt[1]);
    downAt = null;
    if (moved > (host ? 12 : 5)) return; // it was a drag (orbit), not a click
    const m = pick(ev), row = m?.userData.row || null;
    if (host) selectedKey = row ? m.userData.key : ''; // on the symbol a tap selects; on the page the search form does
    if (row) pulseAt(m.userData, clock.elapsedTime);
    if (row || host) document.dispatchEvent(new CustomEvent('hologram:region', { detail: { region: row ? row.region : null, row } }));
  });
  // Ranking <-> map: hover or focus a row and its governorate lifts; hover a governorate and its row lights up.
  if (rank) {
    const over = e => { const b = e.target.closest('button[data-region]'); extHover = b ? regionKey(b.dataset.region) : null; };
    const out = () => { extHover = null; };
    rank.addEventListener('pointerover', over); rank.addEventListener('pointerleave', out);
    rank.addEventListener('focusin', over); rank.addEventListener('focusout', out);
  }
  if (controls) document.getElementById('vm-holo-reset')?.addEventListener('click', () => { camera.position.copy(HOME); controls.target.set(0, 0.4, 0); controls.update(); });

  // ── Sizing / visibility (page only: MindAR sizes its own canvas and runs while the camera is on) ──
  let running = false;
  function setRunning(on) { // no frames while the stage is off screen or the tab is hidden
    if (on === running) return;
    running = on;
    renderer.setAnimationLoop(on ? frame : null);
    if (on) clock.getDelta();
  }
  function resize() {
    const w = stage.clientWidth, h = stage.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h; camera.updateProjectionMatrix();
  }
  if (!host) {
    new ResizeObserver(resize).observe(stage); resize();
    let onScreen = false;
    const shouldRun = () => onScreen && !document.hidden;
    new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; setRunning(shouldRun()); }, { threshold: 0.15 }).observe(stage);
    document.addEventListener('visibilitychange', () => setRunning(shouldRun()));
  }

  // ── Render loop ─────────────────────────────────────────────────────────
  const clock = new THREE.Clock();
  const tmp = new THREE.Color();
  let idle = true, idleTimer, camIntro = !reduced && !host, live = false, ema = 0.016, frames = 0;
  function endCamIntro() { if (camIntro) { camIntro = false; controls.enabled = true; } }
  if (controls) {
    controls.enabled = reduced; // the swoop-in owns the camera until it ends or the user grabs it
    controls.addEventListener('start', () => { idle = false; clearTimeout(idleTimer); });
    controls.addEventListener('end', () => { idleTimer = setTimeout(() => { idle = true; }, 4000); });
  }

  applyStats(JSON.parse(document.getElementById('region-stats-update')?.textContent || '[]'));
  document.addEventListener('vm:stats', e => applyStats(e.detail));
  region && region.addEventListener('change', () => { selectedKey = regionKey(region.value); });

  function frame() {
    const dt = Math.min(clock.getDelta(), 0.1), now = clock.elapsedTime, k = 1 - Math.exp(-7 * dt);
    uTime.value = now;
    if (introT0 === null) { introT0 = now; startScan(now, 1, 1.9, 0.25); } // first frame in view: the intro starts here
    introRunning = !reduced && now - introT0 < 2.8;

    if (needPick && lastMove) { // one raycast per frame at most
      needPick = false;
      const m = pick(lastMove), r = stage.getBoundingClientRect();
      if (m !== hovered) { hovered = m; if (m) fillTip(m); }
      if (m) {
        tipPos.tx = Math.min(lastMove.clientX - r.left + 14, r.width - 190); tipPos.ty = Math.max(lastMove.clientY - r.top - 10, 4);
        if (!tipShown) { tipPos.x = tipPos.tx; tipPos.y = tipPos.ty; tipShown = true; }
        tip.hidden = false;
      } else { tip.hidden = true; tipShown = false; }
    }
    if (tipShown) { // the tooltip trails the cursor a little
      tipPos.x += (tipPos.tx - tipPos.x) * (reduced ? 1 : 1 - Math.exp(-18 * dt)); tipPos.y += (tipPos.ty - tipPos.y) * (reduced ? 1 : 1 - Math.exp(-18 * dt));
      tip.style.transform = `translate(${tipPos.x.toFixed(1)}px, ${tipPos.y.toFixed(1)}px)`;
    }
    const activeKey = hovered ? hovered.userData.key : extHover;
    if (activeKey !== hoveredKey) { hoveredKey = activeKey; setHot(hovered ? hoveredKey : null); }

    for (const m of meshes) {
      const u = m.userData;
      // a new target is picked up in a south -> north wave (slower during the intro, to follow the beam)
      if (u.cur !== u.tgt) {
        if (u.wait === null) u.wait = now + (reduced ? 0 : introRunning ? 0.3 + u.tn * 1.5 : u.tn * 0.3);
        if (now >= u.wait) { if (u.drawAt === null) u.drawAt = reduced ? -9 : now; u.cur = u.tgt; u.wait = null; }
      }
      u.hoverTarget = (u.key === selectedKey ? 0.55 : 0) + (u.key === activeKey ? 0.5 : 0);
      u.hover += (u.hoverTarget - u.hover) * k;
      const goal = u.cur > 0 ? u.cur + LIFT * u.hover : 0;
      if (reduced) { u.h = goal; u.v = 0; } else { // spring: small overshoot when a block rises or changes
        u.v += ((goal - u.h) * SPRING_K - u.v * SPRING_D) * dt; u.h += u.v * dt;
        if (Math.abs(goal - u.h) < 0.0005 && Math.abs(u.v) < 0.005) { u.h = goal; u.v = 0; }
      }
      m.visible = u.h > 0.003; m.scale.y = Math.max(u.h, 0.0001);
      if (u.draw < 1 && u.drawAt !== null) { // outline draws on
        u.draw = clamp01((now - u.drawAt) / 0.9);
        u.outline.geometry.setDrawRange(0, u.draw >= 1 ? Infinity : Math.floor(easeInOut(u.draw) * u.outlineVerts / 2) * 2);
      }
      m.material.uniforms.uHover.value = u.hover;
      u.outline.material.opacity = Math.min(0.42 + 0.55 * u.hover, 1); // selected / hovered border stands out
      tmp.copy(u.colorTarget); u.color.lerp(tmp, reduced ? 1 : k); m.material.uniforms.uColor.value.copy(u.color);
    }

    if (scan && now >= scan.t0) { // the beam: south -> north, fading in and out
      const p = (now - scan.t0) / scan.dur;
      if (p >= 1) { scan = null; uScan.value = 0; curtain.visible = false; }
      else {
        const z = zMax + 0.5 + (zMin - zMax - 1) * easeInOut(p), fade = Math.sin(Math.PI * clamp01(p));
        curtain.position.z = z; uScanZ.value = z; uScan.value = scan.strength * fade; curtain.material.uniforms.uK.value = scan.strength * fade; curtain.visible = true;
      }
    }
    for (const p of pulses) if (p.visible) { // click shockwaves
      const t = (now - p.userData.t0) / 0.9;
      if (t >= 1) { p.visible = false; continue; }
      p.scale.setScalar(0.15 + 1.5 * easeOut(t)); p.material.opacity = 0.85 * (1 - t);
    }
    if (leg.lo !== leg.loT || leg.hi !== leg.hiT) { // legend numbers count up
      leg.lo += (leg.loT - leg.lo) * k; leg.hi += (leg.hiT - leg.hi) * k;
      if (Math.abs(leg.loT - leg.lo) < 0.5) leg.lo = leg.loT; if (Math.abs(leg.hiT - leg.hi) < 0.5) leg.hi = leg.hiT;
      const a = fmt(leg.lo) + ' TND', b = fmt(leg.hi) + ' TND';
      if (a !== leg.shown[0]) legLo.textContent = leg.shown[0] = a; if (b !== leg.shown[1]) legHi.textContent = leg.shown[1] = b;
    }

    if (camIntro) { // swoop-in from above
      const p = easeOut(clamp01((now - introT0) / 2.2));
      camera.position.lerpVectors(START, HOME, p);
      if (p >= 1) endCamIntro();
    }
    if (!reduced) {
      rings.forEach(r => { const p = (now * 0.25 + r.userData.phase) % 1; r.scale.setScalar(1.2 + p * 3.4); r.material.opacity = 0.35 * (1 - p); });
      const a = pGeo.attributes.position;
      for (let i = 0; i < N; i++) { let y = a.getY(i) + speed[i] * dt; if (y > 3) y = 0; a.setY(i, y); }
      a.needsUpdate = true;
    }
    if (controls) {
      controls.autoRotate = !reduced && idle && !activeKey && !camIntro;
      controls.update();
    }
    if (host) { // follow the tracked symbol: shader space and particle size are in world units
      holo.updateWorldMatrix(true, false);
      uHoloInv.value.copy(holo.matrixWorld).invert();
      pMat.size = 0.04 * holo.matrixWorld.getMaxScaleOnAxis() / HEIGHT_BOOST;
    }
    renderer.render(scene, camera);
    if (!live) { live = true; stage.classList.add('is-live'); } // canvas fades in, the SVG outline map fades out

    if (!host) { // slow device -> lower the pixel ratio a step
      ema += (dt - ema) * 0.05;
      if (++frames % 90 === 0 && ema > 0.034 && pixelRatio > 1) { pixelRatio = Math.max(1, pixelRatio - 0.25); renderer.setPixelRatio(pixelRatio); resize(); }
    }
  }
  return { setZoom, run: () => setRunning(true) }; // host: run() when the symbol is first found, so the intro plays on it
}
