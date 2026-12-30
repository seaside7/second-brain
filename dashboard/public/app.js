/* ═══════════════════════════════════════════════════════════════════
   app.js — boot, hash router, UI state, refresh loop, Drawer wiring,
   and the complete ⭐ Today tab. Other tabs are owned by tab-work.js /
   tab-meetings.js / tab-system.js registering on window.Tabs; if a
   module is missing, its panel renders a calm "under construction"
   EmptyState instead of erroring.
   ═══════════════════════════════════════════════════════════════════ */
'use strict';

window.Tabs = window.Tabs || {};

const $id = id => document.getElementById(id);

/* ── Office-safe /samudera mode ──────────────────────────────────────
   The server serves this page (and every /samudera page) with
   window.PSB_MODE='samudera'. Two rules keep it office-safe:
     1. Every fetch carries the X-PSB-Workspace: samudera header, so GET
        endpoints resolve to the Samudera-ONLY data sources and anything
        not Samudera-aware is denied server-side (404 + scope:'samudera').
     2. Personal-harness tabs (Meetings/Hours/System) are hidden.
   The flag is exposed on window so tab modules + chatbox can branch. */
const PSB_SAMUDERA = window.PSB_MODE === 'samudera';
window.PSB_SAMUDERA = PSB_SAMUDERA;

if (PSB_SAMUDERA) {
  const _fetchJSON = U.fetchJSON.bind(U);
  U.fetchJSON = async (url, opts = {}) =>
    _fetchJSON(url, {
      ...opts,
      headers: { ...(opts.headers || {}), 'X-PSB-Workspace': 'samudera' },
    });
}

/* ── UI state: expansion memory (openKeys/closedKeys + sessionStorage) ── */
const UI = {
  openKeys: new Set(),    // keys the user explicitly opened
  closedKeys: new Set(),  // keys the user explicitly closed (beats defaultOpen)

  load() {
    try {
      const raw = JSON.parse(sessionStorage.getItem('psb.open') || '{}');
      UI.openKeys = new Set(raw.o || []);
      UI.closedKeys = new Set(raw.c || []);
    } catch { /* fresh session */ }
  },

  save() {
    try {
      sessionStorage.setItem('psb.open',
        JSON.stringify({ o: [...UI.openKeys], c: [...UI.closedKeys] }));
    } catch { /* storage blocked — expansion just won't persist */ }
  },

  /* Comp._open delegates here: explicit user state wins, else the default */
  isOpen(key, def) {
    if (UI.openKeys.has(key)) return true;
    if (UI.closedKeys.has(key)) return false;
    return !!def;
  },
};
window.UI = UI;

/* record every <details data-key> toggle ('toggle' doesn't bubble → capture) */
document.addEventListener('toggle', e => {
  const el = e.target;
  if (!(el instanceof HTMLDetailsElement) || !el.dataset.key) return;
  if (el.open) { UI.openKeys.add(el.dataset.key); UI.closedKeys.delete(el.dataset.key); }
  else { UI.openKeys.delete(el.dataset.key); UI.closedKeys.add(el.dataset.key); }
  UI.save();
}, true);

/* ── App state ── */
const App = {
  overview: null,
  overviewError: null,
  lastFetched: null,
  progress: null,          // /api/progress — momentum band; null = absent (fetch failed or not yet loaded)
  calendar: null,
  calendarState: 'idle',   // idle | loading | ready | error
  calendarError: null,
  calendarAt: 0,
  activeTab: 'today',
  filter: null,
};

/* focus guard: never re-render a container the user is typing in */
function canRender(container) {
  const a = document.activeElement;
  return !(a && container && container.contains(a) && a.matches('input, textarea, select'));
}

/* ── Router: #today (default) | #chat | #reminders | #news | #finance | #memory | #invoices ── */
/* Tabs switched off for now: hidden from every menu and unreachable by URL, but their code is kept.
   To bring one back, remove it from this list. 'chat' also hides the header Ask button (it only opens Chat). */
