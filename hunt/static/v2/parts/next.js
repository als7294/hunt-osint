// The AI detective's side of a case (the detective branch, GET /api/cases/{slug}/next): one calm note on what Hunt
// thinks next, and the moves it ran as plain lines. No chat: the investigator reads it and carries on.
import { html } from '../core.js';
import { icon } from '../icons/index.js';
import { many } from '../state.js';

// The detective's moves as plain lines under the searching panel: what it ran and what each turned up
export const moveLine = m => html`<li class="${m.status || ''}">${m.status === 'running' ? html`<span class="spinner"></span>` : icon(m.status === 'skipped' ? 'x' : 'check', { size: 15 })}<span>${m.text}${m.found ? ` · ${many(m.found, 'new lead')}` : ''}${m.why ? html` <span class="why">(${m.why})</span>` : ''}</span></li>`;
// What Hunt thinks next. With the detective's brief: one page of who fits, who was ruled out and why, what isn't known and
// the next move, every line describe-only as the server wrote it. Without it, the one calm note. Nothing from the
// server (404, no pass yet): nothing shows.
const ACTION = { search: 'Search', likers: 'Open the likes on', stop: 'Stop', paste: 'Check the people-search sites below' };
const acct = x => x.url ? html`<a href="${x.url}" target="_blank" rel="noopener noreferrer">${x.account}</a>` : x.account;
const done = n => (n.moves || []).length ? html`<details><summary>What Hunt did (${n.moves.length})</summary><ul class="moves">${n.moves.map(moveLine)}</ul></details>` : '';
// Leads from their posts (circle's post reader): names, places, employers and events their confirmed accounts mention,
// each with where and how often, and what Hunt is doing with it; a line opens to the posts. Shape: brief.leads
// [{id, text, kind, platforms, posts, post_urls, status: waiting|checking|done|nothing, moves: [{text, status, found}]}],
// ranked by the server; the job's {type: 'lead', id, status, found} moves a line live (screens/check.js).
const STATUS = { waiting: 'next', checking: 'checking', done: 'checked', nothing: 'nothing new from it' };
const where = l => [(l.platforms || []).length ? `on ${(l.platforms || []).join(' and ')}` : '', l.posts ? `${l.posts} post${l.posts === 1 ? '' : 's'}` : ''].filter(Boolean).join(', ');
export const leadLine = l => html`<details class="lead" data-lead="${l.id ?? l.text}"><summary><b>${l.text}</b>${where(l) ? `: ${where(l)}` : ''}${l.status ? html` <span class="lead-st ${l.status}">→ ${STATUS[l.status] || l.status}${l.found ? `, ${many(l.found, 'new lead')}` : ''}</span>` : ''}</summary>
  ${(l.moves || []).length ? html`<ul class="moves">${l.moves.map(moveLine)}</ul>` : ''}
  ${(l.post_urls || []).length ? html`<ul>${l.post_urls.map(u => html`<li><a href="${u}" target="_blank" rel="noopener noreferrer">${u.replace(/^https?:\/\/(www\.)?/, '').slice(0, 70)}</a></li>`)}</ul>` : html`<p class="muted">The posts aren’t listed for this one.</p>`}</details>`;
const leads = b => (b?.leads || []).length ? html`<div class="brief-leads"><h4>Leads from their posts</h4>${b.leads.slice(0, 6).map(leadLine)}
  ${b.leads.length > 6 ? html`<p class="muted">and ${b.leads.length - 6} more</p>` : ''}</div>` : '';
// Family in their posts (circle's postleads.family): people a post or comment names with a family word, or who share the
// surname. Shape: brief.family [{who, relation, confidence: high|medium|low, evidence: [{quote, url}]}], surest first. Each
// stays "possible": a line opens to the words and the post they came from.
const SURE = { high: 'said more than once', medium: 'said once', low: 'surname only' };
const famLine = f => html`<details class="lead"><summary><b>${f.who}</b>: possible ${f.relation}${SURE[f.confidence] && !/surname/.test(f.relation) ? html` <span class="lead-st">· ${SURE[f.confidence]}</span>` : ''}</summary>
  <ul>${(f.evidence || []).map(e => html`<li>“${e.quote}” ${e.url ? html`<a href="${e.url}" target="_blank" rel="noopener noreferrer">post</a>` : ''}</li>`)}</ul></details>`;
const family = b => (b?.family || []).length ? html`<div class="brief-leads"><h4>Family in their posts</h4>${b.family.slice(0, 6).map(famLine)}
  ${b.family.length > 6 ? html`<p class="muted">and ${b.family.length - 6} more</p>` : ''}</div>` : '';

export const nextCard = n => {
  const b = n?.brief;
  if (b && (b.who || (b.fits || []).length || (b.ruled_out || []).length)) {
    const L = v => Array.isArray(v) ? v : [], go = L(b.next)[0];
    return html`<div class="next-note brief card"><p class="brief-who">${b.who || 'What Hunt has so far'}</p>
      <div class="brief-cols">
        ${L(b.fits).length ? html`<div><h4>${icon('check', { size: 16 })} Fits</h4><ul>${L(b.fits).map(x => html`<li><b>${acct(x)}</b> ${x.why}</li>`)}</ul></div>` : ''}
        ${L(b.ruled_out).length ? html`<div class="out"><h4>${icon('x', { size: 16 })} Ruled out</h4><ul>${L(b.ruled_out).map(x => html`<li><b>${acct(x)}</b> ${x.why}</li>`)}</ul></div>` : ''}
      </div>
      ${leads(b)}
      ${family(b)}
      ${L(b.unknown).length ? html`<div class="brief-unknown"><h4>Not known yet</h4><ul>${L(b.unknown).map(u => html`<li>${u}</li>`)}</ul></div>` : ''}
      ${go ? html`<p class="brief-next"><b>Next</b> ${go.action === 'stop' ? 'Stop here' : go.action === 'paste' ? ACTION.paste : `${ACTION[go.action] || go.action} ${go.value || ''}`.trim()}${go.why ? html` <span class="muted">· ${go.why}</span>` : ''}</p>` : n.note ? html`<p class="brief-next"><b>Next</b> ${n.note}</p>` : ''}
      ${done(n)}</div>`;
  }
  return n?.note ? html`<div class="next-note card"><p><b>What Hunt thinks next</b> ${n.note}</p>${done(n)}</div>` : '';
};
