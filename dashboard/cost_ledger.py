"""Cost ledger for the Content Tracker (owner only, personal workspace). Pure functions: no provider calls, no writes.

Categories are kept apart and never added together:
- production_estimated_idr: usage in the production ledger priced at configured or quoted rates (NOT a bill).
- free_quota: Google Chirp 3 HD characters inside the monthly free tier. Actual cost is 0; gross value tracked separately.
- verified_billed: account totals imported from provider billing (provider_billing table). Never derived from usage.
- pending verification: estimated usage with no verified invoice behind it. Shown as pending, never as zero.
- research (parked): historical research stages. Excluded from every production, monthly and profitability total;
  kept in the database for audit and shown only in Technical Details.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

WIB = timezone(timedelta(hours=7))
RESEARCH_STAGES = {'research_extract', 'research_web', 'verify_web', 'script_qa', 'script_revise',
                   'research_grounded', 'verify_grounded'}
GOOGLE_PROVIDER = 'google-tts'
FREE_TTS_CHARS_MONTH = 1_000_000
STALE_AFTER = timedelta(hours=2)          # PC snapshot older than this is shown as stale
APPROVED_STATES = {'GENERATING_ASSETS', 'ASSEMBLING', 'VIDEO_QA', 'VIDEO_APPROVAL_PENDING', 'REVISION_REQUESTED',
                   'PREVIEWS_DELIVERED', 'APPROVED_FOR_PUBLICATION', 'SCHEDULED', 'PUBLISHED', 'ANALYZED', 'BUDGET_PAUSED'}
FINISHED_STATES = {'VIDEO_APPROVAL_PENDING', 'APPROVED_FOR_PUBLICATION', 'SCHEDULED', 'PUBLISHED', 'ANALYZED'}
PROVIDER_LABEL = {'higgsfield': 'Higgsfield', GOOGLE_PROVIDER: 'Google TTS (Chirp 3 HD)', 'elevenlabs': 'ElevenLabs',
                  'openai': 'OpenAI', 'openai-web-search': 'OpenAI web search', 'deepseek': 'DeepSeek'}
PHASE_OF = {'image': 'Visuals', 'video': 'Visuals', 'tts': 'Narration', 'tts_preview': 'Narration',
            'music': 'Music & SFX', 'sfx': 'Music & SFX', 'render': 'Render & QA', 'qa': 'Render & QA',
            'storyboard': 'Pre-production', 'prompts': 'Pre-production'}
# job states, most urgent first: the status shown for an episode is the first match
STATUS_RULES = [
    ({'FAILED'}, 'Failed'),
    ({'BUDGET_PAUSED'}, 'Paused at budget cap'),
    ({'COST_APPROVAL_PENDING', 'STORYBOARDED', 'IMPORTED', 'NEEDS_REAPPROVAL'}, 'Awaiting Gate 1 approval'),
    ({'GENERATING_ASSETS', 'APPROVED_FOR_PRODUCTION'}, 'In production'),
    ({'ASSEMBLING', 'VIDEO_QA', 'PREVIEWS_DELIVERED'}, 'Rendering and QA'),
    ({'VIDEO_APPROVAL_PENDING', 'REVISION_REQUESTED'}, 'Gate 2 preview ready'),
    ({'APPROVED_FOR_PUBLICATION', 'SCHEDULED'}, 'Approved, not published'),
    ({'PUBLISHED', 'ANALYZED'}, 'Published'),
]


def series_of(code: str | None) -> str:
    """EP003-LF and EP003-S02 belong to the EP003 series; EP001 and EP002 are their own series."""
    if not code or code == 'Unassigned':
        return 'Unassigned'
    return code.split('-')[0] if code.startswith('EP') else code


def _units(units_json) -> dict:
    try:
        return json.loads(units_json or '{}') or {}
    except ValueError:
        return {}


def _wib(iso: str | None) -> str | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace('Z', '+00:00'))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB).strftime('%Y-%m-%d %H:%M WIB')


def status_of(job_states: list[str]) -> str:
    if not job_states:
        return 'No production job'
    for states, label in STATUS_RULES:
        if any(s in states for s in job_states):
            return label
    return job_states[-1].replace('_', ' ').lower()


def classify(usage_rows: list[dict]) -> dict:
    """Split every usage row into one category. Returns per-row tags plus the free-quota ledger by month."""
    tagged = []
    used_chars_before: dict[str, int] = {}
    for r in sorted(usage_rows, key=lambda x: x['id']):
        stage = r['stage'] or 'other'
        idr = float(r['cost_idr'] or 0)
        month = (r['created_at'] or '')[:7]
        row = {'row': r, 'phase': PHASE_OF.get(stage, 'Other'), 'provider': r['provider'] or 'unknown', 'gross_idr': idr}
        if stage in RESEARCH_STAGES:
            row.update(category='research_excluded', billable_idr=0.0, free_gross_idr=0.0, free_chars=0)
        elif r['provider'] == GOOGLE_PROVIDER and 'gross_idr' in _units(r['units_json']):
            # verified free-quota call: actual cost is the stored cost (Rp0); the gross value is kept for reference
            chars = int(_units(r['units_json']).get('characters', 0) or 0)
            gross = float(_units(r['units_json'])['gross_idr'] or 0)
            row.update(gross_idr=gross, category='free_quota' if float(r['cost_idr'] or 0) == 0 else 'estimated_usage',
                       free_chars=chars if float(r['cost_idr'] or 0) == 0 else 0,
                       free_gross_idr=gross if float(r['cost_idr'] or 0) == 0 else 0.0,
                       billable_idr=float(r['cost_idr'] or 0))
        elif r['provider'] == GOOGLE_PROVIDER:
            chars = int(_units(r['units_json']).get('characters', 0) or 0)
            before = used_chars_before.get(month, 0)
            free = max(0, min(chars, FREE_TTS_CHARS_MONTH - before))
            used_chars_before[month] = before + chars
            share_free = (free / chars) if chars else 0.0
            row.update(category='free_quota' if free == chars and chars else ('mixed' if free else 'estimated_usage'),
                       free_chars=free, free_gross_idr=idr * share_free,
                       billable_idr=idr * (1 - share_free))
        else:
            row.update(category='estimated_usage', billable_idr=idr, free_gross_idr=0.0, free_chars=0)
        tagged.append(row)
    return {'rows': tagged, 'google_chars_by_month': used_chars_before}


def build(usage_rows, jobs, billing, pubs_by_series, live_privacy, caps, usd_idr, now=None, db_updated_at=None) -> dict:
    """usage_rows: usage_event joined to job.episode_code (dicts); jobs: job rows (dicts with budget_cap_idr, state, episode_code)."""
    now = now or datetime.now(timezone.utc)
    month = now.astimezone(WIB).strftime('%Y-%m')
    tagged = classify(usage_rows)['rows']

    series: dict[str, dict] = {}

    def ser(code):
        return series.setdefault(code, {'series': code, 'units': {}, 'production_estimated_idr': 0.0,
                                        'free_quota_gross_idr': 0.0, 'free_quota_chars': 0,
                                        'by_provider': {}, 'by_phase': {}, 'approved_budget_idr': 0,
                                        'jobs': [], 'publications': [], 'research_excluded_idr': 0.0,
                                        'latest_states': [], 'budget_incomplete': False})

    monthly_estimated = 0.0
    research_total = 0.0
    for t in tagged:
        r = t['row']
        code = series_of(r['episode'])
        s = ser(code)
        if t['category'] == 'research_excluded':
            research_total += t['gross_idr']
            s['research_excluded_idr'] += t['gross_idr']
            continue
        s['production_estimated_idr'] += t['billable_idr']
        s['free_quota_gross_idr'] += t['free_gross_idr']
        s['free_quota_chars'] += t['free_chars']
        if t['billable_idr']:
            prov = PROVIDER_LABEL.get(t['provider'], t['provider'])
            s['by_provider'][prov] = s['by_provider'].get(prov, 0.0) + t['billable_idr']
            s['by_phase'][t['phase']] = s['by_phase'].get(t['phase'], 0.0) + t['billable_idr']
            if (r['created_at'] or '').startswith(month):
                monthly_estimated += t['billable_idr']
        u = s['units'].setdefault(r['episode'] or 'Unassigned', {'unit': r['episode'], 'production_estimated_idr': 0.0})
        u['production_estimated_idr'] += t['billable_idr']

    # Per unit (EP003-LF, EP003-S01, ...): the latest job is the current status; the latest job that passed
    # Gate 1 carries the approved budget. Cancelled research attempts never count toward an approved budget.
    by_unit: dict[str, list[dict]] = {}
    for j in jobs:
        by_unit.setdefault(j['episode_code'] or 'Unassigned', []).append(j)
    for unit, js in by_unit.items():
        code = series_of(unit)
        s = ser(code)
        latest = js[-1]
        approved = [j for j in js if j['state'] in APPROVED_STATES]
        s['units'].setdefault(unit, {'unit': unit, 'production_estimated_idr': 0.0})
        s['units'][unit]['state'] = latest['state']
        s['units'][unit]['job_id'] = latest['id']
        s['units'][unit]['approved_budget_idr'] = int(approved[-1]['budget_cap_idr'] or 0) if approved else None
        s['jobs'].append({'id': latest['id'], 'unit': unit, 'state': latest['state'],
                          'budget_cap_idr': int(latest['budget_cap_idr'] or 0)})
        s['latest_states'].append(latest['state'])
        if approved:
            s['approved_budget_idr'] += int(approved[-1]['budget_cap_idr'] or 0)
        else:
            s['budget_incomplete'] = True

    out = []
    for code in sorted(series):
        s = series[code]
        if code == 'Unassigned' and not s['jobs'] and s['production_estimated_idr'] == 0:
            continue
        unit_list = sorted(s['units'].values(), key=lambda u: str(u['unit'] or ''))
        real_units = [u for u in unit_list if u['unit'] and u['unit'] != 'Unassigned']
        finished_units = [u for u in real_units if u.get('state') in FINISHED_STATES]
        videos_total = 2 * len(real_units)                                  # each unit has an EN and an ID video
        finished_videos = 2 * len(finished_units)
        prod = round(s['production_estimated_idr'], 2)
        budget = s['approved_budget_idr']
        states = s['latest_states']
        label = 'Not linked to an episode (audit only)' if code == 'Unassigned' else status_of(states)
        out.append({
            'series': code,
            'units': [u['unit'] for u in unit_list if u['unit']],
            'videos_total': videos_total,
            'videos_finished': finished_videos,
            'status': label,
            'production_estimated_idr': prod,
            'actual_billed_idr': None,             # no per-episode invoice is verified; never shown as zero
            'free_quota_gross_idr': round(s['free_quota_gross_idr'], 2),
            'free_quota_chars': s['free_quota_chars'],
            'approved_budget_idr': budget or None,
            'budget_incomplete': s['budget_incomplete'],
            'remaining_budget_idr': round(budget - prod, 2) if budget and not s['budget_incomplete'] else None,
            'budget_used_pct': round(prod / budget * 100, 1) if budget and not s['budget_incomplete'] else None,
            'cost_per_finished_video_idr': round(prod / finished_videos, 2) if finished_videos else None,
            'revenue': {'status': 'not recorded', 'idr': None,
                        'note': 'No revenue data is recorded for this series. Not the same as zero revenue.'},
            'by_provider': [{'label': k, 'idr': round(v, 2)} for k, v in sorted(s['by_provider'].items(), key=lambda x: -x[1])],
            'by_phase': [{'label': k, 'idr': round(v, 2)} for k, v in sorted(s['by_phase'].items(), key=lambda x: -x[1])],
            'publications': pubs_by_series.get(code, []),
            'units_detail': [{**u, 'production_estimated_idr': round(u['production_estimated_idr'], 2)} for u in unit_list],
            'jobs': s['jobs'],
            'research_excluded_idr': round(s['research_excluded_idr'], 2),
        })

    # Provider billing: verified account figures only. Top-ups are prepaid balances, not expenses.
    verified = {}
    for b in billing:
        prov = b['provider']
        v = verified.setdefault(prov, {'provider': prov, 'label': PROVIDER_LABEL.get(prov, prov), 'entries': []})
        v['entries'].append({'kind': b['kind'], 'amount_usd': b['amount_usd'], 'as_of': b['as_of'],
                             'source': b['source'], 'note': b['note']})
    ledger_by_label = {}
    for s in out:
        for p_ in s['by_provider']:
            ledger_by_label[p_['label']] = ledger_by_label.get(p_['label'], 0.0) + p_['idr']
    for v in verified.values():
        net = [e for e in v['entries'] if e['kind'] == 'net_usage_usd']
        v['verified_net_usage_idr'] = round(net[-1]['amount_usd'] * usd_idr, 2) if net else None
        # unreconciled: verified account usage minus what the ledger could attribute. Kept as one figure, never
        # allocated to episodes and never added to production cost.
        v['ledger_estimate_idr'] = round(ledger_by_label.get(v['label'], 0.0), 2)
        v['unreconciled_idr'] = (round(v['verified_net_usage_idr'] - v['ledger_estimate_idr'], 2)
                                 if v['verified_net_usage_idr'] is not None else None)
        bal = [e for e in v['entries'] if e['kind'] == 'balance_usd']
        v['balance_usd'] = bal[-1]['amount_usd'] if bal else None
        rep = [e for e in v['entries'] if e['kind'] == 'reported_usage_usd']
        v['reported_usage_usd'] = rep[-1]['amount_usd'] if rep else None
        v['status'] = 'verified account total' if net else 'no verified invoice'

    est_total = round(sum(s['production_estimated_idr'] for s in out), 2)
    free_total = round(sum(s['free_quota_gross_idr'] for s in out), 2)
    month_cap = float(caps.get('MAX_MONTHLY_BUDGET_IDR', 0) or 0)
    snapshot = _snapshot_state(db_updated_at, now)

    # Google TTS: provider-verified billing (Rp0 actual) kept apart from the local-ledger estimate of free characters.
    g_month = 0
    for r in usage_rows:
        if r['provider'] == GOOGLE_PROVIDER and (r['created_at'] or '').startswith(month):
            g_month += int(_units(r['units_json']).get('characters', 0) or 0)
    month_start = now.astimezone(WIB).strftime('%Y-%m-01')
    g_bill = [b for b in billing if b['provider'] == GOOGLE_PROVIDER and b['kind'] == 'invoice_usd'
              and (b['as_of'] or '') >= month_start]
    g_bill.sort(key=lambda b: b['as_of'])
    google_quota = {
        'sku': 'F977-2280-6F1B',
        'verified_actual_usd': g_bill[-1]['amount_usd'] if g_bill else None,
        'verified_as_of': g_bill[-1]['as_of'] if g_bill else None,
        'month_characters_ledger': g_month,
        'estimated_free_remaining_chars': max(0, FREE_TTS_CHARS_MONTH - g_month),
        'basis': 'Remaining free characters are an ESTIMATE from the local character ledger, not provider-verified.',
    }
    return {
        'google_quota': google_quota,
        'series': out,
        'overview': {
            'production_estimated_idr': est_total,
            'actual_billed_verified_idr': round(sum(v['verified_net_usage_idr'] or 0 for v in verified.values()), 2),
            'unreconciled_idr': round(sum(v['unreconciled_idr'] or 0 for v in verified.values()), 2),
            'unverified_estimated_idr': est_total,
            'free_quota_gross_idr': free_total,
            'research_excluded_idr': round(research_total, 2),
            'revenue': {'status': 'not recorded', 'idr': None},
            'profit_loss': {'status': 'not available until revenue is recorded', 'idr': None},
        },
        'month': month,
        'month_estimated_idr': round(monthly_estimated, 2),
        'month_cap_idr': month_cap or None,
        'month_used_pct': round(monthly_estimated / month_cap * 100, 1) if month_cap else None,
        'billing': list(verified.values()),
        'live_privacy_note': live_privacy.get('note') if live_privacy else None,
        'snapshot': snapshot,
        'usd_idr': usd_idr,
    }


def _snapshot_state(db_updated_at: str | None, now: datetime) -> dict:
    if not db_updated_at:
        return {'synced_at_wib': None, 'stale': True, 'note': 'No production snapshot on this server yet.'}
    try:
        dt = datetime.fromisoformat(db_updated_at)
    except ValueError:
        return {'synced_at_wib': None, 'stale': True, 'note': 'Snapshot time unreadable.'}
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    stale = now - dt > STALE_AFTER
    return {'synced_at_wib': _wib(dt.isoformat()), 'stale': stale,
            'note': ('Production data may be behind: the last PC sync is older than 2 hours.' if stale else
                     'Production data is current as of the last sync.')}
