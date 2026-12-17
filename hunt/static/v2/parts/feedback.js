// Beta helper on every screen: "Something's off" (POST /api/feedback {screen, note, case}). The "What's new" card
// that used to open after an update is gone; whatsnew.json is still shipped but nothing reads it.
import { $, actions, busy, html, toast } from '../core.js';
import { icon } from '../icons/index.js';
import { A } from '../api.js';

const slug = () => { const p = location.hash.replace(/^#\/?/, '').split('/'); return p[0] === 'case' && p[1] ? decodeURIComponent(p[1]) : null; };
const screen = () => { const p = location.hash.replace(/^#\/?/, '').split('/'); return p[0] === 'case' ? (p[2] || 'reel') : p[0] || 'who'; };

export function mount() {
  document.body.insertAdjacentHTML('beforeend', html`<button class="fb-btn" type="button" data-act="fb-open" aria-label="Something’s off? Tell the owner" title="Something’s off? Tell the owner">${icon('message-circle', { size: 20 })}</button>
    <div class="fb-pop card" id="fb-pop" hidden><form id="fb-form"><label class="field"><span>What’s off on this screen?</span><textarea name="note" rows="3" required placeholder="The button did nothing, this looks wrong…"></textarea></label>
    <div class="go-row"><button class="btn" type="button" data-act="fb-open">Cancel</button><button class="btn primary" type="submit">Send</button></div></form></div>`.s);
  $('#fb-form').addEventListener('submit', e => {
    e.preventDefault(); const f = e.target;
    busy(f.querySelector('[type=submit]'), async () => { await A.feedback({ screen: screen(), note: f.note.value.trim(), case: slug() }); f.reset(); $('#fb-pop').hidden = true; toast('Thanks, sent to the owner.'); }, 'Sending…');
  });
}

Object.assign(actions, {
  'fb-open': () => { const p = $('#fb-pop'); p.hidden = !p.hidden; if (!p.hidden) p.querySelector('textarea').focus(); },
});
