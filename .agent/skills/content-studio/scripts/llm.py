"""AI Content Studio - budgeted LLM calls through the existing model gateway.

Every call: estimate cost from prompt size and max output -> reserve budget ->
model_router.execute(module) -> settle with the actual token usage priced from
config/model_routing.json -> usage_event row. A failed call releases its
reservation. Tests inject a fake `executor`.
"""
from __future__ import annotations

import json
import re
import sys
from typing import Callable

import budget
import config

sys.path.insert(0, str(config.REPO / '.agent' / 'scripts'))

_PRICES: dict | None = None


def prices() -> dict:
    """USD per 1k tokens by model, from config/model_routing.json."""
    global _PRICES
    if _PRICES is None:
        cfg = json.loads(config.ROUTING_CFG.read_text(encoding='utf-8'))
        p = {}
        prov = cfg.get('providers', {})
        ds = prov.get('deepseek', {})
        p['deepseek-chat'] = (ds.get('price_usd_per_1k_input', 0.00027), ds.get('price_usd_per_1k_output', 0.0011))
        for tier in (prov.get('openai', {}).get('tiers') or {}).values():
            if tier.get('model'):
                p[tier['model']] = (tier.get('price_usd_per_1k_input', 0.003), tier.get('price_usd_per_1k_output', 0.012))
        _PRICES = p
    return _PRICES


def price_of(model: str) -> tuple[float, float]:
    # Unknown model: price as the most expensive known one (never under-reserve).
    p = prices()
    if model in p:
        return p[model]
    for known in sorted(p, key=len, reverse=True):     # dated snapshots, e.g. gpt-5.6-sol-2026-11-01
        if model and model.startswith(known):
            return p[known]
    return max(p.values(), key=lambda x: x[1]) if p else (0.003, 0.012)


def cost_usd(model: str, in_tokens: int, out_tokens: int) -> float:
    pi, po = price_of(model)
    return (in_tokens * pi + out_tokens * po) / 1000.0


def estimate_usd(module_model: str, prompt: str, system: str | None, max_tokens: int) -> float:
    in_tok = (len(prompt) + len(system or '')) / 3.5 + 50
    return cost_usd(module_model, int(in_tok), max_tokens)


def _default_executor(module, prompt, system, max_tokens, temperature, timeout):
    import model_router
    return model_router.execute(module, workspace='personal', prompt=prompt, system=system,
                                max_tokens=max_tokens, temperature=temperature, timeout=timeout)


def _resolved_model(module: str) -> str:
    try:
        import model_router
        r = model_router.resolve_module(module, 'personal')
        return r.get('model') or 'unknown'
    except Exception:
        return 'unknown'


class LLMError(Exception):
    pass


def call(conn, module: str, prompt: str, *, system: str | None = None, max_tokens: int = 2000,
         temperature: float = 0.2, timeout: int = 240, job_id=None, run_id=None, stage=None,
         executor: Callable | None = None, model_hint: str | None = None) -> tuple[str, dict]:
    model = model_hint or _resolved_model(module)
    est = estimate_usd(model, prompt, system, max_tokens)
    # reserve with the fallback's price too if it is pricier
    res_id = budget.reserve(conn, provider=f'llm:{module}', amount_idr=budget.usd_to_idr(est),
                            job_id=job_id, run_id=run_id)
    ex = executor or _default_executor
    try:
        ok, text, meta = ex(module, prompt, system, max_tokens, temperature, timeout)
    except Exception as e:  # network etc.
        budget.release(conn, res_id)
        raise LLMError(config.redact(f'{module}: {e}'))
    if not ok:
        budget.release(conn, res_id)
        raise LLMError(config.redact(f'{module}: {meta.get("reason") or "call failed"}'))
    # deepseek_call / openai_call put counts at the top level of meta; accept both shapes
    tok = meta.get('tokens') or {k: meta.get(k) for k in ('input_tokens', 'output_tokens')}
    used_model = meta.get('model') or model
    it, ot = int(tok.get('input_tokens') or 0), int(tok.get('output_tokens') or 0)
    if it == 0 and ot == 0:   # provider did not report usage: keep the estimate, mark it
        actual, kind = est, 'estimate'
    else:
        actual, kind = cost_usd(used_model, it, ot), 'actual'
    budget.settle(conn, res_id, budget.usd_to_idr(actual))
    budget.record_usage(conn, provider=meta.get('provider') or 'unknown', model=used_model,
                        units={'input_tokens': it, 'output_tokens': ot}, cost_usd=actual,
                        kind=kind, job_id=job_id, run_id=run_id, stage=stage)
    return text, {'model': used_model, 'provider': meta.get('provider'), 'cost_usd': actual,
                  'cost_idr': budget.usd_to_idr(actual), 'kind': kind,
                  'input_tokens': it, 'output_tokens': ot}


def parse_json(text: str):
    """Pull the first JSON object/array out of a model reply (tolerates fences)."""
    s = text.strip()
    m = re.search(r'```(?:json)?\s*(.*?)```', s, flags=re.S)
    if m:
        s = m.group(1).strip()
    start = min([i for i in (s.find('{'), s.find('[')) if i >= 0], default=-1)
    if start < 0:
        raise ValueError('no JSON found in model reply')
    opener = s[start]
    closer = '}' if opener == '{' else ']'
    end = s.rfind(closer)
    return json.loads(s[start:end + 1])
