"""AI Content Studio - Phase 1 tests (no network, no paid calls)."""
import json
import re
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'))

import config  # noqa: E402
import artifacts  # noqa: E402
import budget  # noqa: E402
import episode_import  # noqa: E402
import gate  # noqa: E402
import llm  # noqa: E402
import reviewer  # noqa: E402
import schema  # noqa: E402
import sources  # noqa: E402
import state_machine as sm  # noqa: E402

EP001 = ROOT / 'docs' / 'content-studio' / 'docs'
EP001 = next(EP001.glob('Episode 001*.docx'), None) if EP001.exists() else None

ENV = {'MAX_MONTHLY_BUDGET_IDR': '1500000', 'MAX_JOB_COST_IDR': '75000', 'MAX_RUN_COST_IDR': '10000',
       'USD_IDR_RATE': '16500', 'STUDIO_TELEGRAM_ALLOWED_USER_IDS': '111', 'STUDIO_TELEGRAM_ALLOWED_CHAT_IDS': '222',
       'QA_PASS_SCORE': '85'}


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / 'cs.db'
        self._env = {k: os.environ.get(k) for k in list(ENV) + ['STUDIO_TELEGRAM_BOT_TOKEN', 'TELEGRAM_ID_SOURCE_ENV']}
        os.environ.update(ENV)
        os.environ.pop('STUDIO_TELEGRAM_BOT_TOKEN', None)
        os.environ['TELEGRAM_ID_SOURCE_ENV'] = str(Path(self._tmp.name) / 'none.env')
        self.conn = schema.open_db(self.path)

    def tearDown(self):
        self.conn.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        try:
            self._tmp.cleanup()
        except OSError:
            pass  # Windows may still hold the WAL file

    def job(self, state='DISCOVERED'):
        ts = schema.now()
        tid = self.conn.execute("INSERT INTO topic(title, created_at) VALUES ('t', ?)", (ts,)).lastrowid
        return self.conn.execute('INSERT INTO job(topic_id, state, budget_cap_idr, idempotency_key, created_at, updated_at) '
                                 'VALUES (?,?,?,?,?,?)', (tid, state, 75000, f'k{tid}', ts, ts)).lastrowid


class TestStateMachine(Base):
    def test_happy_path_and_audit(self):
        j = self.job()
        for s in ('RESEARCHING', 'SCRIPT_DRAFT', 'SCRIPT_QA', 'SCRIPT_APPROVAL_PENDING', 'APPROVED_FOR_PRODUCTION'):
            sm.transition(self.conn, j, s)
        n = self.conn.execute('SELECT COUNT(*) FROM transition WHERE job_id=?', (j,)).fetchone()[0]
        self.assertEqual(n, 5)

    def test_illegal_and_terminal(self):
        j = self.job()
        with self.assertRaises(sm.IllegalTransition):
            sm.transition(self.conn, j, 'PUBLISHED')            # cannot skip gates
        sm.transition(self.conn, j, 'REJECTED')
        with self.assertRaises(sm.IllegalTransition):
            sm.transition(self.conn, j, 'RESEARCHING')          # terminal
        self.assertFalse(sm.allowed('SCRIPT_QA', 'APPROVED_FOR_PRODUCTION'))   # gate 1 cannot be bypassed
        self.assertFalse(sm.allowed('VIDEO_QA', 'SCHEDULED'))                  # gate 2 cannot be bypassed

    def test_expect_guards_races(self):
        j = self.job('SCRIPT_APPROVAL_PENDING')
        with self.assertRaises(sm.IllegalTransition):
            sm.transition(self.conn, j, 'APPROVED_FOR_PRODUCTION', expect='SCRIPT_QA')


