#!/usr/bin/env python3
"""
openai_call.py — Call OpenAI API directly.

The escalation layer of the Second Brain model router. Used when the model
router sends a task to the OpenAI provider (moderate/complex/strategic
reasoning). Mirrors the deepseek_call.py contract: returns (ok, text, meta).

Model IDs are tiered and env-overridable:
  OPENAI_MODEL_LUNA   (default gpt-5.6-luna)   cheap / cost-sensitive
  OPENAI_MODEL_TERRA  (default gpt-5.6-terra)  medium reasoning
  OPENAI_MODEL_SOL    (default gpt-5.6-sol)    high / strategic

Usage:
    python openai_call.py --prompt "Classify this task"
    python openai_call.py --prompt "..." --model gpt-5.6-terra
    python openai_call.py --prompt-file input.txt --tier medium
"""
import argparse
import json
import os
import sys
import urllib.request
import urllib.error
from pathlib import Path
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
load_dotenv(str(REPO_ROOT / ".env"))

OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.environ.get(
    "OPENAI_BASE_URL", "https://api.openai.com/v1/chat/completions")
DEFAULT_MODEL = os.environ.get("OPENAI_MODEL_LUNA", "gpt-5.6-luna")
TIER_MODELS = {
    "low": os.environ.get("OPENAI_MODEL_LUNA", "gpt-5.6-luna"),
    "medium": os.environ.get("OPENAI_MODEL_TERRA", "gpt-5.6-terra"),
    "high": os.environ.get("OPENAI_MODEL_SOL", "gpt-5.6-sol"),
}
DEFAULT_TIMEOUT = 60


def resolve_model(model=None, tier=None):
    """Resolve a concrete model id from an explicit model, a tier name, or the default."""
    if model:
        return model
    if tier and tier in TIER_MODELS:
        return TIER_MODELS[tier]
    return DEFAULT_MODEL


def call(prompt, model=None, tier=None, module=None, workspace=None,
         max_tokens=1024, temperature=0.3, timeout=DEFAULT_TIMEOUT, system=None):
    """Call OpenAI API. Returns (ok, text, meta).

    When `model` is omitted and `module` is given, resolve the module's model
    through model_router. If the module resolved to a different provider this
    adapter refuses with a clear reason (the fallback walk handles escalation)."""
    if not OPENAI_API_KEY:
        return False, "", {"reason": "OPENAI_API_KEY not set in .env"}

    if not model and not tier and module:
        import model_router as mr
        r = mr.resolve_module(module, workspace or "personal")
        if not r.get("provider"):
            return False, "", {"reason": "module %s resolved no provider" % module}
        if r.get("provider") != "openai":
            return False, "", {"reason": "module %s resolved to provider %s (openai_call only)"
                               % (module, r.get("provider"))}
        model = r.get("model")

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    model_id = resolve_model(model, tier)
    is_reasoning = model_id.startswith("gpt-5") or model_id.startswith("o")
    body = {
        "model": model_id,
        "messages": messages,
    }
    if is_reasoning:
        body["max_completion_tokens"] = max_tokens
    else:
        body["max_tokens"] = max_tokens
        body["temperature"] = temperature
    body = json.dumps(body).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {OPENAI_API_KEY}",
    }

    req = urllib.request.Request(OPENAI_BASE_URL, data=body, headers=headers,
                                 method="POST")

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices", [])
            if choices:
                text = choices[0].get("message", {}).get("content", "").strip()
                usage = data.get("usage", {})
                meta = {
                    "model": data.get("model", resolve_model(model, tier)),
                    "input_tokens": usage.get("prompt_tokens", 0),
                    "output_tokens": usage.get("completion_tokens", 0),
                    "total_tokens": usage.get("total_tokens", 0),
                }
                return True, text, meta
            return False, "", {"reason": "empty response"}
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8")[:300]
        except Exception:
            pass
        return False, "", {"reason": f"HTTP {e.code}: {detail}"}
    except Exception as e:
        return False, "", {"reason": str(e)}


OPENAI_RESPONSES_URL = os.environ.get("OPENAI_RESPONSES_URL", "https://api.openai.com/v1/responses")


def web_search(prompt, model=None, tier=None, system=None, max_tokens=2000, timeout=180, max_tool_calls=None):
    """OpenAI Responses API with the built-in web_search tool (same OPENAI_API_KEY,
    no extra subscription). Returns (ok, text, meta); meta carries the cited URLs,
    the number of web searches the model ran and token usage."""
    if not OPENAI_API_KEY:
        return False, "", {"reason": "OPENAI_API_KEY not set in .env"}
    body = {"model": resolve_model(model, tier), "tools": [{"type": "web_search"}],
            "input": prompt, "max_output_tokens": max_tokens}
    if max_tool_calls:
        body["max_tool_calls"] = int(max_tool_calls)   # hard cap on searches = bounded cost
    # Ask for every page the searches retrieved: url_citation annotations are not
    # emitted when the model answers in JSON, so this is the reliable provenance list.
    body["include"] = ["web_search_call.action.sources"]
    if system:
        body["instructions"] = system
    req = urllib.request.Request(OPENAI_RESPONSES_URL, data=json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": f"Bearer {OPENAI_API_KEY}",
                                          "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8")[:300]
        except Exception:
            pass
        return False, "", {"reason": f"HTTP {e.code}: {detail}"}
    except Exception as e:
        return False, "", {"reason": str(e)}
    texts, citations, searches, retrieved = [], [], 0, []
    for item in data.get("output", []) or []:
        if item.get("type") == "web_search_call":
            searches += 1
            for src in ((item.get("action") or {}).get("sources") or []):
                if src.get("url"):
                    retrieved.append(src["url"])
        for c in item.get("content", []) or []:
            if c.get("type") == "output_text":
                texts.append(c.get("text", ""))
                for a in c.get("annotations", []) or []:
                    if a.get("type") == "url_citation" and a.get("url"):
                        citations.append({"url": a["url"], "title": a.get("title", "")})
    usage = data.get("usage", {}) or {}
    meta = {"model": data.get("model", body["model"]),
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
            "web_searches": searches, "citations": citations,
            "retrieved": retrieved + [c["url"] for c in citations]}
    text = "\n".join(t for t in texts if t).strip()
    if not text:
        return False, "", {"reason": "empty web_search response", **meta}
    return True, text, meta


# CLI
if __name__ == "__main__":
    p = argparse.ArgumentParser(description="OpenAI API caller (escalation layer)")
    p.add_argument("--prompt", help="Prompt text")
    p.add_argument("--prompt-file", dest="prompt_file", help="Read prompt from file")
    p.add_argument("--model", default=None)
    p.add_argument("--tier", choices=["low", "medium", "high"], default=None)
    p.add_argument("--system", default=None)
    p.add_argument("--max-tokens", type=int, default=1024, dest="max_tokens")
    p.add_argument("--temperature", type=float, default=0.3)
    args = p.parse_args()

    if args.prompt_file:
        prompt = open(args.prompt_file, encoding="utf-8").read()
    elif args.prompt:
        prompt = args.prompt
    else:
        prompt = sys.stdin.read()

    ok, text, meta = call(prompt, model=args.model, tier=args.tier,
                          max_tokens=args.max_tokens, temperature=args.temperature,
                          system=args.system)
    if ok:
        print(text)
    else:
        print(f"[ERROR] {meta.get('reason', 'unknown')}", file=sys.stderr)
        sys.exit(1)
