/* Aptus CV Studio — recoloriage d'un modèle de CV selon la couleur choisie.
 *
 * Chaque modèle a ses propres couleurs (variables CSS ou valeurs en dur). On repère la couleur
 * d'accent dominante du modèle (la « couleur de base ») puis on décale toutes les couleurs de la même
 * famille (teinte proche) vers la couleur choisie, en conservant leurs nuances claires/foncées.
 *
 *   aptusRecolor(racine, '#dc2626')   // racine : Document ou Element contenant les <style> du modèle
 *   aptusRecolor(racine, '#6b34a3')   // couleur d'origine (valeur sentinelle) : restaure le modèle
 */
(function (global) {
  'use strict';

  var ORIGINAL = '#6b34a3';
  var COLOR_RE = /#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-zA-Z_-])|rgba?\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*(?:,\s*[\d.]+\s*)?\)/g;
  var BLOCK_RE = /\{([^{}]*)\}/g;

  function clamp(v, a, b) { return Math.min(b, Math.max(a, v)); }

  function parseColor(str) {
    str = String(str).trim();
    var m;
    if (str.charAt(0) === '#') {
      var h = str.slice(1);
      if (h.length === 3) h = h.charAt(0) + h.charAt(0) + h.charAt(1) + h.charAt(1) + h.charAt(2) + h.charAt(2);
      if (h.length !== 6) return null;
      return { r: parseInt(h.slice(0, 2), 16), g: parseInt(h.slice(2, 4), 16), b: parseInt(h.slice(4, 6), 16), a: null };
    }
    m = str.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)/);
    if (!m) return null;
    return { r: +m[1], g: +m[2], b: +m[3], a: m[4] === undefined ? null : parseFloat(m[4]) };
  }

  function rgbToHsl(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    var max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2, h = 0, s = 0, d = max - min;
    if (d) {
      s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
      if (max === r) h = (g - b) / d + (g < b ? 6 : 0);
      else if (max === g) h = (b - r) / d + 2;
      else h = (r - g) / d + 4;
      h *= 60;
    }
    return { h: h, s: s, l: l };
  }

  function hslToRgb(h, s, l) {
    h = ((h % 360) + 360) % 360 / 360;
    if (!s) { var v = Math.round(l * 255); return { r: v, g: v, b: v }; }
    var q = l < 0.5 ? l * (1 + s) : l + s - l * s, p = 2 * l - q;
    function f(t) {
      if (t < 0) t += 1; if (t > 1) t -= 1;
      if (t < 1 / 6) return p + (q - p) * 6 * t;
      if (t < 1 / 2) return q;
      if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
      return p;
    }
    return { r: Math.round(f(h + 1 / 3) * 255), g: Math.round(f(h) * 255), b: Math.round(f(h - 1 / 3) * 255) };
  }

  function toHex(c) {
    function x(n) { n = clamp(Math.round(n), 0, 255).toString(16); return n.length < 2 ? '0' + n : n; }
    return '#' + x(c.r) + x(c.g) + x(c.b);
  }

  function hueDist(a, b) { var d = Math.abs(a - b) % 360; return d > 180 ? 360 - d : d; }

  /* Couleur de base = couleur saturée de luminosité moyenne la plus fréquente dans le modèle. */
  function findBase(texts) {
    var counts = {}, best = null, bestN = 0;
    texts.forEach(function (t) {
      (t.match(COLOR_RE) || []).forEach(function (token) {
        var c = parseColor(token);
        if (!c) return;
        var hsl = rgbToHsl(c.r, c.g, c.b);
        if (hsl.s < 0.35 || hsl.l < 0.12 || hsl.l > 0.68) return;
        var key = toHex(c);
        counts[key] = (counts[key] || 0) + 1;
        if (counts[key] > bestN) { bestN = counts[key]; best = key; }
      });
    });
    if (!best) return null;
    var c = parseColor(best);
    return rgbToHsl(c.r, c.g, c.b);
  }

  function makeMapper(base, target) {
    var tc = parseColor(target);
    var t = rgbToHsl(tc.r, tc.g, tc.b);
    var dh = t.h - base.h;
    var sRatio = base.s ? t.s / base.s : 1;
    return function (token) {
      var c = parseColor(token);
      if (!c) return token;
      var hsl = rgbToHsl(c.r, c.g, c.b);
      var inFamily = hueDist(hsl.h, base.h) <= 35 && hsl.l > 0.03 && hsl.l < 0.985 &&
        (hsl.s >= 0.35 || (hsl.l >= 0.9 && hsl.s >= 0.2));
      if (!inFamily) return token;
      var s = clamp(hsl.s * sRatio, 0, 1);
      var l;
      if (hsl.l <= base.l) l = base.l ? hsl.l * (t.l / base.l) : hsl.l;
      else l = t.l + (hsl.l - base.l) * ((1 - t.l) / (1 - base.l || 1));
      var rgb = hslToRgb(hsl.h + dh, s, clamp(l, 0, 1));
      if (c.a !== null && c.a !== undefined) return 'rgba(' + rgb.r + ',' + rgb.g + ',' + rgb.b + ',' + c.a + ')';
      return toHex(rgb);
    };
  }

  function recolorCss(css, mapper) {
    return css.replace(BLOCK_RE, function (whole, body) {
      return '{' + body.replace(COLOR_RE, mapper) + '}';
    });
  }

  global.aptusRecolor = function (root, color) {
    if (!root) return;
    var scope = root.querySelectorAll ? root : root.documentElement;
    var styles = Array.prototype.slice.call(scope.querySelectorAll('style')).filter(function (el) {
      return !el.hasAttribute('data-aptus-skip');
    });
    styles.forEach(function (el) {
      if (el.getAttribute('data-aptus-orig') === null) el.setAttribute('data-aptus-orig', el.textContent);
    });
    var originals = styles.map(function (el) { return el.getAttribute('data-aptus-orig'); });
    var wanted = (color || '').trim().toLowerCase();

    if (!/^#[0-9a-f]{6}$/.test(wanted) || wanted === ORIGINAL) {
      styles.forEach(function (el, i) { el.textContent = originals[i]; });
      return;
    }
    if (scope.__aptusBase === undefined) scope.__aptusBase = findBase(originals);
    var base = scope.__aptusBase;
    if (!base) return;   // modèle sans couleur d'accent : seules les variables --cv-accent / --primary réagissent
    var mapper = makeMapper(base, wanted);
    styles.forEach(function (el, i) { el.textContent = recolorCss(originals[i], mapper); });
  };
})(window);