class TestBudget(Base):
    def test_run_cap_blocks_before_call(self):
        budget.reserve(self.conn, provider='x', amount_idr=9000, run_id='r1')
        with self.assertRaises(budget.BudgetExceeded):
            budget.reserve(self.conn, provider='x', amount_idr=2000, run_id='r1')

    def test_concurrent_reservations_cannot_exceed_cap(self):
        ok, errors = [], []

        def worker():
            c = schema.connect(self.path)
            try:
                budget.reserve(c, provider='x', amount_idr=3000, run_id='shared')
                ok.append(1)
            except budget.BudgetExceeded:
                errors.append(1)
            finally:
                c.close()
        ts = [threading.Thread(target=worker) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(ok), 3)            # 3 x 3000 <= 10000, the 4th would exceed
        self.assertLessEqual(budget.committed(self.conn, run_id='shared'), 10000)

    def test_failed_call_releases_reservation(self):
        def boom(*a):
            return False, '', {'reason': 'provider down'}
        with self.assertRaises(llm.LLMError):
            llm.call(self.conn, 'content_research', 'hi', run_id='r2', executor=boom, model_hint='deepseek-chat')
        self.assertEqual(budget.committed(self.conn, run_id='r2'), 0)

    def test_actual_cost_recorded_from_tokens(self):
        def fake(*a):
            return True, '{}', {'tokens': {'input_tokens': 10000, 'output_tokens': 2000}, 'model': 'gpt-5.6-sol',
                                'provider': 'openai'}
        _, meta = llm.call(self.conn, 'content_script_reviewer', 'x', run_id='r3', executor=fake, model_hint='gpt-5.6-sol')
        in_p, out_p = llm.price_of('gpt-5.6-sol')
        self.assertAlmostEqual(meta['cost_usd'], (10000 * in_p + 2000 * out_p) / 1000)
        row = self.conn.execute("SELECT kind FROM usage_event WHERE run_id='r3'").fetchone()
        self.assertEqual(row['kind'], 'actual')


class TestGate(Base):
    def setup_gate(self):
        j = self.job('SCRIPT_APPROVAL_PENDING')
        art = artifacts.save(self.conn, j, 'script', {'v': 1})
        ap = gate.open_gate1(self.conn, j, art)
        return j, ap

    def test_unauthorized_user_or_chat(self):
        j, ap = self.setup_gate()
        self.assertEqual(gate.handle_callback(self.conn, f'cs:{ap["nonce"]}:approve', user_id=999, chat_id=222,
                                              callback_id='c1')['result'], 'unauthorized')
        self.assertEqual(gate.handle_callback(self.conn, f'cs:{ap["nonce"]}:approve', user_id=111, chat_id=999,
                                              callback_id='c2')['result'], 'unauthorized')
        self.assertEqual(self.conn.execute('SELECT state FROM job WHERE id=?', (j,)).fetchone()[0], 'SCRIPT_APPROVAL_PENDING')

    def test_approve_once_and_duplicate_is_noop(self):
        j, ap = self.setup_gate()
        r1 = gate.handle_callback(self.conn, f'cs:{ap["nonce"]}:approve', user_id=111, chat_id=222, callback_id='c1')
        r2 = gate.handle_callback(self.conn, f'cs:{ap["nonce"]}:approve', user_id=111, chat_id=222, callback_id='c1')
        r3 = gate.handle_callback(self.conn, f'cs:{ap["nonce"]}:approve', user_id=111, chat_id=222, callback_id='c9')
        self.assertEqual(r1['result'], 'approved')
        self.assertEqual(r2['result'], 'duplicate')
        self.assertFalse(r3['ok'])
        n = self.conn.execute("SELECT COUNT(*) FROM transition WHERE job_id=? AND to_state='APPROVED_FOR_PRODUCTION'",
                              (j,)).fetchone()[0]
        self.assertEqual(n, 1)

    def test_changed_artifact_makes_approval_stale(self):
        j, ap = self.setup_gate()
        artifacts.save(self.conn, j, 'script', {'v': 2})       # material change after the card was sent
        r = gate.handle_callback(self.conn, f'cs:{ap["nonce"]}:approve', user_id=111, chat_id=222, callback_id='c1')
        self.assertEqual(r['result'], 'stale')
        self.assertEqual(self.conn.execute('SELECT state FROM job WHERE id=?', (j,)).fetchone()[0], 'SCRIPT_APPROVAL_PENDING')

    def test_malformed_and_unknown(self):
        self.setup_gate()
        self.assertEqual(gate.handle_callback(self.conn, 'cs:x', user_id=111, chat_id=222, callback_id='a')['result'], 'malformed')
        self.assertEqual(gate.handle_callback(self.conn, 'cs:nope:approve', user_id=111, chat_id=222, callback_id='b')['result'], 'unknown')

    def test_card_has_no_secrets(self):
        os.environ['STUDIO_TELEGRAM_BOT_TOKEN'] = '123456789:' + 'A' * 35
        j, ap = self.setup_gate()
        script = {'languages': {'en': {'title': 'T 123456789:' + 'A' * 35, 'word_count': 1}, 'id': {'title': 't', 'word_count': 1}},
                  'scene_plan': []}
        qa = {'total': 90, 'threshold': 85, 'passed': True, 'hard_fails': [], 'revision_notes': [], 'unresolved_claims': []}
        card = gate.card_text(self.conn, j, script, qa, None)
        self.assertNotIn('A' * 35, card)


