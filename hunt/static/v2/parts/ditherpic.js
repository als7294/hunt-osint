// A picture coming together out of Hunt's dots, on the hunting screen. It starts as nothing but loose dots, then cells
// lock in at random until the picture is half there, and waits for Hunt's call on it:
//   settle('fit')   the rest fills in and the real picture takes over (the parent gets .fit; CSS fades the dots out)
//   settle('weak')  it stalls half drawn, then runs down like the liquid in the background and is gone (gone() is called: remove the tile)
//   leave()         one that had filled in goes the same way: the real picture gives way to its dots, which run down and are gone
// It builds from the ground up with a bright front where cells are locking in, so a tile reads as rising out of the
// same dots as the background and sinking back into them.
// The picture is the real one (same origin, so the canvas can read it): an account's profile picture as a round crop,
// or with `whole` a document at its own shape. With no picture it is a letter or a number, in dots. Nothing is
// invented: the dots only restate what is there.
const BAYER = [0, 32, 8, 40, 2, 34, 10, 42, 48, 16, 56, 24, 50, 18, 58, 26, 12, 44, 4, 36, 14, 46, 6, 38, 60, 28, 52, 20, 62, 30, 54, 22,
  3, 35, 11, 43, 1, 33, 9, 41, 51, 19, 59, 27, 49, 17, 57, 25, 15, 47, 7, 39, 13, 45, 5, 37, 63, 31, 55, 23, 61, 29, 53, 21].map(v => (v + .5) / 64);
const N = 64, RISE = 2400, FALL = 1500, HOLD = 800, STILL = matchMedia('(prefers-reduced-motion: reduce)'); // ms for a whole picture to fill; to come apart; the stall before it does
const pics = new Set(); let raf = 0, last = 0;

const img = src => new Promise((ok, no) => { const im = new Image(); im.decoding = 'async'; im.onload = () => ok(im); im.onerror = no; im.src = src; });
// → { lum: brightness per cell 0..1, w, h, real: the picture itself was read }. With no picture: a drawn page
// (glyph 'doc'), else the site's logo, else a letter. Only a real round crop gets the soft round edge.
async function read({ src, glyph, logo, whole }) {
  const c = document.createElement('canvas'), x = c.getContext('2d', { willReadFrequently: true }); let w = N, h = N, real = false;
  try {
    if (!src) throw 0;
    const im = await img(src), iw = im.naturalWidth || N, ih = im.naturalHeight || N;
    if (whole) { const L = 84, ch = Math.min(ih, iw * 1.42); // a long page: its top, about a sheet of paper's worth
      w = iw >= ch ? L : Math.max(8, Math.round(L * iw / ch)); h = iw >= ch ? Math.max(8, Math.round(L * ch / iw)) : L; c.width = w; c.height = h; x.drawImage(im, 0, 0, iw, ch, 0, 0, w, h); }
    else { c.width = c.height = N; const k = N / Math.min(iw, ih); x.drawImage(im, (N - iw * k) / 2, (N - ih * k) / 2, iw * k, ih * k); } // the middle square (no source box: a picture with no size of its own crops wrongly with one)
    x.getImageData(0, 0, 1, 1); real = true; // throws if the canvas may not read it
  } catch {
    if (glyph === 'doc') { w = c.width = 60; h = c.height = 78; x.fillStyle = '#1c1d22'; x.fillRect(0, 0, w, h); x.strokeStyle = '#f2f2f5'; x.lineWidth = 2; x.strokeRect(1, 1, w - 2, h - 2); x.fillStyle = '#f2f2f5'; x.fillRect(8, 9, 26, 5); x.fillStyle = '#b9bac2';
      for (let y = 22, i = 0; y < h - 9; y += 7, i++) x.fillRect(8, y, (w - 16) * (i % 4 === 3 ? .55 : 1), 2.5); } // a stand-in page: an edge, a heading, lines of writing
    else { w = h = c.width = c.height = N; x.clearRect(0, 0, N, N); let drawn = false;
      if (logo) try { const s = N * .62; x.drawImage(await img(logo), (N - s) / 2, (N - s) / 2, s, s); x.globalCompositeOperation = 'source-in'; x.fillStyle = '#e6e6ea'; x.fillRect(0, 0, N, N); x.globalCompositeOperation = 'source-over'; drawn = true; } catch { /* the letter, then */ }
      if (!drawn) { const t = String(glyph || '?').slice(0, 4).toUpperCase(); x.fillStyle = '#e6e6ea'; x.font = `700 ${[44, 44, 34, 26, 21][t.length]}px Geist, system-ui, sans-serif`; x.textAlign = 'center'; x.textBaseline = 'middle'; x.fillText(t, N / 2, N / 2 + 3); } }
  }
  const d = x.getImageData(0, 0, w, h).data, lum = new Float32Array(w * h); let lo = 1, hi = 0;
  for (let i = 0; i < lum.length; i++) { const v = (.299 * d[i * 4] + .587 * d[i * 4 + 1] + .114 * d[i * 4 + 2]) / 255 * (d[i * 4 + 3] / 255); lum[i] = v; if (v < lo) lo = v; if (v > hi) hi = v; }
  const span = Math.max(.15, hi - lo), round = real && !whole;
  for (let i = 0; i < lum.length; i++) { // never solid (the brightest part still shows the dots); a round crop's edge breaks up rather than ending on a ruled line
    const r = Math.hypot(i % w - (w - 1) / 2, (i / w | 0) - (h - 1) / 2) / (N / 2), fall = round ? Math.min(1, Math.max(0, (1.12 - r) / .34)) : 1;
    lum[i] = (Math.min(1, Math.max(0, (lum[i] - lo) / span)) * .78 + .05) * fall; }
  return { lum, w, h, real };
}
function size(p, w, h) { p.w = p.cv.width = w; p.h = p.cv.height = h; p.img = p.g.createImageData(w, h); const rnd = () => Float32Array.from({ length: w * h }, Math.random); p.noise = rnd(); p.tint = rnd();
  p.th = p.noise.map((n, i) => n * .55 + (1 - (i / w | 0) / (h - 1)) * .45); p.col = Float32Array.from({ length: w }, Math.random); } // th: when each cell locks in (the bottom first, ragged); col: how fast each column runs down
