/* ═══════════════════════════════════════════════════════════════════
   mobile.js - phone app shell (<= 700px). Desktop is untouched.

   Replaces the desktop sidebar on phones with:
     - a large-title top app bar (search / ask / refresh)
     - a bottom tab bar: 4 pinned sections + "More"
     - a "More" bottom sheet: launcher grid of every section, plus Notes,
       Sign out and "Edit bottom tabs"
   It reuses the existing #tab-nav buttons (labels, icons, visibility rules for
   restricted / samudera users) and the existing hash router, so no tab code
   changes. app.js calls Mobile.sync() after every route change.
   ═══════════════════════════════════════════════════════════════════ */
(() => {
  'use strict';

  const mq = window.matchMedia('(max-width: 700px)');
  const PIN_KEY = 'psb.m.pins';
  const DEFAULT_PINS = ['today', 'reminders', 'transactions', 'fitness'];
  const MAX_PINS = 4;
  /* categorical hue per section for the launcher tiles (--cat-1..8) */
  const HUE = { today: 1, chat: 2, reminders: 3, news: 4, finance: 5, transactions: 6, trading: 7, fitness: 2,
    memory: 5, invoices: 3, coding: 1, tasks: 8, settings: 4 };

  const svg = p => `<svg class="m-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${p}</svg>`;
  const I = {
    search: svg('<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5 21 21"/>'),
    ask: svg('<path d="M21 12a8 8 0 0 1-8 8H7l-4 3V12a8 8 0 0 1 8-8h2a8 8 0 0 1 8 8Z"/>'),
    refresh: svg('<path d="M20 12a8 8 0 1 1-2.6-5.9"/><path d="M20 4v4.5h-4.5"/>'),
    more: svg('<rect x="4" y="4" width="6.5" height="6.5" rx="1.8"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.8"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.8"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.8"/>'),
    notes: svg('<path d="M5 3.5h14v17l-2.3-1.6-2.4 1.6-2.3-1.6L9.7 20.5 7.3 18.9 5 20.5Z"/><path d="M9 8.5h6M9 12h4"/>'),
    logout: svg('<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="M16 17l5-5-5-5"/><path d="M21 12H9"/>'),
    edit: svg('<path d="M4 20h4L19 9a2.1 2.1 0 0 0-3-3L5 17Z"/><path d="M14.5 7.5 17 10"/>'),
    check: svg('<path d="M4.5 12.5 9.5 17.5 19.5 6.5"/>'),
  };

  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  let built = false, editing = false, full = false, lastTab = null, top, bar, sheetRoot;

  /* sections the current user may see (app.js hides the others with display:none) */
  function available() {
    return [...document.querySelectorAll('#tab-nav .tab-btn')]
      .filter(b => b.style.display !== 'none')
      .map(b => ({
        id: b.dataset.tab,
        label: (b.querySelector('.tab-label') || b).textContent.trim(),
        icon: (b.querySelector('svg') || { outerHTML: '' }).outerHTML.replace('class="ico"', 'class="m-ico"'),
        alert: b.classList.contains('has-alert'),
      }));
  }

  function pinned(avail) {
    let p = null;
    try { p = JSON.parse(localStorage.getItem(PIN_KEY) || 'null'); } catch (_) { /* ignore */ }
    const stored = Array.isArray(p);
    p = (stored ? p : DEFAULT_PINS).filter(id => avail.some(t => t.id === id));
    if (!stored || p.length < 2) {                       // nothing usable stored (or tabs vanished): top up
      for (const t of avail) { if (p.length >= MAX_PINS) break; if (!p.includes(t.id)) p.push(t.id); }
    }
    /* keep the same left-to-right order as the sections themselves so the bar never reshuffles */
    return avail.map(t => t.id).filter(id => p.includes(id)).slice(0, MAX_PINS);
  }

  const currentTab = avail => {
    const t = (location.hash || '#today').replace(/^#/, '').split('/')[0];
    return avail.some(a => a.id === t) ? t : (avail[0] || { id: 'today' }).id;
  };

  function build() {
    built = true;
    top = document.createElement('header');
    top.className = 'm-top';
    top.innerHTML = `<div class="m-top-text"><h1 id="m-title"></h1><span id="m-sub"></span></div>
      <div class="m-top-actions">
        <button class="m-act" data-m="search" aria-label="Search">${I.search}</button>
        <button class="m-act" data-m="ask" aria-label="Ask the Second Brain">${I.ask}</button>
        <button class="m-act" data-m="refresh" aria-label="Refresh">${I.refresh}</button>
        <button class="m-act" data-m="logout" aria-label="Sign out" hidden>${I.logout}</button>
      </div>`;
    document.body.insertBefore(top, document.body.firstChild);
    const qi = $('#quickfind-input'); if (qi) qi.placeholder = 'Search tickets and transactions';   // the desktop hint is too long for a phone

    bar = document.createElement('nav');
    bar.className = 'm-bar';
    bar.setAttribute('aria-label', 'Main navigation');
    document.body.appendChild(bar);

    sheetRoot = document.createElement('div');
    sheetRoot.className = 'm-sheet-root';
    document.body.appendChild(sheetRoot);

    top.addEventListener('click', onTop);
    bar.addEventListener('click', e => { if (e.target.closest('[data-m="more"]')) openMore(); });
    sheetRoot.addEventListener('click', onSheet);

    /* close the search box when tapping away / pressing Escape */
    document.addEventListener('click', e => {
      if (document.body.classList.contains('m-search') && !e.target.closest('.quickfind') && !e.target.closest('[data-m="search"]')) closeSearch();
    });
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape') { closeSearch(); closeSheet(); }
    });
    /* hide the tab bar while the on-screen keyboard is up (it would float over the input) */
    document.addEventListener('focusin', e => {
      if (e.target.matches('input:not([type=checkbox]):not([type=radio]):not([type=button]), textarea, select')) document.body.classList.add('m-kb');
    });
    document.addEventListener('focusout', () => setTimeout(() => {
      const a = document.activeElement;
      if (!a || !a.matches('input:not([type=checkbox]):not([type=radio]), textarea, select')) document.body.classList.remove('m-kb');
    }, 120));
  }

  /* ── top app bar actions ── */
  function onTop(e) {
    const b = e.target.closest('[data-m]'); if (!b) return;
    const a = b.dataset.m;
    if (a === 'search') {
      document.body.classList.add('m-search');
      const i = $('#quickfind-input'); if (i) setTimeout(() => i.focus(), 30);
    } else if (a === 'ask') { const x = $('#btn-chat'); if (x) x.click(); }
    else if (a === 'refresh') {
      const x = $('#btn-refresh'); if (x) x.click();
      b.classList.add('is-spin'); setTimeout(() => b.classList.remove('is-spin'), 900);
    } else if (a === 'logout') { const x = $('#btn-logout'); if (x) x.click(); }
  }
  function closeSearch() { document.body.classList.remove('m-search'); const i = $('#quickfind-input'); if (i) i.blur(); }

  /* ── render title + bottom bar ── */
  function render() {
    const avail = available();
    const cur = currentTab(avail);
    const tab = avail.find(t => t.id === cur);
    $('#m-title').textContent = tab ? tab.label : 'Second Brain';
    $('#m-sub').textContent = new Date().toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' });

    const qf = $('#quickfind');
    const hasSearch = !!qf && qf.style.display !== 'none';
    top.querySelector('[data-m="search"]').hidden = !hasSearch;
    const hasAsk = $('#btn-chat') && $('#btn-chat').style.display !== 'none';
    top.querySelector('[data-m="ask"]').hidden = !hasAsk;
    const hasRefresh = $('#btn-refresh') && $('#btn-refresh').style.display !== 'none';
    top.querySelector('[data-m="refresh"]').hidden = !hasRefresh;

    const few = avail.length <= 1;                       // restricted account: nothing to navigate
    bar.hidden = few;
    top.querySelector('[data-m="logout"]').hidden = !few;
    document.body.classList.toggle('m-nobar', few);
    if (few) return;

    const pins = pinned(avail);
    const items = pins.map(id => avail.find(t => t.id === id)).filter(Boolean);
    const inMore = !pins.includes(cur);
    bar.style.setProperty('--m-cols', items.length + (avail.length > items.length ? 1 : 0));
    bar.innerHTML = items.map(t => `<a class="m-tab${t.id === cur ? ' is-active' : ''}" href="#${esc(t.id)}" ${t.id === cur ? 'aria-current="page"' : ''}>
        <span class="m-tab-ico">${t.icon}${t.alert ? '<i class="m-dot"></i>' : ''}</span><span>${esc(t.label)}</span></a>`).join('')
      + (avail.length > items.length ? `<button class="m-tab${inMore ? ' is-active' : ''}" data-m="more" aria-label="More sections" aria-haspopup="dialog">
        <span class="m-tab-ico">${I.more}${avail.some(t => t.alert && !pins.includes(t.id)) ? '<i class="m-dot"></i>' : ''}</span><span>${inMore && tab ? esc(tab.label) : 'More'}</span></button>` : '');
  }

  /* ── "More" bottom sheet ── */
  function openMore() {
    editing = false; full = false;
    drawSheet();
    requestAnimationFrame(() => sheetRoot.classList.add('is-open'));
  }
  function closeSheet() {
    if (!sheetRoot || !sheetRoot.classList.contains('is-open')) return;
    sheetRoot.classList.remove('is-open'); editing = false;
  }

  function drawSheet() {
    const avail = available(), pins = pinned(avail), cur = currentTab(avail);
    const tile = t => `<${editing ? 'button' : 'a'} class="m-tile${t.id === cur ? ' is-cur' : ''}${pins.includes(t.id) ? ' is-pin' : ''}" data-tab="${esc(t.id)}"
        ${editing ? '' : `href="#${esc(t.id)}"`} style="--h:var(--cat-${HUE[t.id] || 8})">
        <span class="m-tile-ico">${t.icon}${t.alert ? '<i class="m-dot"></i>' : ''}${editing && pins.includes(t.id) ? `<span class="m-pin">${I.check}</span>` : ''}</span>
        <span class="m-tile-l">${esc(t.label)}</span></${editing ? 'button' : 'a'}>`;
    sheetRoot.innerHTML = `<div class="m-backdrop" data-m="close"></div>
      <div class="m-sheet" role="dialog" aria-modal="true" aria-label="All sections">
        <div class="m-grab"></div>
        <div class="m-sheet-head"><h2>${editing ? 'Choose bottom tabs' : 'All sections'}</h2>
          <button class="m-link" data-m="edit">${editing ? 'Done' : 'Edit tabs'}</button></div>
        ${editing ? `<p class="m-hint${full ? ' is-warn' : ''}">${full ? 'The bar is full. Unpin one first.' : `Tap to pin or unpin. The bar shows up to ${MAX_PINS} sections (${pins.length}/${MAX_PINS} selected).`}</p>` : ''}
        <div class="m-grid">${avail.map(tile).join('')}</div>
        ${editing ? '' : `<div class="m-foot">
          <button class="m-btn" data-m="notes">${I.notes}<span>Notes</span></button>
          <button class="m-btn m-btn--out" data-m="signout">${I.logout}<span>Sign out</span></button></div>`}
      </div>`;
  }

  function onSheet(e) {
    const b = e.target.closest('[data-m],[data-tab]'); if (!b) return;
    const a = b.dataset.m;
    if (a === 'close') return closeSheet();
    if (a === 'edit') { editing = !editing; full = false; return drawSheet(); }
    if (a === 'notes') { closeSheet(); const x = $('#btn-notes'); if (x) x.click(); return; }
    if (a === 'signout') { const x = $('#btn-logout'); if (x) x.click(); return; }
    if (b.dataset.tab) {
      if (!editing) { closeSheet(); return; }             // link navigates via href
      const avail = available(), pins = pinned(avail), id = b.dataset.tab;
      let next;
      full = false;
      if (pins.includes(id)) { if (pins.length <= 2) return; next = pins.filter(x => x !== id); }
      else if (pins.length >= MAX_PINS) { full = true; return drawSheet(); }   // never silently drop another tab
      else next = [...pins, id];
      try { localStorage.setItem(PIN_KEY, JSON.stringify(next)); } catch (_) { /* ignore */ }
      drawSheet(); render();
    }
  }

  /* ── public ── */
  function sync() {
    const on = mq.matches;
    document.body.classList.toggle('m-on', on);
    if (!on) {
      if (built) { top.hidden = true; bar.hidden = true; closeSheet(); document.body.classList.remove('m-search', 'm-kb'); }
      return;
    }
    if (!built) build();
    top.hidden = false;
    render();
    closeSheet();
    closeSearch();
    const tab = currentTab(available());
    if (tab !== lastTab) { window.scrollTo(0, 0); lastTab = tab; }   // stay put when only the sub-view changes
  }

  /* generic bottom sheet other tabs can use: Mobile.sheet(html) -> { root, close } */
  function sheet(html, opts) {
    const tall = !!(opts && opts.full);
    const root = document.createElement('div');
    root.className = 'm-sheet-root m-gen';
    root.innerHTML = '<div class="m-backdrop"></div><div class="m-sheet' + (tall ? ' m-sheet--tall' : '') +
      '" role="dialog" aria-modal="true"><div class="m-grab"></div>' + html + '</div>';
    document.body.appendChild(root);
    requestAnimationFrame(() => root.classList.add('is-open'));
    let closed = false;
    const close = () => {
      if (closed) return; closed = true;
      root.classList.remove('is-open'); setTimeout(() => root.remove(), 260);
      if (opts && typeof opts.onClose === 'function') opts.onClose();
    };
    root.querySelector('.m-backdrop').addEventListener('click', close);
    return { root, close };
  }

  mq.addEventListener('change', sync);
  window.addEventListener('load', sync);
  window.addEventListener('hashchange', sync);   // do not depend on app.js (a cached copy may lack the hook)
  window.Mobile = { sync, sheet, isPhone: () => mq.matches };
})();