class TestReviewerRules(unittest.TestCase):
    def setUp(self):
        os.environ['QA_PASS_SCORE'] = '85'

    def test_fabricated_citation_blocks_even_with_high_score(self):
        data = {'scores': {k: v for k, v in reviewer.SCORE_DIMS.items()}, 'claims': [],
                'hard_fails': [{'type': 'misattributed_reference', 'claim_key': 'C05',
                                'detail': 'New Testament does not describe Solomon flying'}]}
        r = reviewer.finalize(data, [])
        self.assertEqual(r['total'], 100)
        self.assertFalse(r['passed'])

    def test_unsupported_verdict_becomes_hard_fail(self):
        data = {'scores': dict(reviewer.SCORE_DIMS), 'hard_fails': [],
                'claims': [{'claim_key': 'C07', 'verdict': 'unsupported', 'note': 'stated as fact'}]}
        r = reviewer.finalize(data, [{'claim_key': 'C07', 'status': 'fetched'}])
        self.assertFalse(r['passed'])
        self.assertEqual(r['hard_fails'][0]['type'], 'unverified_claim_as_fact')

    def test_missing_evidence_is_unresolved_and_scores_are_capped(self):
        data = {'scores': {'factual_accuracy': 999}, 'claims': [], 'hard_fails': []}
        r = reviewer.finalize(data, [{'claim_key': 'C09', 'status': 'unavailable'}])
        self.assertEqual(r['scores']['factual_accuracy'], 25)
        self.assertIn('C09', r['unresolved_claims'])
        self.assertFalse(r['passed'])          # 25 < 85


@unittest.skipIf(EP001 is None, 'Episode 001 docx not present')
class TestEpisodeImport(unittest.TestCase):
    def test_parses_episode_001(self):
        s = episode_import.import_docx(EP001)
        self.assertEqual(s['episode_code'], 'EP001')
        self.assertIn('Sulaiman', s['languages']['id']['title'])
        self.assertIn('Solomon', s['languages']['en']['title'])
        self.assertGreater(s['languages']['en']['word_count'], 200)
        self.assertGreater(s['languages']['id']['word_count'], 200)
        self.assertEqual(len(s['scene_plan']), 6)
        self.assertTrue(any('34:10' in n for n in s['evidence_notes']))


class TestSourcesParsing(unittest.TestCase):
    def test_verse_keys(self):
        self.assertEqual(sources._verse_keys('34:10-12'), ['34:10', '34:11', '34:12'])
        self.assertEqual(sources._verse_keys('21:81'), ['21:81'])
        self.assertEqual(sources._verse_keys('200:1'), [])
        self.assertEqual(sources.sefaria_ref('1 Kings 7:13-47'), 'I_Kings.7.13-47')


