/* ═══════════════════════════════════════════════════════════════════
   tab-arabic.js — 📚 Arabic root tab. Owns #tab-arabic only.
   Type an Arabic word (with or without harakat); GET /api/arabic-root
   returns every candidate 3-letter root. Shows all candidates in the
   order returned, with no ranking, and keeps ambiguity visible.
   Uses U + .arabic-* classes (style.css).
   ═══════════════════════════════════════════════════════════════════ */
'use strict';

window.Tabs = window.Tabs || {};

window.Tabs.arabic = (() => {
  const MAX_LEN = 200;
  const state = { q: '', busy: false, result: null, err: null };

  const STATUS_LABEL = {
    ok: 'One root',
    ambiguous: 'Several possible roots',
    unvalidated: 'Not validated',
    not_found: 'No root found',
  };

  function shell() {
    return `
      <div class="arabic-tab">
        <form class="arabic-form" id="arabic-form" role="search">
          <label class="arabic-sr" for="arabic-input">Arabic word</label>
          <input id="arabic-input" class="arabic-input" type="text" dir="rtl" lang="ar"
                 inputmode="text" autocomplete="off" spellcheck="false" maxlength="${MAX_LEN}"
                 placeholder="اكتب كلمة عربية" value="${U.esc(state.q)}" />
          <button type="submit" class="arabic-btn" id="arabic-go">Identify root</button>
        </form>
        <p class="arabic-hint">Works with or without harakat. Every candidate root is shown, with no ranking, and nothing is guessed.</p>
        <div id="arabic-out" aria-live="polite"></div>
      </div>`;
  }

  function rootCard(c) {
    const badges = [
      c.morph_validated
        ? '<span class="arabic-badge is-ok">validated</span>'
        : '<span class="arabic-badge is-warn">not validated</span>',
      c.analyzer_supported ? '<span class="arabic-badge">also proposed by Qalsadi</span>' : '',
      c.root_exists ? '' : '<span class="arabic-badge is-warn">not in dictionary</span>',
    ].join('');
    const rules = (c.rules || []).map(r => `<li>${U.esc(r)}</li>`).join('');
    return `
      <article class="arabic-root-card">
        <div class="arabic-root-letters" dir="rtl" lang="ar">${U.esc(c.root_spaced)}</div>
        <div class="arabic-badges">${badges}</div>
        ${c.lemma ? `<div class="arabic-lemma" dir="rtl" lang="ar">${U.esc(c.lemma)}</div>` : ''}
        ${rules ? `<ul class="arabic-rules">${rules}</ul>` : ''}
      </article>`;
  }

  function renderResult() {
    const out = document.getElementById('arabic-out');
    if (!out) return;
    if (state.busy) {
      out.innerHTML = '<div class="arabic-status">Identifying…</div>';
      return;
    }
    if (state.err) {
      out.innerHTML = `<div class="load-error">${U.esc(state.err)}</div>`;
      return;
    }
    if (!state.result) {
      out.innerHTML = '';
      return;
    }
    const r = state.result;
    const n = r.roots.length;
    const head = `<div class="arabic-status is-${U.esc(r.status)}"><strong>${U.esc(STATUS_LABEL[r.status] || r.status)}</strong>
                    <span>· ${n} candidate${n === 1 ? '' : 's'}</span></div>`;
    const cards = n ? `<div class="arabic-results">${r.roots.map(rootCard).join('')}</div>` : '';
    const note = r.status === 'unvalidated'
      ? '<p class="arabic-hint">Qalsadi proposed these roots, but the word\'s shape and the dictionary do not support them.</p>'
      : '';
    out.innerHTML = head + cards + note;
  }

  async function search(word) {
    state.q = word;
    state.busy = true;
    state.err = null;
    renderResult();

    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 90000);   // first call loads the analyzer
    try {
      const res = await fetch('/api/arabic-root?q=' + encodeURIComponent(word),
        { credentials: 'same-origin', signal: ctrl.signal });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) {
        throw new Error(data.error || `Request failed (HTTP ${res.status})`);
      }
      state.result = data;
    } catch (err) {
      state.result = null;
      state.err = err.name === 'AbortError'
        ? 'Still working after 90 seconds. Try again.'
        : err.message;
    } finally {
      clearTimeout(timer);
      state.busy = false;
      renderResult();
    }
  }

  function bind() {
    const form = document.getElementById('arabic-form');
    if (!form) return;
    form.addEventListener('submit', (ev) => {
      ev.preventDefault();
      const word = document.getElementById('arabic-input').value.trim();
      if (!word) {
        state.err = 'Type an Arabic word first.';
        state.result = null;
        renderResult();
        return;
      }
      search(word);
    });
  }

  return {
    load() {
      const panel = document.getElementById('tab-arabic');
      if (!panel) return;
      panel.innerHTML = shell();
      bind();
      renderResult();
    },
  };
})();
