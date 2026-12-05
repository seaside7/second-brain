/* ═══════════════════════════════════════════════════════════════════
   tab-fitness-more.js - Fitness views other than Today:
   Strength, Body, History, Program, Reports, Settings.
   Registers on FT.views (see tab-fitness.js). Rule-based numbers only.
   ═══════════════════════════════════════════════════════════════════ */
'use strict';

(() => {
  const { api, act, esc, n, kg, sgn, dshort, dlong, todayStr, toast, lineChart, state, $, $$, statusBadge } = FT;
  const V = FT.state.views;

  const tile = (label, value, sub) => `<div class="ft-tile"><span class="ft-tile-l">${esc(label)}</span><b class="ft-tile-v">${esc(value)}</b><span class="ft-tile-s">${esc(sub || '')}</span></div>`;
  const settings = async () => { if (!state.settings) state.settings = (await api('/api/fitness/settings')).settings; return state.settings; };

  /* ═══════════════ STRENGTH ═══════════════ */
  V.progress = async el => {
    const d = await api('/api/fitness/dashboard');
    const ex = d.strength || [];
    if (!ex.length) { el.innerHTML = '<div class="ft-panel"><h3>Strength progress</h3><p class="ft-muted">No working sets logged yet. Finish a workout and your weight, rep and volume history appears here.</p></div>'; return; }
    const prs = ex.filter(e => e.pr && e.pr.max_weight != null);
    let html = `<div class="ft-tiles">${tile('Exercises tracked', ex.length, 'with working sets')}
      ${tile('Working sets', ex.reduce((a, e) => a + e.working_sets, 0), 'all time')}
      ${tile('Total sessions', Math.max(...ex.map(e => e.sessions)), 'most frequent exercise')}</div>
      <div class="ft-row ft-filter"><input id="ft-ex-filter" class="ft-in" placeholder="Filter exercises" aria-label="Filter exercises"></div><div id="ft-ex-list">`;
    html += ex.map(e => {
      const h = e.history, pr = e.pr || {};
      const rows = h.slice(-10).reverse().map(s => `<tr><td>${esc(dshort(s.date))}</td><td>${s.sets}</td><td>${esc(kg(s.top_weight))} × ${s.top_reps}</td><td>${s.total_reps}</td><td>${s.volume == null ? 'n/a' : n(s.volume, 0)}</td><td>${s.e1rm == null ? 'n/a' : n(s.e1rm)}</td></tr>`).join('');
      return `<details class="ft-card" data-name="${esc(e.name.toLowerCase())}"><summary>
        <span class="ft-card-t"><b>${esc(e.name)}</b><small>${esc(e.equipment)} · ${esc(e.weight_mode_label)}</small></span>
        <span class="ft-card-m">${e.sessions}× · ${esc(kg(e.first_weight))} → ${esc(kg(e.latest_weight))}${e.weight_change != null ? ` (${sgn(e.weight_change, 1)})` : ''}</span></summary>
        <div class="ft-card-b">
          <div class="ft-prs">${pr.max_weight != null ? `<span class="ft-pr">Heaviest ${esc(kg(pr.max_weight))} × ${pr.max_weight_reps} <i>${esc(dshort(pr.max_weight_date))}</i></span>` : ''}
            ${pr.best_e1rm != null ? `<span class="ft-pr">Best est. 1RM ${n(pr.best_e1rm)} kg <i>${esc(dshort(pr.best_e1rm_date))}</i></span>` : ''}
            ${pr.max_reps != null ? `<span class="ft-pr">Most reps ${pr.max_reps} <i>${esc(dshort(pr.max_reps_date))}</i></span>` : ''}
            <span class="ft-pr">Highest ${esc(kg(e.highest_weight))}</span></div>
          <div class="ft-charts">${lineChart({ title: 'Top-set weight', unit: 'kg', points: h.map(s => ({ x: s.date, y: s.top_weight })) })}
            ${lineChart({ title: 'Training volume', unit: 'kg × reps', dec: 0, points: h.map(s => ({ x: s.date, y: s.volume })) })}
            ${lineChart({ title: 'Top-set reps', unit: 'reps', dec: 0, points: h.map(s => ({ x: s.date, y: s.top_reps })) })}</div>
          <div class="table-scroll"><table class="ft-table"><thead><tr><th>Date</th><th>Sets</th><th>Top set</th><th>Reps</th><th>Volume</th><th>Est. 1RM</th></tr></thead><tbody>${rows}</tbody></table></div>
        </div></details>`;
    }).join('') + '</div><p class="ft-muted ft-foot">Volume and estimated 1RM are calculated from recorded sets. Weights depend on the recording method of each exercise (per dumbbell, stack, total...), so compare an exercise only with itself.</p>';
    el.innerHTML = html;
    $('#ft-ex-filter', el).addEventListener('input', e => {
      const q = e.target.value.trim().toLowerCase();
      $$('#ft-ex-list .ft-card', el).forEach(c => { c.hidden = q && !c.dataset.name.includes(q); });
    });
  };

  /* ═══════════════ BODY ═══════════════ */
  const SEG_FIELDS = ['lean_left_arm', 'lean_right_arm', 'lean_left_leg', 'lean_right_leg', 'lean_torso', 'fat_left_arm', 'fat_right_arm', 'fat_left_leg', 'fat_right_leg', 'fat_torso'];
  const PRIMARY = ['weight_kg', 'smm_kg', 'bf_pct', 'fat_mass_kg', 'visceral_level', 'visceral_area_cm2'];
  const EXTRA = ['lbm_kg', 'tbw_l', 'bio_age', 'bwi'];

  function scanForm(S, sc) {
    const M = S.metrics, v = k => (sc && sc[k] != null ? sc[k] : '');
    const field = k => `<label>${esc(M[k].label)} (${esc(M[k].unit)})<input class="ft-in" data-k="${k}" inputmode="decimal" value="${esc(v(k))}"></label>`;
    const now = new Date();
    const hhmm = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
    return `<form class="ft-scanform" data-id="${sc ? sc.id : ''}">
      <div class="ft-grid">
        <label>Scan date<input type="date" class="ft-in" data-k="scan_date" required value="${esc(sc ? sc.scan_date : todayStr())}"></label>
        <label>Scan time<input type="time" class="ft-in" data-k="scan_time" value="${esc(sc ? (sc.scan_time || '') : hhmm)}"></label>
        <label>Measured<select class="ft-in" data-k="condition">${Object.entries(S.conditions).map(([k, l]) => `<option value="${k}"${(sc ? sc.condition : 'before_training') === k ? ' selected' : ''}>${esc(l)}</option>`).join('')}</select></label>
      </div>
      <div class="ft-grid">${PRIMARY.map(field).join('')}</div>
      <details><summary class="ft-link">More metrics (lean mass, water, biological age, BWI)</summary><div class="ft-grid">${EXTRA.map(field).join('')}</div></details>
      <details><summary class="ft-link">Segmental lean and fat mass</summary><div class="ft-grid">${SEG_FIELDS.map(field).join('')}</div></details>
      <label>Notes<input class="ft-in" data-k="notes" value="${esc(sc ? sc.notes || '' : '')}" placeholder="e.g. fasted, after coffee, hydration"></label>
      ${sc ? '' : '<label>Evolt screenshots (optional)<input type="file" class="ft-in" id="ft-scan-files" accept="image/*,application/pdf" multiple></label>'}
      <p class="ft-muted">Exercise and hydration change Evolt results, so the measurement condition is saved with every scan.</p>
      <div class="ft-actions"><button type="submit" class="ft-btn ft-btn--primary">${sc ? 'Save changes' : 'Save scan'}</button>
        ${sc ? '<button type="button" class="ft-btn ft-btn--ghost" data-a="cancel-edit">Cancel</button>' : ''}</div></form>`;
  }

  const readFile = f => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(f); });

  V.body = async el => {
    const [sc, S] = await Promise.all([api('/api/fitness/scans'), settings()]);
    const sum = sc.summary, M = sum.metrics, base = sum.baseline;
    const tg = S.targets;
    const band = k => (tg[k] ? [tg[k].min, tg[k].max] : null);

    const progress = sc.targets.map(t => {
      const stat = { below: 'Below range', within: 'In range', above: 'Above range', unavailable: 'No data' }[t.status];
      const d = M[t.key].decimals;
      return `<div class="ft-target-card"><div class="ft-target-top"><b>${esc(t.label)}</b><span class="ft-badge ft-badge--${t.status === 'within' ? 'good' : t.status === 'unavailable' ? 'muted' : 'warn'}">${stat}</span></div>
        <div class="ft-target-v">${n(t.current, d)} <small>${esc(t.unit)}</small></div>
        <div class="ft-sub">Baseline ${n(t.baseline, d)} · target ${t.min != null ? n(t.min, d) : 'any'}-${t.max != null ? n(t.max, d) : 'any'}</div>
        ${t.progress_pct != null ? `<div class="ft-bar"><span style="width:${t.progress_pct}%"></span></div><div class="ft-sub">${t.progress_pct}% of the way from baseline to target min</div>` : ''}</div>`;
    }).join('');

    const chart = (k, title, extra = {}) => lineChart({ title, unit: M[k].unit, dec: M[k].decimals, baseline: base ? base[k] : null, band: band(k),
      points: sum.scans.map(s => ({ x: s.scan_date, y: s[k] })), ...extra });

    const delta = (k) => {
      const m = M[k]; const c = m.change_from_previous_scan;
      if (c == null) return 'n/a';
      const within = m.noise_band != null && Math.abs(c) < m.noise_band;
      return `${sgn(c, m.decimals)}${within ? ' <i class="ft-noise" title="Smaller than normal Evolt measurement variation">within noise</i>' : ''}`;
    };
    const tr = sum.trends || {};
    const trRow = (key, label) => {
      const t = tr[key];
      if (!t) return `<tr><td>${label}</td><td colspan="6" class="ft-muted">No scan near that date</td></tr>`;
      const c = t.changes;
      return `<tr><td>${label}<br><small>${esc(dshort(t.from_date))} → ${esc(dshort(t.to_date))}</small></td>
        <td>${t.same_condition ? 'same' : `<span class="ft-flag">${esc(t.from_condition)} vs ${esc(t.to_condition)}</span>`}</td>
        ${['weight_kg', 'smm_kg', 'bf_pct', 'fat_mass_kg', 'visceral_level'].map(k => `<td>${sgn(c[k], M[k].decimals)}</td>`).join('')}</tr>`;
    };

    const rows = PRIMARY.concat(['lbm_kg', 'tbw_l', 'bio_age', 'bwi']).map(k => {
      const m = M[k];
      return `<tr><td>${esc(m.label)} <small>${esc(m.unit)}</small></td><td>${n(m.baseline, m.decimals)}</td><td>${n(m.previous_scan, m.decimals)}</td><td><b>${n(m.latest, m.decimals)}</b></td>
        <td>${sgn(m.change_from_baseline, m.decimals)}</td><td>${delta(k)}</td></tr>`;
    }).join('');
    const seg = ['lean_left_arm', 'lean_right_arm', 'lean_left_leg', 'lean_right_leg', 'lean_torso'].map(k => {
      const m = M[k]; return `<tr><td>${esc(m.label)}</td><td>${n(m.baseline, 2)}</td><td><b>${n(m.latest, 2)}</b></td><td>${sgn(m.change_from_baseline, 2)}</td></tr>`;
    }).join('');
    const L = sum.latest;
    const asym = (a, b) => (L && L[a] != null && L[b] != null ? sgn(L[a] - L[b], 2) + ' kg' : 'n/a');

    const list = sum.scans.slice().reverse().map(s => `<div class="ft-scan" data-id="${s.id}">
      <div class="ft-scan-top"><b>${esc(dlong(s.scan_date))}${s.scan_time ? ' · ' + esc(s.scan_time) : ''}</b>
        <span class="ft-badge ft-badge--muted">${esc(s.condition_label)}</span>${s.is_baseline ? '<span class="ft-badge ft-badge--p2">Baseline</span>' : ''}</div>
      <div class="ft-sub">${n(s.weight_kg)} kg · SMM ${n(s.smm_kg)} kg · BF ${n(s.bf_pct)}% · fat ${n(s.fat_mass_kg)} kg · visceral ${n(s.visceral_level, 0)} (${n(s.visceral_area_cm2, 0)} cm²)</div>
      ${s.notes ? `<div class="ft-sub">${esc(s.notes)}</div>` : ''}
      <div class="ft-row">${(s.attachments || []).map(a => `<a class="ft-link" target="_blank" rel="noopener" href="/api/fitness/scan/file?id=${a.id}">${esc(a.filename)}</a><button class="ft-x" data-a="del-att" data-id="${a.id}" aria-label="Remove attachment">×</button>`).join('')}
        <label class="ft-link ft-attach">+ attach<input type="file" hidden data-a="attach" accept="image/*,application/pdf"></label>
        <button class="ft-mini" data-a="edit-scan">Edit</button>${s.is_baseline ? '' : '<button class="ft-mini ft-mini--warn" data-a="del-scan">Delete</button>'}</div>
      <div class="ft-edit-slot"></div></div>`).join('');

    el.innerHTML = `
      <div class="ft-panel"><h3>Progress toward targets</h3><div class="ft-targets">${progress}</div>
        <p class="ft-muted ft-foot">${esc(sum.note)}</p></div>
      <div class="ft-panel"><h3>Body composition history</h3><div class="ft-charts">
        ${chart('weight_kg', 'Body weight')}${chart('smm_kg', 'Skeletal muscle mass')}${chart('bf_pct', 'Body fat percentage')}
        ${chart('visceral_level', 'Visceral fat level')}${chart('fat_mass_kg', 'Total fat mass')}${chart('visceral_area_cm2', 'Visceral fat area')}</div>
        <p class="ft-muted ft-foot">Dashed line = baseline. Green band = your target range (editable in Settings).</p></div>
      <div class="ft-panel"><h3>Change summary</h3><div class="table-scroll"><table class="ft-table"><thead><tr><th>Metric</th><th>Baseline</th><th>Previous scan</th><th>Latest</th><th>vs baseline</th><th>vs previous scan</th></tr></thead><tbody>${rows}</tbody></table></div>
        <h4>Trends</h4><div class="table-scroll"><table class="ft-table"><thead><tr><th>Window</th><th>Conditions</th><th>Weight</th><th>SMM</th><th>BF %</th><th>Fat kg</th><th>Visceral</th></tr></thead><tbody>
          ${trRow('weekly', 'Weekly')}${trRow('monthly', 'Monthly')}${trRow('three_month', 'Three-month')}</tbody></table></div>
        <h4>Segmental lean mass</h4><div class="table-scroll"><table class="ft-table"><thead><tr><th>Segment</th><th>Baseline kg</th><th>Latest kg</th><th>Change</th></tr></thead><tbody>${seg}</tbody></table></div>
        <p class="ft-muted ft-foot">Left minus right (latest scan): arm ${asym('lean_left_arm', 'lean_right_arm')}, leg ${asym('lean_left_leg', 'lean_right_leg')}. A "within noise" tag means the change is smaller than normal Evolt measurement variation and should not be read as real gain or loss.</p></div>
      <div class="ft-panel"><h3>Add a scan</h3>${scanForm(S)}</div>
      <div class="ft-panel"><h3>All scans</h3><div class="ft-scans">${list}</div></div>`;

    const reloadBody = () => FT.reload();
    el.addEventListener('submit', async e => {
      e.preventDefault();
      const form = e.target.closest('form'); if (!form) return;
      const body = {};
      $$('[data-k]', form).forEach(i => { body[i.dataset.k] = i.value === '' ? null : i.value; });
      const id = form.dataset.id;
      try {
        let r;
        if (id) r = await api('/api/fitness/scan/update', { id: +id, ...body });
        else {
          r = await api('/api/fitness/scan/add', body);
          const files = $('#ft-scan-files', form);
          for (const f of (files ? [...files.files] : [])) await api('/api/fitness/scan/attach', { id: r.scan.id, filename: f.name, data: await readFile(f) });
        }
        toast('Scan saved.', true); reloadBody();
      } catch (err) { toast(err.message, false); }
    });
    el.addEventListener('change', async e => {
      if (e.target.dataset.a !== 'attach' || !e.target.files[0]) return;
      const id = +e.target.closest('.ft-scan').dataset.id, f = e.target.files[0];
      try { await api('/api/fitness/scan/attach', { id, filename: f.name, data: await readFile(f) }); toast('Attached.', true); reloadBody(); }
      catch (err) { toast(err.message, false); }
    });
    el.addEventListener('click', async e => {
      const b = e.target.closest('[data-a]'); if (!b) return;
      const card = b.closest('.ft-scan');
      if (b.dataset.a === 'edit-scan') {
        const s = sum.scans.find(x => x.id === +card.dataset.id);
        card.querySelector('.ft-edit-slot').innerHTML = scanForm(S, s);
      } else if (b.dataset.a === 'cancel-edit') card.querySelector('.ft-edit-slot').innerHTML = '';
      else if (b.dataset.a === 'del-scan') { if (confirm('Delete this scan and its attachments?')) act('/api/fitness/scan/delete', { id: +card.dataset.id }, reloadBody); }
      else if (b.dataset.a === 'del-att') act('/api/fitness/scan/attachment/delete', { id: +b.dataset.id }, reloadBody);
    });
  };

  /* ═══════════════ HISTORY / CONSISTENCY ═══════════════ */
  let calMonth = null;
  const COLOR = { completed: 'good', partial: 'warn', skipped: 'muted', scheduled: 'p2', in_progress: 'p1', rest_day: 'rest' };

  V.history = async el => {
    const d = await api('/api/fitness/dashboard');
    const c = d.consistency, wk = c.week, mo = c.month, tw = c.twelve_weeks;
    const weeks = Object.entries(tw.by_week);
    const maxW = Math.max(5, ...weeks.map(([, v]) => v));
    const rec = d.recovery.map(r => `<tr><td>${esc(r.label)}</td><td>${r.last_trained ? esc(r.last_trained.replace('T', ' ')) : 'n/a'}</td>
      <td>${r.hours_since == null ? 'n/a' : n(r.hours_since, 0) + ' h'}</td>
      <td>${r.ready == null ? 'never trained' : r.ready ? '<span class="ft-badge ft-badge--good">Recovered</span>' : `ready in ${n(r.hours_to_ready, 0)} h`}</td></tr>`).join('');
    el.innerHTML = `
      <div class="ft-tiles">${tile('This week', `${wk.sessions_done} done`, `${wk.skipped} skipped`)}
        ${tile('This month', `${mo.sessions_done} done`, `${mo.skipped} skipped · ${mo.partial} partial`)}
        ${tile('12-week average', tw.per_week == null ? 'n/a' : `${n(tw.per_week, 1)} / wk`, 'sessions per week')}
        ${tile('Completion', tw.completion_pct == null ? 'n/a' : `${tw.completion_pct}%`, `${tw.completed} completed of ${tw.total_scheduled}`)}</div>
      <div class="ft-panel"><h3>Weekly training frequency</h3><div class="ft-bars">${weeks.length ? weeks.map(([k, v]) => `<div class="ft-bar-col" title="Week of ${esc(k)}: ${v}"><span style="height:${Math.round(100 * v / maxW)}%"></span><small>${esc(dshort(k))}</small><em>${v}</em></div>`).join('') : '<p class="ft-muted">No completed workouts yet.</p>'}</div></div>
      <div class="ft-panel"><div class="ft-panel-head"><h3>Calendar</h3><div class="ft-row"><button class="ft-icon" data-a="prev" aria-label="Previous month">◀</button><b id="ft-cal-title"></b><button class="ft-icon" data-a="next" aria-label="Next month">▶</button></div></div>
        <div id="ft-cal"></div><div id="ft-cal-detail"></div></div>
      <div class="ft-panel"><h3>Last trained and estimated recovery</h3><div class="table-scroll"><table class="ft-table"><thead><tr><th>Muscle group</th><th>Last direct session</th><th>Since</th><th>Recovery (about 48 h)</th></tr></thead><tbody>${rec}</tbody></table></div></div>`;

    const drawCal = async () => {
      const [y, m] = calMonth.split('-').map(Number);
      const r = await api(`/api/fitness/calendar?month=${calMonth}`);
      const by = Object.fromEntries(r.days.map(x => [x.date, x]));
      const first = new Date(y, m - 1, 1), last = new Date(y, m, 0);
      const pad = (first.getDay() + 6) % 7;
      let cells = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map(x => `<div class="ft-cal-h">${x}</div>`).join('') + '<div></div>'.repeat(pad);
      for (let i = 1; i <= last.getDate(); i++) {
        const ds = `${calMonth}-${String(i).padStart(2, '0')}`, w = by[ds];
        const cls = w ? COLOR[w.status] || 'muted' : '';
        const lbl = w ? (w.status === 'skipped' && w.moved ? 'Moved' : (w.name || 'Rest')) : '';
        cells += `<button class="ft-cal-c${cls ? ' is-' + cls : ''}${ds === todayStr() ? ' is-today' : ''}" data-d="${ds}" data-id="${w ? w.id : ''}"><span>${i}</span><small>${esc(lbl)}</small></button>`;
      }
      $('#ft-cal', el).innerHTML = `<div class="ft-cal">${cells}</div>
        <div class="ft-legend"><span class="is-good">Completed</span><span class="is-warn">Partial</span><span class="is-muted">Skipped</span><span class="is-p2">Scheduled</span></div>`;
      $('#ft-cal-title', el).textContent = first.toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });
    };
    calMonth = calMonth || todayStr().slice(0, 7);
    await drawCal();
    el.addEventListener('click', async e => {
      const b = e.target.closest('[data-a],[data-d]'); if (!b) return;
      if (b.dataset.a === 'prev' || b.dataset.a === 'next') {
        const [y, m] = calMonth.split('-').map(Number);
        const dt = new Date(y, m - 1 + (b.dataset.a === 'next' ? 1 : -1), 1);
        calMonth = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}`;
        return drawCal();
      }
      if (b.dataset.d && b.dataset.id) {
        const r = await api(`/api/fitness/workout?id=${b.dataset.id}`); const w = r.workout;
        const exs = (w.exercises || []).filter(x => x.status !== 'removed');
        $('#ft-cal-detail', el).innerHTML = `<div class="ft-detail"><h4>${esc(dlong(w.date))} · ${esc(w.name || 'Rest')} ${statusBadge(w.status)}</h4>
          <div class="ft-sub">${w.duration_min ? n(w.duration_min, 0) + ' min · ' : ''}${w.fatigue ? 'fatigue ' + w.fatigue + '/5 · ' : ''}${esc([w.skip_reason, w.soreness, w.pain_notes, w.notes].filter(Boolean).join(' · '))}</div>
          ${exs.map(x => `<div class="ft-prev"><span>${esc(x.name)} <small>(${esc(x.equipment)})</small></span> ${esc(FT.groupSets((x.sets || []).filter(s => s.completed && !s.is_warmup).map(s => ({ weight: s.weight_kg, reps: s.reps, side: s.side }))) || 'no sets recorded')}</div>`).join('')}</div>`;
      } else if (b.dataset.d) $('#ft-cal-detail', el).innerHTML = '';
    });
  };

  /* ═══════════════ PROGRAM (templates) ═══════════════ */
  V.program = async el => {
    const [tp, exs, S] = await Promise.all([api('/api/fitness/templates'), FT.getExercises(), settings()]);
    const opts = sel => FT.exerciseOptions(exs, sel);
    const row = x => `<div class="ft-trow" data-ex="${x.exercise_id}"><select class="ft-in ft-tex" data-f="exercise_id">${opts(x.exercise_id)}</select>
      <input class="ft-in" data-f="sets" inputmode="numeric" value="${x.sets}" aria-label="Sets"><span>×</span>
      <input class="ft-in" data-f="rep_min" inputmode="numeric" value="${x.rep_min}" aria-label="Min reps"><span>-</span>
      <input class="ft-in" data-f="rep_max" inputmode="numeric" value="${x.rep_max}" aria-label="Max reps">
      <button class="ft-icon" data-a="t-up" aria-label="Move up">▲</button><button class="ft-icon" data-a="t-down" aria-label="Move down">▼</button><button class="ft-x" data-a="t-del" aria-label="Remove">×</button></div>`;
    const card = t => `<details class="ft-card" data-code="${esc(t.code)}"><summary><span class="ft-card-t"><b>${esc(t.name)}</b><small>${esc(t.focus || '')}</small></span>
      <span class="ft-card-m">${t.exercises.length} exercises${t.in_rotation ? '' : ' · not in rotation'}</span></summary><div class="ft-card-b">
      <div class="ft-grid"><label>Name<input class="ft-in" data-t="name" value="${esc(t.name)}"></label><label>Focus<input class="ft-in" data-t="focus" value="${esc(t.focus || '')}"></label></div>
      <div class="ft-trows">${t.exercises.map(row).join('')}</div>
      <div class="ft-row"><select class="ft-in" data-t="add">${opts(null)}</select><button class="ft-mini" data-a="t-add">+ Add exercise</button></div>
      <div class="ft-actions"><button class="ft-btn ft-btn--primary" data-a="t-save">Save workout</button>
        ${t.in_rotation ? '' : '<button class="ft-btn ft-btn--ghost" data-a="t-archive">Archive</button>'}</div></div></details>`;
    el.innerHTML = `<div class="ft-panel"><h3>Workout program</h3>
      <p class="ft-muted">Rotation: ${tp.rotation.map(c => esc((tp.templates.find(t => t.code === c) || {}).name || c)).join(' → ')}. Edit order and membership in Settings. Changes apply to future sessions; past sessions keep what you actually did.</p>
      ${tp.templates.map(card).join('')}
      <div class="ft-actions"><button class="ft-btn" data-a="t-new">+ New workout</button></div></div>
      <div class="ft-panel"><h3>Add a custom exercise</h3><form id="ft-newex" class="ft-grid">
        <label>Name<input class="ft-in" name="name" required></label>
        <label>Equipment<select class="ft-in" name="equipment">${S.equipment.map(e => `<option>${esc(e)}</option>`).join('')}</select></label>
        <label>Weight is recorded as<select class="ft-in" name="weight_mode">${Object.entries(S.weight_modes).map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join('')}</select></label>
        <label>Smallest weight step (kg)<input class="ft-in" name="increment_kg" inputmode="decimal" value="2.5"></label>
        <label>Primary muscles<select class="ft-in" name="primary_muscles" multiple size="5">${Object.entries(S.muscles).map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join('')}</select></label>
        <label>Secondary muscles<select class="ft-in" name="secondary_muscles" multiple size="5">${Object.entries(S.muscles).map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join('')}</select></label>
        <label class="ft-check-inline"><input type="checkbox" name="is_compound"> Compound lift</label>
        <label class="ft-check-inline"><input type="checkbox" name="is_unilateral"> One side at a time (left / right)</label>
        <div class="ft-actions"><button class="ft-btn ft-btn--primary" type="submit">Create exercise</button></div></form></div>`;

    el.addEventListener('submit', async e => {
      if (e.target.id !== 'ft-newex') return;
      e.preventDefault();
      const f = e.target, fd = new FormData(f);
      const body = { name: fd.get('name'), equipment: fd.get('equipment'), weight_mode: fd.get('weight_mode'), increment_kg: fd.get('increment_kg'),
        primary_muscles: fd.getAll('primary_muscles'), secondary_muscles: fd.getAll('secondary_muscles'),
        is_compound: f.is_compound.checked, is_unilateral: f.is_unilateral.checked };
      try { await api('/api/fitness/exercise/define', body); state.exercises = null; toast('Exercise created.', true); FT.reload(); } catch (err) { toast(err.message, false); }
    });
    const collect = card => ({
      code: card.dataset.code || null, name: $('[data-t="name"]', card).value, focus: $('[data-t="focus"]', card).value,
      exercises: $$('.ft-trow', card).map(r => ({ exercise_id: +$('[data-f="exercise_id"]', r).value, sets: +$('[data-f="sets"]', r).value, rep_min: +$('[data-f="rep_min"]', r).value, rep_max: +$('[data-f="rep_max"]', r).value })),
    });
    el.addEventListener('click', async e => {
      const b = e.target.closest('[data-a]'); if (!b) return;
      const a = b.dataset.a, card = b.closest('.ft-card'), r = b.closest('.ft-trow');
      if (a === 't-up' && r.previousElementSibling) r.parentNode.insertBefore(r, r.previousElementSibling);
      else if (a === 't-down' && r.nextElementSibling) r.parentNode.insertBefore(r.nextElementSibling, r);
      else if (a === 't-del') r.remove();
      else if (a === 't-add') { const id = +$('[data-t="add"]', card).value; const ex = exs.find(x => x.id === id); $('.ft-trows', card).insertAdjacentHTML('beforeend', row({ exercise_id: id, sets: 3, rep_min: ex && ex.is_compound ? 6 : 10, rep_max: ex && ex.is_compound ? 10 : 15 })); }
      else if (a === 't-save') act('/api/fitness/template/save', collect(card), () => { toast('Workout saved.', true); FT.reload(); });
      else if (a === 't-archive') { if (confirm('Archive this workout? History is kept.')) act('/api/fitness/template/delete', { code: card.dataset.code }, () => FT.reload()); }
      else if (a === 't-new') {
        const name = prompt('Name for the new workout:'); if (!name) return;
        act('/api/fitness/template/save', { name, focus: '', exercises: [{ exercise_id: exs[0].id, sets: 3, rep_min: 8, rep_max: 12 }] }, () => FT.reload());
      }
    });
  };

  /* ═══════════════ REPORTS ═══════════════ */
  V.reports = async el => {
    const periods = [['7d', 'Last 7 days'], ['14d', 'Last 14 days'], ['30d', 'Last 30 days'], ['90d', 'Last 90 days'], ['custom', 'Custom range'], ['all', 'All-time history']];
    el.innerHTML = `<div class="ft-panel"><h3>Fitness report (PDF)</h3>
      <p class="ft-muted">A complete A4 report with selectable text: profile and goals, consistency, body composition, strength, muscle groups, every logged set, program changes and recovery notes. Built for sharing with a coach or uploading to ChatGPT. It contains recorded data and rule-based calculations only, no AI commentary.</p>
      <div class="ft-chips">${periods.map(([k, l], i) => `<button class="ft-chip${i === 2 ? ' is-active' : ''}" data-p="${k}">${l}</button>`).join('')}</div>
      <div class="ft-row" id="ft-custom" hidden><label>From <input type="date" id="ft-from" class="ft-in"></label><label>To <input type="date" id="ft-to" class="ft-in" value="${todayStr()}"></label></div>
      <div id="ft-rp" class="ft-rp"></div>
      <div class="ft-actions"><a class="ft-btn ft-btn--primary" id="ft-dl" href="#" download>Download PDF</a></div></div>`;
    let period = '30d';
    const qs = () => {
      let q = `period=${period}`;
      if (period === 'custom') { q += `&start=${$('#ft-from').value}&end=${$('#ft-to').value}`; }
      return q;
    };
    const refresh = async () => {
      $('#ft-custom').hidden = period !== 'custom';
      const dl = $('#ft-dl'), rp = $('#ft-rp');
      if (period === 'custom' && (!$('#ft-from').value || !$('#ft-to').value)) { rp.innerHTML = '<span class="ft-muted">Pick a start and end date.</span>'; dl.classList.add('is-disabled'); return; }
      dl.classList.remove('is-disabled');
      try {
        const r = await api(`/api/fitness/report/preview?${qs()}`);
        const s = r.summary;
        rp.innerHTML = `<div class="ft-tiles">${tile('Period', `${r.period.start} to ${r.period.end}`, `${r.period.days} days`)}${tile('Sessions done', s.sessions_done, `${s.completed} completed · ${s.partial} partial`)}
          ${tile('Skipped', s.skipped, `${s.rescheduled} rescheduled`)}${tile('Completion', s.completion_pct == null ? 'n/a' : s.completion_pct + '%', 'completed / scheduled')}</div>
          <p class="ft-muted">File: <b>${esc(r.filename)}</b></p>`;
        dl.href = `/api/fitness/report?${qs()}`; dl.setAttribute('download', r.filename);
      } catch (err) { rp.innerHTML = `<div class="load-error">${esc(err.message)}</div>`; dl.classList.add('is-disabled'); }
    };
    el.addEventListener('click', e => {
      const b = e.target.closest('[data-p]'); if (b) { period = b.dataset.p; $$('.ft-chip', el).forEach(x => x.classList.toggle('is-active', x === b)); refresh(); }
      if (e.target.closest('#ft-dl') && e.target.closest('#ft-dl').classList.contains('is-disabled')) e.preventDefault();
    });
    el.addEventListener('change', e => { if (e.target.id === 'ft-from' || e.target.id === 'ft-to') refresh(); });
    refresh();
  };

  /* ═══════════════ SETTINGS ═══════════════ */
  V.settings = async el => {
    const [S, tp] = await Promise.all([settings(), api('/api/fitness/templates')]);
    const nameOf = c => (tp.templates.find(t => t.code === c) || {}).name || c;
    const tg = S.targets, sc = S.schedule, rt = S.rest_timer;
    const tgRow = (k, label, unit) => `<div class="ft-trow"><b>${label} <small>${unit}</small></b>
      <label>min<input class="ft-in" data-tg="${k}.min" inputmode="decimal" value="${tg[k].min == null ? '' : tg[k].min}"></label>
      <label>max<input class="ft-in" data-tg="${k}.max" inputmode="decimal" value="${tg[k].max == null ? '' : tg[k].max}"></label></div>`;
    const rot = S.rotation;
    el.innerHTML = `
      <div class="ft-panel"><h3>Fitness targets</h3>${tgRow('weight_kg', 'Body weight', 'kg')}${tgRow('smm_kg', 'Skeletal muscle mass', 'kg')}${tgRow('bf_pct', 'Body fat', '%')}${tgRow('visceral_level', 'Visceral fat level', 'level')}
        <label>Notes<input class="ft-in" id="ft-tg-notes" value="${esc(tg.notes || '')}"></label>
        <div class="ft-actions"><button class="ft-btn ft-btn--primary" data-a="save-targets">Save targets</button></div></div>
      <div class="ft-panel"><h3>Schedule</h3><div class="ft-days" id="ft-days">${['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((d, i) => `<label class="ft-chip${sc.training_days.includes(i) ? ' is-active' : ''}"><input type="checkbox" hidden value="${i}"${sc.training_days.includes(i) ? ' checked' : ''}>${d}</label>`).join('')}</div>
        <div class="ft-grid"><label>Window start<input type="time" id="ft-ws" class="ft-in" value="${esc(sc.window_start)}"></label><label>Window end<input type="time" id="ft-we" class="ft-in" value="${esc(sc.window_end)}"></label>
          <label>Recovery between same-muscle sessions (h)<input id="ft-rh" class="ft-in" inputmode="numeric" value="${sc.recovery_hours}"></label>
          <label>Partial counts as done at (share of sets)<input id="ft-pr" class="ft-in" inputmode="decimal" value="${sc.partial_advance_ratio}"></label></div>
        <p class="ft-muted">Time zone: ${esc(sc.timezone)}. Weekends are rest days unless you add a workout manually.</p>
        <div class="ft-actions"><button class="ft-btn ft-btn--primary" data-a="save-schedule">Save schedule</button></div></div>
      <div class="ft-panel"><h3>Rotation</h3><p class="ft-muted">The rotation advances when the pending workout is completed, never on a fixed weekday.</p>
        <div id="ft-rot">${rot.map(c => `<div class="ft-trow" data-code="${esc(c)}"><b>${esc(nameOf(c))}</b>
          <button class="ft-icon" data-a="r-up">▲</button><button class="ft-icon" data-a="r-down">▼</button><button class="ft-x" data-a="r-del">×</button></div>`).join('')}</div>
        <div class="ft-row"><select id="ft-rot-add" class="ft-in">${tp.templates.filter(t => !rot.includes(t.code)).map(t => `<option value="${esc(t.code)}">${esc(t.name)}</option>`).join('')}</select><button class="ft-mini" data-a="r-add">+ Add to rotation</button></div>
        <div class="ft-actions"><button class="ft-btn ft-btn--primary" data-a="save-rotation">Save rotation</button></div>
        <h4>Next workout (manual override)</h4>
        <div class="ft-row"><select id="ft-next" class="ft-in">${rot.map(c => `<option value="${esc(c)}"${c === S.next_code ? ' selected' : ''}>${esc(nameOf(c))}</option>`).join('')}</select><button class="ft-btn" data-a="set-next">Make this the next workout</button></div></div>
      <div class="ft-panel"><h3>Rest timer (seconds)</h3>
        <div class="ft-grid"><label>Compound min<input class="ft-in" data-rt="compound.min" value="${rt.compound.min}"></label><label>Compound max<input class="ft-in" data-rt="compound.max" value="${rt.compound.max}"></label><label>Compound default<input class="ft-in" data-rt="compound.default" value="${rt.compound.default}"></label>
          <label>Isolation min<input class="ft-in" data-rt="isolation.min" value="${rt.isolation.min}"></label><label>Isolation max<input class="ft-in" data-rt="isolation.max" value="${rt.isolation.max}"></label><label>Isolation default<input class="ft-in" data-rt="isolation.default" value="${rt.isolation.default}"></label></div>
        <div class="ft-actions"><button class="ft-btn ft-btn--primary" data-a="save-timer">Save timer</button></div></div>`;

    const saved = r => { state.settings = r.settings; toast('Saved.', true); };
    el.addEventListener('change', e => { const l = e.target.closest('.ft-days label'); if (l) l.classList.toggle('is-active', e.target.checked); });
    el.addEventListener('click', async e => {
      const b = e.target.closest('[data-a]'); if (!b) return;
      const a = b.dataset.a, r = b.closest('.ft-trow');
      try {
        if (a === 'save-targets') {
          const t = { notes: $('#ft-tg-notes').value };
          $$('[data-tg]', el).forEach(i => { const [k, m] = i.dataset.tg.split('.'); (t[k] = t[k] || {})[m] = i.value; });
          saved(await api('/api/fitness/settings/update', { targets: t }));
        } else if (a === 'save-schedule') {
          saved(await api('/api/fitness/settings/update', { schedule: { training_days: $$('#ft-days input:checked', el).map(i => +i.value), window_start: $('#ft-ws').value, window_end: $('#ft-we').value, recovery_hours: $('#ft-rh').value, partial_advance_ratio: $('#ft-pr').value } }));
        } else if (a === 'r-up' && r.previousElementSibling) r.parentNode.insertBefore(r, r.previousElementSibling);
        else if (a === 'r-down' && r.nextElementSibling) r.parentNode.insertBefore(r.nextElementSibling, r);
        else if (a === 'r-del') r.remove();
        else if (a === 'r-add') {
          const sel = $('#ft-rot-add'); if (!sel.value) return;
          $('#ft-rot').insertAdjacentHTML('beforeend', `<div class="ft-trow" data-code="${esc(sel.value)}"><b>${esc(sel.options[sel.selectedIndex].text)}</b><button class="ft-icon" data-a="r-up">▲</button><button class="ft-icon" data-a="r-down">▼</button><button class="ft-x" data-a="r-del">×</button></div>`);
          sel.remove(sel.selectedIndex);
        } else if (a === 'save-rotation') { saved(await api('/api/fitness/settings/update', { rotation: $$('#ft-rot .ft-trow', el).map(x => x.dataset.code) })); FT.reload(); }
        else if (a === 'set-next') { await act('/api/fitness/rotation/next', { code: $('#ft-next').value }, () => { state.settings = null; }); }
        else if (a === 'save-timer') {
          const t = {}; $$('[data-rt]', el).forEach(i => { const [k, m] = i.dataset.rt.split('.'); (t[k] = t[k] || {})[m] = i.value; });
          saved(await api('/api/fitness/settings/update', { rest_timer: t }));
        }
      } catch (err) { toast(err.message, false); }
    });
  };
})();
