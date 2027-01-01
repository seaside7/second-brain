"""Throttled snapshot sync: success is not repeated too soon, failures are recorded and retried, and a sync error
never escapes to the pipeline command that called it."""
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / '.agent' / 'skills' / 'content-studio' / 'scripts'))
import sync_due as S  # noqa: E402


class SyncDue(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig = S.STATE
        S.STATE = Path(self._tmp.name) / 'vps_sync.json'

    def tearDown(self):
        S.STATE = self._orig
        self._tmp.cleanup()

    def test_success_then_skipped_inside_the_interval(self):
        calls = []
        self.assertEqual(S.flush('run', push=lambda a: calls.append(1) or 0), 'synced')
        self.assertEqual(S.flush('run', push=lambda a: calls.append(1) or 0), 'skipped: synced recently')
        self.assertEqual(len(calls), 1)
        self.assertFalse(S.status()['pending'])
        self.assertIsNotNone(S.status()['last_ok_wib'])

    def test_failure_is_recorded_pending_and_retried_after_the_retry_interval(self):
        self.assertTrue(S.flush('run', push=lambda a: 1).startswith('failed (will retry)'))
        self.assertTrue(S.status()['pending'])
        self.assertEqual(S.flush('run', push=lambda a: 0), 'skipped: retry not due yet')
        # move the last attempt back past the retry interval
        st = S._load()
        st['last_attempt_at'] = (datetime.now(timezone.utc) - S.RETRY_INTERVAL - timedelta(minutes=1)).isoformat()
        S._save(st)
        self.assertEqual(S.flush('run', push=lambda a: 0), 'synced')
        self.assertFalse(S.status()['pending'])

    def test_exception_in_push_is_contained_and_recorded(self):
        def boom(_a):
            raise OSError('network down')
        outcome = S.flush('run', push=boom)
        self.assertIn('OSError', outcome)
        self.assertTrue(S.status()['pending'])
        self.assertEqual(S.status()['attempts_since_ok'], 1)

    def test_force_pushes_even_inside_the_interval(self):
        S.flush('run', push=lambda a: 0)
        self.assertEqual(S.flush('manual', force=True, push=lambda a: 0), 'synced')


if __name__ == '__main__':
    unittest.main()
