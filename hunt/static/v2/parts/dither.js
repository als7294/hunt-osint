// The moving dither behind every screen, on black: a ground of ordered-dither dots (a Bayer 8x8 threshold, on a small
// canvas scaled up crisp) seen in perspective, with sand-like ripples drifting toward you, so it feels like moving
// slowly over dunes. Sparse dots are a dark plum; where the field is dense they run to Hunt's pink. Each new screen or
// find sends one soft wave through it (pulse()), in the dots' own density, never a pink circle
// with slight ripples like sand", "a little too busy"). It moves a little faster while a search is live (body[data-live]) and is strongest on Hunt's first screen
// (body[data-start]). Every display frame at a third of the screen's resolution, every other one on a slow machine;
// the browser stops it in a hidden tab; reduced motion gets one still frame.
//
// Hunt's first screen opens with one drop (intro()): a small circle of dots just under the search box falls to the bottom, squashes
// softly as it lands and spreads out into the ground like liquid, and the field settles to a calmer idle. About 4 s. No picture
// any more;
// the spyglass and dog code stays for pick = 'glass' | 'dog', unused.
const BAYER = [0, 32, 8, 40, 2, 34, 10, 42, 48, 16, 56, 24, 50, 18, 58, 26, 12, 44, 4, 36, 14, 46, 6, 38, 60, 28, 52, 20, 62, 30, 54, 22,
  3, 35, 11, 43, 1, 33, 9, 41, 51, 19, 59, 27, 49, 17, 57, 25, 15, 47, 7, 39, 13, 45, 5, 37, 63, 31, 55, 23, 61, 29, 53, 21].map(v => (v + .5) / 64);
const CELL = 3, STILL = matchMedia('(prefers-reduced-motion: reduce)');
let lit = 1; // how bright the dots are: full while Hunt's first screen arrives, then dimmer so the words stand clear
let noise = new Float32Array(1), slow = 0; // one random number per dot, so the pattern is never ruled
let cv, g, img, w = 0, h = 0, t = 0, last = 0, ring = 0, show = -1; // show: seconds into the opening, -1 when it isn't playing
const P0 = 1.2, PIC = [P0, P0 + 1, P0 + 1.8, P0 + 2.6], SHOW_S = P0 + 2.9, HORIZON = .4, M = 192; // the picture's [in, full, hold, gone] seconds; mask size
let pick = null; // which picture this opening plays: none now
const env = (x, [a, b, c, d]) => x <= a || x >= d ? 0 : x < b ? (x - a) / (b - a) : x <= c ? 1 : (d - x) / (d - c);
// The dog: a head and neck in profile, looking toward the bar. Its outline is a picture file (icons/hound.png, white on clear).
const hpic = new Image(); hpic.src = new URL('../icons/hound.png', import.meta.url).href;
function mask(paint) { // a picture as a 192x192 grid of 0..255, edges softened
  const c = document.createElement('canvas'); c.width = c.height = M; const x = c.getContext('2d');
  x.filter = 'blur(1.5px)'; x.fillStyle = x.strokeStyle = '#fff'; x.lineCap = 'round'; x.lineJoin = 'round'; paint(x);
  const d = x.getImageData(0, 0, M, M).data, out = new Uint8Array(M * M); for (let i = 0; i < out.length; i++) out[i] = d[i * 4 + 3]; return out;
}
const GLASS = () => mask(x => { x.lineWidth = 13; x.beginPath(); x.arc(78, 78, 52, 0, 7); x.stroke(); // the ring
  x.globalAlpha = .28; x.beginPath(); x.arc(78, 78, 45, 0, 7); x.fill(); x.globalAlpha = 1; // the glass
  x.lineWidth = 20; x.beginPath(); x.moveTo(120, 120); x.lineTo(170, 170); x.stroke(); }); // the handle
const HOUND = () => mask(x => x.drawImage(hpic, 0, 0, M, M));
let glass, hound;
const c01 = x => x < 0 ? 0 : x > 1 ? 1 : x, ease = x => x * x * (3 - 2 * x), out3 = x => 1 - (1 - x) ** 3;