const HIDDEN_TABS = ['chat'];
const TAB_NAMES = ['today', 'chat', 'reminders', 'news', 'finance', 'transactions', 'trading', 'fitness', 'arabic', 'content', 'memory', 'invoices', 'coding', 'tasks', 'settings']
  .filter(t => !HIDDEN_TABS.includes(t));

function applyHiddenTabs() {
  HIDDEN_TABS.forEach(t => {
    const b = document.querySelector(`.tab-btn[data-tab="${t}"]`); if (b) b.style.display = 'none';
    const p = $id(`tab-${t}`); if (p) p.style.display = 'none';
  });
  if (HIDDEN_TABS.includes('chat')) { const ask = $id('btn-chat'); if (ask) ask.style.display = 'none'; }
}

/* Restricted accounts (e.g. a family viewer) only get the tabs the server
   lists in /api/session. The server enforces it; this only hides what is closed. */
const PSB_ROLE = { restricted: false, tabs: [], tx_views: [] };
window.PSB_ROLE = PSB_ROLE;

async function loadSession() {
  try {
    const r = await fetch('/api/session', { credentials: 'same-origin' });
    if (r.ok) Object.assign(PSB_ROLE, await r.json());
  } catch (_) { /* owner defaults stay */ }
}

function parseHash() {
  const h = (location.hash || '#today').replace(/^#/, '');
  const [tab, ...rest] = h.split('/');
  let name = TAB_NAMES.includes(tab) ? tab : 'today';
  let filter = rest.join('/') || null;
  if (PSB_ROLE.restricted && !PSB_ROLE.tabs.includes(name)) {
    name = PSB_ROLE.tabs[0] || 'today';
    filter = null;
  }
  return { tab: name, filter };
}

function applyRoute() {
  const { tab, filter } = parseHash();
  App.activeTab = tab;
  App.filter = filter;
  document.querySelectorAll('.tab-btn').forEach(b => {
    const on = b.dataset.tab === tab;
    b.classList.toggle('is-active', on);
    /* role="tab" semantics: exactly one tab is selected. Without this the
       SR announces all 11 tabs as selected at once.
       Roving tabindex: only the active tab is reachable with Tab; arrows
       move between them (WAI-ARIA authoring practices). */
    b.setAttribute('aria-selected', on ? 'true' : 'false');
    b.tabIndex = on ? 0 : -1;
  });
  /* Panels are shown/hidden with .is-active, which is `display: block` /
     `display: none` — and display:none already removes a node from the
     accessibility tree, so no extra [hidden] attribute is needed. */
  document.querySelectorAll('.tab-panel')
    .forEach(p => p.classList.toggle('is-active', p.id === `tab-${tab}`));
  if (window.Mobile) window.Mobile.sync();   // phone shell: title, bottom tabs
  loadActiveTab();
}

function loadActiveTab() {
  if (App.activeTab === 'today') {
    renderHome();
    return;
  }
  const mod = window.Tabs[App.activeTab];
  const panel = $id(`tab-${App.activeTab}`);
  if (mod && typeof mod.load === 'function') {
    try {
      mod.load(App.filter);
    } catch (err) {
      panel.innerHTML = `<div class="load-error">Tab failed to render: ${U.esc(err.message)}</div>`;
    }
  } else {
    panel.innerHTML = Comp.emptyState({
      icon: 'construction',
      title: `${App.activeTab[0].toUpperCase()}${App.activeTab.slice(1)} tab is under construction`,
      hint: 'Its module has not shipped yet — everything else keeps working.',
    });
  }
}

/* ── Refresh loop: AI runs + active tab, every 60s, paused when
   hidden. The old /api/dashboard (overview), /api/progress and
   /api/briefing calls are gone — the hero tiles, momentum band, work
   cards and Pagi/Malam briefing card they fed no longer exist on Home.
   The ai-task list seeds AI.adoptList so rows built with Comp.aiButton
   show the done pill for a completed run after a reload. */
async function refreshOverview(manual = false) {
  if (document.hidden && !manual) return;
  const btn = $id('btn-refresh');
  btn.classList.add('is-busy');
  const [aiRes] = await Promise.allSettled([
    U.fetchJSON('/api/ai-task?list=1'),
  ]);
  if (aiRes.status === 'fulfilled') AI.adoptList(aiRes.value && aiRes.value.runs);
  App.commandQueue = null;
  if (aiRes.status === 'fulfilled') {
    App.lastFetched = new Date();
  } else if (manual) {
    Comp.toast(`Refresh failed: ${aiRes.reason?.message || aiRes.reason}`, false);
  }
  btn.classList.remove('is-busy');
  updateChrome();
  /* Background polls must never clobber a tab the user is reading (e.g.
     mid-story in News). Home is designed for live refresh; every other tab
     reloads only on explicit navigation or a manual Refresh click. */
  if (manual || App.activeTab === 'today') loadActiveTab();
}

/* header date + updated-at */
function updateChrome() {
  const now = new Date();
  $id('app-date').textContent = now.toLocaleDateString('en-GB',
    { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
  $id('app-updated').textContent = App.lastFetched
    ? `updated ${App.lastFetched.toLocaleTimeString('en-GB')}`
    : 'loading…';
}

/* ═══════════════════════════════════════════
   ⭐ TODAY TAB
   ═══════════════════════════════════════════ */

/* project name → fixed categorical slot (never cycled) */
function projCat(project) {
  const p = (project || '').toLowerCase();
  if (p.includes('marketplace')) return 'cat-1';
  if (p.includes('b2c') || p.includes('superapp') || p.includes('super app')) return 'cat-2';
  if (p.includes('pim')) return 'cat-3';
  if (p.includes('seller')) return 'cat-4';
  if (p.includes('ExampleProgram') || p.includes('exampleco')) return 'cat-5';
  if (p.includes('work id')) return 'cat-6';
  if (p.includes('ecom')) return 'cat-7';
  return 'cat-8';
}
window.projCat = projCat;   // Stage 2 tabs reuse the same project→slot map

function skeletonBlock(lines = 3) {
  let out = '<div class="skeleton">';
  const widths = ['', 'w-80', 'w-60'];
  for (let i = 0; i < lines; i++) out += `<div class="skeleton-line ${widths[i % 3]}"></div>`;
  return out + '</div>';
}

function renderHome() {
  const panel = $id('tab-today');
  if (!canRender(panel)) return;
  panel.innerHTML =
    skeletonBlock(2) + skeletonBlock(3) + skeletonBlock(3);
  Promise.all([U.fetchJSON('/api/home'), fitnessHomeCard()])
    .then(([h, fit]) => {
      const el = $id('tab-today');
      if (!el) return;
      App.home = h;
      if (!canRender(el)) return;
      el.innerHTML = [
        fit,
        topTicketsCard(h),
        topNewsCard(h),
      ].join('\n');
    })
    .catch(err => {
      const el = $id('tab-today');
      if (el) el.innerHTML = `<div class="load-error">Could not load Home: ${U.esc(err.message)}</div>`;
    });
}

/* Today's workout on Home (personal view only; a failure never blocks Home) */
async function fitnessHomeCard() {
  if (PSB_SAMUDERA || PSB_ROLE.restricted) return '';
  try {
    const r = await fetch('/api/fitness/today', { credentials: 'same-origin' });
    if (!r.ok) return '';
    const d = await r.json();
    const w = d.workout;
    const icon = '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M6.5 6.5v11M17.5 6.5v11M3.5 9v6M20.5 9v6M6.5 12h11"/></svg>';
    const labels = { scheduled: 'Scheduled', in_progress: 'In Progress', completed: 'Completed', partial: 'Partially Completed', skipped: 'Skipped', rest_day: 'Rest Day' };
    let line, cta = 'Open';
    if (!w) {
      line = `<b>Rest day</b><span class="ft-sub">${U.esc(d.is_training_day ? 'No workout planned' : 'Weekend rest')} · next up: ${U.esc(d.next_name)}</span>`;
    } else {
      const bits = [labels[w.status] || w.status];
      if (['scheduled', 'in_progress'].includes(w.status) && w.scheduled_time) bits.push(`${U.esc(w.scheduled_time)} (${U.esc(d.window)})`);
      if (w.duration_min) bits.push(`${Math.round(w.duration_min)} min`);
      if (d.recovery) bits.push('recovery check');
      line = `<b>${U.esc(w.name || 'Rest Day')}</b><span class="ft-sub">${bits.join(' · ')}</span>`;
      cta = w.status === 'scheduled' ? 'Start workout' : w.status === 'in_progress' ? 'Continue workout' : 'Open';
    }
    return Comp.card({
      key: 'home-fitness', icon, title: 'Workout today',
      count: w ? (labels[w.status] || '') : 'Rest',
      open: true,
      body: `<div class="ft-home-row"><div>${line}</div><a class="ft-btn ft-btn--primary" href="#fitness">${cta}</a></div>`,
    });
  } catch (_) { return ''; }
}

function homeWhen(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) +
    ' · ' + d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
}

/* Top Tickets — up to 3 items per category:
   ⏰ reminders due today/overdue · 🎯 project deadlines from memory ·
   🔨 what I'm currently working on */
function topTicketsCard(h) {
  const remRow = r => `
    <div class="home-row">
      <span class="home-row-text">${U.esc(r.text)}</span>
      <span class="home-when${r.bucket === 'overdue' ? ' is-late' : ''}">${r.bucket === 'overdue' ? 'overdue · ' : ''}${homeWhen(r.due)}</span>
    </div>`;
  const dlRow = d => `
    <div class="home-row">
      <span class="home-row-text">${U.esc(d.text)}</span>
      <span class="home-when">${homeWhen(d.date)}</span>
    </div>`;
  const wkRow = w => `
    <div class="home-row">
      <span class="home-row-text">${U.esc(w.text)}</span>
      ${w.due ? `<span class="home-when">${homeWhen(w.due)}</span>` : ''}
    </div>`;

  const section = (icon, title, items, rowFn, emptyHint, manageHref) => `
    <div class="home-section">
      <div class="home-section-head">
        <span>${icon} ${title}</span>
        ${manageHref && items.length ? `<a class="prep-link" href="${manageHref}">kelola →</a>` : ''}
      </div>
      ${items.length
        ? items.map(rowFn).join('')
        : `<div class="home-empty">${emptyHint}</div>`}
    </div>`;

  return Comp.card({
    key: 'home-top-tickets',
    icon: 'ticket', title: 'Top Tickets',
    count: String((h.reminders.length + h.deadlines.length + h.working_on.length)),
    open: true,
    body:
      section('⏰', 'Reminders', h.reminders, remRow, 'nothing due today', '#reminders') +
      section('🎯', 'Deadlines', h.deadlines, dlRow, 'no dated deadlines in memory') +
      section('🔨', 'Working on', h.working_on, wkRow, "tell the chat what you're working on"),
  });
}

/* Current news — top story per intel category; the full read lives in News */
function topNewsCard(h) {
  const rows = (h.news || []).map(n => `
    <div class="home-row">
      <span class="home-news-cat">${n.icon || '📰'} ${U.esc(n.label)}</span>
      <a class="home-row-text" href="${U.esc(n.url)}" target="_blank" rel="noopener">${U.esc(n.headline)}</a>
      <span class="home-when">${U.esc(n.source || '')}</span>
    </div>`).join('');
  if (!rows) return '';
  return Comp.card({
    key: 'home-top-news',
    icon: 'news', title: 'Current news',
    open: true,
    body: rows + `<p class="row-note"><a href="#news" class="prep-link">Buka News tab untuk full briefing →</a></p>`,
  });
}

/* ── boot ── */
/* The /samudera office-safe view hides personal-finance surfaces:
   reminders + finance. Memory stays visible on both views — ONE shared
   brain; only scope=private entries stay personal-only. */
const SAMUDERA_HIDDEN_TABS = ['reminders', 'finance', 'transactions', 'trading', 'fitness', 'invoices', 'arabic', 'content'];

function applySamuderaMode() {
  const hidden = new Set(SAMUDERA_HIDDEN_TABS);
  document.querySelectorAll('.tab-btn').forEach(b => {
    if (hidden.has(b.dataset.tab)) b.style.display = 'none';
  });
  document.querySelectorAll('.tab-panel').forEach(p => {
    if (hidden.has(p.id.replace('tab-', ''))) p.style.display = 'none';
  });
  const { tab } = parseHash();
  if (hidden.has(tab)) {
    location.hash = '#today';   // parseHash/applyRoute re-run via hashchange
    applyRoute();
  }
}

function applyCombinedMode() {
  /* combined view ships everything — no tabs to hide */
}

/* Restricted account: show only its tabs, drop owner-only chrome. */
function applyRestrictedMode() {
  const allowed = new Set(PSB_ROLE.tabs);
  document.querySelectorAll('.tab-btn').forEach(b => {
    if (!allowed.has(b.dataset.tab)) b.style.display = 'none';
  });
  document.querySelectorAll('.tab-panel').forEach(p => {
    if (!allowed.has(p.id.replace('tab-', ''))) p.style.display = 'none';
  });
  ['quickfind', 'btn-chat', 'btn-notes', 'btn-refresh', 'app-updated'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
  });
  document.body.classList.add('is-restricted');
  const first = PSB_ROLE.tabs[0];
  const { tab } = parseHash();
  if (first && location.hash.replace(/^#/, '').split('/')[0] !== tab) location.hash = `#${tab}`;
}

async function boot() {
  await loadSession();
  if (PSB_ROLE.restricted) applyRestrictedMode();
  else if (PSB_SAMUDERA) applySamuderaMode();
  else applyCombinedMode();
  applyHiddenTabs();
  UI.load();
  Drawer.init();
  updateChrome();

  $id('tab-nav').addEventListener('click', e => {
    const btn = e.target.closest('.tab-btn');
    if (btn) location.hash = `#${btn.dataset.tab}`;
  });

  /* role="tablist" implies arrow-key navigation (WAI-ARIA tabs pattern).
     Only visible tabs take part, so the hidden personal-harness tabs that
     applySamuderaMode/applyCombinedMode remove are skipped. */
  $id('tab-nav').addEventListener('keydown', e => {
    const keys = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 };
    if (!(e.key in keys) && e.key !== 'Home' && e.key !== 'End') return;
    const tabs = [...document.querySelectorAll('.tab-btn')]
      .filter(b => b.offsetParent !== null);
    if (!tabs.length) return;
    const cur = tabs.indexOf(document.activeElement.closest('.tab-btn'));
    e.preventDefault();
    let next;
    if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = tabs.length - 1;
    else next = (cur + keys[e.key] + tabs.length) % tabs.length;
    tabs[next].focus();
    location.hash = `#${tabs[next].dataset.tab}`;
  });

  $id('btn-refresh').addEventListener('click', () => refreshOverview(true));

  /* Sign out: the server destroys the session and clears the cookie, then we go to /login. */
  $id('btn-logout').addEventListener('click', async () => {
    try { await fetch('/api/logout', { method: 'POST', credentials: 'same-origin' }); }
    catch (_) { /* fall through - /logout below clears it server-side too */ }
    location.href = '/login';
  });

  /* ActionBar saves (components.js emits this) → targeted refetch */
  window.addEventListener('psb:ticket-saved', () => refreshOverview(true));

  /* ⏱ Chase (components.js emits this) → refetch: escalations may now
     include the new watchdog item; toast is already handled by the button */
  window.addEventListener('psb:waiting-added', () => refreshOverview(true));

  window.addEventListener('hashchange', applyRoute);
  applyRoute();
  if (PSB_ROLE.restricted) return;   // the owner overview feeds are closed to this account
  refreshOverview(true);
  setInterval(() => refreshOverview(false), 60000);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) refreshOverview(false);
  });
}

boot();