function draw(p, dt) {
  const still = STILL.matches, box = p.cv.parentElement, k0 = p.k; let leaving = false;
  if (p.lum) { // where it is headed: half until Hunt's call; then all the way, or (after a stall) back to nothing
    let goal = .5;
    if (p.v === 'fit') goal = 1;
    else if (p.v === 'weak') { if (p.k >= .5) p.held += dt; if (p.held > HOLD || still) { goal = 0; leaving = true; } }
    p.k = still ? goal : p.k < goal ? Math.min(goal, p.k + dt / (p.whole ? RISE / 2 : RISE)) /* a document comes up twice as fast */ : Math.max(goal, p.k - dt / FALL);
    if (p.k >= .5) box?.classList.add('ready');
    if (p.v === 'fit' && p.k >= 1 && !p.done) { p.done = true; box?.classList.add('fit'); }
    if (p.v === 'weak' && goal === 0 && p.k <= 0) { box?.classList.remove('ready'); p.fade -= still ? 1 : dt / 500; if (p.fade <= 0) { pics.delete(p); p.gone?.(); return; } }
  }
  const d = p.img.data, w = p.w, h = p.h, grey = p.tone === 'grey', loose = (p.lum && !leaving ? .16 : .09) * p.fade, rising = p.k > k0, run = leaving ? (1 - p.k) ** 2 * h * .9 : 0;
  for (let i = 0, j = 0; i < w * h; i++, j += 4) {
    const x = i % w, y = i / w | 0, sy = run ? y - Math.round(run * (.15 + .85 * p.col[x])) : y, si = sy * w + x; // leaving: each column runs down at its own speed
    if (p.lum && sy >= 0 && p.th[si] < p.k) { // this cell has locked in
      const v = p.lum[si]; let on = v > BAYER[(sy & 7) << 3 | (x & 7)] * .7 + p.noise[si] * .3; // a rough threshold: the pattern never looks ruled
      if (p.k >= 1 && !still && Math.random() < .003) on = !on; // a few keep flickering
      const edge = rising && p.k - p.th[si] < .07; // the front where it is locking in right now: white-hot
      if (on || (edge && p.noise[si] < .5)) { const q = v * v, g = grey || p.tint[si] < .12; d[j] = edge ? 255 : g ? 140 + 115 * q : 255; d[j + 1] = edge ? 235 : g ? 140 + 115 * q : 45 + 150 * q; d[j + 2] = edge ? 240 : g ? 146 + 109 * q : 85 + 125 * q; d[j + 3] = 255; }
      else d[j + 3] = 0;
    } else if ((still ? p.tint[i] : Math.random()) < loose * (p.lum && !leaving ? .4 + 1.2 * y / h : 1)) { const pk = !grey && p.lum && !leaving; d[j] = pk ? 190 : 96; d[j + 1] = pk ? 60 : 96; d[j + 2] = pk ? 95 : 104; d[j + 3] = 255; } // not yet: loose dots, pink and thicker toward the ground while it builds
    else d[j + 3] = 0;
  }
  p.g.putImageData(p.img, 0, 0);
  if (p.done && p.real) pics.delete(p); // the real picture has taken over: nothing left to animate
}
function frame(now) {
  raf = requestAnimationFrame(frame); const dt = now - last; if (dt < 60) return; last = now;
  for (const p of pics) { if (!p.cv.isConnected) pics.delete(p); else draw(p, Math.min(dt, 200)); }
  if (!pics.size) { cancelAnimationFrame(raf); raf = 0; }
}
// pic(canvas, { src, glyph, logo, tone, whole, gone }) → { settle(v), show(src) }. glyph 'doc': a drawn page. logo: a logo file to draw when there is no picture. src null: not known yet, show(src) brings it. glyph: what to draw with no picture. tone: 'pink' | 'grey'.
// whole: keep the picture's own shape (the canvas's parent gets that aspect ratio). gone: called once a weak one has left.
export function pic(cv, { src = '', glyph = '?', logo = '', tone = 'pink', whole = false, gone } = {}) {
  const p = { cv, g: cv.getContext('2d'), lum: null, k: 0, v: '', held: 0, fade: 1, tone, gone, whole, real: false, done: false };
  size(p, N, N); pics.add(p);
  const load = from => read({ src: from, glyph, logo, whole }).then(r => { size(p, r.w, r.h); p.lum = r.lum; p.real = r.real; p.k = 0; p.done = false; if (whole && cv.parentElement) cv.parentElement.style.aspectRatio = `${r.w} / ${r.h}`; });
  if (src !== null) load(src); // null: the picture is still being fetched; it stays loose dots until show(src)
  if (!raf) { last = performance.now(); raf = requestAnimationFrame(frame); }
  const wake = () => { if (!pics.has(p)) pics.add(p); if (!raf) { last = performance.now(); raf = requestAnimationFrame(frame); } };
  return { settle(v) { p.v = v; }, leave() { cv.parentElement?.classList.remove('fit'); p.v = 'weak'; p.held = HOLD + 1; p.done = false; wake(); }, show(from) { if (!pics.has(p)) pics.add(p); load(from); if (!raf) { last = performance.now(); raf = requestAnimationFrame(frame); } } };
}
