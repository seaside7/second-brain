"""Content Tracker API - cost breakdown per episode (read-only)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'dashboard'))
sys.path.insert(0, str(ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'))

import schema  # noqa: E402
import content_tracker_api as ct  # noqa: E402


class FakeHandler:
    def __init__(self, path, ws='personal'):
        self.path, self.ws, self.sent = path, ws, None

    def _send_json(self, status, body):
        self.sent = (status, json.loads(body))


class TestContentTracker(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / 'cs.db'
        c = schema.open_db(self.db)
        ts = schema.now()
        tid = c.execute("INSERT INTO topic(title, created_at) VALUES ('t', ?)", (ts,)).lastrowid
        j1 = c.execute("INSERT INTO job(topic_id, episode_code, state, budget_cap_idr, idempotency_key, created_at, updated_at) "
                       "VALUES (?, 'EP001', 'CANCELLED', 75000, 'a', ?, ?)", (tid, ts, ts)).lastrowid
        j2 = c.execute("INSERT INTO job(topic_id, episode_code, state, budget_cap_idr, idempotency_key, created_at, updated_at) "
                       "VALUES (?, 'EP002', 'IMPORTED', 75000, 'b', ?, ?)", (tid, ts, ts)).lastrowid
        ev = [(j1, 'research_web', 'openai-web-search', 'gpt-5.6-luna', {'input_tokens': 100, 'output_tokens': 10, 'web_searches': 2}, 500, 'actual'),
              (j1, 'tts_preview', 'elevenlabs', 'eleven_multilingual_v2', {'characters': 450}, 1200, 'actual'),
              (j1, 'image', 'higgsfield', 'muse-image-2.0', {'images': 4}, 660, 'estimate'),
              (j2, 'storyboard', 'deepseek', 'deepseek-chat', {'input_tokens': 50, 'output_tokens': 50}, 40, 'actual')]
        for job, stage, prov, model, units, idr, kind in ev:
            c.execute("INSERT INTO usage_event(job_id, stage, provider, model, units_json, cost_usd, cost_idr, kind, created_at) "
                      "VALUES (?,?,?,?,?,0,?,?,?)", (job, stage, prov, model, json.dumps(units), idr, kind, ts))
        c.close()
        self._orig = ct.DB_PATH
        ct.DB_PATH = self.db

    def tearDown(self):
        ct.DB_PATH = self._orig
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    def get(self, path, ws='personal'):
        h = FakeHandler(path, ws)
        ct.route_get(h)
        return h.sent

    def test_summary_groups_costs_per_episode(self):
        status, d = self.get('/api/content-tracker/summary')
        self.assertEqual(status, 200)
        eps = {e['series']: e for e in d['series']}
        # research (parked) is excluded from production totals and kept as an audit figure
        self.assertEqual(eps['EP001']['production_estimated_idr'], 1860)
        self.assertEqual(eps['EP001']['research_excluded_idr'], 500)
        self.assertEqual(eps['EP001']['by_provider'][0]['label'], 'ElevenLabs')
        self.assertEqual(eps['EP001']['by_provider'][0]['idr'], 1200)
        self.assertEqual(eps['EP002']['production_estimated_idr'], 40)
        self.assertEqual(d['overview']['research_excluded_idr'], 500)
        self.assertEqual(d['spent_month_idr'], 1900)

    def test_episode_detail_by_stage_and_model(self):
        status, d = self.get('/api/content-tracker/episode?code=EP001')
        self.assertEqual(status, 200)
        img = [s for s in d['by_stage_model'] if s['stage'] == 'image'][0]
        self.assertEqual(img['units'], {'images': 4})
        self.assertEqual(img['estimated_calls'], 1)
        self.assertEqual(d['jobs'][0]['cost_idr'], 2360)

    def test_samudera_and_bad_input_refused(self):
        self.assertEqual(self.get('/api/content-tracker/summary', ws='samudera')[0], 403)
        self.assertEqual(self.get('/api/content-tracker/episode')[0], 400)

    def test_missing_db_is_empty_not_error(self):
        ct.DB_PATH = Path(self._tmp.name) / 'nope.db'
        status, d = self.get('/api/content-tracker/summary')
        self.assertEqual(status, 200)
        self.assertTrue(d['empty'])

    def test_restricted_role_cannot_reach_route(self):
        import access
        self.assertFalse(access.allows('dinda', 'GET', '/api/content-tracker/summary'))


if __name__ == '__main__':
    unittest.main()
