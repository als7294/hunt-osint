// The live panel: a large modal showing Hunt's own browser, which she can click and type in. Used to sign in
// (Settings → Accounts) and when a job reports needs_human ("Instagram wants a quick check…").
// Wire format (collect's hunt/api2/browser.py, the project notes):
//   POST /api/browser/tabs {platform} → {tab}            (skipped when the job event already names a tab)
//   WS   /api/browser/{tab}/ws  (fast path: 0.35 s a click through the reverse proxy, against 2.7 s over SSE)
//        send {type: size, width, height} on open and on resize: the page is sized to the picture box, so x/y are 1:1
//        receive text {type: frame, width, height, url}, then a binary JPEG; send {type: ack} or no next frame comes
//        input on the same socket, the same JSON as POST …/input; close 4403 not allowed, 4404 no such tab
//   fallback when the socket can't open (an old proxy): GET /api/browser/{tab}/stream SSE {data|jpeg, w|width, h|height}
//        and POST /api/browser/{tab}/input, one at a time, in order
//   input: {type: click|move|wheel|key|text|back|reload, x, y, button, deltaX, deltaY, key, text}, x and y in page CSS px
//   POST /api/browser/{tab}/close
import { html, toast } from '../core.js';
import { icon } from '../icons/index.js';
import { A, MOCK, frames, hooks } from '../api.js';
import { NAMES } from '../state.js';

let cur = null; // {dialog, tab, stream, onClose}
const nice = p => NAMES[p] || (p ? p[0].toUpperCase() + p.slice(1) : 'The site');

