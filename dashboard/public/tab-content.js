/* ═══════════════════════════════════════════════════════════════════
   tab-content.js - Content Tracker (personal, owner only)

   Two views in one tab:
   - Costs: cost breakdown per episode from the AI Content Studio database
     (total vs monthly / per-episode caps, by phase, by provider, by stage + model).
   - Analytics (phase F1): YouTube performance for both channels with channel and
     episode filters. API values are shown as reported; owner-entered Earn-tab
     figures carry their as-of date; production costs are labelled as such.
   Read-only. Data: GET /api/content-tracker/summary, /episode?code=, /analytics?channel=&episode=
   ═══════════════════════════════════════════════════════════════════ */
'use strict';

window.Tabs = window.Tabs || {};

window.Tabs.content = (() => {
  const esc = s => U.esc(String(s == null ? '' : s));
  const rp = n => 'Rp' + Math.round(Number(n) || 0).toLocaleString('id-ID');
  const num = n => (Number(n) || 0).toLocaleString('id-ID');
  const waiting = 'Awaiting YouTube Analytics';
  const nv = (n) => (n == null ? waiting : num(n));
  const dur = s => { const t = Math.round(Number(s) || 0); return Math.floor(t / 60) + ':' + String(t % 60).padStart(2, '0'); };
  const hours = min => ((Number(min) || 0) / 60).toLocaleString('id-ID', { maximumFractionDigits: 1 }) + ' h';
  const state = { data: null, open: null, detail: {}, err: null, view: 'costs',
                  an: null, anErr: null, anFilter: { channel: 'all', episode: 'all' }, mon: null, monErr: null,
                  geo: null, geoErr: null, geoFilter: { channel: 'all', video: 'all', period: 28 } };

  const CSS = `
  .ct-wrap{display:flex;flex-direction:column;gap:16px;max-width:1100px}
  .ct-head{display:flex;flex-wrap:wrap;gap:12px;align-items:stretch}
  .ct-tile{flex:1 1 200px;background:var(--bg-card);border:1px solid var(--border,#e5e7eb);border-radius:12px;padding:14px 16px;box-shadow:var(--shadow-card)}
  .ct-tile .k{font-size:12px;color:var(--text-muted,#667085);text-transform:uppercase;letter-spacing:.04em}
  .ct-tile .v{font-size:22px;font-weight:650;margin-top:4px;font-variant-numeric:tabular-nums}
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
  .ct-empty{padding:28px;text-align:center;color:var(--text-muted,#667085)}
  .ct-seg{display:inline-flex;gap:4px;background:var(--bg-card-hover,#f2f4f7);border-radius:10px;padding:3px;align-self:flex-start}
  .ct-seg button{all:unset;cursor:pointer;padding:6px 14px;border-radius:8px;font-size:13px;font-weight:600;color:var(--text-muted,#667085)}
  .ct-seg button[aria-selected="true"]{background:var(--bg-card);color:inherit;box-shadow:var(--shadow-card)}
  .ct-seg button:focus-visible{outline:2px solid var(--accent,#3b82f6)}
  .ct-filters{display:flex;flex-wrap:wrap;gap:12px;align-items:end}
  .ct-filters label{display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--text-muted,#667085)}
  .ct-filters select{font:inherit;font-size:13px;padding:6px 8px;border-radius:8px;border:1px solid var(--border,#d0d5dd);background:var(--bg-card);color:inherit;min-width:180px}
  .ct-card{background:var(--bg-card);border:1px solid var(--border,#e5e7eb);border-radius:12px;padding:16px;box-shadow:var(--shadow-card);display:flex;flex-direction:column;gap:14px}
  .ct-card h3{margin:0;font-size:16px}
  .ct-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px}
  .ct-kpi{background:var(--bg-card-hover,#f9fafb);border-radius:10px;padding:10px 12px}
  .ct-kpi .k{font-size:11px;color:var(--text-muted,#667085);text-transform:uppercase;letter-spacing:.04em}
  .ct-kpi .v{font-size:18px;font-weight:650;font-variant-numeric:tabular-nums;margin-top:2px}
  .ct-grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px}
  .ct-chart h4{margin:0 0 6px;font-size:13px;color:var(--text-muted,#667085);font-weight:600}
  .ct-chart svg{width:100%;height:auto;display:block}
  .ct-src{font-size:11.5px;color:var(--text-muted,#667085);border-left:3px solid var(--border,#d0d5dd);padding-left:8px}
  .ct-ypp .ct-prog{height:8px;border-radius:4px;background:var(--bg-card-hover,#f2f4f7);overflow:hidden;margin:4px 0 2px}
  .ct-ypp .ct-prog>span{display:block;height:100%;background:var(--accent,#3b82f6)}
  .ct-link{color:var(--accent,#3b82f6);text-decoration:none}
  .ct-mon{display:flex;flex-direction:column;gap:12px;padding:12px 0;border-top:1px solid var(--border,#eaecf0)}
  .ct-req{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1fr);gap:6px 14px;align-items:center;font-size:13px}
  .ct-req .lbl{font-weight:600}
  .ct-req .sub{font-size:11.5px;color:var(--text-muted,#667085)}
  .ct-tag{display:inline-block;font-size:11px;padding:1px 7px;border-radius:10px;background:var(--bg-card-hover,#f2f4f7);margin-left:6px;white-space:nowrap}
  .ct-tag.est{background:#fff4e5;color:#8a4b00}
  .ct-tag.off{background:#e8f5ec;color:#185a2c}
  .ct-btn{font:inherit;font-size:13px;padding:6px 12px;border-radius:8px;border:1px solid var(--border,#d0d5dd);background:var(--bg-card);color:inherit;cursor:pointer}
  .ct-btn:focus-visible{outline:2px solid var(--accent,#3b82f6)}
  .ct-btn[disabled]{opacity:.55;cursor:default}
  .ct-form{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;align-items:end;padding:12px;border-radius:10px;background:var(--bg-card-hover,#f9fafb)}
  .ct-form label{display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--text-muted,#667085)}
  .ct-form input,.ct-form select{font:inherit;font-size:13px;padding:6px 8px;border-radius:8px;border:1px solid var(--border,#d0d5dd);background:var(--bg-card);color:inherit}
  .ct-msg{font-size:12.5px}
  .ct-geo-bar{display:grid;grid-template-columns:90px 1fr 60px;gap:8px;align-items:center;font-size:12.5px}
  .ct-geo-bar .bar{height:10px;border-radius:5px;background:var(--accent,#3b82f6)}
  .ct-geo-bar .bar.hl{background:#d89b1a}
  .ct-hl{background:#fff4e5;font-weight:600}
  @media (max-width:600px){.ct-filters select{min-width:0;width:100%}.ct-kpi .v{font-size:16px}.ct-req{grid-template-columns:1fr}}`;

  function barClass(p) { return p >= 100 ? 'crit' : p >= 80 ? 'warn' : ''; }

  function tile(k, v, s, p) {
    const bar = p == null ? '' :
      `<div class="ct-bar ${barClass(p)}" role="img" aria-label="${Math.round(p)}% used"><span style="width:${Math.min(100, p)}%"></span></div>`;
    return `<div class="ct-tile"><div class="k">${esc(k)}</div><div class="v">${v}</div>${s ? `<div class="s">${s}</div>` : ''}${bar}</div>`;
  }

  /* ── Costs (revamp 2027-01-01): business view, categories kept apart ─────── */
  const pct = p => (p == null ? '' : Math.round(p) + '%');
  const wibStamp = s => (s ? String(s) : 'unknown');

  function hbars(list, total) {
    if (!list || !list.length) return '<div class="ct-note">No usage recorded yet.</div>';
    const max = Math.max(1, ...list.map(x => x.idr));
    return list.map(x => `<div class="ct-row" style="display:grid;grid-template-columns:170px 1fr 110px;gap:10px;align-items:center">
        <span class="lbl">${esc(x.label)}</span>
        <div class="ct-bar" role="img" aria-label="${esc(x.label)} ${rp(x.idr)}" style="margin:0"><span style="width:${Math.max(2, x.idr / max * 100)}%"></span></div>
        <span style="text-align:right">${rp(x.idr)}${total ? ` <span class="ct-note">${pct(x.idr / total * 100)}</span>` : ''}</span></div>`).join('');
  }

  function budgetCell(s) {
    if (s.approved_budget_idr == null) return '<span class="ct-note">not approved</span>';
    return `${rp(s.approved_budget_idr)}${s.budget_incomplete ? ' <span class="ct-chip" title="Some units have no approved job yet">partial</span>' : ''}`;
  }

  function pubCell(s) {
    if (!s.publications || !s.publications.length) return '<span class="ct-note">not uploaded</span>';
    return s.publications.map(p => {
      const live = p.privacy_live ? `${esc(p.privacy_live)}${p.privacy_live_stale ? ' <span class="ct-chip warn">stale</span>' : ''}` :
        `<span class="ct-note">${esc(p.privacy || p.state || 'unknown')} (not checked)</span>`;
      return `<div>${esc(String(p.language || '').toUpperCase())}: ${live}</div>`;
    }).join('');
  }

  function revenueCell() {
    return '<span class="ct-note">not recorded</span>';
  }

  function seriesRow(s) {
    const open = state.open === s.series;
    const title = s.title ? `<div class="ct-note">${esc(s.title)}</div>` : '';
    const units = (s.units || []).length > 1 ? `<div class="ct-note">${esc(s.units.join(', '))}</div>` : '';
    return `<tr class="ct-ep-row" style="cursor:pointer" data-ep="${esc(s.series)}" aria-expanded="${open}">
      <td><strong>${esc(s.series)}</strong>${title}${units}</td>
      <td>${num(s.videos_finished)} / ${num(s.videos_total)}</td>
      <td>${rp(s.production_estimated_idr)}<div class="ct-note">estimated from usage</div></td>
      <td><span class="ct-note">not verified per episode</span></td>
      <td>${budgetCell(s)}</td>
      <td>${s.remaining_budget_idr == null ? '<span class="ct-note">-</span>' : rp(s.remaining_budget_idr) + (s.budget_used_pct != null ? `<div class="ct-note">${pct(s.budget_used_pct)} used</div>` : '')}</td>
      <td>${esc(s.status)}${s.budget_incomplete ? ' <span class="ct-chip" title="Some units have no approved job yet">partial</span>' : ''}</td>
      <td>${pubCell(s)}</td></tr>
      ${open ? `<tr><td colspan="8">${seriesDetail(s)}</td></tr>` : ''}`;
  }

  function seriesDetail(s) {
    const total = s.production_estimated_idr || 0;
    const tech = `
      <details class="ct-tech" style="margin-top:12px"><summary>Technical details</summary>
        <div class="ct-note">Job IDs, unit states, caps and free-quota counts. Raw API calls, tokens, models and retry records are in the server logs.</div>
        <table><thead><tr><th>Unit</th><th>Job</th><th>State</th><th>Job cap</th><th>Production estimate</th></tr></thead>
        <tbody>${(s.jobs || []).map(j => `<tr><td>${esc(j.unit)}</td><td>#${esc(j.id)}</td><td>${esc(j.state)}</td><td>${rp(j.budget_cap_idr)}</td>
          <td>${rp((s.units_detail || []).find(u => u.unit === j.unit)?.production_estimated_idr || 0)}</td></tr>`).join('')}</tbody></table>
        <div class="ct-row"><span class="lbl">Free-quota characters used (Google TTS)</span><span>${num(s.free_quota_chars)} chars, gross value ${rp(s.free_quota_gross_idr)} (actual Rp0)</span></div>
        <div class="ct-row"><span class="lbl">Research costs (parked, audit only, excluded)</span><span>${rp(s.research_excluded_idr)}</span></div>
      </details>`;
    return `<div style="padding:8px 4px">
      <div class="ct-head" style="margin-bottom:10px">
        ${tile('Production cost', rp(total), `estimated, ${s.videos_total} videos across ${(s.units || []).length} unit(s)`, s.budget_used_pct)}
        ${tile('Approved budget', s.approved_budget_idr == null ? 'Not approved' : rp(s.approved_budget_idr), s.remaining_budget_idr == null ? '' : `remaining ${rp(s.remaining_budget_idr)}`)}
        ${tile('Cost per finished video', s.cost_per_finished_video_idr == null ? 'n/a' : rp(s.cost_per_finished_video_idr), `${num(s.videos_finished)} finished of ${num(s.videos_total)}`)}
      </div>
      <div class="ct-card" style="margin:0 0 10px"><h4>Cost by provider (estimated usage)</h4>${hbars(s.by_provider, total)}</div>
      <div class="ct-card" style="margin:0 0 10px"><h4>Visuals, narration and other</h4>${hbars(s.by_phase, total)}</div>
      <div class="ct-card" style="margin:0 0 10px"><h4>Revenue and profitability</h4>
        <div class="ct-row"><span class="lbl">Revenue</span><span>${revenueCell()}</span></div>
        <div class="ct-row"><span class="lbl">Production profit / loss</span><span class="ct-note">not available until revenue is recorded</span></div>
        <div class="ct-row"><span class="lbl">Revenue needed to recover production cost</span><span>${rp(total)}</span></div>
        <div class="ct-note">Not monetized or no revenue data is shown as "not recorded", which is different from confirmed zero revenue.</div>
      </div>
      ${tech}
    </div>`;
  }

  function googleBlock(g) {
    g = g || {};
    const verified = g.verified_actual_usd == null ? 'not checked this month' :
      `$${esc(g.verified_actual_usd)} actual (Google Cloud Billing, SKU ${esc(g.sku)}, as of ${esc(g.verified_as_of)})`;
    return `<div class="ct-card" style="margin:0 0 10px"><h4>Google TTS (Chirp 3 HD)</h4>
        <div class="ct-row"><span class="lbl">Provider-verified actual</span><span>${verified}</span></div>
        <div class="ct-row"><span class="lbl">Characters this month (local ledger)</span><span>${num(g.month_characters_ledger)}</span></div>
        <div class="ct-row"><span class="lbl">Estimated free characters left (estimate)</span><span>${num(g.estimated_free_remaining_chars)}</span></div>
        <div class="ct-note">${esc(g.basis || '')} Billing is re-checked by hand; free reservations stop if the check is older than 7 days.</div></div>`;
  }

  function billingBlock(d) {
    const bl = d.billing || [];
    const byProv = {};
    (d.series || []).forEach(s => (s.by_provider || []).forEach(p => { byProv[p.label] = (byProv[p.label] || 0) + p.idr; }));
    if (!bl.length) return '<div class="ct-note">No verified provider figures recorded yet.</div>';
    return bl.map(b => {
      const ledger = byProv[b.label] || 0;
      const verified = b.verified_net_usage_idr;
      const gap = verified == null ? null : verified - ledger;
      return `<div class="ct-card" style="margin:0 0 10px"><h4>${esc(b.label)}</h4>
        <div class="ct-row"><span class="lbl">Verified net usage (account)</span><span>${verified == null ? 'not verified' : rp(verified)}</span></div>
        <div class="ct-row"><span class="lbl">Ledger estimate (episodes)</span><span>${rp(ledger)}</span></div>
        ${gap == null ? '' : `<div class="ct-row"><span class="lbl">Unreconciled difference (not allocated to episodes, not added to cost)</span><span>${rp(gap)}</span></div>`}
        ${b.balance_usd != null ? `<div class="ct-row"><span class="lbl">Prepaid balance (not an expense)</span><span>$${esc(b.balance_usd)}</span></div>` : ''}
        ${b.reported_usage_usd != null ? `<div class="ct-row"><span class="lbl">Reported usage value (not an invoice)</span><span>$${esc(b.reported_usage_usd)}</span></div>` : ''}
        <div class="ct-note">${esc(b.status)}. Verified figures come from the provider account; usage is priced at configured or quoted rates.</div></div>`;
    }).join('') + googleBlock(d.google_quota);
  }

  function costsHTML() {
    if (state.err) return `<div class="ct-empty">Could not load costs: ${esc(state.err)}</div>`;
    const d = state.data;
    if (!d) return '<div class="ct-empty">Loading…</div>';
    if (d.empty) return `<div class="ct-empty">${esc(d.note || 'No data yet.')}</div>`;
    const o = d.overview || {};
    const snap = d.snapshot || {};
    const series = (d.series || []).filter(s => s.series !== 'Unassigned');
    const unassigned = (d.series || []).find(s => s.series === 'Unassigned');
    return `<div class="ct-wrap">
      <div class="ct-note" style="margin-bottom:8px">Last production sync: <strong>${esc(wibStamp(snap.synced_at_wib))}</strong>
        ${snap.stale ? '<span class="ct-chip warn">stale</span>' : ''}. ${esc(snap.note || '')}</div>
      <div class="ct-head">
        ${tile('Production cost', rp(o.production_estimated_idr), 'estimated from usage; research excluded', null)}
        ${tile('Actual billed (verified)', rp(o.actual_billed_verified_idr), 'Higgsfield account net usage; not split by episode', null)}
        ${tile('Unverified / estimated', rp(o.unverified_estimated_idr), 'no invoice matched to episodes yet', null)}
        ${tile('Monthly budget', rp(d.month_estimated_idr), d.month_cap_idr ? `${pct(d.month_used_pct)} of ${rp(d.month_cap_idr)} (${esc(d.month)})` : '', d.month_used_pct)}
        ${tile('Revenue', 'Not recorded', 'not zero: no revenue data', null)}
        ${tile('Profit / loss', 'n/a', 'needs recorded revenue', null)}
      </div>
      <div class="ct-card"><h3>Episodes</h3>
        <div class="ct-src">One row per episode. EP003 groups the long-form and all three Shorts (EN and ID). Budgets are each job's approved cap; research costs are excluded.</div>
        <div class="ct-tbl"><table>
          <thead><tr><th>Episode</th><th>Videos (finished / total)</th><th>Production cost</th><th>Actual billed</th><th>Approved budget</th><th>Remaining</th><th>Production status</th><th>Publication (EN / ID)</th></tr></thead>
          <tbody>${series.map(seriesRow).join('') || '<tr><td colspan="8" class="ct-note">No episodes yet.</td></tr>'}</tbody>
        </table></div>
        ${unassigned ? `<div class="ct-note" style="margin-top:8px">Not linked to an episode (audit only, included in production cost): ${rp(unassigned.production_estimated_idr)}.</div>` : ''}
      </div>
      <div class="ct-card"><h3>Provider reconciliation</h3>
        <div class="ct-src">Verified account figures are not split by episode. Gaps are shown, not hidden. Top-ups and balances are not expenses.</div>
        ${billingBlock(d)}
      </div>
      <details class="ct-tech"><summary>Technical details (all episodes)</summary>
        <div class="ct-note">Research costs, historical and excluded from every total: ${rp(o.research_excluded_idr)}. Database records are kept for audit.</div>
        <div class="ct-note">Google TTS free-quota usage and Higgsfield job IDs are listed per episode above. Raw API calls, tokens, model names and retry logs stay in the server logs.</div>
      </details>
      <div class="ct-note">Data read ${esc(String(d.db_updated_at || '').replace('T', ' ').slice(0, 16))} UTC. Live YouTube status is checked by the server and labelled with its own time.</div>
    </div>`;
  }

  /* ── Analytics (phase F1) ───────────────────────────────────────────── */
  function bars(points, label) {
    if (!points.length) return '<div class="ct-note">No daily data yet.</div>';
    const W = 520, H = 130, pad = 22;
    const max = Math.max(1, ...points.map(p => p.v));
    const bw = (W - pad) / points.length;
    const body = points.map((p, i) => {
      const h = (p.v / max) * (H - pad - 10);
      const x = pad + i * bw + bw * 0.15, y = H - pad - h;
      return `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${(bw * 0.7).toFixed(1)}" height="${h.toFixed(1)}" fill="var(--accent,#3b82f6)"><title>${esc(p.l)}: ${num(p.v)}</title></rect>`;
    }).join('');
    const first = points[0].l, last = points[points.length - 1].l;
    return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">${body}
      <text x="${pad}" y="${H - 4}" font-size="11" fill="var(--text-muted,#667085)">${esc(first)}</text>
      <text x="${W}" y="${H - 4}" font-size="11" text-anchor="end" fill="var(--text-muted,#667085)">${esc(last)}</text>
      <text x="0" y="12" font-size="11" fill="var(--text-muted,#667085)">${num(max)}</text></svg>`;
  }

  function retentionChart(points) {
    if (!points.length) return '<div class="ct-note">Retention curve not available yet.</div>';
    const W = 520, H = 150, pad = 26;
    const x = r => pad + r * (W - pad - 6), y = v => H - pad - Math.min(1, Math.max(0, v)) * (H - pad - 10);
    const line = points.map(p => `${x(p.ratio).toFixed(1)},${y(p.watch).toFixed(1)}`).join(' ');
    return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Audience retention curve">
      <line x1="${pad}" y1="${y(0)}" x2="${W}" y2="${y(0)}" stroke="var(--border,#d0d5dd)"/>
      <line x1="${pad}" y1="${y(0.5)}" x2="${W}" y2="${y(0.5)}" stroke="var(--border,#eaecf0)" stroke-dasharray="3 3"/>
      <polyline points="${line}" fill="none" stroke="var(--accent,#3b82f6)" stroke-width="2"/>
      <text x="${pad}" y="${H - 6}" font-size="11" fill="var(--text-muted,#667085)">0%</text>
      <text x="${W}" y="${H - 6}" font-size="11" text-anchor="end" fill="var(--text-muted,#667085)">end of video</text>
      <text x="0" y="${y(0.5) + 4}" font-size="11" fill="var(--text-muted,#667085)">50%</text></svg>
      <div class="ct-note">Share of the audience still watching at each point of the video (API audienceWatchRatio).</div>`;
  }

  function table(title, cols, rowsList) {
    if (!rowsList.length) return `<div><h4>${esc(title)}</h4><div class="ct-note">No data yet.</div></div>`;
    return `<div><h4>${esc(title)}</h4><div class="ct-tbl" style="grid-column:auto"><table>
      <thead><tr>${cols.map(c => `<th>${esc(c.h)}</th>`).join('')}</tr></thead>
      <tbody>${rowsList.map(r => `<tr>${cols.map(c => `<td>${esc(c.f(r))}</td>`).join('')}</tr>`).join('')}</tbody>
    </table></div></div>`;
  }

  function videoCard(v) {
    const s = v.stats || {}, t = v.totals || {};
    const kpi = (k, val) => `<div class="ct-kpi"><div class="k">${esc(k)}</div><div class="v">${val}</div></div>`;
    const has = Object.keys(t).length > 0;
    const kpis = has ? [
      kpi('Views (Analytics)', nv(t.views)),
      kpi('Engaged views', nv(t.engagedViews)),
      kpi('Watch time', t.estimatedMinutesWatched == null ? waiting : hours(t.estimatedMinutesWatched)),
      kpi('Avg view duration', t.averageViewDuration == null ? waiting : dur(t.averageViewDuration)),
      kpi('Avg % viewed', t.averageViewPercentage == null ? waiting : (Number(t.averageViewPercentage)).toFixed(1) + '%'),
      kpi('Likes', nv(t.likes)), kpi('Comments', nv(t.comments)), kpi('Shares', nv(t.shares)),
      kpi('Subscribers gained', nv(t.subscribersGained)), kpi('Subscribers lost', nv(t.subscribersLost)),
    ].join('') : '';
    const daily = v.daily.map(d => ({ l: d.day.slice(5), v: d.views || 0 }));
    const geo = table('Audience geography (top 10)', [{ h: 'Country', f: r => r.country }, { h: 'Views', f: r => num(r.views) },
      { h: 'Watch time', f: r => hours(r.estimatedMinutesWatched) }], v.countries);
    const traffic = table('Traffic sources', [{ h: 'Source', f: r => r.source }, { h: 'Views', f: r => num(r.views) },
      { h: 'Watch time', f: r => hours(r.estimatedMinutesWatched) }], v.traffic);
    const window = v.window && v.window.start ? `Analytics window ${v.window.start} to ${v.window.end}` : 'Analytics window not synced yet';
    return `<div class="ct-card">
      <h3>${esc(v.episode)} &middot; ${esc(String(v.language || '').toUpperCase())} &middot; ${esc(v.channel || v.channel_key)}
        <a class="ct-link" href="${esc(v.link)}" target="_blank" rel="noopener" style="font-size:12px;font-weight:500">watch</a>
        <a class="ct-link" href="${esc(v.studio)}" target="_blank" rel="noopener" style="font-size:12px;font-weight:500">Studio analytics</a></h3>
      <div class="ct-src">Privacy as last read from the API: <strong>${esc(v.privacy_api || 'unknown')}</strong>.
        Statistics: YouTube Data API${v.stats ? `, taken ${esc(String(v.stats.taken_at || '').replace('T', ' ').slice(0, 16))} UTC` : ' (not synced yet)'}.
        ${esc(window)} (YouTube Analytics API).</div>
      ${has ? `<div class="ct-kpis">${kpis}</div>` : '<div class="ct-note">No Analytics report yet. It appears after the first daily report.</div>'}
      ${s.views != null ? `<div class="ct-note">Public view count from the Data API: ${num(s.views)} (likes ${num(s.likes)}, comments ${num(s.comments)}).</div>` : ''}
      <div class="ct-grid2">
        <div class="ct-chart"><h4>Daily views, stored days</h4>${bars(daily, 'Daily views')}</div>
        <div class="ct-chart"><h4>Audience retention</h4>${retentionChart(v.retention)}</div>
      </div>
      <div class="ct-grid2">${geo}${traffic}</div>
    </div>`;
  }

  function yppPanel(c) {
    const y = c.ypp_window || {};
    const cfg = state.data_ypp || {};
    const api = y.api || {};
    const subsMin = cfg.subscribers_min, hoursMin = cfg.watch_hours_min;
    const manual = c.manual || {};
    const prog = (val, min) => (val == null || !min) ? '' :
      `<div class="ct-prog" role="img" aria-label="${Math.min(100, Math.round(val / min * 100))}% of threshold"><span style="width:${Math.min(100, val / min * 100)}%"></span></div>`;
    const manRow = (key, min, fmt) => {
      const m = manual[key];
      if (!m) return `<div class="ct-row"><span class="lbl">${esc(key === 'subscribers' ? 'Subscribers' : 'Watch hours, 12 months')}</span><span>not entered</span></div>`;
      return `<div class="ct-row"><span class="lbl">${esc(m.label)} <span class="ct-chip">as of ${esc(m.as_of)}</span></span><span>${fmt(m.value)} / ${fmt(min)}</span></div>${prog(m.value, min)}`;
    };
    return `<div class="ct-ypp"><h4>YouTube Partner Program (${esc(cfg.label || '')})</h4>
      ${manRow('subscribers', subsMin, v => num(v))}
      ${manRow('watch_hours_12m', hoursMin, v => num(v) + ' h')}
      <div class="ct-src" style="margin-top:8px">Owner-entered figures from YouTube Studio, with the date shown there. These are the figures to rely on.</div>
      <div class="ct-row" style="margin-top:8px"><span class="lbl">API watch time, last ${esc(cfg.window_days || 365)} days (approximate)</span><span>${!y.start || api.estimatedMinutesWatched == null ? waiting : hours(api.estimatedMinutesWatched)}</span></div>
      <div class="ct-row"><span class="lbl">API subscribers gained / lost, same window</span><span>${!y.start || api.subscribersGained == null ? waiting : num(api.subscribersGained) + ' / ' + num(api.subscribersLost)}</span></div>
      <div class="ct-note">API figures are not the official YPP numbers and are not converted into a progress percentage.</div>
    </div>`;
  }

  function channelCard(c) {
    const t = c.totals || {};
    const daily = c.daily.map(d => ({ l: d.day.slice(5), v: d.views || 0 }));
    const subsDaily = c.daily.map(d => ({ day: d.day, gained: d.subscribersGained || 0, lost: d.subscribersLost || 0 }));
    return `<div class="ct-card">
      <h3>${esc(c.name)} &middot; channel</h3>
      <div class="ct-kpis">
        <div class="ct-kpi"><div class="k">Views, since first upload</div><div class="v">${nv(t.views)}</div></div>
        <div class="ct-kpi"><div class="k">Watch time, since first upload</div><div class="v">${t.estimatedMinutesWatched == null ? waiting : hours(t.estimatedMinutesWatched)}</div></div>
        <div class="ct-kpi"><div class="k">Subscribers gained</div><div class="v">${nv(t.subscribersGained)}</div></div>
        <div class="ct-kpi"><div class="k">Subscribers lost</div><div class="v">${nv(t.subscribersLost)}</div></div>
      </div>
      <div class="ct-grid2">
        <div class="ct-chart"><h4>Daily channel views, stored days</h4>${bars(daily, 'Daily channel views')}</div>
        ${yppPanel(c)}
      </div>
      ${table('Subscribers by day (stored days)', [{ h: 'Day', f: r => r.day }, { h: 'Gained', f: r => num(r.gained) }, { h: 'Lost', f: r => num(r.lost) }], subsDaily)}
    </div>`;
  }

  function analyticsHTML() {
    if (state.anErr) return `<div class="ct-empty">Could not load analytics: ${esc(state.anErr)}</div>`;
    const a = state.an;
    if (!a) return '<div class="ct-empty">Loading analytics…</div>';
    state.data_ypp = a.ypp;
    const f = a.filter || {};
    const chanOpts = [['all', 'Both channels']].concat((a.channels || []).map(c => [c.key, c.name]));
    const epOpts = [['all', 'All episodes']].concat((a.episodes || []).map(e => [e, e]));
    const sel = (id, opts, cur, label) => `<label>${esc(label)}<select id="${id}">${opts.map(([v, t]) =>
      `<option value="${esc(v)}" ${v === cur ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></label>`;
    const fr = a.freshness || {};
    const runs = fr.runs || {};
    const lastRun = k => (runs[k] || []).map(r => `${esc(r.channel_key || '')} ${esc(r.status)} ${esc(String(r.finished_at || '').replace('T', ' ').slice(0, 16))} UTC`).join(' · ');
    const costs = a.costs || {};
    const costRows = Object.entries(costs).map(([ep, c]) => ({ ep, ...c }));
    const empty = !(a.videos || []).length;
    const att = a.attribution || {};
    return `<div class="ct-wrap">
      <div class="ct-filters">${sel('ct-f-channel', chanOpts, f.channel, 'Channel')}${sel('ct-f-episode', epOpts, f.episode, 'Episode')}</div>
      <div class="ct-src">Statistics: ${lastRun('stats') || 'not synced yet'}. Reports: ${lastRun('reports') || 'not synced yet'}.
        ${esc(att.statistics || '')} ${esc(att.reports || '')}</div>
      ${empty ? '<div class="ct-empty">No live videos for this filter. Analytics appear after a video is published and the first sync runs.</div>' :
        (a.videos || []).map(videoCard).join('')}
      ${monetizationHTML()}
      ${geoHTML()}
      ${(a.channels_detail || []).map(channelCard).join('')}
      ${costRows.length ? `<div class="ct-card"><h3>Production cost per episode</h3>
        <div class="ct-src">${esc(att.costs || '')} Not YouTube performance data.</div>
        <div class="ct-tbl" style="grid-column:auto"><table>
          <thead><tr><th>Episode</th><th>Total cost</th><th>Actual (provider usage)</th><th>Estimated</th><th>Paid calls</th></tr></thead>
          <tbody>${costRows.map(r => `<tr><td>${esc(r.ep)}</td><td>${rp(r.total_idr)}</td><td>${rp(r.actual_idr)}</td><td>${rp(r.estimate_idr)}</td><td>${num(r.calls)}</td></tr>`).join('')}</tbody>
        </table></div></div>` : ''}
      <div class="ct-note">YouTube API data is kept ${esc(String(a.retention_days || 30))} days and purged if a channel revokes access. Figures are as reported by YouTube; nothing here is an estimate of revenue.</div>
    </div>`;
  }

  /* ── Monetization progress (phase F1): API values are estimates; owner-entered Earn values are official ── */
  function fmtN(v) { return v == null ? '-' : num(v); }
  function reqRow(r) {
    const bar = r.progress_pct == null ? '' :
      `<div class="ct-prog" role="img" aria-label="${r.progress_pct}% of target"><span style="width:${r.progress_pct}%"></span></div>`;
    const tag = r.source.startsWith('official') ? '<span class="ct-tag off">official</span>' :
                r.source.startsWith('estimate') ? '<span class="ct-tag est">estimate</span>' :
                r.source.startsWith('disabled') ? '<span class="ct-tag">disabled pending compliance review</span>' : '<span class="ct-tag">missing</span>';
    let fc;
    if (r.estimated_date) fc = `Estimated date ${esc(r.estimated_date)} (${num(r.daily_rate)} per day, ${r.history_days} days of history)`;
    else fc = `No estimated date: ${esc(r.reason || '')}`;
    return `<div class="ct-req">
      <div><div class="lbl">${esc(r.label)}${tag}</div><div class="sub">Target ${num(r.target)} | Remaining gap ${r.gap == null ? '-' : num(Math.round(r.gap))}
        | Source as of ${esc(String(r.as_of || '-').slice(0, 16).replace('T', ' '))}</div></div>
      <div><div>${r.current == null ? `${waiting} <span class="ct-note">(target ${num(r.target)})</span>` : `${num(Math.round(r.current))} of ${num(r.target)} (${r.progress_pct == null ? '-' : r.progress_pct + '%'})`}</div>${bar}
        <div class="sub">${fc}. Last sync ${esc(String(r.last_sync || '-').slice(0, 16).replace('T', ' '))}</div></div>
    </div>`;
  }
  function programBlock(title, note, p) {
    if (!p) return `<div class="ct-note">${esc(title)}: no rule in force today.</div>`;
    return `<div><h4>${esc(title)} ${p.verified ? '' : '<span class="ct-tag est">threshold to confirm</span>'}</h4>
      <div class="ct-note">${esc(note)} Rule effective ${esc(p.effective_from)}.</div>
      <div class="ct-note"><strong>${esc(p.assessment.text)}</strong></div>
      ${p.requirements.map(reqRow).join('')}</div>`;
  }
  function strategyBlock(st) {
    if (!st) return '';
    const row = (k, label) => {
      const t = st.types[k];
      return `<div class="ct-row"><span class="lbl">${esc(label)}: ${num(t.uploads)} in ${st.weeks} weeks (${t.per_week}/week)</span>
        <span>target ${t.target_min}${t.target_max && t.target_max !== t.target_min ? '-' + t.target_max : ''}/week ${t.on_target ? '<span class="ct-tag off">on target</span>' : '<span class="ct-tag est">off target</span>'}</span></div>
        <div class="ct-note">Median public views: ${t.median_views == null ? (t.views_samples ? 'hidden pending compliance review' : 'not enough data') : num(t.median_views)} (${num(t.views_samples)} videos)</div>`;
    };
    return `<div><h4>Publishing vs strategy</h4>${row('shorts', 'Shorts')}${row('long_form', 'Long-form')}
      <div class="ct-note">${esc(st.note)}${st.unclassified ? ' Unclassified uploads: ' + num(st.unclassified) + '.' : ''}</div></div>`;
  }
  const YPP_CODES = [['', 'Not changed'], ['0', 'Not applied'], ['1', 'Applied'], ['2', 'Approved'], ['3', 'Monetized (confirmed in Studio)'], ['4', 'Rejected']];
  async function postJSON(url, body) {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                 body: JSON.stringify(body || {}), signal: AbortSignal.timeout(30000) });
    let parsed = null;
    try { parsed = await r.json(); } catch (err) { /* non-JSON */ }
    if (!r.ok) return { error: (parsed && parsed.error) || ('HTTP ' + r.status) };
    return parsed || {};
  }
  function historyList(rows) {
    if (!rows || !rows.length) return '<div class="ct-note">No manual entries yet.</div>';
    return `<div class="ct-tbl" style="grid-column:auto"><table><thead><tr><th>Entered</th><th>Metric</th><th>Value</th><th>As of</th><th>Note</th></tr></thead>
      <tbody>${rows.map(r => `<tr><td>${esc(String(r.entered_at || '').slice(0, 16).replace('T', ' '))}</td><td>${esc(r.metric)}</td>
        <td>${num(r.value)}</td><td>${esc(r.as_of)}</td><td>${esc(r.note || '')}</td></tr>`).join('')}</tbody></table></div>`;
  }
  function ypForm(c) {
    const open = !!(state.ypOpen && state.ypOpen[c.key]);
    const today = new Date(Date.now() + 7 * 3600 * 1000).toISOString().slice(0, 10);
    return `<div class="ct-mon"><div class="ct-note">Official figures from YouTube Studio > Earn. Leave a field blank to keep it unchanged. Every save is kept in the history below.</div>
      <div><button type="button" class="ct-btn" data-ypp-toggle="${esc(c.key)}" aria-expanded="${open}">${open ? 'Hide YPP form' : 'Update YPP progress'}</button></div>
      ${open ? `<form class="ct-form" data-ypp-form="${esc(c.key)}">
        <label>Qualified Shorts views, 90 days<input name="shorts_qualified_views_90d" type="number" min="0" step="1"></label>
        <label>Qualified public watch hours, 12 months<input name="watch_hours_12m" type="number" min="0" step="1"></label>
        <label>Subscribers (Studio, if needed)<input name="subscribers" type="number" min="0" step="1"></label>
        <label>YPP application status<select name="ypp_status">${YPP_CODES.map(([v, t]) => `<option value="${v}">${esc(t)}</option>`).join('')}</select></label>
        <label>Reporting date (as shown in Studio)<input name="as_of" type="date" required value="${today}"></label>
        <label>Note (optional)<input name="note" type="text" maxlength="300"></label>
        <div><button type="submit" class="ct-btn">Save official figures</button> <span class="ct-msg" data-ypp-msg="${esc(c.key)}"></span></div>
      </form>` : ''}
      <div class="ct-src" style="margin-top:8px">Manual history (newest first)</div>${historyList(c.manual_history)}</div>`;
  }
  function statusBlock(c) {
    const auth = c.last_authorization_check ? String(c.last_authorization_check).slice(0, 16).replace('T', ' ') + ' UTC' : 'not checked yet';
    const fails = (c.recent_failures || []).map(f => `${esc(f.kind)} ${esc(f.status)} ${esc(String(f.finished_at || '').slice(0, 16).replace('T', ' '))}`).join(' · ');
    return `<div class="ct-src">Authorization last verified: <strong>${esc(auth)}</strong> (re-checked at least every 30 days).
      ${fails ? `Recent problems: ${fails}.` : 'No recent sync problems.'}</div>`;
  }

  function monChannel(c) {
    const yp = c.programs.ypp_entry, sh = c.programs.shorts_revenue_monthly, early = c.programs.early_monetization;
    const st = c.ypp_status;
    const last = c.last_sync || {};
    return `<div class="ct-card">
      <h3>${esc(c.name)} (${esc(String(c.language || '').toUpperCase())}) &middot; monetization progress</h3>
      <div class="ct-src">YouTube Partner Program application status (owner-entered from YouTube Studio): <strong>${esc(st.text)}</strong>${st.as_of ? ' as of ' + esc(st.as_of) : ''}.
        Last sync: statistics ${esc(String(last.statistics || '-').slice(0, 16).replace('T', ' '))} UTC, reports ${esc(String(last.reports || '-').slice(0, 16).replace('T', ' '))} UTC.</div>
      <div class="ct-mon">${programBlock('YPP entry (ad revenue)', 'Subscribers AND (Shorts views in 90 days OR long-form watch hours in 365 days). Estimates until YouTube Studio > Earn shows the official values.', yp)}</div>
      <div class="ct-mon">${programBlock('Monthly Shorts revenue (from 1 February 2027)', 'Separate from YPP entry. Owner-provided requirement, not confirmed on an official page.', sh)}</div>
      <div class="ct-mon">${programBlock('Early monetization (fan funding and Shopping, not ad revenue)', 'Subscribers, 3 uploads in 90 days, and Shorts views or long-form watch hours.', early)}</div>
      <div class="ct-mon">${c.earn_url ? `<a class="ct-link" href="${esc(c.earn_url)}" target="_blank" rel="noopener">Open YouTube Studio Earn for ${esc(c.name)}</a>${c.earn_url_verified ? '' : ' <span class="ct-tag est">link to confirm</span>'}` : '<span class="ct-note">Earn link unavailable (channel ID missing).</span>'}</div>
      ${statusBlock(c)}
      ${ypForm(c)}
      <div class="ct-mon">${strategyBlock(c.strategy)}</div>
    </div>`;
  }
  function monetizationHTML() {
    if (state.monErr) return `<div class="ct-empty">Could not load monetization progress: ${esc(state.monErr)}</div>`;
    const m = state.mon;
    if (!m) return '<div class="ct-empty">Loading monetization progress…</div>';
    return `<div class="ct-card"><h3>Monetization progress</h3>
      <div class="ct-mon"><div><button type="button" class="ct-btn" data-refresh>Refresh analytics now</button> <span class="ct-msg" data-refresh-msg></span></div>
        <div class="ct-src">Analytics sync runs on the server every day at 06:00 WIB (and statistics every 6 hours), even when this PC is off.</div></div>
      <div class="ct-src">Thresholds checked ${esc(m.config.last_checked || '-')}. ${esc(m.config.note || '')}
        Official values come only from YouTube Studio entered by the owner. API values are estimates: YouTube does not expose qualified views or qualified watch hours through the API. Nothing here says a channel is eligible or monetized; those are statuses the owner confirms in YouTube Studio.</div>
    </div>${(m.channels || []).map(monChannel).join('')}`;
  }

  /* ── Audience geography (YouTube Analytics, country dimension) ─────────────────── */
  const CC = (code) => { try { return new Intl.DisplayNames(['en'], { type: 'region' }).of(code); } catch (e) { return code; } };
  function geoTable(sc) {
    const hl = new Set((sc.highlight && sc.highlight.countries) || []);
    if (sc.status !== 'ok') {
      const why = sc.status === 'unavailable' ? 'Geography data is unavailable right now (the request was refused or failed). Nothing has been estimated.'
        : sc.status === 'no_data' ? `${waiting}. Country data appears after the reporting lag (about 2 days after publication).`
        : 'Not synced yet.';
      return `<div class="ct-note">${esc(why)} ${esc(sc.status_detail || '')}</div>`;
    }
    const rows = sc.countries.slice(0, 50);
    const top = rows.slice(0, 10);
    const max = Math.max(1, ...top.map(r => r.views || 0));
    const bars = top.map(r => `<div class="ct-geo-bar"><span>${esc(CC(r.country))}</span>
      <span><span class="bar ${hl.has(r.country) ? 'hl' : ''}" style="display:block;width:${((r.views || 0) / max * 100).toFixed(1)}%"></span></span>
      <span>${num(r.views)}</span></div>`).join('');
    const tbl = rows.map(r => `<tr class="${hl.has(r.country) ? 'ct-hl' : ''}"><td>${esc(CC(r.country))} <span class="ct-note">${esc(r.country)}</span>${hl.has(r.country) ? ' <span class="ct-tag off">priority</span>' : ''}</td>
      <td>${num(r.views)}</td><td>${hours(r.watch_minutes)}</td><td>${r.avg_view_duration == null ? '-' : dur(r.avg_view_duration)}</td>
      ${sc.derived_enabled ? `<td>${r.share == null ? '-' : (r.share * 100).toFixed(1) + '%'}</td>` : ''}</tr>`).join('');
    const hist = sc.history_dates && sc.history_dates.length > 1 ? `<div class="ct-tbl" style="grid-column:auto"><table>
      <thead><tr><th>Country</th>${sc.history_dates.map(d => `<th>${esc(d)}</th>`).join('')}</tr></thead>
      <tbody>${top.map(r => `<tr><td>${esc(CC(r.country))}</td>${sc.history_dates.map(d => `<td>${num((sc.history[r.country] || {})[d])}</td>`).join('')}</tr>`).join('')}</tbody>
    </table></div>` : '<div class="ct-note">History builds up with each daily sync (raw values per snapshot).</div>';
    return `<div class="ct-grid2"><div><h4>Top countries</h4>${bars}</div>
      <div class="ct-tbl" style="grid-column:auto"><table><thead><tr><th>Country</th><th>Views</th><th>Watch time</th><th>Avg duration</th>${sc.derived_enabled ? '<th>Share</th>' : ''}</tr></thead>
      <tbody>${tbl}</tbody></table></div></div>
      <div><h4>Change over time (raw snapshots)</h4>${hist}</div>
      <div class="ct-note">${esc(sc.note)} Window ends ${esc(sc.window_end || '-')}; synced ${esc(String(sc.fetched_at || '-').slice(0, 16).replace('T', ' '))} UTC. Views shown are for the listed countries only.${sc.derived_enabled ? '' : ' Shares and day-to-day changes are switched off until the derived-metrics use case is accepted.'}</div>`;
  }
  function geoHTML() {
    if (state.geoErr) return `<div class="ct-empty">Could not load audience geography: ${esc(state.geoErr)}</div>`;
    const g = state.geo;
    const f = state.geoFilter;
    if (!g) return '<div class="ct-empty">Loading audience geography…</div>';
    const vids = (state.an && state.an.videos) ? state.an.videos : [];
    const vidOpts = [['all', 'Whole channel']].concat(vids.map(v => [v.video_id, `${v.episode} ${String(v.language).toUpperCase()} (${v.video_id})`]));
    const sel = (id, opts, cur, label) => `<label>${esc(label)}<select id="${id}">${opts.map(([v, t]) =>
      `<option value="${esc(v)}" ${String(v) === String(cur) ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></label>`;
    const chOpts = [['all', 'Both channels'], ['yt_en', 'Ancient Unveiled (EN)'], ['yt_id', 'Tabir Peradaban (ID)']];
    const per = [[7, 'Last 7 days'], [28, 'Last 28 days'], [90, 'Last 90 days']];
    return `<div class="ct-card"><h3>Audience geography</h3>
      <div class="ct-filters">${sel('ct-g-channel', chOpts, f.channel, 'Channel')}${sel('ct-g-video', vidOpts, f.video, 'Video')}${sel('ct-g-period', per, f.period, 'Period')}</div>
      ${(g.scopes || []).length ? g.scopes.map(sc => `<div class="ct-mon"><h4>${esc(sc.channel_key === 'yt_en' ? 'Ancient Unveiled' : 'Tabir Peradaban')} ${sc.video_id ? '· video ' + esc(sc.video_id) : '· whole channel'}</h4>${geoTable(sc)}</div>`).join('') : '<div class="ct-note">No channel in scope.</div>'}
    </div>`;
  }
  async function loadGeo(root) {
    state.geoErr = null;
    const f = state.geoFilter;
    try {
      state.geo = await U.fetchJSON(`/api/content-tracker/geo?channel=${encodeURIComponent(f.channel)}&video=${encodeURIComponent(f.video)}&period=${f.period}`);
    } catch (e) { state.geoErr = e.message || String(e); }
    render(root);
  }

  /* ── shared shell ───────────────────────────────────────────────────── */
  function seg() {
    const btn = (v, label) => `<button type="button" role="tab" data-view="${v}" aria-selected="${state.view === v}">${label}</button>`;
    return `<div class="ct-seg" role="tablist" aria-label="Content Tracker view">${btn('costs', 'Costs')}${btn('analytics', 'Analytics')}</div>`;
  }

  function render(root) {
    const body = state.view === 'analytics' ? analyticsHTML() : costsHTML();
    root.innerHTML = `<style>${CSS}</style><div class="ct-wrap">${seg()}${body}</div>`;
    root.querySelectorAll('[data-view]').forEach(b => b.addEventListener('click', () => switchView(root, b.dataset.view)));
    root.querySelectorAll('.ct-ep>button').forEach(b => b.addEventListener('click', () => toggle(root, b.dataset.ep)));
    root.querySelectorAll('tr.ct-ep-row').forEach(tr => tr.addEventListener('click', () => toggle(root, tr.dataset.ep)));
    root.querySelectorAll('[data-ypp-toggle]').forEach(b => b.addEventListener('click', () => {
      state.ypOpen = state.ypOpen || {};
      state.ypOpen[b.dataset.yppToggle] = !state.ypOpen[b.dataset.yppToggle];
      render(root);
    }));
    root.querySelectorAll('form[data-ypp-form]').forEach(f => f.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const key = f.dataset.yppForm, msg = root.querySelector(`[data-ypp-msg="${key}"]`);
      const fd = new FormData(f), base = { channel: key, as_of: String(fd.get('as_of') || ''), note: String(fd.get('note') || '') };
      const items = [];
      for (const metric of ['shorts_qualified_views_90d', 'watch_hours_12m', 'subscribers']) {
        const v = String(fd.get(metric) || '').trim();
        if (v !== '') items.push({ ...base, metric, value: Number(v) });
      }
      const st = String(fd.get('ypp_status') || '');
      if (st !== '') items.push({ ...base, metric: 'ypp_status', value: Number(st) });
      if (!items.length) { if (msg) msg.textContent = 'Nothing to save.'; return; }
      if (msg) msg.textContent = 'Saving…';
      for (const it of items) {
        const res = await postJSON('/api/content-tracker/manual', it);
        if (res.error) { if (msg) msg.textContent = 'Not saved: ' + res.error; return; }
      }
      state.mon = null; state.ypOpen = {};
      await loadAnalytics(root);
    }));
    const refreshBtn = root.querySelector('[data-refresh]');
    if (refreshBtn) refreshBtn.addEventListener('click', async () => {
      const m = root.querySelector('[data-refresh-msg]');
      refreshBtn.disabled = true;
      const res = await postJSON('/api/content-tracker/refresh', {});
      refreshBtn.disabled = false;
      if (m) m.textContent = res.error ? ('Not started: ' + res.error) : 'Refresh started. It takes a few minutes; reload this view then.';
    });
    ['#ct-g-channel', '#ct-g-video', '#ct-g-period'].forEach(id => {
      const el = root.querySelector(id);
      if (el) el.addEventListener('change', () => {
        if (id === '#ct-g-channel') state.geoFilter.channel = el.value;
        if (id === '#ct-g-video') state.geoFilter.video = el.value;
        if (id === '#ct-g-period') state.geoFilter.period = Number(el.value);
        loadGeo(root);
      });
    });
    const ch = root.querySelector('#ct-f-channel'), ep = root.querySelector('#ct-f-episode');
    if (ch) ch.addEventListener('change', () => { state.anFilter.channel = ch.value; loadAnalytics(root); });
    if (ep) ep.addEventListener('change', () => { state.anFilter.episode = ep.value; loadAnalytics(root); });
  }

  async function switchView(root, view) {
    state.view = view;
    render(root);
    if (view === 'analytics' && !state.an) await loadAnalytics(root);
  }

  function toggle(root, code) {
    state.open = state.open === code ? null : code;
    render(root);
  }

  async function loadAnalytics(root) {
    state.anErr = null;
    const f = state.anFilter;
    try {
      state.an = await U.fetchJSON(`/api/content-tracker/analytics?channel=${encodeURIComponent(f.channel)}&episode=${encodeURIComponent(f.episode)}`);
    } catch (e) { state.anErr = e.message || String(e); }
    render(root);
    if (!state.mon) {
      try {
        state.mon = await U.fetchJSON('/api/content-tracker/monetization');
      } catch (e) { state.monErr = e.message || String(e); }
      render(root);
    }
    if (!state.geo) await loadGeo(root);
  }

  async function load() {
    const root = document.getElementById('tab-content');
    if (!root) return;
    if (new URLSearchParams(location.search).get('view') === 'analytics') state.view = 'analytics';
    state.err = null;
    render(root);
    try {
      state.data = await U.fetchJSON('/api/content-tracker/summary');
      state.detail = {};
    } catch (e) { state.err = e.message || String(e); }
    render(root);
    if (state.view === 'analytics') await loadAnalytics(root);
  }

  return { load };
})();
