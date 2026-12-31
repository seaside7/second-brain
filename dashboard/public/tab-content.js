/* ═══════════════════════════════════════════════════════════════════
   tab-content.js - Content Tracker (personal, owner only)

   Cost breakdown per episode from the AI Content Studio database:
   total vs monthly / per-episode caps, by phase, by provider, and by
   stage + model (calls, tokens, web searches, estimated vs actual).
   Read-only. Data: GET /api/content-tracker/summary, /episode?code=
   ═══════════════════════════════════════════════════════════════════ */
'use strict';

window.Tabs = window.Tabs || {};

window.Tabs.content = (() => {
  const esc = s => U.esc(String(s == null ? '' : s));
  const rp = n => 'Rp' + Math.round(Number(n) || 0).toLocaleString('id-ID');
  const num = n => (Number(n) || 0).toLocaleString('id-ID');
  const state = { data: null, open: null, detail: {}, err: null };

  const CSS = `
  .ct-wrap{display:flex;flex-direction:column;gap:16px;max-width:1100px}
  .ct-head{display:flex;flex-wrap:wrap;gap:12px;align-items:stretch}
  .ct-tile{flex:1 1 200px;background:var(--bg-card);border:1px solid var(--border,#e5e7eb);border-radius:12px;padding:14px 16px;box-shadow:var(--shadow-card)}
  .ct-tile .k{font-size:12px;color:var(--text-muted,#667085);text-transform:uppercase;letter-spacing:.04em}
  .ct-tile .v{font-size:22px;font-weight:650;margin-top:4px}
  .ct-tile .s{font-size:12px;color:var(--text-muted,#667085);margin-top:2px}
  .ct-bar{height:6px;border-radius:4px;background:var(--bg-card-hover,#f2f4f7);overflow:hidden;margin-top:8px}
  .ct-bar>span{display:block;height:100%;background:var(--accent,#3b82f6)}
  .ct-bar.warn>span{background:#ec835a}.ct-bar.crit>span{background:#d03b3b}
  .ct-ep{background:var(--bg-card);border:1px solid var(--border,#e5e7eb);border-radius:12px;box-shadow:var(--shadow-card)}
  .ct-ep>button{all:unset;cursor:pointer;display:flex;gap:12px;align-items:center;width:100%;box-sizing:border-box;padding:14px 16px}
  .ct-ep>button:focus-visible{outline:2px solid var(--accent,#3b82f6);outline-offset:-2px;border-radius:12px}
  .ct-ep .code{font-weight:650;min-width:90px}
  .ct-ep .meta{flex:1;color:var(--text-muted,#667085);font-size:13px}
  .ct-ep .tot{font-weight:650;font-variant-numeric:tabular-nums}
  .ct-ep .chev{transition:transform .15s}.ct-ep.open .chev{transform:rotate(90deg)}
  .ct-body{padding:0 16px 16px;display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:16px}
  .ct-body h4{margin:0 0 8px;font-size:13px;color:var(--text-muted,#667085);font-weight:600}
  .ct-row{display:flex;justify-content:space-between;gap:8px;font-size:13px;padding:3px 0;font-variant-numeric:tabular-nums}
  .ct-row .lbl{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .ct-tbl{grid-column:1/-1;overflow-x:auto}
  .ct-tbl table{width:100%;border-collapse:collapse;font-size:12.5px}
  .ct-tbl th,.ct-tbl td{padding:6px 8px;border-bottom:1px solid var(--border,#eaecf0);text-align:right;white-space:nowrap}
  .ct-tbl th:nth-child(-n+3),.ct-tbl td:nth-child(-n+3){text-align:left}
  .ct-tbl th{color:var(--text-muted,#667085);font-weight:600}
  .ct-chip{display:inline-block;font-size:11px;padding:1px 7px;border-radius:10px;background:var(--bg-card-hover,#f2f4f7);margin-left:6px}
  .ct-note{font-size:12px;color:var(--text-muted,#667085)}
  .ct-empty{padding:28px;text-align:center;color:var(--text-muted,#667085)}`;

  function barClass(p) { return p >= 100 ? 'crit' : p >= 80 ? 'warn' : ''; }

  function tile(k, v, s, pct) {
    const bar = pct == null ? '' :
      `<div class="ct-bar ${barClass(pct)}" role="img" aria-label="${Math.round(pct)}% used"><span style="width:${Math.min(100, pct)}%"></span></div>`;
    return `<div class="ct-tile"><div class="k">${esc(k)}</div><div class="v">${v}</div>${s ? `<div class="s">${s}</div>` : ''}${bar}</div>`;
  }

  function rows(obj) {
    const entries = Object.entries(obj || {}).sort((a, b) => b[1] - a[1]);
    if (!entries.length) return '<div class="ct-note">No costs yet.</div>';
    return entries.map(([k, v]) => `<div class="ct-row"><span class="lbl">${esc(k)}</span><span>${rp(v)}</span></div>`).join('');
  }

  function stageTable(list) {
    if (!list || !list.length) return '';
    const units = u => Object.entries(u || {}).map(([k, v]) => `${num(v)} ${k}`).join(', ');
    return `<div class="ct-tbl"><h4>By stage and model</h4><table>
      <thead><tr><th>Stage</th><th>Model</th><th>Provider</th><th>Calls</th><th>In tokens</th><th>Out tokens</th><th>Searches</th><th>Other units</th><th>Cost</th></tr></thead>
      <tbody>${list.map(s => `<tr><td>${esc(s.stage)}<span class="ct-chip">${esc(s.phase)}</span></td><td>${esc(s.model)}</td><td>${esc(s.provider)}</td>
        <td>${num(s.calls)}</td><td>${num(s.input_tokens)}</td><td>${num(s.output_tokens)}</td><td>${num(s.web_searches)}</td>
        <td>${esc(units(s.units))}</td><td>${rp(s.cost_idr)}${s.estimated_calls ? ' <span class="ct-chip" title="Some calls had no usage report; cost is the estimate">est.</span>' : ''}</td></tr>`).join('')}</tbody>
    </table></div>`;
  }

  function pubs(list) {
    if (!list || !list.length) return '';
    return `<div class="ct-tbl"><h4>Uploads (YouTube)</h4><table>
      <thead><tr><th>Lang</th><th>Channel</th><th>Video</th><th>Privacy</th><th>State</th><th>Thumbnail</th><th>Captions</th></tr></thead>
      <tbody>${list.map(p => `<tr><td>${esc(String(p.language || '').toUpperCase())}</td><td>${esc(p.channel || p.channel_key)}</td>
        <td>${p.link ? `<a href="${esc(p.studio)}" target="_blank" rel="noopener">${esc(p.video_id)}</a>` : '-'}</td>
        <td>${esc(p.privacy || '-')}</td><td>${esc(p.state)}</td><td>${esc(String(p.thumbnail_state || '-').slice(0, 40))}</td>
        <td>${esc(String(p.captions_state || '-').slice(0, 30))}</td></tr>`).join('')}</tbody></table></div>`;
  }

  function episodeCard(ep, caps) {
    const open = state.open === ep.episode;
    const d = open ? (state.detail[ep.episode] || ep) : ep;
    const cap = caps.MAX_JOB_COST_IDR || 0;
    const jobs = ep.jobs || [];
    const states = [...new Set(jobs.map(j => j.state))].join(', ');
    const id = `ct-ep-${esc(ep.episode)}`;
    return `<div class="ct-ep ${open ? 'open' : ''}">
      <button type="button" data-ep="${esc(ep.episode)}" aria-expanded="${open}" aria-controls="${id}">
        <span class="chev" aria-hidden="true">&#9656;</span>
        <span class="code">${esc(ep.episode)}</span>
        <span class="meta">${jobs.length} job${jobs.length === 1 ? '' : 's'}${states ? ' &middot; ' + esc(states) : ''}${ep.last ? ' &middot; last cost ' + esc(String(ep.last).slice(0, 10)) : ''}</span>
        <span class="tot">${rp(ep.total_idr)}</span>
      </button>
      ${open ? `<div class="ct-body" id="${id}">
        <div><h4>Totals</h4>
          <div class="ct-row"><span>Total</span><span>${rp(d.total_idr)}</span></div>
          <div class="ct-row"><span>Actual (provider usage)</span><span>${rp(d.actual_idr)}</span></div>
          <div class="ct-row"><span>Estimated (no usage report)</span><span>${rp(d.estimate_idr)}</span></div>
          <div class="ct-row"><span>Paid calls</span><span>${num(d.calls)}</span></div>
          ${cap ? `<div class="ct-row"><span>Per-episode production cap</span><span>${rp(cap)}</span></div>` : ''}
          ${(d.jobs || []).length ? `<h4 style="margin-top:12px">Jobs</h4>${d.jobs.map(j => `<div class="ct-row"><span class="lbl">#${esc(j.id)} ${esc(j.state)}</span><span>${j.cost_idr != null ? rp(j.cost_idr) : ''}</span></div>`).join('')}` : ''}
        </div>
        ${pubs(d.publications)}
        <div><h4>By phase</h4>${rows(d.by_phase)}</div>
        <div><h4>By provider</h4>${rows(d.by_provider)}</div>
        ${stageTable(d.by_stage_model)}
      </div>` : ''}
    </div>`;
  }

  function render(root) {
    if (state.err) { root.innerHTML = `<div class="ct-empty">Could not load costs: ${esc(state.err)}</div>`; return; }
    const d = state.data;
    if (!d) { root.innerHTML = '<div class="ct-empty">Loading…</div>'; return; }
    const caps = d.caps || {};
    const monthCap = caps.MAX_MONTHLY_BUDGET_IDR || 0;
    const pct = monthCap ? (d.spent_month_idr || 0) / monthCap * 100 : null;
    const total = (d.episodes || []).reduce((a, e) => a + (e.total_idr || 0), 0);
    root.innerHTML = `<style>${CSS}</style><div class="ct-wrap">
      <div class="ct-head">
        ${tile('This month', rp(d.spent_month_idr), monthCap ? `of ${rp(monthCap)} ceiling (${d.month || ''})` : '', pct)}
        ${tile('All episodes', rp(total), `${(d.episodes || []).length} episode${(d.episodes || []).length === 1 ? '' : 's'}`)}
        ${tile('Per-episode cap', rp(caps.MAX_JOB_COST_IDR), 'production ceiling, not a target')}
      </div>
      ${d.empty ? `<div class="ct-empty">${esc(d.note || 'No data yet.')}</div>` :
        (d.episodes || []).map(e => episodeCard(e, caps)).join('')}
      <div class="ct-note">Costs come from provider usage (tokens, characters, seconds, images) priced in config; rows marked est. had no usage report.
        Data updated ${esc(String(d.db_updated_at || '').replace('T', ' ').slice(0, 16))} UTC.</div>
    </div>`;
    root.querySelectorAll('.ct-ep>button').forEach(b => b.addEventListener('click', () => toggle(root, b.dataset.ep)));
  }

  async function toggle(root, code) {
    state.open = state.open === code ? null : code;
    render(root);
    if (state.open && !state.detail[code]) {
      try {
        state.detail[code] = await U.fetchJSON('/api/content-tracker/episode?code=' + encodeURIComponent(code));
      } catch (e) { state.detail[code] = null; }
      render(root);
    }
  }

  async function load() {
    const root = document.getElementById('tab-content');
    if (!root) return;
    state.err = null;
    render(root);
    try {
      state.data = await U.fetchJSON('/api/content-tracker/summary');
      state.detail = {};
    } catch (e) { state.err = e.message || String(e); }
    render(root);
  }

  return { load };
})();