export async function open({ platform, tab, note, onClose }) {
  if (cur) { if (cur.tab === tab) return; close(); }
  const d = document.createElement('dialog'); d.className = 'live';
  d.innerHTML = html`<div class="live-head"><div><h2>${note ? `${nice(platform)} needs you` : `Sign in to ${nice(platform)}`}</h2>
      <p>${note || 'Sign in here as you normally would. Hunt keeps the sign-in on this computer.'}</p></div>
      <button class="icon-btn" type="button" data-nav="back" aria-label="Back a page">${icon('arrow-left', { size: 20 })}</button><button class="icon-btn" type="button" data-nav="reload" aria-label="Reload the page">${icon('rotate-ccw', { size: 18 })}</button>
      <button class="btn primary" type="button" data-live="done">Done</button><button class="icon-btn" type="button" data-live="done" aria-label="Close">${icon('x', { size: 20 })}</button></div>
    <div class="live-frame" tabindex="-1" aria-label="${nice(platform)} in Hunt’s browser. Click and type here."><img alt=""><textarea class="live-keys" aria-label="Type here" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false"
      style="position:absolute;left:0;top:0;width:2px;height:2px;opacity:0;border:0;padding:0;resize:none;font-size:16px;caret-color:transparent;background:transparent;color:transparent"></textarea><div class="live-wait"><span class="spinner"></span>Opening ${nice(platform)}…</div></div>`.s;
  const from = document.activeElement; // closing puts the keyboard back where she was, not at the top of the page
  d.addEventListener('close', () => setTimeout(() => { // the screen behind may redraw as the panel closes: find the same button again, by what it does and says
    const same = from?.dataset?.act && [...document.querySelectorAll(`[data-act="${from.dataset.act}"]`)].find(e => e.textContent === from.textContent);
    if (!document.querySelector('dialog[open]')) (from?.isConnected && from !== document.body ? from : same || document.getElementById('main'))?.focus({ preventScroll: true }); }, 400));
  document.body.appendChild(d); d.showModal();
  cur = { dialog: d, tab, own: !tab, stream: null, onClose }; // own: the panel opened the tab (a job's paused tab is Hunt's, it stays)
  d.addEventListener('close', () => close());
  d.querySelectorAll('[data-live="done"]').forEach(b => b.addEventListener('click', () => d.close()));
  try { if (!tab) ({ tab } = await A.browserOpen(platform)); }
  catch (e) { d.querySelector('.live-wait').textContent = e.status === 404 ? 'Signing in from here isn’t ready yet.' : `Couldn’t open ${nice(platform)}: ${e.message}`; return; }
  if (cur?.dialog !== d) return;
  cur.tab = tab;
  const img = d.querySelector('img'), frame = d.querySelector('.live-frame'); let size = { width: 1, height: 1 };
  const shown = () => d.querySelector('.live-wait')?.remove();
  let queue = Promise.resolve(), ws = null, blob = ''; // POST inputs go one at a time, in order, or typed letters arrive shuffled
  const out = ev => { if (ws?.readyState === 1) ws.send(JSON.stringify(ev)); else queue = queue.then(() => A.browserInput(tab, ev)).catch(() => {}); };
  // typed text goes in one message per screen refresh, never one per letter; anything else first flushes what's typed
  // so a key never overtakes the letters before it
  let typed = '', flush = 0;
  const sendTyped = () => { flush = 0; if (typed) { const text = typed; typed = ''; out({ type: 'text', text }); } };
  const send = ev => {
    if (ev.type === 'text') { typed += ev.text; flush ||= requestAnimationFrame(sendTyped); return; }
    if (flush) { cancelAnimationFrame(flush); sendTyped(); }
    out(ev);
  };
  const box = () => { const r = frame.getBoundingClientRect(); return { type: 'size', width: Math.max(320, Math.round(r.width)), height: Math.max(240, Math.round(r.height)) }; };
  const sse = () => { cur.stream = frames(tab, f => { size = { width: f.w ?? f.width, height: f.h ?? f.height }; img.src = `data:image/jpeg;base64,${f.data ?? f.jpeg}`; shown(); }); };
  if (MOCK || !('WebSocket' in window)) sse();
  else {
    let opened = false;
    ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/browser/${encodeURIComponent(tab)}/ws`);
    ws.binaryType = 'blob';
    ws.onopen = () => { opened = true; ws.send(JSON.stringify(box())); };
    ws.onmessage = m => {
      if (typeof m.data !== 'string') { if (blob) URL.revokeObjectURL(blob); blob = img.src = URL.createObjectURL(new Blob([m.data], { type: 'image/jpeg' })); shown(); ws.send('{"type":"ack"}'); return; }
      const ev = JSON.parse(m.data);
      if (ev.type === 'frame') size = { width: ev.width, height: ev.height };
      else if (ev.type === 'error') toast(ev.message);
    };
    ws.onclose = e => {
      if (cur?.dialog !== d) return;
      if (!opened) { ws = null; sse(); return; } // the socket can't get through here: the slower picture still works
      if (e.code === 4403 || e.code === 4404) { const w = d.querySelector('.live-wait') || frame.appendChild(Object.assign(document.createElement('div'), { className: 'live-wait' }));
        w.textContent = e.code === 4404 ? 'That page was closed. Close this and try again.' : 'Hunt’s browser can’t be reached from here.'; }
    };
    const resized = () => { if (ws?.readyState === 1) ws.send(JSON.stringify(box())); };
    let t; window.addEventListener('resize', cur.onResize = () => { clearTimeout(t); t = setTimeout(resized, 250); });
    cur.stream = { close: () => { if (blob) URL.revokeObjectURL(blob); ws?.close(); } };
  }
  const at = e => { const r = img.getBoundingClientRect(); return { x: Math.round((e.clientX - r.left) * size.width / r.width), y: Math.round((e.clientY - r.top) * size.height / r.height) }; };
  let lastMove = 0;
  // Typing goes through a real (invisible) text box over the picture, not the picture itself: a phone or iPad keyboard only
  // opens for a text box, and keyboards, paste and password managers deliver text as input events, which a picture never
  // gets. Keys that aren't text (Tab, Enter, Backspace,
  // arrows) and Ctrl/Cmd shortcuts go as key presses; everything typed or pasted goes as text.
  const keys = d.querySelector('.live-keys');
  const typeHere = e => { const r = frame.getBoundingClientRect(); keys.style.left = `${Math.max(0, e.clientX - r.left)}px`; keys.style.top = `${Math.max(0, e.clientY - r.top)}px`; keys.focus({ preventScroll: true }); };
  img.addEventListener('click', e => { typeHere(e); send({ type: 'click', button: 'left', ...at(e) }); });
  img.addEventListener('mousemove', e => { if (Date.now() - lastMove > 80) { lastMove = Date.now(); send({ type: 'move', ...at(e) }); } });
  frame.addEventListener('wheel', e => { e.preventDefault(); send({ type: 'wheel', deltaX: Math.round(e.deltaX), deltaY: Math.round(e.deltaY), ...at(e) }); }, { passive: false });
  d.querySelectorAll('[data-nav]').forEach(b => b.addEventListener('click', () => { send({ type: b.dataset.nav }); keys.focus({ preventScroll: true }); }));
  const SPECIAL = new Set(['Enter', 'Tab', 'Backspace', 'Delete', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End', 'PageUp', 'PageDown']);
  keys.addEventListener('keydown', e => {
    if (e.key === 'Escape' || e.isComposing) return; // Escape closes the panel; an IME finishes its word first
    if (e.ctrlKey || e.metaKey) {
      if (e.key.toLowerCase() === 'v') return; // paste arrives as text (the input event below)
      if (e.key.length === 1) { e.preventDefault(); send({ type: 'key', key: `Control+${e.key.toLowerCase()}` }); } // select all, copy, undo…
      return;
    }
    if (SPECIAL.has(e.key)) { e.preventDefault(); send({ type: 'key', key: (e.shiftKey && e.key === 'Tab' ? 'Shift+' : '') + e.key }); }
    // letters, digits and symbols: left to the text box, sent by the input event (physical and on-screen keyboards alike)
  });
  keys.addEventListener('input', e => {
    if (e.isComposing) return;
    const t = keys.value; keys.value = '';
    if (t) send({ type: 'text', text: t.replace(/\r?\n/g, '') });
    else if (e.inputType === 'deleteContentBackward') send({ type: 'key', key: 'Backspace' }); // an on-screen keyboard's delete
    if (e.inputType === 'insertLineBreak' || /\n/.test(t)) send({ type: 'key', key: 'Enter' });
  });
  keys.addEventListener('compositionend', () => { const t = keys.value; keys.value = ''; if (t) send({ type: 'text', text: t }); });
  frame.addEventListener('mousedown', e => { if (e.target !== img) keys.focus({ preventScroll: true }); });
  keys.focus({ preventScroll: true });
}

function close() {
  if (!cur) return;
  const { dialog, tab, own, stream, onClose, onResize } = cur; cur = null;
  stream?.close(); if (tab && own) A.browserClose(tab).catch(() => {});
  if (onResize) window.removeEventListener('resize', onResize);
  if (dialog.open) dialog.close(); dialog.remove(); onClose?.();
}

export function mount() {
  hooks.needsHuman = ev => { import('./helpqueue.js').then(m => m.add(ev)); }; // onto the Help Hunt list: no pop-up in the middle of her work
}
