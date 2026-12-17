// The assistant: an orb on every screen. She talks, types or drops files; Hunt answers aloud and moves the app
// (hunt/api2/assistant.py). Hearing, thinking and speaking all happen on her model computer; with none set, typing
// still works and the mic says why it can't. Mounted once by main.js.
import { $, actions, api, html, toast } from '../core.js';
import { icon } from '../icons/index.js';
import * as who from '../screens/who.js';

const RATE = 16000, QUIET = 1300, GIVE_UP = 7000; // Hz whisper wants; ms of silence that ends a sentence; ms with no speech at all
const GO = /^(?:ok(?:ay)?[, ]+)?(?:go|go ahead|investigate|search|run it|start|do it|find (?:them|him|her))[.! ]*$/i;
const TEXTY = /\.(txt|md|csv|vcf|json)$/i;
const S = { open: false, mode: 'idle', log: [], voice: null, mute: false, talk: false, pics: null };
try { S.mute = localStorage.getItem('hunt-assistant-mute') === '1'; } catch { /* private window */ }
let rec, stream, ctx, audio, drags = 0;

const slug = () => { const p = location.hash.replace(/^#\/?/, '').split('/'); return p[0] === 'case' && p[1] ? decodeURIComponent(p[1]) : null; };
const go = hash => { if (location.hash === hash) window.dispatchEvent(new HashChangeEvent('hashchange')); else location.hash = hash; };
const SHOW = { photos: 'reel', accounts: 'check', records: 'people', report: 'report', live: 'check' };

function paint() {
  const orb = $('#va-orb'), panel = $('#va-panel'); if (!orb) return;
  orb.dataset.mode = S.mode; panel.hidden = !S.open;
  orb.innerHTML = icon(S.voice === false ? 'keyboard' : 'mic', { size: 24 }).s;
  orb.setAttribute('aria-label', S.mode === 'listening' ? 'Stop listening' : S.voice === false ? 'Type to Hunt' : 'Talk to Hunt');
  if (!S.open) return;
  const hint = S.mode === 'listening' ? 'Listening…' : S.mode === 'thinking' ? 'Thinking…' : S.mode === 'speaking' ? 'Tap the orb to interrupt'
    : S.voice === false ? 'Voice is off: no model computer is set. Typing works.' : 'Tap the orb to talk, type, or drop files anywhere';
  panel.innerHTML = html`<div class="va-log" aria-live="polite">${S.log.map(m => m.who === 'me' ? html`<div class="va-me">${m.text}</div>`
      : html`<div class="va-hunt ${m.err ? 'err' : ''}">${m.text}</div>${m.facts?.length ? html`<div class="va-facts">${m.facts.map(f => f.url
        ? html`<a href="${f.url}" target="_blank" rel="noopener noreferrer" title="${f.text}">${f.source || f.id}</a>` : html`<span title="${f.text}">${f.source || f.id}</span>`)}</div>` : ''}`)}
      ${S.pics ? html`<div class="va-pics">${S.pics.map(p => html`<a href="${p.url}" target="_blank" rel="noopener noreferrer" title="${p.text}"><img src="${p.url}" alt="${p.text}" loading="lazy" style="${p.blur ? 'filter:blur(10px)' : ''}"></a>`)}</div>` : ''}</div>
    <div class="va-hint">${hint}</div>
    <form class="va-row" data-va-form><input name="q" placeholder="Ask Hunt, or describe someone" maxlength="600" autocomplete="off" aria-label="Message Hunt">
      <button type="button" class="va-btn ${S.mute ? '' : 'on'}" data-act="va-mute" aria-pressed="${String(!S.mute)}" title="${S.mute ? 'Spoken replies are off' : 'Spoken replies are on'}">${icon('volume-2', { size: 17 })}</button>
      <button type="submit" class="va-btn on" aria-label="Send">${icon('send', { size: 16 })}</button></form>`.s;
  const log = $('.va-log', panel); log.scrollTop = log.scrollHeight;
}
const set = mode => { S.mode = mode; paint(); };
const say = (text, more = {}) => { S.log.push({ who: 'hunt', text, ...more }); paint(); };

// --- hearing: record until she pauses, then a 16 kHz mono WAV to the model computer ----------------------------------
function wav(samples) {
  const v = new DataView(new ArrayBuffer(44 + samples.length * 2)), str = (at, s) => [...s].forEach((c, i) => v.setUint8(at + i, c.charCodeAt(0)));
  str(0, 'RIFF'); v.setUint32(4, 36 + samples.length * 2, true); str(8, 'WAVEfmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, RATE, true); v.setUint32(28, RATE * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); str(36, 'data'); v.setUint32(40, samples.length * 2, true);
  samples.forEach((x, i) => v.setInt16(44 + i * 2, Math.max(-1, Math.min(1, x)) * 0x7fff, true));
  let bin = ''; const bytes = new Uint8Array(v.buffer);
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}
async function toWav(blob) { // whatever the browser recorded (webm, mp4) → what whisper reads
  const heard = await ctx.decodeAudioData(await blob.arrayBuffer());
  const off = new OfflineAudioContext(1, Math.ceil(heard.duration * RATE), RATE), src = off.createBufferSource();
  src.buffer = heard; src.connect(off.destination); src.start();
  return wav((await off.startRendering()).getChannelData(0));
}
async function listen() {
  if (S.voice === false) { S.open = true; paint(); return toast('Voice needs the model computer. Typing works.'); }
  stopSpeaking();
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
  catch { S.talk = false; S.open = true; paint(); $('#va-panel input')?.focus(); return toast('Hunt can’t hear you: allow the microphone for this page. Typing works.'); }
  ctx ||= new AudioContext(); await ctx.resume();
  const meter = ctx.createAnalyser(), buf = new Uint8Array(meter.fftSize = 512), chunks = [], began = Date.now();
  ctx.createMediaStreamSource(stream).connect(meter);
  rec = new MediaRecorder(stream); rec.ondataavailable = e => chunks.push(e.data);
  let spoke = 0, quiet = Date.now();
  const watch = setInterval(() => {
    meter.getByteTimeDomainData(buf);
    const level = Math.sqrt(buf.reduce((a, b) => a + (b - 128) ** 2, 0) / buf.length) / 128;
    $('#va-orb').style.setProperty('--va-level', Math.min(1, level * 6).toFixed(2));
    if (level > .035) { spoke ||= Date.now(); quiet = Date.now(); }
    if (spoke ? Date.now() - quiet > QUIET : Date.now() - began > GIVE_UP) rec.stop();
    if (Date.now() - began > 55000) rec.stop(); // the server takes a minute at most
  }, 60);
  rec.onstop = async () => {
    clearInterval(watch); stream.getTracks().forEach(t => t.stop()); rec = null;
    if (!spoke || !S.talk) { S.talk = false; if (S.mode === 'listening') set('idle'); return; } // she said nothing, tapped to stop, or typed instead
    set('thinking');
    try {
      const { text } = await api('/api2/assistant/listen', { method: 'POST', body: { wav: await toWav(new Blob(chunks, { type: chunks[0]?.type })) } });
      if (text) await send(text); else { S.talk = false; set('idle'); }
    } catch (e) { S.talk = false; say(e.message, { err: true }); set('idle'); }
  };
  rec.start(); S.open = true; set('listening');
}

// --- speaking ---------------------------------------------------------------------------------------------------------
function stopSpeaking() { if (audio) { audio.pause(); audio = null; } }
async function speak(text) {
  if (S.mute || S.voice === false) return;
  try {
    const r = await fetch('/api2/assistant/speak', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }) });
    if (!r.ok) return;
    audio = new Audio(URL.createObjectURL(await r.blob())); set('speaking');
    await new Promise(done => { audio.onended = audio.onpause = audio.onerror = done; audio.play().catch(done); });
  } catch { /* the answer is on screen */ }
}