@unittest.skipIf(EP001 is None, 'Episode 001 docx not present')
class TestDryRunPipeline(Base):
    """End to end with fake models and stubbed sources: no network, no cost."""

    def fake_executor(self, fail_first_review=True):
        state = {'reviews': 0}

        def ex(module, prompt, system, max_tokens, temperature, timeout):
            meta = {'tokens': {'input_tokens': 1000, 'output_tokens': 300}, 'provider': 'fake',
                    'model': 'deepseek-chat' if module != 'content_script_reviewer' else 'gpt-5.6-sol'}
            if module == 'content_research':
                return True, json.dumps({'claims': [
                    {'claim_key': 'C01', 'text': 'Saba 34:12 wind subjected to Solomon', 'category': 'scripture',
                     'tradition': 'Islamic', 'source_type': 'quran', 'locator': '34:12'},
                    {'claim_key': 'C02', 'text': 'Saqqara Bird glides poorly (2023 study)', 'category': 'established',
                     'tradition': 'academic', 'source_type': 'web', 'locator': '',
                     'verify_question': 'Zierow Lesemann 2023 Saqqara bird glide'}],
                    'source_categories': {'Hadith': {'relevant': False, 'reason': 'no hadith cited'}}}), meta
            if module == 'content_script_reviewer':
                state['reviews'] += 1
                if fail_first_review and state['reviews'] == 1:
                    return True, json.dumps({'scores': {k: v * 0.7 for k, v in reviewer.SCORE_DIMS.items()},
                                             'claims': [], 'hard_fails': [{'type': 'misleading_certainty', 'claim_key': 'C02',
                                                                           'detail': 'too certain'}],
                                             'revision_notes': ['soften C02']}), meta
                return True, json.dumps({'scores': dict(reviewer.SCORE_DIMS), 'claims': [{'claim_key': 'C01', 'verdict': 'supported'},
                                                                                         {'claim_key': 'C02', 'verdict': 'supported'}],
                                         'hard_fails': [], 'revision_notes': []}), meta
            if module == 'content_script_writer':
                return True, json.dumps({'narration_en': ['Revised EN line.'], 'narration_id': ['Baris ID revisi.'],
                                         'change_log': ['softened C02']}), meta
            return False, '', {'reason': 'unexpected module'}
        return ex, state

    def test_dry_run_reaches_gate1_with_one_revision(self):
        import studio
        fetched = {'status': 'fetched', 'source_type': 'quran', 'locator': '34:12', 'edition': 'fixture',
                   'url': 'fixture://', 'excerpt': 'fixture text', 'note': None}
        orig_fetch = sources.fetch
        sources.fetch = lambda st, loc, focus=None: (dict(fetched, source_type=st, locator=loc) if st == 'quran'
                                                     else orig_fetch(st, loc, focus))
        web_calls = []

        def web(module, prompt, system, max_tokens, timeout, max_tool_calls=None):
            web_calls.append(module)
            keys = sorted(set(re.findall(r'\b(C\d\d)\b', prompt)))
            return True, json.dumps({'results': [{'claim_key': k, 'verdict': 'verified', 'finding': 'fixture',
                                                  'distinction': 'x', 'sources': [{'url': 'https://doi.org/10.2478/ama-2023-0046',
                                                                                   'title': 't', 'type': 'peer_reviewed'}]}
                                                 for k in keys]}), \
                {'input_tokens': 9000, 'output_tokens': 200, 'web_searches': 1, 'model': 'gpt-5.6-luna',
                 'citations': [{'url': 'https://doi.org/10.2478/ama-2023-0046'}]}
        try:
            ex, state = self.fake_executor()
            res = studio.run_episode(self.conn, str(EP001), max_cycles=3, executor=ex, web_executor=web,
                                     out=lambda *a: None)
        finally:
            sources.fetch = orig_fetch
        self.assertIn('content_web_research', web_calls)
        self.assertIn('content_web_verifier', web_calls)     # reviewer searched independently
        self.assertEqual(res['final_state'], 'SCRIPT_APPROVAL_PENDING', res.get('error'))
        self.assertEqual(len(res['cycles']), 2)
        self.assertFalse(res['cycles'][0]['passed'])
        self.assertTrue(res['cycles'][1]['passed'])
        self.assertEqual(res['gate']['telegram']['sent'], False)       # no bot configured -> nothing sent
        versions = self.conn.execute("SELECT COUNT(*) FROM artifact WHERE job_id=? AND kind='script'",
                                     (res['job_id'],)).fetchone()[0]
        self.assertEqual(versions, 2)
        # every state change audited, and spend stayed under the run cap
        self.assertGreater(self.conn.execute('SELECT COUNT(*) FROM transition WHERE job_id=?', (res['job_id'],)).fetchone()[0], 8)
        self.assertLessEqual(budget.committed(self.conn, run_id=res['run_id']), 10000)

    def test_escalates_after_max_cycles(self):
        import studio
        orig_fetch = sources.fetch
        sources.fetch = lambda st, loc, focus=None: {'status': 'fetched', 'source_type': st, 'locator': loc,
                                                     'excerpt': 'x', 'edition': None, 'url': None, 'note': None}
        try:
            def always_fail(module, *a):
                ok, text, meta = self.fake_executor(fail_first_review=True)[0](module, *a)
                if module == 'content_script_reviewer':
                    text = json.dumps({'scores': {}, 'claims': [], 'hard_fails': [{'type': 'fabricated_source', 'detail': 'x'}],
                                       'revision_notes': ['fix']})
                return ok, text, meta
            nothing = lambda *a: (False, '', {'reason': 'offline'})
            res = studio.run_episode(self.conn, str(EP001), max_cycles=2, executor=always_fail, web_executor=nothing,
                                     out=lambda *a: None)
        finally:
            sources.fetch = orig_fetch
        self.assertEqual(res['final_state'], 'SCRIPT_APPROVAL_PENDING')
        states = [r[0] for r in self.conn.execute('SELECT to_state FROM transition WHERE job_id=? ORDER BY id', (res['job_id'],))]
        self.assertIn('HUMAN_ESCALATION', states)


