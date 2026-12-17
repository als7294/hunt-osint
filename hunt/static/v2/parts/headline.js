// The headline on Hunt's first screen comes together out of the same dots as everything else on it. The real words
// are laid out (so nothing moves) but hidden; a small canvas over them draws the same words as dots that lock in from
// left to right, sparse at first and then solid; at the end the canvas fades out as the real words fade in.
// form(h1, { start, end }): ms after the call at which the dots begin and the words are fully there.
const CELL = 3, PAD = 12, STILL = matchMedia('(prefers-reduced-motion: reduce)');
const BAYER = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5].map(v => (v + .5) / 16);

export async function form(h1, { start = 200, end = 1420 } = {}) {
  if (!h1 || STILL.matches) return;
  h1.classList.add('forming'); const t0 = performance.now(), done = () => h1.classList.remove('forming');
  try { await document.fonts.load(getComputedStyle(h1).font); } catch { /* the fallback face forms instead */ }
  const box = h1.getBoundingClientRect(); if (!box.width || !h1.isConnected) return done();
  const W = Math.ceil((box.width + PAD * 2) / CELL), H = Math.ceil((box.height + PAD * 2) / CELL), cs = getComputedStyle(h1);
  // the words at full size where they sit, each in its own colour, then shrunk to one value per dot
  const big = Object.assign(document.createElement('canvas'), { width: W * CELL, height: H * CELL }), bx = big.getContext('2d');
  bx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`; bx.textBaseline = 'alphabetic';
  for (const el of h1.querySelectorAll('span, em')) { const r = el.getBoundingClientRect(); bx.fillStyle = getComputedStyle(el).color; bx.fillText(el.textContent, r.left - box.left + PAD, r.top - box.top + PAD + bx.measureText(el.textContent).fontBoundingBoxAscent); }
  const small = Object.assign(document.createElement('canvas'), { width: W, height: H }), sx = small.getContext('2d', { willReadFrequently: true });
  sx.drawImage(big, 0, 0, W, H); const src = sx.getImageData(0, 0, W, H).data;
  const cv = Object.assign(document.createElement('canvas'), { width: W, height: H }), g = cv.getContext('2d'), out = g.createImageData(W, H), d = out.data, noise = Float32Array.from({ length: W * H }, Math.random);
  cv.setAttribute('aria-hidden', 'true'); cv.style.cssText = `left:${-PAD}px;top:${-PAD}px;width:${W * CELL}px;height:${H * CELL}px`; h1.append(cv);
  let last = 0;
  (function frame(now) {
    if (!cv.isConnected) return;
    const p = Math.min(1, Math.max(0, (now - t0 - start) / Math.max(1, end - 280 - start)));
    if (now - last > 32) { last = now;
      for (let i = 0, j = 0; i < W * H; i++, j += 4) { const a = src[j + 3] / 255, x = i % W, y = i / W | 0;
        if (a > .08 && noise[i] < p * 1.5 - x / W * .5) { // this dot has locked in: dotty early, solid by the end
          const on = a * (.45 + .75 * p) > BAYER[(y & 3) << 2 | (x & 3)] * .95; d[j] = src[j]; d[j + 1] = src[j + 1]; d[j + 2] = src[j + 2]; d[j + 3] = on ? 255 : 0; }
        else if (Math.random() < (a > .08 ? .1 : .012) * (1 - p)) { d[j] = d[j + 1] = 150; d[j + 2] = 158; d[j + 3] = 255; } // not yet: loose dots, thicker where a word will be
        else d[j + 3] = 0; }
      g.putImageData(out, 0, 0); }
    if (p < 1) return requestAnimationFrame(frame);
    done(); cv.style.opacity = '0'; setTimeout(() => cv.remove(), 320); // the real words take over
  })(performance.now());
}
