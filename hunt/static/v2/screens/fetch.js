// Fetch (#/fetch): two big choices. AI Investigator reads their posts against the claim (#/fetch/ai: pick a case or
// paste profile links); MediaPuller just pulls every photo and video as dated stills, no reading (#/tool/media).
import { html, mount, words } from '../core.js';
import { page } from '../shell.js';
import { brand } from '../icons/index.js';

const PICKS = [
  ['#/fetch/ai', 'fp-ai', 'AI Investigator', 'Reads their posts against the claim'],
  ['#/tool/media', 'fp-media', 'MediaPuller', 'Just their photos and videos'],
];

// MediaPuller's art: the sites it pulls from, big, stacked and fading downward; the AI Investigator's: a detective with a spyglass
const SITES = ['instagram', 'tiktok', 'facebook', 'youtube'];  // no X: it reads nothing without a login (MediaPuller's own row says so)
const SPY = html`<svg class="fp-spy" viewBox="0 0 240 240" aria-hidden="true">
  <defs><linearGradient id="spyBody" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#6a5260"/><stop offset="1" stop-color="#2a2430"/></linearGradient>
    <linearGradient id="spyHat" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8a6a7a"/><stop offset="1" stop-color="#3f3340"/></linearGradient>
    <radialGradient id="spyLens" cx=".4" cy=".35" r=".7"><stop offset="0" stop-color="#cfd6e4" stop-opacity=".35"/><stop offset="1" stop-color="#8a93a6" stop-opacity=".12"/></radialGradient></defs>
  <path d="M40 240c4-46 28-74 62-82l18 20 18-20c34 8 58 36 62 82z" fill="url(#spyBody)"/>
  <path d="M102 158l18 46 18-46-18 20z" fill="#0d0b10"/>
  <path d="M96 150c0-10 4-24 6-40h36c2 16 6 30 6 40-8 8-16 12-24 12s-16-4-24-12z" fill="#4a3a45"/>
  <ellipse cx="120" cy="104" rx="64" ry="13" fill="url(#spyHat)"/>
  <path d="M80 102c0-30 10-52 40-52s40 22 40 52c-26 6-54 6-80 0z" fill="url(#spyHat)"/>
  <path d="M80 92c26 6 54 6 80 0v9c-26 6-54 6-80 0z" fill="#ff2d55" opacity=".85"/>
  <path d="M150 196l26-30" stroke="#5a4a55" stroke-width="12" stroke-linecap="round"/>
  <circle cx="190" cy="146" r="30" fill="url(#spyLens)" stroke="#9a8a95" stroke-width="7"/>
  <path d="M176 134a18 18 0 0 1 16-6" stroke="#fff" stroke-opacity=".7" stroke-width="4" stroke-linecap="round" fill="none"/></svg>`;

export async function render({ stale }) {
  if (stale()) return;
  mount(page(html`<section class="fetch-pick">
    <h1 class="title fp-title">Fetch<em>.</em></h1><p class="fp-sub">Pick how Hunt brings in their posts.</p>
    <div class="fp-row">${PICKS.map(([href, kind, name, line]) => html`<a class="fp-card ${kind}" href="${href}">
      <span class="fp-art" aria-hidden="true">${kind === 'fp-media' ? html`${SITES.map((k, i) => html`<i style="--i:${i}">${brand(k, { size: 64 })}</i>`)}` : SPY}</span>
      <b>${name}</b><span class="fp-line">${line}</span></a>`)}</div></section>`));
}
