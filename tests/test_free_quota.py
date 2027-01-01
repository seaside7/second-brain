"""Google TTS free-quota reservations: Rp0 only against a verified remaining figure, concurrent reservations counted,
paid rate otherwise, released on failure, and the ledger keeps the gross value on free calls."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / '.agent' / 'skills' / 'content-studio' / 'scripts'))
sys.path.insert(0, str(REPO / 'dashboard'))
import schema  # noqa: E402
import free_quota as FQ  # noqa: E402
import production as P  # noqa: E402
import cost_ledger as CL  # noqa: E402

NOW = datetime(2027, 1, 15, 12, 0, tzinfo=timezone.utc)
TS = '2027-01-15T10:00:00+00:00'


class FreeQuota(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = schema.open_db(Path(self._tmp.name) / 'cs.db')
        self.addCleanup(self.conn.close)
        tid = self.conn.execute("INSERT INTO topic(title, created_at) VALUES ('t', ?)", (TS,)).lastrowid
        self.job = self.conn.execute("INSERT INTO job(topic_id, episode_code, state, budget_cap_idr, idempotency_key, "
                                     "created_at, updated_at) VALUES (?, 'EP003-S01', 'GENERATING_ASSETS', 9075, 'k', ?, ?)",
                                     (tid, TS, TS)).lastrowid
        self.conn.commit()

    def verify(self, chars, as_of='2027-01-15'):
        self.conn.execute("INSERT INTO provider_billing(provider, kind, amount_usd, as_of, source, note, created_at) "
                          "VALUES ('google-tts','free_chars_remaining',?,?,'Google Cloud console','',?)", (chars, as_of, TS))
        self.conn.commit()

    def use(self, chars, created=TS):
        self.conn.execute("INSERT INTO usage_event(job_id, stage, provider, model, units_json, cost_usd, cost_idr, kind, created_at) "
                          "VALUES (?, 'tts_preview', 'google-tts', 'voice', ?, 0, 0, 'actual', ?)",
                          (self.job, json.dumps({'characters': chars}), created))
        self.conn.commit()

    def test_nothing_is_free_without_a_verified_figure(self):
        self.assertEqual(FQ.available(self.conn, NOW), 0)
        self.assertIsNone(FQ.reserve(self.conn, self.job, 100, NOW))

    def test_verified_remaining_minus_usage_since_verification(self):
        self.verify(1_000_000)
        self.use(600_000)
        self.assertEqual(FQ.available(self.conn, NOW), 400_000)

    def test_concurrent_reservations_are_counted_across_jobs(self):
        self.verify(1_000_000)
        r1 = FQ.reserve(self.conn, self.job, 300_000, NOW)
        self.assertIsNotNone(r1)
        self.assertEqual(FQ.available(self.conn, NOW), 700_000)
        self.assertIsNone(FQ.reserve(self.conn, self.job, 800_000, NOW))   # would exceed the free quota
        FQ.release(self.conn, r1)                                             # failed call frees its characters
        self.assertEqual(FQ.available(self.conn, NOW), 1_000_000)

    def test_settled_reservation_is_not_counted_twice(self):
        self.verify(1_000_000)
        r = FQ.reserve(self.conn, self.job, 300_000, NOW)
        self.use(300_000)                                   # the usage row the call writes
        FQ.settle(self.conn, r)
        self.assertEqual(FQ.available(self.conn, NOW), 700_000)

    def test_verification_from_last_month_is_not_used(self):
        self.verify(1_000_000, as_of='2026-12-31')
        self.assertEqual(FQ.available(self.conn, NOW), 0)


class PaidAssetPath(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = schema.open_db(Path(self._tmp.name) / 'cs.db')
        self.addCleanup(self.conn.close)
        tid = self.conn.execute("INSERT INTO topic(title, created_at) VALUES ('t', ?)", (TS,)).lastrowid
        self.job = self.conn.execute("INSERT INTO job(topic_id, episode_code, state, budget_cap_idr, idempotency_key, "
                                     "created_at, updated_at) VALUES (?, 'EP003-S01', 'GENERATING_ASSETS', 9075, 'k', ?, ?)",
                                     (tid, TS, TS)).lastrowid
        self.conn.commit()
        self.out = Path(self._tmp.name) / 'a.wav'

    def _call(self, text, fail=False):
        def produce(key):
            if fail:
                raise RuntimeError('provider down')
            return b'wav', {}
        units_of = lambda m: ({'characters': len(text)}, len(text) * 30 / 1e6)
        return P.paid_asset(self.conn, self.job, kind='tts_preview', provider='google-tts', model='voice',
                            params={'text': text, 'n': len(text)}, path=self.out, est_idr=50, produce=produce,
                            units_of=units_of, free_chars=len(text))

    def test_covered_call_reserves_zero_and_keeps_gross_value(self):
        self.conn.execute("INSERT INTO provider_billing(provider, kind, amount_usd, as_of, source, note, created_at) "
                          "VALUES ('google-tts','free_chars_remaining',1000000,'2027-01-01','console','',?)", (TS,))
        self.conn.commit()
        self._call('x' * 2000)
        row = self.conn.execute("SELECT cost_idr, units_json FROM usage_event WHERE provider='google-tts'").fetchone()
        self.assertEqual(row[0], 0)
        units = json.loads(row[1])
        self.assertEqual(units['characters'], 2000)
        self.assertGreater(units['gross_idr'], 0)
        self.assertEqual(self.conn.execute("SELECT status FROM tts_free_reservation").fetchone()[0], 'settled')

    def test_uncovered_call_falls_back_to_the_paid_rate(self):
        self._call('x' * 2000)                         # no verified figure
        row = self.conn.execute("SELECT cost_idr FROM usage_event WHERE provider='google-tts'").fetchone()
        self.assertGreater(row[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM tts_free_reservation").fetchone()[0], 0)

    def test_failed_covered_call_releases_its_reservation(self):
        self.conn.execute("INSERT INTO provider_billing(provider, kind, amount_usd, as_of, source, note, created_at) "
                          "VALUES ('google-tts','free_chars_remaining',1000000,'2027-01-01','console','',?)", (TS,))
        self.conn.commit()
        with self.assertRaises(RuntimeError):
            self._call('x' * 500, fail=True)
        self.assertEqual(self.conn.execute("SELECT status FROM tts_free_reservation").fetchone()[0], 'released')

    def _has(self, table):
        return self.conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone() is not None


class LedgerFreeRows(unittest.TestCase):
    def test_free_call_is_actual_zero_with_gross_kept(self):
        rows = [{'id': 1, 'episode': 'EP003-LF', 'stage': 'tts_preview', 'provider': 'google-tts', 'cost_idr': 0,
                 'created_at': '2027-01-15T10:00:00+00:00',
                 'units_json': json.dumps({'characters': 2000, 'gross_idr': 990.0}), 'job_id': 9, 'model': 'v', 'kind': 'actual'}]
        d = CL.build(rows, [{'id': 9, 'episode_code': 'EP003-LF', 'state': 'GENERATING_ASSETS', 'budget_cap_idr': 40260}],
                     [], {}, {}, {'MAX_MONTHLY_BUDGET_IDR': 1500000}, 16500.0, now=NOW, db_updated_at=None)
        s = d['series'][0]
        self.assertEqual(s['production_estimated_idr'], 0)
        self.assertEqual(s['free_quota_gross_idr'], 990.0)
        self.assertEqual(s['free_quota_chars'], 2000)


if __name__ == '__main__':
    unittest.main()
