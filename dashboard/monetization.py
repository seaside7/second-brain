"""Monetization progress for the Content Studio dashboard (pure logic, no I/O except load_config).

Rules: config/youtube_monetization.json (effective-dated, configurable). Data sources per requirement:
- "official" = the owner's value typed from YouTube Studio > Earn (manual input, with its as-of date).
- "estimate" = derived from the YouTube APIs (rolling Shorts-feed views, total watch time, uploads). YouTube does not
  expose qualified views or qualified watch hours through the API, so API values are never labelled as qualified.
- A requirement without a value is "missing": the tracker never reports a channel as eligible or monetized from
  missing data. Eligibility is only ever stated as "requirements appear met (estimate)". YPP acceptance, ad
  eligibility and monetization are owner-confirmed statuses, never inferred here.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from statistics import median

REPO = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO / 'config' / 'youtube_monetization.json'

LABELS = {
    'subscribers': 'Subscribers',
    'shorts_views_90d': 'Shorts views, rolling 90 days',
    'watch_hours_365d': 'Long-form watch hours, rolling 365 days',
    'uploads_90d': 'Public uploads, last 90 days',
}
# requirement metric -> (manual metric key, API snapshot key)
SOURCES = {
    'subscribers': ('subscribers', 'subscribers'),
    'shorts_views_90d': ('shorts_qualified_views_90d', 'shorts_views_90d'),
    'watch_hours_365d': ('watch_hours_12m', 'watch_hours_365d'),
    'uploads_90d': (None, 'uploads_90d'),
}
YPP_STATUS = {0: 'Not applied', 1: 'Applied', 2: 'Approved', 3: 'Monetized (owner-confirmed)', 4: 'Rejected'}
MIN_HISTORY_DAYS_DEFAULT = 14
RAW_METRICS = {'subscribers', 'uploads_90d'}     # plain API counts, not derived: always shown as reported


def load_config(path: Path | str | None = None) -> dict:
    return json.loads(Path(path or DEFAULT_CONFIG).read_text(encoding='utf-8'))


def rule_for(program: dict, today: date) -> dict | None:
    """The rule in force on `today`: the latest effective_from not after today."""
    applicable = [r for r in program.get('rules', []) if date.fromisoformat(r['effective_from']) <= today]
    return max(applicable, key=lambda r: r['effective_from']) if applicable else None


def _requirements(rule: dict) -> dict:
    return {k: v for k, v in rule.items() if k not in ('effective_from', 'verified', 'source')}


def _history_days(points: list[tuple[date, float]]) -> int:
    if len(points) < 2:
        return 0
    return (points[-1][0] - points[0][0]).days


def growth_per_day(points: list[tuple[date, float]]) -> float | None:
    days = _history_days(points)
    if days <= 0:
        return None
    return (points[-1][1] - points[0][1]) / days


def forecast(current: float | None, target: float, points: list[tuple[date, float]], today: date,
             min_history_days: int, enabled: bool = False) -> dict:
    """Estimated achievement date, only with enough history and a positive trend. Never a promise.
    Disabled until the derived-metrics use case is accepted (config compliance.forecasts_enabled)."""
    out = {'daily_rate': None, 'history_days': _history_days(points), 'estimated_date': None, 'reason': None}
    if not enabled:
        out['reason'] = 'forecasts are switched off until compliance is confirmed'
        return out
    rate = growth_per_day(points)
    if current is None:
        out['reason'] = 'no value yet'
        return out
    if current >= target:
        out['reason'] = 'target already reached'
        return out
    if out['history_days'] < min_history_days:
        out['reason'] = f'needs {min_history_days} days of history ({out["history_days"]} so far)'
        return out
    if rate is None or rate <= 0:
        out['reason'] = 'no positive growth in the history window'
        return out
    out['daily_rate'] = round(rate, 2)
    out['estimated_date'] = (today + timedelta(days=(target - current) / rate)).isoformat()
    return out


def requirement_row(metric: str, target: float, manual: dict | None, api: dict | None, points: list[tuple[date, float]],
                    today: date, min_history_days: int, forecasts_enabled: bool = False, api_enabled: bool = True) -> dict:
    """One requirement with its current value, source, gap, progress and forecast."""
    value, source, as_of = None, 'missing', None
    if manual and manual.get('value') is not None:
        value, source, as_of = float(manual['value']), 'official (owner-entered)', manual.get('as_of')
    elif not api_enabled:
        source = 'disabled (compliance review)'
    elif api and api.get('value') is not None:
        value, source, as_of = float(api['value']), 'estimate (API)', api.get('taken_at')
    progress = None if value is None or not target else min(100.0, value / target * 100.0)
    gap = None if value is None else max(0.0, target - value)
    row = {'metric': metric, 'label': LABELS.get(metric, metric), 'target': target, 'current': value, 'source': source,
           'as_of': as_of, 'progress_pct': None if progress is None else round(progress, 1),
           'gap': None if gap is None else round(gap, 2), 'met': value is not None and value >= target,
           'last_sync': api.get('taken_at') if api else None}
    row.update(forecast(value, target, points, today, min_history_days, enabled=forecasts_enabled))
    return row


def evaluate_channel(cfg: dict, today: date, manual: dict, api: dict, history: dict) -> dict:
    """manual: metric -> {value, as_of}; api: metric -> {value, taken_at}; history: metric -> [(date, value)]."""
    min_days = cfg.get('forecast', {}).get('min_history_days', MIN_HISTORY_DAYS_DEFAULT)
    out = {'as_of_day': today.isoformat(), 'programs': {}}
    for pname, prog in cfg['programs'].items():
        rule = rule_for(prog, today)
        if rule is None:
            continue
        reqs = _requirements(rule)
        rows = {}
        comp = cfg.get('compliance', {})
        for metric, target in reqs.items():
            man_key, api_key = SOURCES.get(metric, (None, metric))
            # Threshold estimates from the API are off until compliance is confirmed; raw counts stay visible.
            api_ok = metric in RAW_METRICS or bool(comp.get('api_estimates_enabled'))
            rows[metric] = requirement_row(metric, float(target), manual.get(man_key) if man_key else None,
                                           api.get(api_key), history.get(api_key, []), today, min_days,
                                           forecasts_enabled=bool(comp.get('forecasts_enabled')), api_enabled=api_ok)
        out['programs'][pname] = {
            'label': prog['label'], 'logic': prog['logic'], 'effective_from': rule['effective_from'],
            'verified': bool(rule.get('verified')), 'source': rule.get('source'),
            'requirements': list(rows.values()), 'assessment': _assess(pname, rows),
        }
    out['ypp_status'] = _ypp(manual)
    return out


def _assess(pname: str, rows: dict) -> dict:
    """Conservative wording: 'missing' when any input is absent, otherwise met/not met (estimate)."""
    def met(m):
        r = rows.get(m)
        return None if r is None or r['current'] is None else r['met']

    if pname == 'ypp_entry':
        subs, shorts, watch = met('subscribers'), met('shorts_views_90d'), met('watch_hours_365d')
        if subs is None or (shorts is None and watch is None):
            return {'status': 'insufficient_data', 'text': 'Not enough data yet to assess entry requirements.'}
        if subs and (shorts or watch):
            return {'status': 'met_estimate', 'text': 'Entry requirements appear met (estimate). The channel still has to apply and be accepted in YouTube Studio.'}
        return {'status': 'not_met', 'text': 'Entry requirements not met on the current figures (estimate).'}
    if pname == 'shorts_revenue_monthly':
        s = met('shorts_views_90d')
        if s is None:
            return {'status': 'insufficient_data', 'text': 'Not enough data yet for the monthly Shorts revenue requirement.'}
        return {'status': 'met_estimate' if s else 'not_met',
                'text': 'Monthly Shorts revenue requirement appears met (estimate).' if s else
                        'Monthly Shorts revenue requirement not met on the current figures (estimate).'}
    if pname == 'early_monetization':
        subs, uploads = met('subscribers'), met('uploads_90d')
        views_or_hours = None
        s, w = met('shorts_views_90d'), met('watch_hours_365d')
        if s is not None or w is not None:
            views_or_hours = bool(s) or bool(w)
        if subs is None or uploads is None or views_or_hours is None:
            return {'status': 'insufficient_data', 'text': 'Not enough data yet for early monetization (fan funding and Shopping).'}
        if subs and uploads and views_or_hours:
            return {'status': 'met_estimate', 'text': 'Early monetization requirements appear met (estimate). Fan funding and Shopping only, not ad revenue.'}
        return {'status': 'not_met', 'text': 'Early monetization requirements not met on the current figures (estimate).'}
    return {'status': 'insufficient_data', 'text': ''}


def _ypp(manual: dict) -> dict:
    m = manual.get('ypp_status')
    if not m or m.get('value') is None:
        return {'code': None, 'text': 'Not entered. Enter the status shown in YouTube Studio.', 'as_of': None}
    code = int(m['value'])
    return {'code': code, 'text': YPP_STATUS.get(code, 'Unknown'), 'as_of': m.get('as_of')}


def strategy(uploads: list[dict], cfg: dict, today: date, weeks: int = 4) -> dict:
    """Publishing cadence over the last `weeks` weeks. Type comes from the classification stored at sync:
    'shorts' (our production record, 3 minutes or less), 'long_form' (over 3 minutes), 'uncertain' (not confirmed).
    Duration alone never makes a video a Short. uploads: [{published_at (date), classification, views}]."""
    t = cfg['strategy_targets']
    derived_ok = bool(cfg.get('compliance', {}).get('derived_stats_enabled'))
    start = today - timedelta(days=7 * weeks)
    recent = [u for u in uploads if u.get('published_at') and start <= u['published_at'] <= today]
    out = {'weeks': weeks, 'types': {}}
    for name, key in (('shorts', 'shorts_per_week'), ('long_form', 'long_form_per_week')):
        items = [u for u in recent if u.get('classification') == name]
        per_week = len(items) / weeks
        target = t[key]
        views = [u['views'] for u in items if u.get('views') is not None]
        out['types'][name] = {
            'uploads': len(items), 'per_week': round(per_week, 2), 'target_min': target['min'], 'target_max': target['max'],
            'on_target': target['min'] <= per_week <= target['max'] if target['max'] else per_week >= target['min'],
            'median_views': (median(views) if views else None) if derived_ok else None,
            'views_samples': len(views),
        }
    out['uncertain'] = sum(1 for u in recent if u.get('classification') not in ('shorts', 'long_form'))
    out['note'] = ('Shorts are counted only when our production record confirms them. Videos of 3 minutes or less from '
                   'other sources are shown as uncertain. Views are public statistics, not qualified views.')
    return out
