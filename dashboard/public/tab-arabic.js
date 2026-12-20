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

  /* On-screen keyboard: letters and harakat as typed (no transliteration). */
  const KB_LETTERS = [
    'ض', 'ص', 'ث', 'ق', 'ف', 'غ', 'ع', 'ه', 'خ', 'ح', 'ج', 'د',
    'ش', 'س', 'ي', 'ب', 'ل', 'ا', 'ت', 'ن', 'م', 'ك', 'ط', 'ذ',
    'ئ', 'ء', 'ؤ', 'ر', 'لا', 'ى', 'ة', 'و', 'ز', 'ظ', 'أ', 'إ',
  ];
  const KB_HARAKAT = [
    ['\u064E', 'فَتْحة'], ['\u064B', 'فتحتان'], ['\u064F', 'ضمة'], ['\u064C', 'ضمتان'],
    ['\u0650', 'كسرة'], ['\u064D', 'كسرتان'], ['\u0652', 'سكون'], ['\u0651', 'شدة'],
  ];

  function kbRows() {
    const rowsOf = (items, cls) => `<div class="arabic-kb-row ${cls}">${items.map(([ch, label]) =>
      `<button type="button" class="arabic-key" data-ch="${ch}" aria-label="${label || ch}">${ch}</button>`).join('')}</div>`;
    const letters = KB_LETTERS.map(ch => [ch, ch]);
    const rows = [];
    for (let i = 0; i < letters.length; i += 12) rows.push(rowsOf(letters.slice(i, i + 12), 'arabic-kb-letters'));
    rows.push(rowsOf(KB_HARAKAT.map(([ch, label]) => [ch, label]), 'arabic-kb-harakat'));
    return rows.join('');
  }

  /* Insert text at the caret (or replace the selection), respecting maxlength. */
  function insertAtCaret(input, text) {
    const start = input.selectionStart ?? input.value.length;
    const end = input.selectionEnd ?? start;
    const next = input.value.slice(0, start) + text + input.value.slice(end);
    if (next.length > MAX_LEN) return;
    input.value = next;
    const pos = start + text.length;
    input.setSelectionRange(pos, pos);
  }

  function backspaceAtCaret(input) {
    const start = input.selectionStart ?? input.value.length;
    const end = input.selectionEnd ?? start;
    if (start !== end) {
      input.value = input.value.slice(0, start) + input.value.slice(end);
      input.setSelectionRange(start, start);
    } else if (start > 0) {
      input.value = input.value.slice(0, start - 1) + input.value.slice(start);
      input.setSelectionRange(start - 1, start - 1);
    }
  }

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
        <div class="arabic-kb" id="arabic-kb" hidden role="group" aria-label="Arabic keyboard">
          ${kbRows()}
          <div class="arabic-kb-row arabic-kb-ctl">
            <button type="button" class="arabic-key arabic-key--wide" data-act="space" aria-label="Space">مسافة</button>
            <button type="button" class="arabic-key arabic-key--wide" data-act="back" aria-label="Backspace">⌫</button>
            <button type="button" class="arabic-key arabic-key--wide" data-act="enter" aria-label="Identify">↵</button>
            <button type="button" class="arabic-key arabic-key--wide" data-act="close" aria-label="Hide keyboard">✕</button>
          </div>
        </div>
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

  function bindKeyboard(form, input) {
    const kb = document.getElementById('arabic-kb');
    if (!kb) return;

    /* On touch screens the phone keyboard would fight the on-screen one. */
    if (window.matchMedia && window.matchMedia('(pointer: coarse)').matches) {
      input.setAttribute('inputmode', 'none');
    }

    const show = () => { kb.hidden = false; };
    const hide = () => { kb.hidden = true; };
    input.addEventListener('focus', show);
    input.addEventListener('click', show);   // reopen after Escape, while still focused
    input.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') hide(); });

    /* mousedown/touchstart keep focus in the input; the key is applied on click. */
    kb.addEventListener('mousedown', (ev) => ev.preventDefault());
    kb.addEventListener('click', (ev) => {
      const key = ev.target.closest('.arabic-key');
      if (!key) return;
      if (key.dataset.ch !== undefined) insertAtCaret(input, key.dataset.ch);
      else if (key.dataset.act === 'space') insertAtCaret(input, ' ');
      else if (key.dataset.act === 'back') backspaceAtCaret(input);
      else if (key.dataset.act === 'enter') form.requestSubmit();
      else if (key.dataset.act === 'close') { hide(); input.blur(); return; }
      input.focus({ preventScroll: true });
    });
  }

  function bind() {
    const form = document.getElementById('arabic-form');
    if (!form) return;
    bindKeyboard(form, document.getElementById('arabic-input'));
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
