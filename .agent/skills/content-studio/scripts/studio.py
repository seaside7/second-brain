#!/usr/bin/env python3
"""AI Content Studio - CLI.

  python .agent/skills/content-studio/scripts/studio.py readiness
  python .agent/skills/content-studio/scripts/studio.py run-episode "<path to episode .docx>" [--max-cycles 3]
  python .agent/skills/content-studio/scripts/studio.py status [--job N]
  python .agent/skills/content-studio/scripts/studio.py bot --once      # process Telegram gate callbacks

Phase 1 scope: research -> script -> independent QA -> Gate 1. No paid media,
no publishing, no deployment. Every paid call is budget-gated
(MAX_RUN_COST_IDR per run, MAX_JOB_COST_IDR per job, MAX_MONTHLY_BUDGET_IDR).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402

config.load_env()

import artifacts  # noqa: E402
import budget  # noqa: E402
import episode_import  # noqa: E402
import gate  # noqa: E402
import research  # noqa: E402
import reviewer  # noqa: E402
import schema  # noqa: E402
import sources  # noqa: E402
import state_machine as sm  # noqa: E402
import writer  # noqa: E402

READINESS = [
    ('LLM writer/research (DeepSeek)', 'DEEPSEEK_API_KEY', True),
    ('LLM reviewer (OpenAI gpt-5.6-sol)', 'OPENAI_API_KEY', True),
    ('Studio Telegram bot token (new bot)', 'STUDIO_TELEGRAM_BOT_TOKEN', False),
    ('YouTube Data API key (discovery)', 'YOUTUBE_API_KEY', False),
    ('Higgsfield API key (images, Phase 3)', 'HIGGSFIELD_API_KEY', False),
    ('Google Cloud project (TTS, Phase 3)', 'GOOGLE_CLOUD_PROJECT', False),
    ('Google service account file (TTS, Phase 3)', 'GOOGLE_APPLICATION_CREDENTIALS', False),
]


def cmd_readiness(_a) -> int:
    print('AI Content Studio - readiness (values are never shown)\n')
    print(f'  token.env present: {"yes" if config.TOKEN_ENV.exists() else "NO (copy token.env.example)"}')
    for label, name, required in READINESS:
        state = 'set' if config.has(name) else ('MISSING (required)' if required else 'missing')
        print(f'  {label:<44} {name:<36} {state}')
    print(f'\n  Switches: PUBLISH_ENABLED={config.get("PUBLISH_ENABLED")} '
          f'PAID_GENERATION_ENABLED={config.get("PAID_GENERATION_ENABLED")} DRY_RUN={config.get("DRY_RUN")}')
    print(f'  Budget: month Rp{config.get_float("MAX_MONTHLY_BUDGET_IDR"):,.0f} | job Rp{config.get_float("MAX_JOB_COST_IDR"):,.0f}'
          f' | run Rp{config.get_float("MAX_RUN_COST_IDR"):,.0f} | USD/IDR {config.get("USD_IDR_RATE")}')
    try:
        import model_router
        for m in ('content_research', 'content_script_writer', 'content_script_reviewer'):
            r = model_router.resolve_module(m, 'personal')
            print(f'  Router {m:<26} -> {r.get("provider")}/{r.get("model")} (source {r.get("source")})')
    except Exception as e:
        print(f'  Router check failed: {config.redact(e)}')
    u, c = config.telegram_allowed('user'), config.telegram_allowed('chat')
    src = 'STUDIO_TELEGRAM_ALLOWED_* override' if config.get('STUDIO_TELEGRAM_ALLOWED_CHAT_IDS') else \
        f'reused existing TELEGRAM_CHAT_ID ({config.telegram_id_source()})'
    print(f'  Telegram allowlist: {len(u)} user id(s), {len(c)} chat id(s) - {src if c else "NOT FOUND"}')
    try:
        import model_router
        for m in ('content_web_research', 'content_web_verifier'):
            r = model_router.resolve_module(m, 'personal')
            print(f'  Web search {m:<22} -> {r.get("provider")}/{r.get("model")} (OpenAI Responses web_search)')
    except Exception as e:
        print(f'  Web search check failed: {config.redact(e)}')
    for label, fn in (('quran.com', lambda: sources.quran('34:12')),
                      ('Ibn Kathir tafsir', lambda: sources.tafsir_ibn_kathir('21:81', focus='wood')),
                      ('Sefaria', lambda: sources.sefaria('1 Chronicles 22:3'))):
        r = fn()
        print(f'  Source {label:<22} {r["status"]}' + (f' ({r.get("note")})' if r.get('note') else ''))
    # Files and tools (paths are not secrets; contents are never printed)
    gac = config.get('GOOGLE_APPLICATION_CREDENTIALS')
    if gac and Path(gac).exists():
        try:
            d = json.loads(Path(gac).read_text(encoding='utf-8'))
            ok_sa = d.get('type') == 'service_account' and 'private_key' in d
            print(f'  Google TTS credentials file: present, {"service account OK" if ok_sa else "UNEXPECTED FORMAT"}')
        except Exception:
            print('  Google TTS credentials file: present but unreadable JSON')
        import subprocess
        ign = subprocess.run(['git', '-C', str(config.REPO), 'check-ignore', '-q', gac]).returncode == 0
        if Path(gac).resolve().is_relative_to(config.REPO) and not ign:
            print('  !! Google TTS credentials file is inside the repo and NOT gitignored')
    else:
        print(f'  Google TTS credentials file: {"MISSING at configured path" if gac else "not configured"}')
    ff = config.get('FFMPEG_PATH')
    if ff:
        import subprocess
        try:
            v = subprocess.run([ff, '-version'], capture_output=True, text=True, timeout=20).stdout.split('\n')[0]
            print(f'  FFmpeg: {v[:60]}')
        except Exception as e:
            print(f'  FFmpeg: NOT RUNNABLE ({type(e).__name__})')
    else:
        print('  FFmpeg: not configured')
    yc = config.youtube_client_secret()
    if yc.exists():
        try:
            d = json.loads(yc.read_text(encoding='utf-8'))
            kind = 'desktop (installed) client' if 'installed' in d else ('web client' if 'web' in d else 'unknown format')
        except Exception:
            kind = 'unreadable JSON'
        print(f'  YouTube OAuth client file: present, {kind}')
    else:
        print('  YouTube OAuth client file: missing')
    if config.get('YOUTUBE_API_KEY'):
        import urllib.parse, urllib.request
        try:
            q = urllib.parse.urlencode({'part': 'id,snippet', 'forHandle': 'AncientUnveiledTV', 'key': config.get('YOUTUBE_API_KEY')})
            with urllib.request.urlopen(f'https://www.googleapis.com/youtube/v3/channels?{q}', timeout=20) as r:
                items = json.loads(r.read().decode()).get('items', [])
            print(f'  YouTube Data API key: works | @AncientUnveiledTV -> '
                  f'{(items[0]["snippet"]["title"] + " (" + items[0]["id"] + ")") if items else "handle not found"}')
        except Exception as e:
            print(f'  YouTube Data API key: FAILED ({config.redact(e)[:120]})')
    tok = config.REPO / '.agent' / 'workspaces' / 'personal' / 'token_drive.json'
    print(f'  Google Drive (personal token_drive.json): {"present" if tok.exists() else "missing"} | '
          f'folder {config.get("DRIVE_FOLDER_ID")} (upload adapter: Phase 3)')
    for ch in config.CHANNELS:
        print(f'  Channel {ch["key"]}: {ch["display_name"]} {ch["handle"] or ""} - external ID verified at OAuth (Phase 4)')
    return 0


def cost_breakdown(conn, run_id) -> list[dict]:
    rows = conn.execute(
        "SELECT stage, model, COUNT(*) AS calls, "
        "SUM(CAST(json_extract(units_json,'$.input_tokens') AS INTEGER)) AS input_tokens, "
        "SUM(CAST(json_extract(units_json,'$.output_tokens') AS INTEGER)) AS output_tokens, "
        "SUM(COALESCE(CAST(json_extract(units_json,'$.web_searches') AS INTEGER),0)) AS web_searches, "
        "SUM(cost_idr) AS cost_idr, SUM(CASE WHEN kind!='actual' THEN 1 ELSE 0 END) AS estimated "
        "FROM usage_event WHERE run_id=? GROUP BY stage, model ORDER BY MIN(id)", (run_id,)).fetchall()
    return [dict(r) for r in rows]


def _print_cost(conn, run_id):
    rows = conn.execute('SELECT stage, provider, model, units_json, cost_idr, kind FROM usage_event WHERE run_id=? ORDER BY id',
                        (run_id,)).fetchall()
    total = 0.0
    for r in rows:
        total += r['cost_idr']
        print(f'    {r["stage"]:<18} {r["provider"]}/{r["model"]:<16} {r["units_json"]:<48} Rp{r["cost_idr"]:>8,.2f} ({r["kind"]})')
    print(f'    TOTAL this run: Rp{total:,.2f}')
    return total


def run_episode(conn, path: str, *, max_cycles: int, executor=None, web_executor=None, out=print) -> dict:
    script = episode_import.import_docx(path)
    run_id = uuid.uuid4().hex[:12]
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]
    ts = schema.now()
    conn.execute('INSERT INTO topic(title, pillar, origin, created_at) VALUES (?,?,?,?)',
                 (script['working_title'], 'Ancient technology and prophets', 'owner_draft', ts))
    topic_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
    job_id = conn.execute('INSERT INTO job(topic_id, episode_code, format, state, budget_cap_idr, idempotency_key, created_at, updated_at) '
                          'VALUES (?,?,?,?,?,?,?,?)',
                          (topic_id, script['episode_code'], 'short', 'DISCOVERED', config.get_int('MAX_JOB_COST_IDR'),
                           f'{script["episode_code"]}:{digest}:{run_id}', ts, ts)).lastrowid
    conn.execute("INSERT INTO transition(job_id, from_state, to_state, actor, reason, at) VALUES (?,?,?,?,?,?)",
                 (job_id, None, 'DISCOVERED', 'owner', f'imported {script["source_file"]}', ts))
    out(f'Job #{job_id} {script["episode_code"]} run {run_id}: EN {script["languages"]["en"]["word_count"]} words, '
        f'ID {script["languages"]["id"]["word_count"]} words, {len(script["scene_plan"])} scenes')
    result = {'job_id': job_id, 'run_id': run_id, 'cycles': []}
    try:
        sm.transition(conn, job_id, 'RESEARCHING', reason='start research')
        art = artifacts.save(conn, job_id, 'script', script)
        for cycle in range(1, max_cycles + 1):
            brief = research.run(conn, script, job_id=job_id, run_id=run_id, executor=executor, web_executor=web_executor)
            artifacts.save(conn, job_id, 'brief', brief, parent_id=art['id'])
            out(f'  cycle {cycle}: research {len(brief["claims"])} claims, '
                f'{sum(1 for c in brief["claims"] if c["evidence"]["status"] == "fetched")} fetched, '
                f'{brief["web_calls"]} web calls, {brief["web_cached"]} cached')
            sm.transition(conn, job_id, 'SCRIPT_DRAFT', reason=f'script v{art["version"]}')
            sm.transition(conn, job_id, 'SCRIPT_QA', reason=f'qa cycle {cycle}')
            evidence = reviewer.verify(conn, brief['claims'], job_id=job_id, run_id=run_id, web_executor=web_executor)
            qa = reviewer.review(conn, script, brief['claims'], evidence, job_id=job_id, run_id=run_id, executor=executor)
            qa_art = artifacts.save(conn, job_id, 'qa_report', qa, parent_id=art['id'])
            conn.execute('INSERT INTO qa_result(job_id, artifact_id, cycle, reviewer_model, total_score, scores_json, '
                         'hard_fails_json, passed, report, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
                         (job_id, art['id'], cycle, (qa.get('reviewer') or {}).get('model'), qa['total'],
                          json.dumps(qa['scores']), json.dumps(qa['hard_fails'], ensure_ascii=False),
                          1 if qa['passed'] else 0, json.dumps(qa, ensure_ascii=False), schema.now()))
            out(f'  cycle {cycle}: QA {qa["total"]}/100, hard fails {len(qa["hard_fails"])}, '
                f'unresolved {len(qa["unresolved_claims"])} -> {"PASS" if qa["passed"] else "FAIL"}')
            result['cycles'].append({'cycle': cycle, 'script_version': art['version'], 'qa_artifact': qa_art['id'],
                                     'total': qa['total'], 'passed': qa['passed'],
                                     'hard_fails': len(qa['hard_fails']), 'unresolved': qa['unresolved_claims']})
            if qa['passed']:
                sm.transition(conn, job_id, 'SCRIPT_APPROVAL_PENDING', reason=f'qa passed {qa["total"]}')
                break
            if cycle == max_cycles:
                sm.transition(conn, job_id, 'HUMAN_ESCALATION', reason=f'qa not passed after {cycle} cycles')
                sm.transition(conn, job_id, 'SCRIPT_APPROVAL_PENDING', reason='escalated to owner at gate 1')
                break
            try:
                revised, _meta = writer.revise(conn, script, qa, job_id=job_id, run_id=run_id, executor=executor)
            except writer.RevisionRejected as e:
                out(f'  cycle {cycle}: revision rejected ({e}); escalating with script v{art["version"]}')
                sm.transition(conn, job_id, 'HUMAN_ESCALATION', reason=f'revision rejected: {e}')
                sm.transition(conn, job_id, 'SCRIPT_APPROVAL_PENDING', reason='escalated to owner at gate 1')
                break
            script = revised
            sm.transition(conn, job_id, 'SCRIPT_DRAFT', reason='revision')
            art = artifacts.save(conn, job_id, 'script', script, parent_id=art['id'])
            sm.transition(conn, job_id, 'RESEARCHING', reason=f're-research script v{art["version"]}')
        ap = gate.open_gate1(conn, job_id, art)
        card = gate.card_text(conn, job_id, script, qa, None)
        artifacts.save(conn, job_id, 'gate_card', card, parent_id=art['id'])
        sent = gate.send_telegram(card, gate.keyboard(ap['nonce']))
        result.update({'final_state': conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0],
                       'gate': {'approval_id': ap['id'], 'telegram': sent}, 'card': card, 'qa': qa})
    except budget.BudgetExceeded as e:
        # Pause, do not fail: nothing is lost, the job resumes from this state once the owner allows more budget.
        state = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
        sm.transition(conn, job_id, 'BUDGET_PAUSED', reason=f'paused in {state}: {e}')
        spent = budget.committed(conn, run_id=run_id)
        msg = (f'<b>Content Studio paused - budget</b> | job #{job_id} {script.get("episode_code") or ""}\n'
               f'Stopped before the next paid call in {state}.\n{e}\nSpent this run: Rp{spent:,.0f}. '
               f'Nothing was lost; raise the cap or approve a new run to resume.')
        result.update({'final_state': 'BUDGET_PAUSED', 'paused_in': state, 'error': str(e),
                       'telegram': gate.send_telegram(config.redact(msg))})
    except Exception as e:
        try:
            sm.transition(conn, job_id, 'FAILED', reason=config.redact(e)[:400])
        except Exception:
            pass
        result.update({'final_state': 'FAILED', 'error': config.redact(e)})
    return result


def cmd_run_episode(a) -> int:
    conn = schema.open_db()
    res = run_episode(conn, a.path, max_cycles=a.max_cycles)
    print(f'\nFinal state: {res.get("final_state")}' + (f' | error: {res["error"]}' if res.get('error') else ''))
    if res.get('card'):
        print('\n--- Gate 1 card ---\n' + res['card'])
        print(f'Telegram: {res["gate"]["telegram"]}')
    print('\n  Cost by stage and model (this run):')
    br = cost_breakdown(conn, res['run_id'])
    print(f'    {"stage":<18} {"model":<16} {"calls":>5} {"in tok":>8} {"out tok":>8} {"search":>6} {"Rp":>9}')
    for r in br:
        print(f'    {r["stage"]:<18} {r["model"]:<16} {r["calls"]:>5} {r["input_tokens"] or 0:>8} {r["output_tokens"] or 0:>8}'
              f' {r["web_searches"]:>6} {r["cost_idr"]:>9,.0f}' + ('  (some estimated)' if r['estimated'] else ''))
    print(f'    TOTAL this run: Rp{sum(r["cost_idr"] for r in br):,.0f} | month to date Rp{budget.committed(conn):,.0f}')
    res['cost_breakdown'] = br
    rep = config.STATE_DIR / 'studio_runs' / f'job{res["job_id"]}_{res["run_id"]}.json'
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    print(f'\nRun report: {rep}')
    return 0 if res.get('final_state') not in ('FAILED', 'BUDGET_PAUSED') else 1


def cmd_status(a) -> int:
    conn = schema.open_db()
    q = 'SELECT * FROM job' + (' WHERE id=?' if a.job else '') + ' ORDER BY id DESC LIMIT 20'
    for j in conn.execute(q, (a.job,) if a.job else ()):
        spent = budget.committed(conn, job_id=j['id'])
        print(f'#{j["id"]} {j["episode_code"]} {j["state"]:<26} spent Rp{spent:,.0f} updated {j["updated_at"]}')
    print(f'Month to date: Rp{budget.committed(conn):,.0f} of Rp{config.get_float("MAX_MONTHLY_BUDGET_IDR"):,.0f}')
    return 0


def cmd_bot(a) -> int:
    """Poll Telegram once (or forever) and process gate callbacks."""
    import urllib.request
    token = config.get('STUDIO_TELEGRAM_BOT_TOKEN')
    if not token:
        print('studio Telegram bot not configured')
        return 1
    conn = schema.open_db()
    off_file = config.STATE_DIR / 'studio_bot_offset.txt'
    offset = int(off_file.read_text()) if off_file.exists() else 0
    while True:
        url = f'https://api.telegram.org/bot{token}/getUpdates?timeout={0 if a.once else 45}&offset={offset}'
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                ups = json.loads(r.read().decode()).get('result', [])
        except Exception as e:
            print(config.redact(e))
            ups = []
        for u in ups:
            offset = u['update_id'] + 1
            cq = u.get('callback_query')
            if not cq:
                continue
            res = gate.handle_callback(conn, cq.get('data', ''), user_id=cq['from']['id'],
                                       chat_id=cq['message']['chat']['id'], callback_id=cq['id'])
            print(f'callback -> {res}')
            body = json.dumps({'callback_query_id': cq['id'], 'text': res['result'][:180]}).encode()
            try:
                urllib.request.urlopen(urllib.request.Request(f'https://api.telegram.org/bot{token}/answerCallbackQuery',
                                       data=body, headers={'Content-Type': 'application/json'}), timeout=15)
            except Exception:
                pass
        off_file.write_text(str(offset))
        if a.once:
            return 0


def cmd_pilot(a) -> int:
    """EP001 four-preview pilot: import -> storyboard -> Gate 1 -> assets -> 4 previews -> Telegram."""
    import production
    conn = schema.open_db()
    try:
        res = production.run_pilot(conn, a.episode, wait_minutes=a.wait)
    except production.StopRun as e:
        print(f'STOPPED: {e}')
        return 2
    print('\nQA:')
    for k, q in res['qa'].items():
        print(f'  {k:<10} {"PASS" if q["passed"] else "CHECK"} {q["duration_s"]}s {q["integrated_lufs"]} LUFS '
              f'peak {q["true_peak_dbfs"]} dBFS {q["size_mb"]} MB')
    if not a.no_send:
        production.deliver(conn, res)
        print('Previews sent to Telegram.')
    print('\nCost by stage and provider (job):')
    for r in conn.execute('SELECT stage, provider, model, COUNT(*) n, ROUND(SUM(cost_idr),1) idr FROM usage_event '
                          'WHERE job_id=? GROUP BY stage, provider, model', (res['job_id'],)):
        print(f'  {r["stage"]:<12} {r["provider"]:<12} {r["model"][:34]:<34} x{r["n"]:<3} Rp{r["idr"]:,.1f}')
    print(f'  TOTAL Rp{budget.committed(conn, job_id=res["job_id"]):,.0f} of Rp{config.get_float("PILOT_BUDGET_IDR"):,.0f}')
    return 0


def cmd_rerender(a) -> int:
    """Re-render previews from existing assets only (free) and send them to Telegram."""
    import production
    conn = schema.open_db()
    job = a.job or conn.execute("SELECT MAX(id) FROM job WHERE format='pilot'").fetchone()[0]
    keys = [k.strip() for k in a.voices.split(',') if k.strip()]
    try:
        res = production.rerender(conn, job, keys)
    except production.StopRun as e:
        print(f'STOPPED: {e}')
        return 2
    for k, q in res['qa'].items():
        print(f'  {k:<10} {"PASS" if q["passed"] else "CHECK " + str([c for c, v in q["checks"].items() if not v])} '
              f'{q["duration_s"]}s {q["integrated_lufs"]} LUFS peak {q["true_peak_dbfs"]} | opening {q["opening"]}')
    if not a.no_send:
        production.deliver(conn, res, note=a.note)
        print('Sent to Telegram.')
    return 0 if all(q['passed'] for q in res['qa'].values()) else 1


def cmd_produce(a) -> int:
    """Full episode: Gate 1 (cost) -> assets -> both languages -> QA -> final files -> Telegram."""
    import production_full as F
    conn = schema.open_db()
    try:
        res = F.produce(conn, a.episode, wait_minutes=a.wait)
    except F.P.StopRun as e:
        print(f'STOPPED: {e}')
        return 2
    for lang, r in res['results'].items():
        q = r['qa']
        print(f'  {lang.upper()} {"PASS" if q["passed"] else "CHECK " + str([c for c, v in q["checks"].items() if not v])} '
              f'{q["duration_s"]}s {q["integrated_lufs"]} LUFS peak {q["true_peak_dbfs"]} opening {q["opening"]["worst_margin_db"]} dB '
              f'| {r["final"]}')
    if not a.no_send:
        F.deliver(conn, res)
        print('Final episode sent to Telegram.')
    for r in conn.execute('SELECT stage, provider, COUNT(*) n, ROUND(SUM(cost_idr),1) idr FROM usage_event WHERE job_id=? '
                          'GROUP BY stage, provider', (res['job_id'],)):
        print(f'  {r["stage"]:<12} {r["provider"]:<12} x{r["n"]:<3} Rp{r["idr"]:,.1f}')
    print(f'  TOTAL Rp{budget.committed(conn, job_id=res["job_id"]):,.0f}')
    return 0


def cmd_library(a) -> int:
    import library
    conn = schema.open_db()
    if a.action == 'index':
        n = library.index_episode(conn, a.episode)
        if a.episode == 'EP001':
            _record_ep001_usage(conn, library)
        print(f'indexed {n} new image(s); library size {conn.execute("SELECT COUNT(*) FROM image_library").fetchone()[0]}')
    elif a.action == 'search':
        row, dec = library.choose(conn, a.query, episode=a.episode, beat=a.beat, record=False)
        for c in sorted(dec['candidates'], key=lambda x: -x['total']):
            print(f'  #{c["image_id"]} {c["total"]:5.1f} {Path(c["path"]).name:<34} {c["scores"]} '
                  f'{"BLOCKED: " + c["blocked"] if c["blocked"] else ""} | {c["reason"]}')
        print(f'decision: {dec["decision"]}' + (f' -> #{row["id"]} {Path(row["path"]).name}' if row else ''))
    else:
        for r in conn.execute('SELECT l.*, (SELECT COUNT(*) FROM image_usage u WHERE u.image_id=l.id) uses FROM image_library l ORDER BY id'):
            print(f'  #{r["id"]:<3} {Path(r["path"]).name:<36} uses {r["uses"]} | {r["subject"]} | {r["period"]} | {r["location"]} | '
                  f'{r["composition"]} | Rp{r["cost_idr"]:,.0f}{" | REAL PHOTO " + (r["licence"] or "") if r["is_real_photo"] else ""}')
    return 0


def _record_ep001_usage(conn, library):
    """Record where EP001 already uses each indexed image (for repetition limits)."""
    if conn.execute("SELECT COUNT(*) FROM image_usage WHERE episode='EP001'").fetchone()[0]:
        return
    placements = {'beat2_image.png': [2, 9], 'beat3_image.png': [3], 'beat4_image.png': [4], 'beat6_image.png': [6],
                  'beat7_image.png': [7], 'beat11_image.png': [11], 'beat16_image.png': [16], 'beat17_image.png': [17],
                  'beat18_image.png': [18], 'beatvitrine_image.png': [12, 14], 'beatthumbnail_image.png': ['thumbnail'],
                  'met_flying_fish_pendant.jpg': [13]}
    for r in conn.execute('SELECT id, path FROM image_library WHERE episode=?', ('EP001',)).fetchall():
        for b in placements.get(Path(r['path']).name, []):
            library.record_usage(conn, r['id'], episode='EP001', beat=b, job_id=6, kind='generated' if b != 9 else 'reused')


def cmd_revise(a) -> int:
    """EP001 revision 2: new closing narration, no blanket AI overlay, CTA, thumbnail concepts gate, Telegram delivery."""
    import production_revision as R
    conn = schema.open_db()
    try:
        res = R.run(conn, wait_minutes=a.wait)
    except R.P.StopRun as e:
        print(f'STOPPED: {e}')
        return 2
    import production_full as F
    F.write_manifest(conn, R.JOB, R.P.episode_dir('EP001'), res['results'])
    for lang, r in res['results'].items():
        q = r['qa']
        print(f'  {lang.upper()} {"PASS" if q["passed"] else "CHECK"} {q["duration_s"]}s {q["integrated_lufs"]} LUFS opening '
              f'{q["opening"]["worst_margin_db"]} dB cta {q["checks"].get("cta_shown")} | {r["final"]}')
    if not a.no_send:
        R.deliver(conn, res)
        print('Sent to Telegram.')
    for r in R.revision_costs(conn, res['since']):
        print(f'  revision cost {r["provider"]:<11} {r["stage"]:<12} x{r["n"]:<3} Rp{r["idr"]:,.1f}')
    return 0


def cmd_youtube(a) -> int:
    """YouTube: auth <yt_en|yt_id> | upload (EP001 rev 2, private only) | status. Never publishes."""
    import youtube as Y
    conn = schema.open_db()
    if a.action == 'auth':
        try:
            r = Y.authorize(conn, a.channel)
        except Y.YouTubeError as e:
            print(f'STOPPED: {e}')
            return 2
        print(json.dumps(r, indent=1))
        return 0
    if a.action == 'status':
        for r in conn.execute('SELECT channel_key, language, video_id, state, privacy, thumbnail_state, captions_state, updated_at '
                              'FROM publication ORDER BY id'):
            print(dict(r))
        for r in conn.execute("SELECT key, display_name, external_id, token_ref FROM channel"):
            print(dict(r), '| token file present:', Y.token_path(r['key']).exists())
        return 0
    import youtube_publish as YP
    try:
        res = YP.upload_ep001_private(conn)
    except (Y.YouTubeError, YP.P.StopRun) as e:
        print(f'STOPPED: {e}')
        return 2
    print(json.dumps(res, indent=1, default=str))
    return 0


VPS_HOST = 'ubuntu@43.157.241.209'
VPS_REPO = '/home/ubuntu/projects/second-brain'
VPS_DB = '/home/ubuntu/projects/second-brain/.agent/workspaces/personal/state/content_studio.db'


def cmd_episode(a) -> int:
    """Generic episode engine (any episode with a Doc and episodes/<CODE>/plan.json)."""
    import episode_engine as EE
    conn = schema.open_db()
    try:
        plan = EE.load_plan(a.code)
        script = EE.fetch_script(a.code)
        if a.action == 'gate1':
            note = EE.series_note(conn, plan['series']) if plan.get('series') else None
            res = EE.gate1(conn, plan, script, send=a.send, series_note=note)
            print(json.dumps({k: v for k, v in res.items() if k != 'reuse'}, indent=1, ensure_ascii=False, default=str))
            print('Gate 1 sent to Telegram.' if res.get('sent') else 'dry run: nothing sent, nothing generated.')
            return 0
        if a.action == 'upload':
            import episode_publish as EPB
            res = EPB.upload_private(conn, plan, script)
            print(json.dumps({l: {k: r.get(k) for k in ('video_id', 'link', 'privacy', 'private_ok', 'channel_ok', 'processing')}
                              for l, r in res.items()}, indent=1, ensure_ascii=False, default=str))
            return 0
        if a.action == 'revise':
            spec = json.loads((EE.EPISODES_DIR / a.code / 'revisions' / f'{a.revision}.json').read_text(encoding='utf-8'))
            summary = EE.revise(conn, plan, script, spec)
        else:
            summary = EE.run(conn, plan, script)
        print(json.dumps(summary, indent=1, ensure_ascii=False, default=str))
        return 0
    except EE.EngineError as e:
        print(f'STOPPED: {e}')
        return 2


def cmd_analytics(a) -> int:
    """YouTube analytics, phase F1. stats (every 6 h) | reports (daily 06:00 WIB) | sync-all | prune |
    manual-set (Earn-tab figures typed from YouTube Studio) | purge (one channel's API data) | status. Read-only on YouTube."""
    import analytics as A
    if a.action in ('stats', 'reports', 'sync-all', 'prune', 'manual-set', 'purge'):
        print('The VPS is the authoritative writer for YouTube analytics and manual YPP entries.\n'
              'Run it there (the dashboard button or the server timers). This PC only prepares video production.')
        return 2
    conn = schema.open_db()
    if a.action == 'auth':
        import youtube as Y
        if not a.channel:
            print('auth needs --channel yt_en or yt_id')
            return 2
        try:
            res = Y.authorize_analytics(conn, a.channel)
        except Y.YouTubeError as e:
            print(f'STOPPED: {e}')
            return 2
    elif a.action == 'stats':
        res = A.sync_stats(conn)
    elif a.action == 'reports':
        res = A.sync_reports(conn)
    elif a.action == 'sync-all':
        res = {'stats': A.sync_stats(conn)}
        res['reports'] = A.sync_reports(conn)
        res['prune'] = A.prune(conn)
    elif a.action == 'prune':
        res = A.prune(conn)
    elif a.action == 'manual-set':
        if not (a.channel and a.metric and a.value is not None and a.as_of):
            print('manual-set needs --channel, --metric, --value and --as-of YYYY-MM-DD')
            return 2
        try:
            A.manual_set(conn, a.channel, a.metric, a.value, a.as_of, a.note)
        except ValueError as e:
            print(f'STOPPED: {e}')
            return 2
        res = {'saved': {'channel': a.channel, 'metric': a.metric, 'value': a.value, 'as_of': a.as_of}}
    elif a.action == 'purge':
        if not a.channel:
            print('purge needs --channel')
            return 2
        res = A.purge_channel(conn, a.channel, 'owner request')
    else:
        res = A.status(conn)
    print(json.dumps(res, indent=1, default=str, ensure_ascii=False))
    return 0


def cmd_sync_vps(_a) -> int:
    """Push a consistent snapshot of content_studio.db to the VPS (the dashboard there
    reads it for the Content Tracker menu). The PC stays the only writer; media never leaves the PC."""
    import sqlite3
    import subprocess
    import tempfile
    src = schema.open_db()
    tmp = Path(tempfile.gettempdir()) / 'content_studio_snapshot.db'
    if tmp.exists():
        tmp.unlink()
    dst = sqlite3.connect(str(tmp))
    src.backup(dst)
    dst.execute("DELETE FROM web_cache")        # not needed for tracking; keeps the snapshot small
    # YouTube analytics is owned by the VPS (analytics.db). Never push analytics rows from the PC.
    for t in ('yt_stats', 'yt_report', 'yt_snapshot', 'yt_upload', 'yt_manual', 'yt_sync_run'):
        dst.execute(f'DELETE FROM {t}')
    dst.commit()
    dst.close()
    remote_tmp = VPS_DB + '.uploading'
    r = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', str(tmp), f'{VPS_HOST}:{remote_tmp}'], capture_output=True, text=True)
    if r.returncode != 0:
        print('sync failed (scp):', config.redact(r.stderr)[:300])
        return 1
    r = subprocess.run(['ssh', '-o', 'BatchMode=yes', VPS_HOST, f'mv {remote_tmp} {VPS_DB}'], capture_output=True, text=True)
    if r.returncode != 0:
        print('sync failed (mv):', config.redact(r.stderr)[:300])
        return 1
    print(f'synced snapshot ({tmp.stat().st_size // 1024} KB) to VPS')
    return push_registry(src)


def push_registry(conn) -> int:
    """Our video list and channel IDs for the VPS analytics job. Only these rows; analytics data is never sent."""
    import subprocess
    import tempfile
    data = {'publication': [dict(r) for r in conn.execute(
                "SELECT * FROM publication WHERE video_id IS NOT NULL")],
            'channel': [dict(r) for r in conn.execute('SELECT key, external_id, handle FROM channel')]}
    tmp = Path(tempfile.gettempdir()) / 'content_studio_registry.json'
    tmp.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding='utf-8')
    remote = '/tmp/content_studio_registry.json'
    r = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', str(tmp), f'{VPS_HOST}:{remote}'], capture_output=True, text=True)
    tmp.unlink(missing_ok=True)
    if r.returncode != 0:
        print('registry push failed (scp):', config.redact(r.stderr)[:200])
        return 1
    r = subprocess.run(['ssh', '-o', 'BatchMode=yes', VPS_HOST,
                        f'cd {VPS_REPO} && python3 .agent/skills/content-studio/scripts/analytics_vps.py import-registry {remote} '
                        f'&& rm -f {remote}'], capture_output=True, text=True)
    if r.returncode != 0:
        print('registry import failed on VPS:', config.redact(r.stderr or r.stdout)[:200])
        return 1
    print('registry sent to VPS (video list and channel IDs only)')
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('readiness')
    r = sub.add_parser('run-episode')
    r.add_argument('path')
    r.add_argument('--max-cycles', type=int, default=config.get_int('QA_MAX_CYCLES'))
    s = sub.add_parser('status')
    s.add_argument('--job', type=int)
    sub.add_parser('sync-vps')
    ep = sub.add_parser('episode', help='generic episode engine: gate1 <CODE> [--send] | run <CODE>')
    ep.add_argument('action', choices=['gate1', 'run', 'revise', 'upload'])
    ep.add_argument('code')
    ep.add_argument('--send', action='store_true', help='gate1: open Gate 1 and send it to Telegram')
    ep.add_argument('--revision', default='rev2', help='revise: revision spec in episodes/<CODE>/revisions/')
    an = sub.add_parser('analytics')
    an.add_argument('action', choices=['auth', 'stats', 'reports', 'sync-all', 'prune', 'manual-set', 'purge', 'status'])
    an.add_argument('--channel', choices=['yt_en', 'yt_id'])
    an.add_argument('--metric', choices=['qualified_views', 'watch_hours_12m', 'subscribers', 'shorts_qualified_views_90d', 'ypp_status'])
    an.add_argument('--value', type=float)
    an.add_argument('--as-of', dest='as_of', help='YYYY-MM-DD shown in YouTube Studio')
    an.add_argument('--note')
    lb = sub.add_parser('library')
    lb.add_argument('action', choices=['index', 'search', 'list'])
    lb.add_argument('query', nargs='?', default='')
    lb.add_argument('--episode', default='EP001')
    lb.add_argument('--beat', default=None)
    yt = sub.add_parser('youtube')
    yt.add_argument('action', choices=['auth', 'upload', 'status'])
    yt.add_argument('channel', nargs='?', choices=['yt_en', 'yt_id'])
    rv = sub.add_parser('revise')
    rv.add_argument('--wait', type=float, default=30.0)
    rv.add_argument('--no-send', action='store_true')
    pr = sub.add_parser('produce')
    pr.add_argument('--episode', default='EP001')
    pr.add_argument('--wait', type=float, default=20.0)
    pr.add_argument('--no-send', action='store_true')
    rr = sub.add_parser('rerender')
    rr.add_argument('--job', type=int)
    rr.add_argument('--voices', default='en_eleven,id_eleven')
    rr.add_argument('--note', default=None)
    rr.add_argument('--no-send', action='store_true')
    pp = sub.add_parser('pilot')
    pp.add_argument('--episode', default='EP001')
    pp.add_argument('--wait', type=float, default=None, help='minutes to wait for the Telegram Gate 1 tap')
    pp.add_argument('--no-send', action='store_true')
    b = sub.add_parser('bot')
    b.add_argument('--once', action='store_true')
    a = p.parse_args(argv)
    handlers = {'readiness': cmd_readiness, 'run-episode': cmd_run_episode, 'status': cmd_status, 'bot': cmd_bot,
                'sync-vps': cmd_sync_vps, 'pilot': cmd_pilot, 'analytics': cmd_analytics,
                'rerender': cmd_rerender, 'produce': cmd_produce, 'library': cmd_library,
                'revise': cmd_revise, 'youtube': cmd_youtube, 'episode': cmd_episode}
    rc = handlers[a.cmd](a)
    if a.cmd in ('run-episode', 'bot', 'produce', 'revise', 'episode', 'pilot', 'rerender'):
        # automatic, throttled snapshot push to the VPS; a failure is recorded and retried, never changes rc
        try:
            import sync_due
            print('vps sync:', sync_due.flush(a.cmd, push=cmd_sync_vps))
        except Exception as e:  # noqa: BLE001
            print('vps sync: skipped:', type(e).__name__)
    return rc


if __name__ == '__main__':
    sys.exit(main())
