/* ═══════════════════════════════════════════════════════════════════
   tab-fitness.js - Workout & Fitness (personal only)

   Shell + shared helpers + the Today / workout-runner view.
   Other views (Strength, Body, History, Program, Reports, Settings) live in
   tab-fitness-more.js and register on FT.views.

   All numbers and suggestions come from the server (rule-based, no AI).
   Weights are kg. Inputs auto-save; the check button confirms a set.
   ═══════════════════════════════════════════════════════════════════ */
'use strict';

window.Tabs = window.Tabs || {};

const FT = (() => {
  const esc = s => U.esc(String(s == null ? '' : s));
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => [...(root || document).querySelectorAll(sel)];

  const ICON = '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M6.5 6.5v11M17.5 6.5v11M3.5 9v6M20.5 9v6M6.5 12h11"/></svg>';

  const toast = (msg, ok) => { try { Comp.toast(String(msg), !!ok); } catch (_) { alert(msg); } };

  /* GET when body is undefined, POST otherwise. Surfaces the server's own error text. */
  async function api(path, body, timeoutMs) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs || 30000);
    try {
      const res = await fetch(path, body === undefined
        ? { credentials: 'same-origin', signal: ctrl.signal }
        : { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body), signal: ctrl.signal });
      let data = null;
      try { data = await res.json(); } catch (_) {}
      if (!res.ok || (data && data.ok === false)) throw new Error((data && data.error) || `HTTP ${res.status}`);
      return data;
    } finally { clearTimeout(timer); }
  }

  /* run an action, toast the rule-based explanation, then refresh */
  async function act(path, body, after) {
    try {
      const r = await api(path, body);
      if (r && r.explanation) toast(r.explanation, true);
      if (after) await after(r);
      return r;
    } catch (e) { toast(e.message, false); return null; }
  }

  const n = (v, d = 1) => (v == null || v === '' ? 'n/a' : Number(v).toLocaleString('en-US', { maximumFractionDigits: d, minimumFractionDigits: 0 }));
  const kg = v => (v == null ? 'n/a' : `${Number(v).toLocaleString('en-US', { maximumFractionDigits: 2 })} kg`);
  const sgn = (v, d = 1) => (v == null ? 'n/a' : `${v > 0 ? '+' : ''}${Number(v).toFixed(d)}`);
  const dshort = s => { if (!s) return 'n/a'; const d = new Date(s + 'T00:00:00'); return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }); };
  const dlong = s => { if (!s) return 'n/a'; const d = new Date(s + 'T00:00:00'); return d.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }); };
  const todayStr = () => { const d = new Date(); const p = x => String(x).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`; };

  const STATUS = {
    scheduled: ['Scheduled', 'p2'], in_progress: ['In Progress', 'p1'], completed: ['Completed', 'good'],
    partial: ['Partially Completed', 'warn'], skipped: ['Skipped', 'muted'], rest_day: ['Rest Day', 'muted'],
  };
  const statusBadge = s => { const [t, k] = STATUS[s] || [s, 'muted']; return `<span class="ft-badge ft-badge--${k}">${esc(t)}</span>`; };

  const ACTION = {
    increase_weight: ['Increase Weight', 'good'], maintain: ['Maintain Weight', 'muted'], increase_reps: ['Increase Reps', 'p2'],
    consider_reducing: ['Consider Reducing Weight', 'warn'], insufficient: ['Insufficient Data', 'muted'],
  };
  const actionBadge = a => { const [t, k] = ACTION[a] || [a, 'muted']; return `<span class="ft-badge ft-badge--${k}">${esc(t)}</span>`; };

  /* ── SVG line chart (responsive; band = target range, baseline = dashed) ── */
  function lineChart({ title, unit, points, baseline, band, dec = 1, h = 150 }) {
    const pts = (points || []).filter(p => p.y != null && p.y !== '').map(p => ({ t: new Date(p.x + 'T00:00:00').getTime(), x: p.x, y: Number(p.y) }));
    const W = 340, H = h, L = 36, R = 10, T = 22, B = 22;
    const head = `<text x="0" y="12" class="ft-ch-title">${esc(title)}${unit ? ` (${esc(unit)})` : ''}</text>`;
    if (!pts.length) return `<svg class="ft-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}">${head}<text x="${L + 8}" y="${H / 2}" class="ft-ch-empty">No recorded data</text></svg>`;
    let vals = pts.map(p => p.y);
    if (baseline != null) vals.push(baseline);
    if (band) vals = vals.concat(band.filter(v => v != null));
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
    const m = (hi - lo) * 0.12; lo -= m; hi += m;
    const t0 = pts[0].t, t1 = pts[pts.length - 1].t, span = Math.max(t1 - t0, 1);
    const X = t => L + (t1 === t0 ? (W - L - R) / 2 : (W - L - R) * (t - t0) / span);
    const Y = v => H - B - (H - T - B) * (v - lo) / (hi - lo);
    let g = '';
    if (band && (band[0] != null || band[1] != null)) {
      const y0 = band[0] != null ? Y(band[0]) : H - B, y1 = band[1] != null ? Y(band[1]) : T;
      const top = Math.max(T, Math.min(y0, y1)), bot = Math.min(H - B, Math.max(y0, y1));
      if (bot > top) g += `<rect x="${L}" y="${top}" width="${W - L - R}" height="${bot - top}" class="ft-ch-band"/>`;
    }
    for (let i = 0; i < 5; i++) {
      const v = lo + (hi - lo) * i / 4;
      g += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" class="ft-ch-grid"/><text x="${L - 4}" y="${Y(v) + 3}" class="ft-ch-y">${v.toFixed(dec)}</text>`;
    }
    if (baseline != null) g += `<line x1="${L}" x2="${W - R}" y1="${Y(baseline)}" y2="${Y(baseline)}" class="ft-ch-base"/>`;
    if (pts.length > 1) g += `<polyline class="ft-ch-line" points="${pts.map(p => `${X(p.t).toFixed(1)},${Y(p.y).toFixed(1)}`).join(' ')}"/>`;
    g += pts.map(p => `<circle cx="${X(p.t).toFixed(1)}" cy="${Y(p.y).toFixed(1)}" r="3" class="ft-ch-dot"><title>${esc(p.x)}: ${p.y.toFixed(dec)}${unit ? ' ' + esc(unit) : ''}</title></circle>`).join('');
    g += `<text x="${L}" y="${H - 6}" class="ft-ch-x">${esc(dshort(pts[0].x))}</text>`;
    if (pts.length > 1) g += `<text x="${W - R}" y="${H - 6}" class="ft-ch-x" text-anchor="end">${esc(dshort(pts[pts.length - 1].x))}</text>`;
    g += `<text x="${W - R}" y="12" class="ft-ch-last" text-anchor="end">latest ${pts[pts.length - 1].y.toFixed(dec)}</text>`;
    return `<svg class="ft-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}">${head}${g}</svg>`;
  }

  /* ── rest timer (optional, floating) ── */
  const timer = { t: null, end: 0, label: '' };
  const timerOn = () => localStorage.getItem('ft.timer') !== 'off';
  function beep() {
    try {
      const a = new (window.AudioContext || window.webkitAudioContext)();
      const o = a.createOscillator(), g = a.createGain();
      o.frequency.value = 880; g.gain.value = 0.08; o.connect(g); g.connect(a.destination);
      o.start(); o.stop(a.currentTime + 0.25);
    } catch (_) {}
    if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
  }
  function timerEl() {
    let el = $('#ft-timer');
    if (!el) {
      el = document.createElement('div');
      el.id = 'ft-timer'; el.className = 'ft-timer'; el.hidden = true;
      el.innerHTML = '<span class="ft-timer-label"></span><b class="ft-timer-time">0:00</b><button data-a="+15">+15s</button><button data-a="stop">Skip</button>';
      el.addEventListener('click', e => {
        const a = e.target.dataset.a;
        if (a === '+15') timer.end += 15000;
        if (a === 'stop') stopTimer();
      });
      document.body.appendChild(el);
    }
    return el;
  }
  function stopTimer() { clearInterval(timer.t); timer.t = null; const el = $('#ft-timer'); if (el) el.hidden = true; }
  function startTimer(seconds, label) {
    if (!timerOn() || !seconds) return;
    const el = timerEl();
    clearInterval(timer.t);
    timer.end = Date.now() + seconds * 1000;
    $('.ft-timer-label', el).textContent = label || 'Rest';
    el.hidden = false; el.classList.remove('is-done');
    const tick = () => {
      const left = Math.max(0, Math.round((timer.end - Date.now()) / 1000));
      $('.ft-timer-time', el).textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
      if (left <= 0) { clearInterval(timer.t); timer.t = null; el.classList.add('is-done'); beep(); setTimeout(() => { if (!timer.t) el.hidden = true; }, 6000); }
    };
    tick(); timer.t = setInterval(tick, 250);
  }

  const state = { view: 'today', views: {}, today: null, settings: null, exercises: null };

  const VIEWS = [['today', 'Today'], ['progress', 'Strength'], ['body', 'Body'], ['history', 'History'],
    ['program', 'Program'], ['reports', 'Reports'], ['settings', 'Settings']];

  async function getExercises() {
    if (!state.exercises) state.exercises = (await api('/api/fitness/exercises')).exercises;
    return state.exercises;
  }
  const exerciseOptions = (list, sel) => list.map(e => `<option value="${e.id}"${e.id === sel ? ' selected' : ''}>${esc(e.name)} (${esc(e.equipment)})</option>`).join('');

  /* ── mobile detection: phones get a separate app-like layout (tab-fitness-mobile.js) ── */
  const mq = window.matchMedia('(max-width: 700px)');
  const isMobile = () => mq.matches;
  const MORE_VIEWS = ['program', 'reports', 'settings'];
  const NAV_ICONS = {
    today: '<path d="M6.5 6.5v11M17.5 6.5v11M3.5 9v6M20.5 9v6M6.5 12h11"/>',
    progress: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    body: '<circle cx="12" cy="5" r="2.2"/><path d="M12 8v6M7.5 10l4.5 1.2 4.5-1.2M9.5 21l2.5-7 2.5 7"/>',
    history: '<rect x="4" y="5" width="16" height="15" rx="2.5"/><path d="M4 10h16M9 3v4M15 3v4"/>',
    more: '<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>',
  };
  const mIcon = k => `<svg class="ftm-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${NAV_ICONS[k]}</svg>`;
  const VIEW_TITLE = { today: 'Today', progress: 'Strength', body: 'Body', history: 'History', program: 'Program', reports: 'Reports', settings: 'Settings' };

  function mobileShell() {
    const main = [['today', 'Today'], ['progress', 'Strength'], ['body', 'Body'], ['history', 'History'], ['more', 'More']];
    const inMore = MORE_VIEWS.includes(state.view);
    const active = inMore ? 'more' : state.view;
    const sub = inMore ? `<div class="ftm-segs ftm-segs--sub">${MORE_VIEWS.map(v => `<a class="${v === state.view ? 'is-on' : ''}" href="#fitness/${v}">${VIEW_TITLE[v]}</a>`).join('')}</div>` : '';
    return `<div class="ftm-app">
      <div class="ftm-segs" role="tablist" aria-label="Fitness sections">${main.map(([id, label]) =>
        `<a class="${id === active ? 'is-on' : ''}" role="tab" aria-selected="${id === active}" href="#fitness/${id === 'more' ? (inMore ? state.view : 'program') : id}">${label}</a>`).join('')}</div>${sub}
      <div id="ft-body" class="ftm-body"><div class="skeleton"><div class="skeleton-line w-80"></div><div class="skeleton-line"></div><div class="skeleton-line w-60"></div></div></div></div>`;
  }

  /* the full-screen workout mode hides the app shell; always release it when leaving Fitness */
  window.addEventListener('hashchange', () => { if (!/^#fitness/.test(location.hash)) document.body.classList.remove('ft-run'); });
  mq.addEventListener('change', () => { if (/^#fitness/.test(location.hash)) load(state.view); });

  /* ── shell ── */
  async function load(filter) {
    const root = $('#tab-fitness');
    if (!root) return;
    const want = (filter || '').split('/')[0];
    state.view = VIEWS.some(v => v[0] === want) ? want : (state.view || 'today');
    document.body.classList.remove('ft-run');
    if (isMobile()) {
      root.innerHTML = mobileShell();
      const mbody = $('#ft-body');
      try { await (state.views[state.view] || (() => {}))(mbody); }
      catch (err) { mbody.innerHTML = `<div class="load-error">Could not load Fitness: ${esc(err.message)}</div>`; }
      return;
    }
    root.innerHTML = `<div class="ft-wrap">
      <div class="ft-nav" role="tablist">${VIEWS.map(([id, label]) =>
        `<a class="ft-chip${id === state.view ? ' is-active' : ''}" href="#fitness/${id}" role="tab" aria-selected="${id === state.view}">${label}</a>`).join('')}</div>
      <div id="ft-body"><div class="skeleton"><div class="skeleton-line w-80"></div><div class="skeleton-line"></div><div class="skeleton-line w-60"></div></div></div></div>`;
    const body = $('#ft-body');
    try {
      await (state.views[state.view] || (() => { body.innerHTML = '<div class="load-error">Unknown view</div>'; }))(body);
    } catch (err) {
      body.innerHTML = `<div class="load-error">Could not load Fitness: ${esc(err.message)}</div>`;
    }
  }
  const reload = () => load(state.view);

  /* ═══════════════ TODAY ═══════════════ */
  const groupSets = sets => {
    const g = new Map();
    (sets || []).forEach(s => { const k = s.weight == null ? 'bw' : s.weight; if (!g.has(k)) g.set(k, []); g.get(k).push(s.reps + (s.side && s.side !== 'both' ? s.side[0].toUpperCase() : '')); });
    return [...g.entries()].map(([w, r]) => `${w === 'bw' ? 'BW' : kg(w)} × ${r.join(', ')}`).join(' · ');
  };
  const prevLine = p => p ? `<div class="ft-prev"><span>Previous (${esc(dshort(p.date))})</span> ${esc(groupSets(p.sets))}</div>`
    : '<div class="ft-prev"><span>Previous</span> no history for this exercise and equipment yet</div>';

  function sugBlock(ex, live) {
    const s = ex.suggestion;
    if (!s) return '';
    let h = `<div class="ft-sug">${actionBadge(s.action)} <span class="ft-sug-reason">${esc(s.reason)}</span>`;
    (s.flags || []).forEach(f => { h += `<div class="ft-flag">${esc(f)}</div>`; });
    if (s.needs_confirmation && s.suggested_weight != null) {
      h += live && ex.id ? ` <button class="ft-mini" data-a="use-weight" data-weid="${ex.id}" data-w="${s.suggested_weight}">Use ${esc(kg(s.suggested_weight))}</button>` : '';
    }
    if (s.action === 'consider_reducing' && live && ex.id) h += ` <button class="ft-mini" data-a="use-weight" data-weid="${ex.id}" data-w="${s.suggested_weight}">Use ${esc(kg(s.suggested_weight))}</button>`;
    return h + '</div>';
  }

  function targetText(ex) {
    const s = ex.suggestion || {};
    const w = s.action === 'insufficient' || s.weight == null ? null : s.weight;
    const reps = s.target_reps || ex.rep_min;
    return `Target ${ex.target_sets} × ${ex.rep_min}-${ex.rep_max}`
      + (w != null && s.action !== 'insufficient' ? ` · try ${kg(w)} × ${reps}` : '');
  }

  const muscleLabels = (w, M) => {
    const seen = []; (w.exercises || []).filter(e => e.status !== 'removed').forEach(e => (e.primary_muscles || []).forEach(m => { if (!seen.includes(m)) seen.push(m); }));
    return seen.map(m => (M && M[m]) || m);
  };

  function previewExercise(ex) {
    return `<div class="ft-ex ft-ex--preview">
      <div class="ft-ex-head"><div><b>${esc(ex.name)}</b>
        <small>${esc(ex.equipment)} · ${esc(ex.weight_mode_label || '')}${ex.is_unilateral ? ' · left/right' : ''}</small></div>
        <span class="ft-target">${esc(targetText(ex))}</span></div>
      ${prevLine(ex.previous)}${sugBlock(ex, false)}</div>`;
  }

  function setRow(s, ex) {
    const label = s.is_warmup ? `W${s.set_no}` : String(s.set_no);
    const side = s.side && s.side !== 'both' ? `<em>${s.side === 'left' ? 'L' : 'R'}</em>` : '';
    const rirs = ['', '0', '1', '2', '3', '4'].map(v => `<option value="${v}"${String(s.rir == null ? '' : s.rir) === v ? ' selected' : ''}>${v === '' ? 'RIR' : v === '4' ? '4+' : v}</option>`).join('');
    return `<div class="ft-set${s.completed ? ' is-done' : ''}${s.is_warmup ? ' is-warm' : ''}" data-sid="${s.id}">
      <span class="ft-set-no">${label}${side}</span>
      <input class="ft-in" data-f="weight_kg" inputmode="decimal" placeholder="kg" value="${s.weight_kg == null ? '' : s.weight_kg}" aria-label="Weight kg">
      <input class="ft-in" data-f="reps" inputmode="numeric" placeholder="reps" value="${s.reps == null ? '' : s.reps}" aria-label="Reps">
      <select class="ft-in ft-rir" data-f="rir" aria-label="Reps in reserve">${rirs}</select>
      <button class="ft-check" data-a="check" aria-label="${s.completed ? 'Undo set' : 'Complete set'}">${s.completed ? '✓' : '○'}</button>
      <button class="ft-x" data-a="del-set" aria-label="Delete set">×</button></div>`;
  }

  function runnerExercise(ex, idx, total) {
    if (ex.status === 'removed') return '';
    const working = ex.sets.filter(s => !s.is_warmup);
    const done = working.filter(s => s.completed).length;
    const req = (ex.target_sets || 0) * (ex.is_unilateral ? 2 : 1);
    const warm = ex.sets.filter(s => s.is_warmup);
    const rest = ex.rest_timer || {};
    const tech = ex.technique_ok;
    return `<section class="ft-ex" data-weid="${ex.id}" data-rest="${rest.default || 90}" data-name="${esc(ex.name)}">
      <div class="ft-ex-head"><div><b>${esc(ex.name)}</b>
        <small>${esc(ex.equipment)} · ${esc(ex.weight_mode_label)}${ex.is_unilateral ? ' · left/right' : ''}${ex.substituted_from ? ` · replaces ${esc(ex.substituted_from)}` : ''}</small></div>
        <div class="ft-ex-side"><span class="ft-count${done >= req ? ' is-full' : ''}">${done}/${req}</span>
          <button class="ft-icon" data-a="up" aria-label="Move up"${idx === 0 ? ' disabled' : ''}>▲</button>
          <button class="ft-icon" data-a="down" aria-label="Move down"${idx === total - 1 ? ' disabled' : ''}>▼</button>
          <details class="ft-menu"><summary aria-label="More">⋯</summary><div class="ft-menu-body">
            <label>Substitute with <select data-r="sub">${exerciseOptions(state.exercises || [], null)}</select></label>
            <button class="ft-mini" data-a="substitute">Substitute</button>
            <button class="ft-mini ft-mini--warn" data-a="remove-ex">Remove exercise</button></div></details></div></div>
      <div class="ft-target-line">${esc(`Target ${ex.target_sets} × ${ex.rep_min}-${ex.rep_max}`)} · rest ${rest.min || 60}-${rest.max || 120}s</div>
      ${prevLine(ex.previous)}${sugBlock(ex, true)}
      <div class="ft-sets">${warm.map(s => setRow(s, ex)).join('')}${working.map(s => setRow(s, ex)).join('')}</div>
      <div class="ft-ex-foot">
        <button class="ft-mini" data-a="add-set">+ Set</button>
        <button class="ft-mini" data-a="add-warm">+ Warm-up</button>
        ${ex.is_unilateral ? '<button class="ft-mini" data-a="add-left">+ Left</button><button class="ft-mini" data-a="add-right">+ Right</button>' : ''}
        <span class="ft-seg" role="group" aria-label="Technique">
          <button data-a="tech" data-v=""${tech == null ? ' class="is-on"' : ''}>Tech: -</button>
          <button data-a="tech" data-v="1"${tech === 1 ? ' class="is-on"' : ''}>Good</button>
          <button data-a="tech" data-v="0"${tech === 0 ? ' class="is-on is-bad"' : ''}>Poor</button></span>
        <label class="ft-pain"><input type="checkbox" data-a="pain"${ex.pain ? ' checked' : ''}> Pain</label>
        <input class="ft-note" data-a="note" placeholder="Notes" value="${esc(ex.notes || '')}">
      </div></section>`;
  }

  async function renderToday(el) {
    const [d, st] = await Promise.all([api('/api/fitness/today'), state.settings ? Promise.resolve(null) : api('/api/fitness/settings'), getExercises()]);
    if (st) state.settings = st.settings;
    state.today = d;
    if (isMobile() && FT.mobile) return FT.mobile.renderToday(el, d);
    const M = (state.settings || {}).muscles || {};
    const w = d.workout;
    let html = '';

    /* header */
    html += `<div class="ft-hero"><div><div class="ft-date">${esc(dlong(d.date))}</div>
      <div class="ft-sub">Window ${esc(d.window)} · ${esc(d.timezone)} · next in rotation: <b>${esc(d.next_name)}</b></div></div></div>`;

    if (!w) {
      html += `<div class="ft-panel"><h3>Rest day</h3><p class="ft-muted">${d.is_training_day ? 'No workout is planned.' : 'Weekend rest. Workouts are not scheduled on rest days unless you ask for one.'}</p>
        <div class="ft-row"><select id="ft-add-code" class="ft-in">${(await templatesOptions())}</select>
        <button class="ft-btn" data-a="add-workout">Add a workout today anyway</button></div></div>`;
    } else {
      html += `<div class="ft-panel ft-panel--main"><div class="ft-panel-head"><div>
          <h3>${esc(w.name || 'Rest Day')}</h3>
          <div class="ft-sub">${statusBadge(w.status)}
            ${w.scheduled_time && ['scheduled', 'in_progress'].includes(w.status) ? ` · scheduled ${esc(w.scheduled_time)}` : ''}
            ${w.origin !== 'rotation' ? ` · ${esc(w.origin)}` : ''}
            ${w.started_at ? ` · started ${esc(w.started_at.slice(11, 16))}` : ''}
            ${w.duration_min ? ` · ${n(w.duration_min, 0)} min` : ''}
            ${w.skip_reason ? ` · ${esc(w.skip_reason)}` : ''}</div>
          ${muscleLabels(w, M).length ? `<div class="ft-muscles">${muscleLabels(w, M).map(m => `<span>${esc(m)}</span>`).join('')}</div>` : ''}
        </div></div>`;

      if (d.recovery) {
        html += `<div class="ft-warn"><b>Recovery check</b><p>${esc(d.recovery.explanation)}</p><div class="ft-row">
          ${d.recovery.alternative.type === 'workout' ? `<button class="ft-btn" data-a="alt" data-code="${esc(d.recovery.alternative.code)}">Do ${esc(d.recovery.alternative.name)} instead</button>` : ''}
          <button class="ft-btn ft-btn--ghost" data-a="rest">Take a rest day</button>
          <span class="ft-muted">or just start the workout</span></div></div>`;
      }

      if (w.status === 'scheduled') {
        html += `<div class="ft-exlist">${w.exercises.map(previewExercise).join('')}</div>
          <div class="ft-actions">
            <button class="ft-btn ft-btn--primary" data-a="start">Start Workout</button>
            <button class="ft-btn" data-a="skip">Skip Workout</button>
            <details class="ft-inline"><summary class="ft-btn ft-btn--ghost">Reschedule</summary>
              <div class="ft-row"><input type="date" id="ft-resched-date" class="ft-in" min="${esc(d.date)}"><input type="time" id="ft-resched-time" class="ft-in" value="${esc(w.scheduled_time || '11:00')}">
              <button class="ft-btn" data-a="reschedule">Move</button></div></details>
            <details class="ft-inline"><summary class="ft-btn ft-btn--ghost">Change workout</summary>
              <div class="ft-row"><select id="ft-change-code" class="ft-in">${await templatesOptions(w.template_code)}</select>
              <button class="ft-btn" data-a="change">Switch</button></div></details>
          </div>`;
      } else if (w.status === 'in_progress') {
        const open = w.exercises.filter(e => e.status !== 'removed');
        html += `<div class="ft-exlist" id="ft-runner" data-wid="${w.id}">${open.map((e, i) => runnerExercise(e, i, open.length)).join('')}</div>
          <div class="ft-add"><select id="ft-add-ex" class="ft-in">${exerciseOptions(state.exercises, null)}</select>
            <button class="ft-btn" data-a="add-ex">Add exercise</button></div>
          <div class="ft-finish"><h4>Finish workout</h4>
            <div class="ft-grid">
              <label>Fatigue (1-5)<select id="ft-fat" class="ft-in"><option value="">-</option>${[1, 2, 3, 4, 5].map(i => `<option>${i}</option>`).join('')}</select></label>
              <label>Soreness<input id="ft-sore" class="ft-in" placeholder="e.g. chest, quads"></label>
              <label>Pain / discomfort<input id="ft-painn" class="ft-in" placeholder="optional"></label>
              <label>Notes<input id="ft-notes" class="ft-in" placeholder="optional"></label></div>
            <div class="ft-actions"><button class="ft-btn ft-btn--primary" data-a="finish">Finish Workout</button>
              <label class="ft-muted ft-check-inline"><input type="checkbox" id="ft-timer-on"${timerOn() ? ' checked' : ''}> Rest timer</label></div></div>`;
      } else {
        const ex = (w.exercises || []).filter(e => e.status !== 'removed' && e.sets && e.sets.length);
        if (ex.length) {
          html += `<div class="ft-exlist">${ex.map(e => `<div class="ft-ex ft-ex--preview"><div class="ft-ex-head"><div><b>${esc(e.name)}</b><small>${esc(e.equipment)} · ${esc(e.weight_mode_label)}</small></div>
            <span class="ft-target">${esc(e.status)}</span></div><div class="ft-prev">${esc(groupSets(e.sets.filter(s => s.completed && !s.is_warmup).map(s => ({ weight: s.weight_kg, reps: s.reps, side: s.side }))))}</div></div>`).join('')}</div>`;
        }
        if (w.fatigue || w.soreness || w.pain_notes || w.notes) {
          html += `<div class="ft-panel-note">${w.fatigue ? `Fatigue ${w.fatigue}/5. ` : ''}${esc([w.soreness, w.pain_notes, w.notes].filter(Boolean).join(' · '))}</div>`;
        }
        if (['skipped', 'rest_day'].includes(w.status) && !w.rescheduled_to) {
          html += `<div class="ft-actions"><button class="ft-btn" data-a="restore">Restore this workout</button>
            <details class="ft-inline"><summary class="ft-btn ft-btn--ghost">Do a different workout today</summary><div class="ft-row"><select id="ft-add-code" class="ft-in">${await templatesOptions()}</select>
            <button class="ft-btn" data-a="add-workout">Add</button></div></details></div>`;
        }
      }
      html += '</div>';
    }

    /* upcoming + notes */
    html += `<div class="ft-panel"><h3>Upcoming schedule</h3><div class="ft-up">${d.upcoming.map(u => `
      <div class="ft-up-row${u.kind === 'today' ? ' is-today' : ''}${u.kind === 'rest' ? ' is-rest' : ''}">
        <span class="ft-up-day">${esc(u.label)}</span>
        <span class="ft-up-name">${esc(u.name)}${u.kind === 'projected' ? ' <i>(projected)</i>' : ''}${u.origin && u.origin !== 'rotation' ? ` <i>(${esc(u.origin)})</i>` : ''}</span>
        <span class="ft-up-meta">${u.status !== 'rest_day' && u.status !== 'scheduled' ? statusBadge(u.status) : ''}${u.time && u.kind !== 'rest' ? ` ${esc(u.time)}` : ''}
          ${(u.conflicts || []).length ? `<span class="ft-conflict" title="Less than ~48 h since these were trained">recovery: ${esc(u.conflicts.join(', '))}</span>` : ''}</span></div>`).join('')}</div>
      <p class="ft-muted ft-foot">The rotation advances only when the pending workout is completed. Skipped or moved workouts keep their place and are never combined.
        <a href="#fitness/settings">Set next workout</a></p></div>`;
    if ((d.notes || []).length) {
      html += `<div class="ft-panel"><h3>Schedule changes</h3><ul class="ft-notes">${d.notes.map(e => `<li><span>${esc(e.ts.slice(5, 16).replace('T', ' '))}</span> ${esc(e.summary)}</li>`).join('')}</ul></div>`;
    }
    el.innerHTML = html;
    bindToday(el);
  }

  async function templatesOptions(sel) {
    const r = await api('/api/fitness/templates');
    return r.templates.map(t => `<option value="${esc(t.code)}"${t.code === sel ? ' selected' : ''}>${esc(t.name)}</option>`).join('');
  }

  function rowValues(row) {
    const g = f => row.querySelector(`[data-f="${f}"]`).value;
    return { weight_kg: g('weight_kg'), reps: g('reps'), rir: g('rir') };
  }

  function bindToday(el) {
    if (el._bound) return;
    el._bound = true;
    const w = () => state.today && state.today.workout;

    /* auto-save field edits */
    el.addEventListener('change', async e => {
      const inp = e.target;
      if (inp.id === 'ft-timer-on') { localStorage.setItem('ft.timer', inp.checked ? 'on' : 'off'); if (!inp.checked) stopTimer(); return; }
      const row = inp.closest('.ft-set');
      if (row && inp.dataset.f) {
        try { await api('/api/fitness/set/update', { id: +row.dataset.sid, [inp.dataset.f]: inp.value === '' ? null : inp.value }); }
        catch (err) { toast(err.message, false); }
        return;
      }
      const ex = inp.closest('.ft-ex');
      if (ex && inp.dataset.a === 'pain') { await act('/api/fitness/exercise/update', { id: +ex.dataset.weid, pain: inp.checked }); return; }
      if (ex && inp.dataset.a === 'note') { await act('/api/fitness/exercise/update', { id: +ex.dataset.weid, notes: inp.value }); }
    });

    el.addEventListener('click', async e => {
      const b = e.target.closest('[data-a]');
      if (!b || b.tagName === 'INPUT') return;
      const a = b.dataset.a;
      const ex = b.closest('.ft-ex');
      const weid = ex ? +ex.dataset.weid : null;
      const refresh = () => reload();

      if (a === 'start') return void act('/api/fitness/workout/start', { id: w().id }, refresh);
      if (a === 'skip') {
        const reason = prompt('Skip this workout? Optional reason (e.g. tired, busy, sick):', '');
        if (reason === null) return;
        return void act('/api/fitness/workout/skip', { id: w().id, reason }, refresh);
      }
      if (a === 'restore') return void act('/api/fitness/workout/restore', { id: w().id }, refresh);
      if (a === 'reschedule') {
        const date = $('#ft-resched-date').value;
        if (!date) return toast('Pick a date first.', false);
        return void act('/api/fitness/workout/reschedule', { id: w().id, date, time: $('#ft-resched-time').value }, refresh);
      }
      if (a === 'change') return void act('/api/fitness/workout/template', { id: w().id, code: $('#ft-change-code').value }, refresh);
      if (a === 'alt') return void act('/api/fitness/workout/template', { id: w().id, code: b.dataset.code }, refresh);
      if (a === 'rest') return void act('/api/fitness/workout/rest', { id: w().id }, refresh);
      if (a === 'add-workout') return void act('/api/fitness/workout/add', { date: state.today.date, code: $('#ft-add-code').value }, refresh);
      if (a === 'add-ex') return void act('/api/fitness/exercise/add', { workout_id: w().id, exercise_id: +$('#ft-add-ex').value }, refresh);
      if (a === 'finish') {
        const open = $$('.ft-set:not(.is-done):not(.is-warm)', el).length;
        if (open && !confirm(`${open} working set(s) are not confirmed. Finish anyway? The workout will be recorded as partially completed.`)) return;
        return void act('/api/fitness/workout/finish', {
          id: w().id, fatigue: $('#ft-fat').value || null, soreness: $('#ft-sore').value, pain_notes: $('#ft-painn').value, notes: $('#ft-notes').value,
        }, () => { stopTimer(); return reload(); });
      }

      if (a === 'check') {
        const row = b.closest('.ft-set');
        const done = row.classList.contains('is-done');
        const v = rowValues(row);
        try {
          await api('/api/fitness/set/update', { id: +row.dataset.sid, ...v, completed: !done });
          row.classList.toggle('is-done', !done);
          b.textContent = done ? '○' : '✓';
          const working = $$('.ft-set:not(.is-warm)', ex);
          const c = ex.querySelector('.ft-count'); const req = +c.textContent.split('/')[1];
          const got = working.filter(r => r.classList.contains('is-done')).length;
          c.textContent = `${got}/${req}`; c.classList.toggle('is-full', got >= req);
          if (!done && !row.classList.contains('is-warm')) startTimer(+ex.dataset.rest || 90, `Rest · ${ex.dataset.name}`);
        } catch (err) { toast(err.message, false); }
        return;
      }
      if (a === 'del-set') return void act('/api/fitness/set/delete', { id: +b.closest('.ft-set').dataset.sid }, refresh);
      if (a === 'add-set') return void act('/api/fitness/set/add', { workout_exercise_id: weid }, refresh);
      if (a === 'add-warm') return void act('/api/fitness/set/add', { workout_exercise_id: weid, is_warmup: true }, refresh);
      if (a === 'add-left') return void act('/api/fitness/set/add', { workout_exercise_id: weid, side: 'left' }, refresh);
      if (a === 'add-right') return void act('/api/fitness/set/add', { workout_exercise_id: weid, side: 'right' }, refresh);
      if (a === 'tech') {
        const v = b.dataset.v;
        return void act('/api/fitness/exercise/update', { id: weid, technique_ok: v === '' ? null : +v }, () => {
          $$('[data-a="tech"]', ex).forEach(x => { x.classList.toggle('is-on', x === b); x.classList.toggle('is-bad', x === b && v === '0'); });
        });
      }
      if (a === 'remove-ex') { if (confirm('Remove this exercise from today\'s workout?')) act('/api/fitness/exercise/remove', { id: weid }, refresh); return; }
      if (a === 'substitute') return void act('/api/fitness/exercise/substitute', { id: weid, exercise_id: +ex.querySelector('[data-r="sub"]').value }, refresh);
      if (a === 'up' || a === 'down') {
        const ids = $$('.ft-ex[data-weid]', el).map(x => +x.dataset.weid);
        const i = ids.indexOf(weid), j = a === 'up' ? i - 1 : i + 1;
        if (j < 0 || j >= ids.length) return;
        [ids[i], ids[j]] = [ids[j], ids[i]];
        return void act('/api/fitness/exercise/reorder', { workout_id: w().id, order: ids }, refresh);
      }
      if (a === 'use-weight') {
        const sets = $$('.ft-set:not(.is-done):not(.is-warm)', ex);
        try {
          for (const row of sets) await api('/api/fitness/set/update', { id: +row.dataset.sid, weight_kg: b.dataset.w });
          sets.forEach(row => { row.querySelector('[data-f="weight_kg"]').value = b.dataset.w; });
          toast(`Weight set to ${b.dataset.w} kg for the remaining sets.`, true);
        } catch (err) { toast(err.message, false); }
      }
    });
  }

  state.views.today = renderToday;

  return { api, act, esc, $, $$, n, kg, sgn, dshort, dlong, todayStr, toast, statusBadge, actionBadge, lineChart, state,
    load, reload, getExercises, exerciseOptions, templatesOptions, ICON, groupSets, isMobile, startTimer, stopTimer, timerOn, mobile: null };
})();

window.FT = FT;
window.Tabs.fitness = { load: FT.load };