// --- one turn ---------------------------------------------------------------------------------------------------------
async function send(text) {
  text = text.trim(); if (!text) return;
  S.open = true; S.pics = null; S.log.push({ who: 'me', text }); set('thinking');
  let reply, facts;
  try {
    if (!slug() && $('#ask-go') && GO.test(text)) { // "go": Investigate, if the Ask screen has what it needs
      const ready = $('#ask-go').getAttribute('aria-disabled') !== 'true';
      reply = ready ? 'Searching now.' : 'Not yet: tell me who to look for first.';
      if (ready) actions['ask-go']();
    } else {
      const r = await api('/api2/assistant', { method: 'POST', body: { text, slug: slug() } });
      reply = r.say;
      if (r.intent === 'search') { who.prefill(r.description); go('#/'); }
      if (r.intent === 'open') go(`#/case/${encodeURIComponent(r.slug)}`);
      if (r.intent === 'show') {
        go(`#/case/${encodeURIComponent(slug())}/${SHOW[r.show]}`);
        if (r.show === 'photos') {
          const f = await api(`/api/cases/${encodeURIComponent(slug())}/flags`);
          S.pics = f.evidence.filter(e => e.media).slice(0, 12).map(e => ({ url: e.media.url, blur: e.media.blur, text: e.text || e.caption || '' }));
          if (!S.pics.length) { S.pics = null; reply = 'There are no saved photos or videos in this case yet.'; }
        }
      }
      facts = r.facts;
    }
    say(reply, { facts }); await speak(reply);
  } catch (e) { S.talk = false; say(e.message, { err: true }); }
  set('idle');
  if (S.talk) listen(); // back and forth: her turn again, until she taps the orb or says nothing
}