class TestWriterGuards(Base):
    SCRIPT = {'languages': {'en': {'title': 'Owner EN title', 'narration': ['a b c'], 'word_count': 100},
                            'id': {'title': 'Judul pemilik', 'narration': ['a b c'], 'word_count': 100}}}

    def ex(self, words, titles=False):
        def f(module, *a):
            d = {'narration_en': [' '.join(['w'] * words)], 'narration_id': [' '.join(['k'] * words)], 'change_log': []}
            if titles:
                d.update(title_en='Model title', title_id='Judul model')
            return True, json.dumps(d), {'input_tokens': 10, 'output_tokens': 10, 'model': 'deepseek-chat'}
        return f

    def test_too_long_twice_is_rejected(self):
        import writer
        with self.assertRaises(writer.RevisionRejected):
            writer.revise(self.conn, self.SCRIPT, {'hard_fails': [], 'revision_notes': ['x']},
                          job_id=None, run_id='w1', executor=self.ex(500))

    def test_titles_kept_without_title_issue(self):
        import writer
        new, _ = writer.revise(self.conn, self.SCRIPT, {'hard_fails': [], 'revision_notes': ['x']},
                               job_id=None, run_id='w2', executor=self.ex(90, titles=True))
        self.assertEqual(new['languages']['en']['title'], 'Owner EN title')
        new2, _ = writer.revise(self.conn, self.SCRIPT, {'hard_fails': [], 'revision_notes': [], 'title_issues': ['overpromises']},
                                job_id=None, run_id='w3', executor=self.ex(90, titles=True))
        self.assertEqual(new2['languages']['en']['title'], 'Model title')

    def test_top_level_token_counts_are_actual(self):
        import writer
        writer.revise(self.conn, self.SCRIPT, {'hard_fails': [], 'revision_notes': ['x']}, job_id=None, run_id='w4',
                      executor=self.ex(90))
        self.assertEqual(self.conn.execute("SELECT kind FROM usage_event WHERE run_id='w4'").fetchone()[0], 'actual')


