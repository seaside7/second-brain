"""summary() must run end to end when a publication has a video id and the VPS analytics holds a live privacy status.
Regression: a missing import made the live summary fail for any episode with an uploaded video."""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / '.agent' / 'skills' / 'content-studio' / 'scripts'))
sys.path.insert(0, str(REPO / 'dashboard'))
import schema  # noqa: E402
import content_tracker_api as ct  # noqa: E402


class SummaryWithPublications(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        d = Path(self._tmp.name)
        self.db = d / 'content_studio.db'
        self.adb = d / 'analytics.db'
        conn = schema.open_db(self.db)
        self.addCleanup(conn.close)
        conn.execute("UPDATE channel SET external_id='UC_TEST', handle='@test' WHERE key='yt_en'")
        tid = conn.execute("INSERT INTO topic(title, created_at) VALUES ('t', '2027-01-01T00:00:00+00:00')").lastrowid
        conn.execute("INSERT INTO job(id, topic_id, episode_code, state, budget_cap_idr, idempotency_key, created_at, updated_at) "
                     "VALUES (6, ?, 'EP001', 'PUBLISHED', 30000, 'k6', '2027-01-01T00:00:00+00:00', '2027-01-01T00:00:00+00:00')", (tid,))
        conn.execute("INSERT INTO publication(job_id, episode, language, channel_key, file_path, file_sha256, idempotency_key, "
                     "state, video_id, privacy, created_at, updated_at) VALUES (6, 'EP001', 'en', 'yt_en', 'x.mp4', 'abc', "
                     "'EP001:en:abc', 'uploaded', 'VID123', 'private', '2027-01-01T00:00:00+00:00', '2027-01-01T00:00:00+00:00')")
        conn.commit()
        conn.close()
        a = sqlite3.connect(self.adb)
        a.execute("CREATE TABLE yt_stats (channel_key TEXT, video_id TEXT, taken_at TEXT, views INT, likes INT, "
                  "comments INT, privacy TEXT, published_at TEXT)")
        from datetime import datetime, timezone
        a.execute("INSERT INTO yt_stats VALUES ('yt_en','VID123', ?, 10, 1, 0, 'public', '2027-01-01T00:00:00Z')",
                  (datetime.now(timezone.utc).isoformat(timespec='seconds'),))
        a.commit()
        a.close()
        self._orig = (ct.DB_PATH, ct.ANALYTICS_DB_PATH)
        ct.DB_PATH, ct.ANALYTICS_DB_PATH = self.db, self.adb

    def tearDown(self):
        ct.DB_PATH, ct.ANALYTICS_DB_PATH = self._orig
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    def test_summary_runs_and_shows_live_privacy_with_its_own_time(self):
        conn = ct._conn()
        try:
            d = ct.summary(conn)
        finally:
            conn.close()
        ep1 = [s for s in d['series'] if s['series'] == 'EP001'][0]
        pub = ep1['publications'][0]
        self.assertEqual(pub['privacy'], 'private')           # what the PC recorded
        self.assertEqual(pub['privacy_live'], 'public')       # what YouTube reported on the server
        self.assertFalse(pub['privacy_live_stale'])
        self.assertTrue(pub['privacy_live_at'].endswith('WIB'))


if __name__ == '__main__':
    unittest.main()