// --- files ------------------------------------------------------------------------------------------------------------
async function drop(files) {
  S.open = true;
  const at = slug();
  try {
    if (at) {
      const form = new FormData(); files.forEach(f => form.append('files[]', f));
      S.log.push({ who: 'me', text: files.length === 1 ? files[0].name : `${files.length} files` }); set('thinking');
      const { added } = await api(`/api/cases/${encodeURIComponent(at)}/media`, { method: 'POST', form });
      const done = `Filed ${added} ${added === 1 ? 'file' : 'files'} in this case.`; say(done); set('idle'); return speak(done).then(() => set('idle'));
    }
    const texts = files.filter(f => TEXTY.test(f.name) && f.size < 200000);
    if (texts.length) return send((await Promise.all(texts.map(f => f.text()))).join(', ').replace(/\s+/g, ' ').slice(0, 600));
    say('Open a case first, then drop photos, videos or saved posts and I’ll file them in it. A text file with someone’s details works here.');
  } catch (e) { say(e.message, { err: true }); set('idle'); }
}

Object.assign(actions, {
  'va-orb': () => {
    if (S.mode === 'speaking') { stopSpeaking(); return; }
    if (S.mode === 'listening') { S.talk = false; rec?.stop(); return; }
    if (S.mode === 'thinking') return;
    if (S.voice === false) { S.open = !S.open; paint(); if (S.open) $('#va-panel input')?.focus(); return; }
    S.talk = true; listen();
  },
  'va-mute': () => { S.mute = !S.mute; if (S.mute) stopSpeaking(); try { localStorage.setItem('hunt-assistant-mute', S.mute ? '1' : '0'); } catch { /* private window */ } paint(); },
});

// Dictation for Hunt's search box (the mic beside the Hunt button): record until she stops talking, then the PC's whisper
// writes it down (the same /listen the assistant uses). Returns the words, '' if she said nothing.
export async function dictate(btn) {
  let stream; try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
  catch { toast('Hunt can’t hear you: allow the microphone for this page.'); return ''; }
  ctx ||= new AudioContext(); await ctx.resume();
  const meter = ctx.createAnalyser(), buf = new Uint8Array(meter.fftSize = 512), chunks = [], began = Date.now();
  ctx.createMediaStreamSource(stream).connect(meter);
  const r = new MediaRecorder(stream); r.ondataavailable = e => chunks.push(e.data);
  let spoke = 0, quiet = Date.now();
  const done = new Promise(ok => { r.onstop = ok; });
  const watch = setInterval(() => {
    meter.getByteTimeDomainData(buf); const level = Math.sqrt(buf.reduce((a, b) => a + (b - 128) ** 2, 0) / buf.length) / 128;
    btn?.style.setProperty('--level', Math.min(1, level * 6).toFixed(2));
    if (level > .035) { spoke ||= Date.now(); quiet = Date.now(); }
    if ((spoke ? Date.now() - quiet > QUIET : Date.now() - began > GIVE_UP) || Date.now() - began > 55000 || btn?.dataset.stop) r.stop();
  }, 60);
  r.start(); await done; clearInterval(watch); stream.getTracks().forEach(t => t.stop());
  if (!spoke) return '';
  const { text } = await api('/api2/assistant/listen', { method: 'POST', body: { wav: await toWav(new Blob(chunks, { type: chunks[0]?.type })) } });
  return (text || '').trim();
}
export function mount() {
  document.body.insertAdjacentHTML('beforeend', html`<div id="va-panel" class="va-panel" hidden></div>
    <button id="va-orb" class="va-orb" data-act="va-orb" data-mode="idle" title="Talk to Hunt (Esc closes)">${icon('mic', { size: 24 })}</button>
    <div id="va-drop" class="va-drop" hidden>Drop to give it to Hunt</div>`.s);
  document.addEventListener('submit', e => { if (!e.target.matches('[data-va-form]')) return; e.preventDefault(); const q = e.target.q.value; e.target.q.value = ''; S.talk = false; rec?.stop(); send(q); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && S.open) { S.talk = false; rec?.stop(); stopSpeaking(); S.open = false; paint(); } });
  const files = e => [...(e.dataTransfer?.types || [])].includes('Files');
  window.addEventListener('dragenter', e => { if (files(e)) { drags++; $('#va-drop').hidden = false; } });
  window.addEventListener('dragleave', e => { if (files(e) && --drags <= 0) { drags = 0; $('#va-drop').hidden = true; } });
  window.addEventListener('dragover', e => { if (files(e)) e.preventDefault(); });
  window.addEventListener('drop', e => { if (!files(e)) return; e.preventDefault(); drags = 0; $('#va-drop').hidden = true; drop([...e.dataTransfer.files]); });
  api('/api2/assistant').then(r => { S.voice = r.voice; paint(); }).catch(() => {}); // also wakes the model there
  paint();
}