class TestWebAndTelegramReuse(Base):
    def test_web_source_not_returned_by_search_is_not_trusted(self):
        import research

        def web(*a, **kw):
            return True, json.dumps({'results': [{'claim_key': 'C1', 'verdict': 'verified', 'finding': 'f',
                                                  'sources': [{'url': 'https://made-up.example/paper'}]}]}), \
                {'input_tokens': 100, 'output_tokens': 10, 'web_searches': 1, 'model': 'gpt-5.6-luna',
                 'citations': [{'url': 'https://real.example/page'}]}
        r = research.web_check(self.conn, {'claim_key': 'C1', 'text': 'x', 'source_type': 'web', 'locator': ''},
                               module='content_web_research', job_id=None, run_id='wb', stage='t', used={},
                               web_executor=web)
        self.assertNotIn('made-up.example', r.get('url') or '')
        self.assertEqual(r['status'], 'not_found')        # no search-backed source -> not verified

    def test_web_cost_includes_search_fee(self):
        def web(*a, **kw):
            return True, '{"verdict":"verified","sources":[]}', {'input_tokens': 0, 'output_tokens': 0,
                                                                 'web_searches': 2, 'model': 'gpt-5.6-luna'}
        _, meta = llm.web_call(self.conn, 'content_web_research', 'q', run_id='wf', executor=web,
                               model_hint='gpt-5.6-luna')
        self.assertAlmostEqual(meta['cost_usd'], 2 * config.get_float('WEB_SEARCH_PRICE_USD_PER_CALL'))

    def test_web_call_cap_per_job(self):
        import research
        os.environ['WEB_SEARCH_MAX_CALLS_PER_JOB'] = '1'
        try:
            r = research.web_check(self.conn, {'claim_key': 'C1', 'text': 'x', 'source_type': 'web', 'locator': ''},
                                   module='content_web_research', job_id=None, run_id='wc', stage='t', used={'n': 1})
        finally:
            os.environ.pop('WEB_SEARCH_MAX_CALLS_PER_JOB', None)
        self.assertEqual(r['status'], 'unavailable')

    def test_reuses_existing_private_chat_id_without_reading_token(self):
        src = Path(self._tmp.name) / 'tb.env'
        src.write_text('TELEGRAM_BOT_TOKEN=999:not-for-studio\nTELEGRAM_CHAT_ID=424242\n', encoding='utf-8')
        os.environ['TELEGRAM_ID_SOURCE_ENV'] = str(src)
        for k in ('STUDIO_TELEGRAM_ALLOWED_USER_IDS', 'STUDIO_TELEGRAM_ALLOWED_CHAT_IDS'):
            os.environ.pop(k, None)
        self.assertEqual(config.telegram_allowed('user'), {'424242'})
        self.assertEqual(config.telegram_allowed('chat'), {'424242'})
        self.assertNotIn('not-for-studio', os.environ.get('TELEGRAM_BOT_TOKEN', ''))
        src.write_text('TELEGRAM_CHAT_ID=-100123\n', encoding='utf-8')     # a group is never a user
        self.assertEqual(config.telegram_allowed('user'), set())

    def test_over_duration_is_hard_fail(self):
        script = {'languages': {'en': {'word_count': 500}, 'id': {'word_count': 300}}}
        r = reviewer.finalize({'scores': dict(reviewer.SCORE_DIMS), 'claims': [], 'hard_fails': []}, [],
                              durations=reviewer.duration_report(script))
        self.assertFalse(r['passed'])
        self.assertEqual([h['language'] for h in r['hard_fails'] if h['type'] == 'over_duration'], ['en'])


