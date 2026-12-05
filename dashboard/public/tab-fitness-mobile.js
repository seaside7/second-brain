/* ═══════════════════════════════════════════════════════════════════
   tab-fitness-mobile.js - phone layout for the Today screen.

   Used only when (max-width: 700px). The desktop layout in tab-fitness.js is
   untouched. Two modes:
     overview  - big hero card, huge Start button, exercise list, schedule
     workout   - one exercise at a time, +/- steppers, big Complete Set button,
                 fixed bottom action bar, everything else in bottom sheets
   Same API and rules as desktop (all suggestions are rule-based, no AI).
   ═══════════════════════════════════════════════════════════════════ */
'use strict';

(() => {
  const { api, esc, n, kg, dshort, dlong, toast, state, $, $$, actionBadge, groupSets, startTimer, stopTimer } = FT;
  const M = { idx: 0, wid: null, open: new Set(), tick: null };

  const svg = p => `<svg class="ftm-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${p}</svg>`;
  const I = {
    check: svg('<path d="M4.5 12.5 9.5 17.5 19.5 6.5"/>'), play: svg('<path d="M7 4.5v15l12-7.5Z"/>'),
    list: svg('<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>'), more: svg('<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>'),
    left: svg('<path d="M15 5.5 8.5 12 15 18.5"/>'), right: svg('<path d="M9 5.5 15.5 12 9 18.5"/>'), minus: svg('<path d="M5 12h14"/>'), plus: svg('<path d="M12 5v14M5 12h14"/>'),
    alert: svg('<path d="M12 4 2.5 20h19Z"/><path d="M12 10v4.5M12 17.5h.01"/>'),
  };

  const vib = ms => { try { navigator.vibrate && navigator.vibrate(ms); } catch (_) {} };
  const addDays = (s, k) => { const d = new Date(s + 'T00:00:00'); d.setDate(d.getDate() + k); const p = x => String(x).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`; };

  /* ── bottom sheet ── */
  function sheet(html) {
    $('.ftm-sheet-root') && $('.ftm-sheet-root').remove();
    const root = document.createElement('div');
    root.className = 'ftm-sheet-root';
    root.innerHTML = `<div class="ftm-backdrop"></div><div class="ftm-sheet" role="dialog" aria-modal="true"><div class="ftm-grab"></div>${html}</div>`;
    document.body.appendChild(root);
    requestAnimationFrame(() => root.classList.add('is-open'));
    const close = () => { root.classList.remove('is-open'); setTimeout(() => root.remove(), 220); };
    $('.ftm-backdrop', root).addEventListener('click', close);
    return { root, close };
  }

  async function rerender() {
    const y = window.scrollY;
    const d = await api('/api/fitness/today');
    renderToday($('#ft-body'), d);
    window.scrollTo(0, y);
  }

  async function post(path, body, { silent } = {}) {
    try {
      const r = await api(path, body);
      if (r && r.explanation && !silent) toast(r.explanation, true);
      return r || {};
    } catch (e) { toast(e.message, false); return null; }
  }

  /* ═══════════ entry ═══════════ */
  function renderToday(el, d) {
    state.today = d;
    const w = d.workout;
    const run = !!(w && w.status === 'in_progress');
    const app = el.closest('.ftm-app');
    if (app) app.classList.toggle('ftm-run', run);
    document.body.classList.toggle('ft-run', run);
    clearInterval(M.tick);
    if (run && M.wid !== w.id) {                       // jump to the first exercise that still needs work
      M.wid = w.id; M.open.clear();
      const exs = w.exercises.filter(e => e.status !== 'removed');
      const i = exs.findIndex(e => !isDone(e));
      M.idx = i < 0 ? exs.length - 1 : i;
    }
    el.innerHTML = run ? runner(w) : overview(w, d);
    bind(el);
    if (run) { elapsed(w); M.tick = setInterval(() => elapsed(w), 15000); }
  }

  /* ═══════════ overview (not started / finished / rest) ═══════════ */
  const muscleChips = (w, MUS) => {
    const seen = [];
    (w.exercises || []).filter(e => e.status !== 'removed').forEach(e => (e.primary_muscles || []).forEach(m => { if (!seen.includes(m)) seen.push(m); }));
    return seen.map(m => `<span>${esc((MUS || {})[m] || m)}</span>`).join('');
  };

  function upcoming(d) {
    const items = (d.upcoming || []).filter(u => u.kind !== 'today');
    return `<section class="ftm-block"><h2>Coming up</h2><div class="ftm-hscroll">${items.map(u => `
      <div class="ftm-day${u.kind === 'rest' ? ' is-rest' : ''}"><small>${esc(u.label)}</small><b>${esc(u.name)}</b>
        ${(u.conflicts || []).length ? `<em>${esc(u.conflicts[0])} still recovering</em>` : u.kind === 'projected' ? '<em>projected</em>' : ''}</div>`).join('')}</div></section>`;
  }

  function notes(d) {
    if (!(d.notes || []).length) return '';
    return `<section class="ftm-block"><h2>Schedule changes</h2>${d.notes.slice(0, 3).map(e => `<p class="ftm-note">${esc(e.summary)}</p>`).join('')}</section>`;
  }

  function overview(w, d) {
    const MUS = (state.settings || {}).muscles || {};
    const dateLine = `${esc(dlong(d.date))}`;
    if (!w) {
      return `<section class="ftm-hero ftm-hero--rest"><div class="ftm-eyebrow">${dateLine}</div><h1>Rest day</h1>
        <p>${d.is_training_day ? 'No workout planned today.' : 'Weekend. Recovery is part of the plan.'}<br>Next up: <b>${esc(d.next_name)}</b></p></section>
        <button class="ftm-btn ftm-btn--big" data-a="add-workout">Train anyway</button>${upcoming(d)}${notes(d)}`;
    }
    const exs = w.exercises.filter(e => e.status !== 'removed');
    const sets = exs.reduce((a, e) => a + (e.target_sets || 0), 0);
    const open = w.status === 'scheduled';
    const cls = { completed: 'ftm-hero--done', partial: 'ftm-hero--part', skipped: 'ftm-hero--skip', rest_day: 'ftm-hero--rest' }[w.status] || '';
    const label = { scheduled: 'Scheduled', completed: 'Completed', partial: 'Partially completed', skipped: 'Skipped', rest_day: 'Rest day' }[w.status] || w.status;
    let h = `<section class="ftm-hero ${cls}"><div class="ftm-eyebrow">${dateLine}</div>
      <h1>${esc(w.name || 'Rest Day')}</h1>
      <div class="ftm-pill">${esc(label)}${open && w.scheduled_time ? ` · ${esc(w.scheduled_time)}` : ''}${w.duration_min ? ` · ${Math.round(w.duration_min)} min` : ''}</div>
      ${w.skip_reason && !open ? `<p>${esc(w.skip_reason)}</p>` : ''}
      <div class="ftm-chips">${muscleChips(w, MUS)}</div>
      <div class="ftm-stats"><div><b>${exs.length}</b><span>exercises</span></div><div><b>${sets}</b><span>sets</span></div><div><b>${esc(d.window.split('-')[0])}</b><span>window</span></div></div></section>`;

    if (d.recovery && open) {
      const alt = d.recovery.alternative;
      h += `<section class="ftm-warn"><div class="ftm-warn-h">${I.alert}<b>Recovery check</b></div><p>${esc(d.recovery.explanation)}</p>
        ${alt.type === 'workout' ? `<button class="ftm-btn" data-a="alt" data-code="${esc(alt.code)}">Do ${esc(alt.name)} instead</button>` : ''}
        <button class="ftm-btn ftm-btn--ghost" data-a="rest">Take a rest day</button></section>`;
    }

    if (open) {
      h += `<button class="ftm-btn ftm-btn--big ftm-btn--go" data-a="start">${I.play}<span>Start workout</span></button>
        <div class="ftm-row2"><button class="ftm-btn" data-a="skip-sheet">Skip</button><button class="ftm-btn" data-a="move-sheet">Move</button><button class="ftm-btn" data-a="change-sheet">Change</button></div>`;
    } else if (['skipped', 'rest_day'].includes(w.status) && !w.rescheduled_to) {
      h += `<button class="ftm-btn ftm-btn--big" data-a="restore">Restore workout</button><button class="ftm-btn" data-a="add-workout">Do a different workout</button>`;
    }
    if (w.fatigue || w.soreness || w.pain_notes || w.notes) {
      h += `<p class="ftm-note">${w.fatigue ? `Fatigue ${w.fatigue}/5. ` : ''}${esc([w.soreness, w.pain_notes, w.notes].filter(Boolean).join(' · '))}</p>`;
    }

    h += `<section class="ftm-block"><h2>${open ? 'Exercises' : 'What you did'}</h2>${exs.map(e => {
      const s = e.suggestion || {};
      const done = (e.sets || []).filter(x => x.completed && !x.is_warmup);
      return `<div class="ftm-ex-row"><div class="ftm-ex-main"><b>${esc(e.name)}</b>
        <small>${esc(e.equipment)}${e.is_unilateral ? ' · left/right' : ''}</small>
        ${open ? `<small>${e.previous ? 'Last: ' + esc(groupSets(e.previous.sets)) : 'No history yet'}</small>` : `<small>${esc(groupSets(done.map(x => ({ weight: x.weight_kg, reps: x.reps, side: x.side }))) || 'no sets logged')}</small>`}</div>
        <div class="ftm-ex-side"><span class="ftm-target">${e.target_sets} × ${e.rep_min}-${e.rep_max}</span>${open && s.action ? actionBadge(s.action) : ''}</div></div>`;
    }).join('')}</section>${upcoming(d)}${notes(d)}`;
    return h;
  }

  /* ═══════════ workout mode ═══════════ */
  const workingSets = e => (e.sets || []).filter(s => !s.is_warmup);
  const isDone = e => { const ws = workingSets(e); return ws.length > 0 && ws.every(s => s.completed); };
  const activeSet = e => workingSets(e).find(s => !s.completed);

  function elapsed(w) {
    const el = $('.ftm-elapsed');
    if (!el) return clearInterval(M.tick);
    const t = Math.max(0, Math.floor((Date.now() - new Date(w.started_at).getTime()) / 60000));
    el.textContent = `${t} min`;
  }

  function stepper(field, value, label, unit) {
    return `<div class="ftm-step" data-f="${field}"><span class="ftm-step-l">${unit.toLowerCase() === label.toLowerCase() ? label : `${label} · ${unit}`}</span>
      <div><button class="ftm-sbtn" data-a="step" data-d="-1" aria-label="Decrease ${label}">${I.minus}</button>
      <input class="ftm-num" inputmode="decimal" data-f="${field}" value="${value == null ? '' : value}" placeholder="–" aria-label="${label}">
      <button class="ftm-sbtn" data-a="step" data-d="1" aria-label="Increase ${label}">${I.plus}</button></div></div>`;
  }

  function setCard(s, ex, activeId) {
    const label = `${s.is_warmup ? 'Warm-up ' : 'Set '}${s.set_no}${s.side !== 'both' ? ` · ${s.side === 'left' ? 'Left' : 'Right'}` : ''}`;
    const expanded = s.id === activeId || M.open.has(s.id);
    const val = `${s.weight_kg == null ? '–' : kg(s.weight_kg)} × ${s.reps == null ? '–' : s.reps}${s.rir != null ? ` · RIR ${s.rir}` : ''}`;
    if (!expanded) {
      return `<button class="ftm-set-sum${s.completed ? ' is-done' : ''}" data-a="open-set" data-sid="${s.id}"><span class="ftm-set-l">${esc(label)}</span><span class="ftm-set-v">${esc(val)}</span><span class="ftm-set-c">${s.completed ? I.check : ''}</span></button>`;
    }
    const rir = ['0', '1', '2', '3', '4'].map(v => `<button class="ftm-rir${String(s.rir) === v ? ' is-on' : ''}" data-a="rir" data-v="${v}">${v === '4' ? '4+' : v}</button>`).join('');
    return `<div class="ftm-set${s.id === activeId ? ' is-active' : ''}${s.completed ? ' is-done' : ''}${s.is_warmup ? ' is-warm' : ''}" data-sid="${s.id}" data-step="${ex.increment_kg || 2.5}" data-rir="${s.rir == null ? '' : s.rir}">
      <div class="ftm-set-top"><b>${esc(label)}</b>${s.completed ? `<span class="ftm-done-tag">${I.check} Done</span>` : ''}
        <span class="ftm-set-tools">${s.completed ? '<button class="ftm-link" data-a="undo-set">Undo</button>' : ''}<button class="ftm-link ftm-link--warn" data-a="del-set">Delete</button></span></div>
      <div class="ftm-steps">${stepper('weight_kg', s.weight_kg, 'Weight', ex.weight_mode_label && ex.weight_mode === 'dumbbell_each' ? 'kg each' : 'kg')}${stepper('reps', s.reps, 'Reps', 'reps')}</div>
      <div class="ftm-rirs"><span>Reps left in tank</span><div>${rir}</div></div>
      ${!s.completed && s.id !== activeId ? '<button class="ftm-btn ftm-btn--soft" data-a="complete-this">Mark set done</button>' : ''}</div>`;
  }

  function runner(w) {
    const exs = w.exercises.filter(e => e.status !== 'removed');
    M.idx = Math.max(0, Math.min(M.idx, exs.length - 1));
    const ex = exs[M.idx];
    const act = activeSet(ex);
    const last = M.idx === exs.length - 1;
    const allDone = !act;
    const sug = ex.suggestion;
    const segs = exs.map((e, i) => {
      const ws = workingSets(e), done = ws.filter(s => s.completed).length;
      return `<i class="${i === M.idx ? 'is-cur ' : ''}${done >= ws.length && ws.length ? 'is-full' : done ? 'is-part' : ''}"></i>`;
    }).join('');
    const warm = (ex.sets || []).filter(s => s.is_warmup), work = workingSets(ex);
    const doneCount = work.filter(s => s.completed).length;

    let primary;
    if (act) primary = `<button class="ftm-btn ftm-btn--big ftm-btn--go" data-a="complete">${I.check}<span>Complete set ${act.set_no}${act.side !== 'both' ? ' · ' + (act.side === 'left' ? 'L' : 'R') : ''}</span></button>`;
    else if (!last) primary = `<button class="ftm-btn ftm-btn--big ftm-btn--go" data-a="next"><span>Next exercise</span>${I.right}</button>`;
    else primary = `<button class="ftm-btn ftm-btn--big ftm-btn--go" data-a="finish-sheet"><span>Finish workout</span>${I.check}</button>`;

    return `<header class="ftm-run-top"><a class="ftm-back" href="#today" aria-label="Leave workout (stays in progress)">‹</a>
        <div class="ftm-run-title"><b>${esc(w.name)}</b><span class="ftm-elapsed">0 min</span></div>
        <button class="ftm-iconbtn" data-a="list-sheet" aria-label="All exercises">${I.list}</button></header>
      <div class="ftm-progress">${segs}</div>
      <div class="ftm-run-main">
        <div class="ftm-exhead"><small>Exercise ${M.idx + 1} of ${exs.length}</small>
          <h1>${esc(ex.name)}</h1>
          <p>${esc(ex.equipment)} · ${esc(ex.weight_mode_label)}${ex.is_unilateral ? ' · left & right' : ''}</p>
          <div class="ftm-target-row"><span class="ftm-pill">Target ${ex.target_sets} × ${ex.rep_min}-${ex.rep_max}</span><span class="ftm-pill ftm-pill--soft">${doneCount}/${work.length} sets</span>
            <button class="ftm-iconbtn ftm-iconbtn--sm" data-a="more-sheet" aria-label="Exercise options">${I.more}</button></div></div>
        <div class="ftm-last">${ex.previous ? `<span>Last time · ${esc(dshort(ex.previous.date))}</span><b>${esc(groupSets(ex.previous.sets))}</b>` : '<span>No history yet. Your first session sets the baseline.</span>'}</div>
        ${sug && sug.action !== 'insufficient' ? `<div class="ftm-sug">${actionBadge(sug.action)}<p>${esc(sug.reason)}</p>
          ${(sug.needs_confirmation || sug.action === 'consider_reducing') && sug.suggested_weight != null ? `<button class="ftm-btn ftm-btn--soft" data-a="use-weight" data-w="${sug.suggested_weight}">Use ${esc(kg(sug.suggested_weight))}</button>` : ''}
          ${(sug.flags || []).map(f => `<p class="ftm-flag">${esc(f)}</p>`).join('')}</div>` : ''}
        <div class="ftm-sets">${warm.map(s => setCard(s, ex, act && act.id)).join('')}${work.map(s => setCard(s, ex, act && act.id)).join('')}</div>
      </div>
      <div class="ftm-actionbar"><button class="ftm-sbtn ftm-sbtn--nav" data-a="prev" aria-label="Previous exercise"${M.idx === 0 ? ' disabled' : ''}>${I.left}</button>${primary}
        <button class="ftm-sbtn ftm-sbtn--nav" data-a="next" aria-label="Next exercise"${last ? ' disabled' : ''}>${I.right}</button></div>`;
  }

  /* ═══════════ interactions ═══════════ */
  const curW = () => state.today && state.today.workout;
  const curEx = () => { const exs = curW().exercises.filter(e => e.status !== 'removed'); return exs[M.idx]; };
  const readSet = card => ({
    weight_kg: $('.ftm-num[data-f="weight_kg"]', card).value.replace(',', '.'),
    reps: $('.ftm-num[data-f="reps"]', card).value,
    rir: card.dataset.rir,
  });

  function bind(el) {
    if (el._m) return;
    el._m = true;

    el.addEventListener('change', async e => {
      const inp = e.target.closest('.ftm-num'); if (!inp) return;
      const card = inp.closest('.ftm-set');
      await post('/api/fitness/set/update', { id: +card.dataset.sid, [inp.dataset.f]: inp.value === '' ? null : inp.value.replace(',', '.') }, { silent: true });
    });

    el.addEventListener('click', async e => {
      const b = e.target.closest('[data-a]'); if (!b) return;
      const a = b.dataset.a, d = state.today, w = d && d.workout;
      const card = b.closest('.ftm-set');

      /* overview actions */
      if (a === 'start') { vib(20); if (await post('/api/fitness/workout/start', { id: w.id })) { M.wid = null; await rerender(); window.scrollTo(0, 0); } return; }
      if (a === 'skip-sheet') return skipSheet(w);
      if (a === 'move-sheet') return moveSheet(w, d);
      if (a === 'change-sheet') return templateSheet('Change workout', code => post('/api/fitness/workout/template', { id: w.id, code }).then(rerender), w.template_code);
      if (a === 'add-workout') return templateSheet('Choose a workout', code => post('/api/fitness/workout/add', { date: d.date, code }).then(rerender));
      if (a === 'alt') { if (await post('/api/fitness/workout/template', { id: w.id, code: b.dataset.code })) rerender(); return; }
      if (a === 'rest') { if (await post('/api/fitness/workout/rest', { id: w.id })) rerender(); return; }
      if (a === 'restore') { if (await post('/api/fitness/workout/restore', { id: w.id })) rerender(); return; }

      /* workout mode */
      if (a === 'step') {
        const inp = $('.ftm-num[data-f="' + b.closest('.ftm-step').dataset.f + '"]', card);
        const isW = inp.dataset.f === 'weight_kg';
        const step = isW ? parseFloat(card.dataset.step) || 2.5 : 1;
        const cur = parseFloat((inp.value || '').replace(',', '.'));
        const base = Number.isFinite(cur) ? cur : (isW ? ((curEx().suggestion || {}).weight || 0) : 0);
        const next = Math.max(0, Math.round((base + step * +b.dataset.d) * 100) / 100);
        inp.value = next;
        vib(8);
        await post('/api/fitness/set/update', { id: +card.dataset.sid, [inp.dataset.f]: next }, { silent: true });
        return;
      }
      if (a === 'rir') {
        const on = b.classList.contains('is-on');
        $$('.ftm-rir', card).forEach(x => x.classList.remove('is-on'));
        card.dataset.rir = on ? '' : b.dataset.v;
        if (!on) b.classList.add('is-on');
        await post('/api/fitness/set/update', { id: +card.dataset.sid, rir: on ? null : b.dataset.v }, { silent: true });
        return;
      }
      if (a === 'complete' || a === 'complete-this') {
        const c = a === 'complete' ? $('.ftm-set.is-active') : card;
        if (!c) return;
        const v = readSet(c);
        if (v.reps === '') { toast('Enter the reps first.', false); $('.ftm-num[data-f="reps"]', c).focus(); return; }
        vib(25);
        const ex = curEx();
        if (await post('/api/fitness/set/update', { id: +c.dataset.sid, ...v, completed: true }, { silent: true })) {
          if (!c.classList.contains('is-warm')) {
            startTimer((ex.rest_timer || {}).default || 90, 'Rest');
            /* carry the weight (and reps) forward to the sets still empty, like most gym apps */
            const me = (ex.sets || []).find(x => x.id === +c.dataset.sid);
            const same = me ? me.side : 'both';
            for (const x of workingSets(ex)) {
              if (x.completed || x.id === +c.dataset.sid || x.side !== same) continue;
              const fill = {};
              if (x.weight_kg == null && v.weight_kg !== '') fill.weight_kg = v.weight_kg;
              if (x.reps == null && v.reps !== '') fill.reps = v.reps;
              if (Object.keys(fill).length) await post('/api/fitness/set/update', { id: x.id, ...fill }, { silent: true });
            }
          }
          M.open.delete(+c.dataset.sid);
          await rerender();
        }
        return;
      }
      if (a === 'open-set') { const id = +b.dataset.sid; M.open.has(id) ? M.open.delete(id) : M.open.add(id); return rerender(); }
      if (a === 'undo-set') { await post('/api/fitness/set/update', { id: +card.dataset.sid, completed: false }, { silent: true }); M.open.add(+card.dataset.sid); return rerender(); }
      if (a === 'del-set') { if (await post('/api/fitness/set/delete', { id: +card.dataset.sid }, { silent: true })) rerender(); return; }
      if (a === 'next') { M.idx++; M.open.clear(); stopTimer(); await rerender(); window.scrollTo(0, 0); return; }
      if (a === 'prev') { M.idx--; M.open.clear(); await rerender(); window.scrollTo(0, 0); return; }
      if (a === 'use-weight') {
        const ex = curEx(); const todo = workingSets(ex).filter(s => !s.completed);
        for (const s of todo) await post('/api/fitness/set/update', { id: s.id, weight_kg: b.dataset.w }, { silent: true });
        toast(`Weight set to ${b.dataset.w} kg for the remaining sets.`, true);
        return rerender();
      }
      if (a === 'list-sheet') return listSheet(w);
      if (a === 'more-sheet') return moreSheet(curEx(), w);
      if (a === 'finish-sheet') return finishSheet(w);
    });
  }

  /* ═══════════ sheets ═══════════ */
  function skipSheet(w) {
    const s = sheet(`<h2>Skip ${esc(w.name)}?</h2><p class="ftm-sub">It keeps its place in the rotation and moves to the next training day.</p>
      <div class="ftm-list">${['Tired', 'Busy', 'Sick', 'Travelling', 'Pain or injury', 'No reason'].map(r => `<button class="ftm-opt" data-r="${esc(r)}">${esc(r)}</button>`).join('')}</div>
      <button class="ftm-btn ftm-btn--ghost" data-close>Cancel</button>`);
    s.root.addEventListener('click', async e => {
      if (e.target.closest('[data-close]')) return s.close();
      const o = e.target.closest('[data-r]'); if (!o) return;
      s.close();
      await post('/api/fitness/workout/skip', { id: w.id, reason: o.dataset.r === 'No reason' ? '' : o.dataset.r });
      rerender();
    });
  }

  function moveSheet(w, d) {
    const tomorrow = addDays(d.date, 1);
    const next = (d.upcoming || []).find(u => u.kind === 'projected');
    const s = sheet(`<h2>Move ${esc(w.name)}</h2>
      <div class="ftm-list"><button class="ftm-opt" data-date="${tomorrow}">Tomorrow<small>${esc(dshort(tomorrow))}</small></button>
        ${next ? `<button class="ftm-opt" data-date="${next.date}">Next training day<small>${esc(next.label)}</small></button>` : ''}</div>
      <label class="ftm-field">Pick a date<input type="date" id="ftm-md" min="${esc(d.date)}"></label>
      <label class="ftm-field">Time<input type="time" id="ftm-mt" value="${esc(w.scheduled_time || '11:00')}"></label>
      <button class="ftm-btn ftm-btn--big" data-go>Move workout</button>`);
    const go = async date => { if (!date) return toast('Pick a date.', false); s.close(); await post('/api/fitness/workout/reschedule', { id: w.id, date, time: $('#ftm-mt', s.root).value }); rerender(); };
    s.root.addEventListener('click', e => {
      const o = e.target.closest('[data-date]'); if (o) return go(o.dataset.date);
      if (e.target.closest('[data-go]')) go($('#ftm-md', s.root).value);
    });
  }

  async function templateSheet(title, onPick, current) {
    const r = await api('/api/fitness/templates');
    const s = sheet(`<h2>${esc(title)}</h2><div class="ftm-list">${r.templates.map(t =>
      `<button class="ftm-opt${t.code === current ? ' is-cur' : ''}" data-code="${esc(t.code)}">${esc(t.name)}<small>${esc(t.focus || '')}</small></button>`).join('')}</div>`);
    s.root.addEventListener('click', async e => { const o = e.target.closest('[data-code]'); if (!o) return; s.close(); await onPick(o.dataset.code); });
  }

  function listSheet(w) {
    const exs = w.exercises.filter(e => e.status !== 'removed');
    const s = sheet(`<h2>Exercises</h2><div class="ftm-list">${exs.map((e, i) => {
      const ws = workingSets(e), done = ws.filter(x => x.completed).length;
      return `<button class="ftm-opt${i === M.idx ? ' is-cur' : ''}" data-i="${i}"><span>${esc(e.name)}</span><small>${done}/${ws.length} sets${isDone(e) ? ' · done' : ''}</small></button>`;
    }).join('')}</div>
      <label class="ftm-field">Add an exercise<select id="ftm-addex"></select></label><button class="ftm-btn" data-add>Add exercise</button>`);
    FT.getExercises().then(list => { $('#ftm-addex', s.root).innerHTML = FT.exerciseOptions(list, null); });
    s.root.addEventListener('click', async e => {
      const o = e.target.closest('[data-i]'); if (o) { M.idx = +o.dataset.i; M.open.clear(); s.close(); return rerender(); }
      if (e.target.closest('[data-add]')) {
        s.close();
        if (await post('/api/fitness/exercise/add', { workout_id: w.id, exercise_id: +$('#ftm-addex', s.root).value })) { M.idx = 9999; rerender(); }
      }
    });
  }

  function moreSheet(ex, w) {
    const tech = ex.technique_ok;
    const s = sheet(`<h2>${esc(ex.name)}</h2>
      <div class="ftm-list">
        <button class="ftm-opt" data-m="warm">Add warm-up set</button>
        <button class="ftm-opt" data-m="set">Add extra set</button>
        ${ex.is_unilateral ? '<button class="ftm-opt" data-m="left">Add left set</button><button class="ftm-opt" data-m="right">Add right set</button>' : ''}</div>
      <div class="ftm-field"><span>Technique</span><div class="ftm-seg">
        <button data-t="" class="${tech == null ? 'is-on' : ''}">Not rated</button><button data-t="1" class="${tech === 1 ? 'is-on' : ''}">Good</button><button data-t="0" class="${tech === 0 ? 'is-on is-bad' : ''}">Poor</button></div></div>
      <label class="ftm-check"><input type="checkbox" id="ftm-pain"${ex.pain ? ' checked' : ''}> Pain or discomfort</label>
      <label class="ftm-field">Notes<input id="ftm-note" value="${esc(ex.notes || '')}" placeholder="Optional"></label>
      <label class="ftm-field">Substitute with<select id="ftm-sub"></select></label>
      <div class="ftm-row2"><button class="ftm-btn" data-m="save">Save</button><button class="ftm-btn" data-m="sub">Substitute</button><button class="ftm-btn ftm-btn--warn" data-m="remove">Remove</button></div>`);
    FT.getExercises().then(list => { $('#ftm-sub', s.root).innerHTML = FT.exerciseOptions(list, null); });
    let techVal = tech;
    s.root.addEventListener('click', async e => {
      const t = e.target.closest('[data-t]');
      if (t) { techVal = t.dataset.t === '' ? null : +t.dataset.t; $$('.ftm-seg button', s.root).forEach(x => { x.classList.toggle('is-on', x === t); x.classList.toggle('is-bad', x === t && t.dataset.t === '0'); }); return; }
      const m = e.target.closest('[data-m]'); if (!m) return;
      const k = m.dataset.m, id = ex.id;
      let ok = true;
      if (k === 'warm') ok = await post('/api/fitness/set/add', { workout_exercise_id: id, is_warmup: true }, { silent: true });
      else if (k === 'set') ok = await post('/api/fitness/set/add', { workout_exercise_id: id }, { silent: true });
      else if (k === 'left' || k === 'right') ok = await post('/api/fitness/set/add', { workout_exercise_id: id, side: k }, { silent: true });
      else if (k === 'save') ok = await post('/api/fitness/exercise/update', { id, technique_ok: techVal, pain: $('#ftm-pain', s.root).checked, notes: $('#ftm-note', s.root).value }, { silent: true });
      else if (k === 'sub') ok = await post('/api/fitness/exercise/substitute', { id, exercise_id: +$('#ftm-sub', s.root).value });
      else if (k === 'remove') { if (!confirm('Remove this exercise from today?')) return; ok = await post('/api/fitness/exercise/remove', { id }); if (ok) M.idx = Math.max(0, M.idx - 1); }
      if (ok) { s.close(); rerender(); }
    });
  }

  function finishSheet(w) {
    const exs = w.exercises.filter(e => e.status !== 'removed');
    const open = exs.reduce((a, e) => a + workingSets(e).filter(s => !s.completed).length, 0);
    const s = sheet(`<h2>Finish workout</h2>
      <p class="ftm-sub">${open ? `${open} set${open > 1 ? 's' : ''} not logged. The workout will be saved as partially completed.` : 'All sets logged. Nice work.'}</p>
      <div class="ftm-field"><span>How tired are you?</span><div class="ftm-fat">${[1, 2, 3, 4, 5].map(i => `<button data-fat="${i}">${i}</button>`).join('')}</div><small class="ftm-hint">1 = fresh, 5 = wrecked</small></div>
      <label class="ftm-field">Soreness<input id="ftm-sore" placeholder="e.g. chest, quads"></label>
      <label class="ftm-field">Pain or discomfort<input id="ftm-pn" placeholder="Optional"></label>
      <label class="ftm-field">Notes<input id="ftm-nt" placeholder="Optional"></label>
      <button class="ftm-btn ftm-btn--big ftm-btn--go" data-fin><span>Finish workout</span>${I.check}</button>`);
    let fat = null;
    s.root.addEventListener('click', async e => {
      const f = e.target.closest('[data-fat]');
      if (f) { fat = +f.dataset.fat; $$('.ftm-fat button', s.root).forEach(x => x.classList.toggle('is-on', x === f)); return; }
      if (!e.target.closest('[data-fin]')) return;
      s.close(); stopTimer(); vib(40);
      const r = await post('/api/fitness/workout/finish', { id: w.id, fatigue: fat, soreness: $('#ftm-sore', s.root).value, pain_notes: $('#ftm-pn', s.root).value, notes: $('#ftm-nt', s.root).value });
      M.wid = null;
      if (r) { await rerender(); window.scrollTo(0, 0); }
    });
  }

  FT.mobile = { renderToday };
})();