function size() { w = Math.ceil(innerWidth / CELL); h = Math.ceil(innerHeight / CELL); cv.width = w; cv.height = h; img = g.createImageData(w, h); noise = Float32Array.from({ length: w * h }, Math.random); }
function draw(dt) {
  const body = document.body, live = body.hasAttribute('data-live'), start = body.hasAttribute('data-start'), gain = start ? 1 : .7;
  t += dt * (live ? 1.7 : 1);
  ring = Math.max(0, ring - dt * .55);
  if (show >= 0) { show += dt; if (show > SHOW_S) show = -1; }
  lit += ((start ? (show < 0 || show > P0 + 1.6 ? .42 : 1) : .85) - lit) * Math.min(1, dt * 1.1); // after the opening the field settles calmer
  // The opening: S runs 0..SHOW_S; after it everything sits at its end state
  const S = show < 0 ? SHOW_S : show, asp = w / h, cx = .5 * asp;
  const grow = ease(c01(S / .45)), fall = ease(c01((S - .35) / .6)), land = ease(c01((S - .85) / .5)), spread = out3(c01((S - .8) / 2.4)); // a quicker drop // slow, eased, no bounce
  const dropY = .6 + (1.03 - .6) * fall, dropR = .055 * grow * (1 - .6 * land), dropA = show < 0 ? 0 : 1 - ease(land);
  const sx = 1 + .6 * land, sy = (1 + .15 * fall) * (1 - .45 * land); // it flattens as it lands, once, no wobble
  const R = .05 + spread * 2.9, front = show < 0 ? 0 : (1 - spread) * .9; // how far the liquid has spread from where it landed; its front stands a little higher
  if (show >= 0 && pick === 'dog' && !hound && hpic.complete && hpic.naturalWidth) hound = HOUND();
  const pa = show < 0 ? 0 : env(show, PIC), pin = ease(c01((S - PIC[0]) / (PIC[1] - PIC[0]))), pout = ease(c01((S - PIC[2]) / (PIC[3] - PIC[2])));
  const pm = pick === 'dog' ? hound : glass, L = noise.length, flow = (1 - pin) * .5 + pout;
  // the spyglass forms on the left and holds still; the dog rises out of the ground on the right
  const gfull = h * .9, gsize = gfull, gx = Math.max(w * .22, gfull * .44), gy = h * .5, gc = 1, gs = 0; // the spyglass stays still once it's formed
  const hsize = h * 1.1, hx = Math.min(w * .8, w - hsize * .3), hy = h * .62; // the dog big and faint behind everything
  // while it forms, the ground is drawn toward the picture's side and thins everywhere else; it flows back as it falls apart
  const pcx = (pick === 'dog' ? hx : gx) / w * asp, suck = show < 0 || !pick ? 0 : ease(c01((S - PIC[0] + .2) / 1.1)) * (1 - ease(c01((S - PIC[2] - .2) / 1.1)));
  const d = img.data, breathe = 1 + .04 * Math.sin(t * .3), rr = (1 - ring) * 1.4, dp0 = .5 + .5 * Math.sin(t * .2);
  for (let y = 0, i = 0; y < h; y++) {
    const v = y / h, gv = c01((v - HORIZON) / (1 - HORIZON)), z = 1 / (gv + .1); // gv: 0 at the horizon, 1 at the bottom edge; z: how far away this row is
    const base = breathe * gv ** 1.7 * .95, sand = Math.min(1, gv * 2.4) * .24, dy = (1.03 - v) * 2.3, ddy = (v - dropY) / sy;
    for (let x = 0; x < w; x++, i += 4) {
      const u = x / w, ua = u * asp, c = i >> 2, n = noise[c];
      // sand ripples: bands across the ground, gently bent, drifting toward you
      const us = suck ? pcx + (ua - pcx) * (1 + 1.6 * suck) : ua; // the ground as if pulled toward the picture
      const ph = z * 2.3 + .55 * Math.sin(us * 1.6 + z * .32 + dp0) + t * .32;
      let f = base * (1 - sand + sand * Math.sin(ph));
      if (suck) f *= 1 - .9 * suck * c01(Math.abs(ua - pcx) / (asp * .55)) ** .7;
      if (show >= 0) { // the opening: the liquid fills the ground from where the drop landed, its front a little denser
        const dd = Math.hypot(ua - cx, dy) + .035 * Math.sin(ua * 9 + S * 4.5) * (1 - spread), m = ease(c01((R - dd) / .3));
        f = f * m + front * .32 * Math.exp(-((dd - R + .12) ** 2) * 60) * gv;
        if (dropA) { const q = Math.hypot((ua - cx) / sx, ddy) / dropR; if (q < 1.3) f += dropA * (1.05 - .25 * q) * ease(c01((1.3 - q) / .45)); }
      }
      let sh = 0; // how much of this dot is the picture (it dims less)
      if (pa && pm) { const drip = noise[(x * 131) % L]; let mx, my; // as the picture melts, each column runs down at its own speed
        let ly0;
        if (pick === 'dog') { ly0 = (y - hy) / hsize; const run = ((1 - pin) ** 2 + pout * pout) * (.12 + .5 * drip); mx = ((x - hx) / hsize + flow * .05 * Math.sin(ly0 * 10 + t * 6) + .5) * M + (n - .5) * 4 | 0; my = (ly0 - run + .5) * M + (noise[(c + 11) % L] - .5) * 4 | 0; }
        else { ly0 = (y - gy) / gsize; const lx = (x - gx) / gsize + pout * .05 * Math.sin(ly0 * 10 + t * 6), ly = ly0 - pout * pout * (.12 + .5 * drip); mx = (lx * gc + ly * gs + .5) * M + (n - .5) * 4 | 0; my = (ly * gc - lx * gs + .5) * M + (noise[(c + 11) % L] - .5) * 4 | 0; }
        if (mx >= 0 && my >= 0 && mx < M && my < M) { // built from the bottom up out of what was drawn in, grain by grain; thins as it falls apart
          const built = c01((pin * 1.7 - (.5 - ly0) * .7 - n * .5) / .25), left = 1 - pout * pout;
          f += (sh = built * left * pm[my * M + mx] / 255) * (pick === 'dog' ? .16 + .1 * n : .2 + .12 * n); } } // very faint: a shape in the dots, not a sign
      if (ring) { const q = Math.hypot(ua - cx, dy * .7) - rr; f *= 1 + .35 * ring * Math.exp(-q * q * 90); } // one soft wave per pulse
      if (live) f += .1 * Math.exp(-((u - ((t * .07) % 1.4 - .2)) ** 2) * 600) * gv; // a search is running: a faint band crosses
      const a = f * gain;
      if (a > BAYER[((y & 7) << 3) | (x & 7)] * .62 + n * .38) { // sparse dots are a dark plum and dense ones run to pink; a few are grey
        const k = Math.min(1, Math.max(0, a * 1.15)), q = k * k, tw = (noise[(c * 13 + 5) % noise.length] + t * .04) % 1; // grey-white glints come and go slowly
        const mid = Math.exp(-(((ua - cx) / (asp * .3)) ** 2)) * c01((v - .3) / .15); // the middle under the search box: few, dim grey dots
        if (tw < .035 * (1 - .85 * mid)) { d[i] = d[i + 1] = (105 + 150 * noise[(c * 7 + 3) % noise.length]) * (1 - .45 * mid); d[i + 2] = d[i] + 6; }
        else { d[i] = 56 + 199 * q; d[i + 1] = 34 + 11 * q; d[i + 2] = 44 + 41 * q; }
        if (lit < .99) { const m = lit + (1 - lit) * .3 * Math.min(1, sh * 1.6); d[i] *= m; d[i + 1] *= m; d[i + 2] *= m; }
        d[i + 3] = 255;
      } else if ((noise[(c * 3 + 1) % noise.length] + t * .005) % 1 < .0012) { d[i] = d[i + 1] = 92 * lit; d[i + 2] = 100 * lit; d[i + 3] = 255; } // a rare stray grey dot
      else d[i + 3] = 0;
    }
  }
  g.putImageData(img, 0, 0);
}
function frame(now) {
  requestAnimationFrame(frame);
  if (slow > 3 && now - last < 30) return; // this machine can't draw every frame: every other one, still smooth
  const t1 = performance.now(); draw(last ? Math.min(.1, (now - last) / 1000) : 0); last = now;
  const cost = performance.now() - t1; slow = cost > 14 ? Math.min(10, slow + 1) : Math.max(0, slow - .2);
}
export const pulse = () => { ring = 1; if (STILL.matches && g) draw(0); };
// Hunt's first screen opened: play the drop and one picture once (not for reduced motion)
export function intro(at = 0) { if (STILL.matches) return; show = at; } // the drop alone
export function mount() {
  cv = document.createElement('canvas'); cv.id = 'dither'; cv.setAttribute('aria-hidden', 'true'); document.body.prepend(cv);
  g = cv.getContext('2d'); size();
  addEventListener('resize', () => { size(); if (STILL.matches) draw(0); });
  if (STILL.matches) draw(0); else requestAnimationFrame(frame);
}