class TestBatchingCacheBudget(Base):
    def claims(self, n, st='web'):
        return [{'claim_key': f'C{i:02d}', 'text': f'distinct claim number {i} about artifact {i} museum',
                 'source_type': st, 'locator': ''} for i in range(1, n + 1)]

    def recorder(self):
        calls = []

        def web(module, prompt, system, max_tokens, timeout, max_tool_calls=None):
            calls.append({'module': module, 'max_tool_calls': max_tool_calls})
            keys = sorted(set(re.findall(r'\b(C\d\d)\b', prompt)))
            return True, json.dumps({'results': [{'claim_key': k, 'verdict': 'verified', 'finding': 'ok',
                                                  'sources': [{'url': 'https://museum.example/obj'}]} for k in keys]}), \
                {'input_tokens': 20000, 'output_tokens': 800, 'web_searches': max_tool_calls or 1,
                 'model': 'gpt-5.6-luna', 'citations': [{'url': 'https://museum.example/obj'}]}
        return web, calls

    def test_claims_are_batched(self):
        import research
        web, calls = self.recorder()
        out = research.batch_web_check(self.conn, self.claims(12), module='content_web_research', scope='research',
                                       job_id=None, run_id='b1', stage='t', used={}, web_executor=web)
        self.assertEqual(len(calls), 3)                    # 12 claims / batch of 5
        self.assertTrue(all(r['status'] == 'fetched' for r in out.values()))
        self.assertTrue(all(c['max_tool_calls'] <= config.get_int('WEB_MAX_SEARCHES_PER_CALL') for c in calls))

    def test_bible_and_web_claims_are_not_mixed(self):
        import research
        web, calls = self.recorder()
        research.batch_web_check(self.conn, self.claims(2) + self.claims(2, 'bible_ot'), module='content_web_research',
                                 scope='research', job_id=None, run_id='b2', stage='t', used={}, web_executor=web)
        self.assertEqual(len(calls), 2)

    def test_cache_reuses_only_unchanged_claims_and_scopes_are_separate(self):
        import research
        web, calls = self.recorder()
        cl = self.claims(3)
        research.batch_web_check(self.conn, cl, module='content_web_research', scope='research', job_id=None,
                                 run_id='c1', stage='t', used={}, web_executor=web)
        self.assertEqual(len(calls), 1)
        changed = cl[:2] + [{**cl[2], 'text': 'a completely different statement about bronze casting'}]
        used = {}
        out = research.batch_web_check(self.conn, changed, module='content_web_research', scope='research', job_id=None,
                                       run_id='c2', stage='t', used=used, web_executor=web)
        self.assertEqual(used['cached'], 2)
        self.assertEqual(len(calls), 2)                    # only the changed claim was re-checked
        self.assertIn('[cached]', out['C01']['note'])
        research.batch_web_check(self.conn, cl, module='content_web_verifier', scope='verifier', job_id=None,
                                 run_id='c3', stage='t', used={}, web_executor=web)
        self.assertEqual(len(calls), 3)                    # verifier never reuses research results

    def test_not_found_results_are_not_cached(self):
        import research

        def web(*a, **kw):
            return True, json.dumps({'results': [{'claim_key': 'C01', 'verdict': 'not_found', 'sources': []}]}), \
                {'input_tokens': 10, 'output_tokens': 10, 'web_searches': 1, 'model': 'gpt-5.6-luna', 'citations': []}
        research.batch_web_check(self.conn, self.claims(1), module='content_web_research', scope='research',
                                 job_id=None, run_id='n1', stage='t', used={}, web_executor=web)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM web_cache').fetchone()[0], 0)

    def test_reservation_covers_worst_case_actual(self):
        web, _ = self.recorder()
        _, meta = llm.web_call(self.conn, 'content_web_research', 'q' * 2000, run_id='e1', executor=web,
                               model_hint='gpt-5.6-luna', max_searches=4, max_tokens=1500)
        self.assertLessEqual(meta['cost_idr'], meta['estimate_idr'])

    def test_budget_pause_instead_of_fail(self):
        import studio
        if EP001 is None:
            self.skipTest('no Episode 001')
        os.environ['MAX_RUN_COST_IDR'] = '1'
        try:
            res = studio.run_episode(self.conn, str(EP001), max_cycles=1,
                                     executor=lambda *a: (True, '{}', {}), out=lambda *a: None)
        finally:
            os.environ['MAX_RUN_COST_IDR'] = '10000'
        self.assertEqual(res['final_state'], 'BUDGET_PAUSED')
        self.assertEqual(res['paused_in'], 'RESEARCHING')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM usage_event').fetchone()[0], 0)   # no paid call made

    def test_cost_breakdown_by_stage_and_model(self):
        import studio
        web, _ = self.recorder()
        llm.web_call(self.conn, 'content_web_research', 'q', run_id='k1', executor=web, model_hint='gpt-5.6-luna')
        llm.web_call(self.conn, 'content_web_research', 'q', run_id='k1', executor=web, model_hint='gpt-5.6-luna')
        br = studio.cost_breakdown(self.conn, 'k1')
        self.assertEqual(len(br), 1)
        self.assertEqual(br[0]['calls'], 2)
        self.assertEqual(br[0]['input_tokens'], 40000)


class TestProvenance(unittest.TestCase):
    def test_url_key_ignores_tracking_and_display_but_not_passage(self):
        import research
        k = research.url_key
        self.assertEqual(k('https://www.biblegateway.com/passage/?search=1+Chronicles+22%3A3&version=NIV&utm_source=openai'),
                         k('https://biblegateway.com/passage/?version=ESV&search=1+Chronicles+22%3A3'))
        self.assertNotEqual(k('https://biblegateway.com/passage/?search=Matthew+12%3A42'),
                            k('https://biblegateway.com/passage/?search=1+Chronicles+22%3A3'))

    def test_json_answers_trust_retrieved_pages(self):
        import research
        r = research._result_from({'verdict': 'verified', 'sources': [{'url': 'https://doi.org/10.2478/ama-2023-0046?utm_source=openai'}]},
                                  ['https://doi.org/10.2478/ama-2023-0046'], 'gpt-5.6-luna', {'source_type': 'web', 'locator': 'x'})
        self.assertEqual(r['status'], 'fetched')


class TestRedaction(unittest.TestCase):
    def test_redacts_known_patterns(self):
        s = config.redact('key sk-abcdefghijklmnop1234 and AIza' + 'B' * 30 + ' and 123456789:' + 'C' * 35)
        self.assertNotIn('sk-abcdefghijklmnop1234', s)
        self.assertNotIn('B' * 30, s)
        self.assertNotIn('C' * 35, s)


if __name__ == '__main__':
    unittest.main()
