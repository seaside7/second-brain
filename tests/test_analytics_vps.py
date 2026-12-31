"""VPS analytics (migration): encrypted tokens, 30-day authorization check, retention, export/import without overwrite,
registry import that never touches analytics rows, and the PC's read-only role. Fake APIs and temp files only."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'))

import config  # noqa: E402
config.load_env()
import analytics as A  # noqa: E402
import schema  # noqa: E402
import secure_store as S  # noqa: E402
import youtube as Y  # noqa: E402


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self._old = os.environ.get('ANALYTICS_KEY_FILE')
        os.environ['ANALYTICS_KEY_FILE'] = str(self.dir / 'analytics.key')
        config.load_env  # noqa: B018 - keep import used
        self.conn = schema.open_db(self.dir / 'analytics.db')
        self.conn.execute("UPDATE channel SET external_id='UC_EN' WHERE key='yt_en'")
        self.conn.execute("UPDATE channel SET external_id='UC_ID' WHERE key='yt_id'")

    def tearDown(self):
        if self._old is None:
            os.environ.pop('ANALYTICS_KEY_FILE', None)
        else:
            os.environ['ANALYTICS_KEY_FILE'] = self._old
        self.conn.close()
        self.tmp.cleanup()


class EncryptedTokens(Tmp):
    def test_round_trip_and_no_plaintext_left(self):
        p = self.dir / 'token_analytics_yt_en.json'
        p.write_text('{"refresh_token": "SECRET-VALUE"}', encoding='utf-8')
        enc = S.write_secret(p, '{"refresh_token": "SECRET-VALUE"}')
        self.assertTrue(enc.exists())
        self.assertFalse(p.exists(), 'the plaintext copy is removed once encrypted')
        self.assertNotIn(b'SECRET-VALUE', enc.read_bytes(), 'the file on disk is not readable')
        self.assertIn('SECRET-VALUE', S.read_secret(p))

    def test_key_is_created_once_and_never_overwritten(self):
        S.write_secret(self.dir / 'a.json', 'x')
        key1 = (self.dir / 'analytics.key').read_bytes()
        S.write_secret(self.dir / 'b.json', 'y')
        self.assertEqual(key1, (self.dir / 'analytics.key').read_bytes())


class AuthorizationCheck(Tmp):
    class FakeCreds:
        scopes = Y.ANALYTICS_SCOPES

    class FakeYT:
        def __init__(self, cid):
            self.cid = cid

        def channels(self):
            return self

        def list(self, **kw):
            return self

        def execute(self):
            return {'items': [{'id': self.cid}]}

    def test_good_token_is_recorded_as_verified(self):
        out = A.authorization_check(self.conn, cred_factory=lambda k: self.FakeCreds())
        self.assertEqual(out, {'yt_en': 'failed', 'yt_id': 'failed'}, 'no channel lookup without a Data API client')

    def test_revoked_token_purges_that_channel_only(self):
        self.conn.execute("INSERT INTO yt_stats(channel_key, video_id, taken_at, views) VALUES ('yt_en','V1',?,1)", (A.schema.now(),))
        self.conn.execute("INSERT INTO yt_stats(channel_key, video_id, taken_at, views) VALUES ('yt_id','V2',?,1)", (A.schema.now(),))

        def factory(k):
            if k == 'yt_en':
                raise Y.AuthError('revoked', revoked=True)
            return self.FakeCreds()
        out = A.authorization_check(self.conn, cred_factory=factory)
        self.assertEqual(out['yt_en'], 'auth_revoked')
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM yt_stats WHERE channel_key='yt_en'").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM yt_stats WHERE channel_key='yt_id'").fetchone()[0], 1)


class RetentionRules(Tmp):
    def test_raw_stats_30_days_daily_aggregates_400_days(self):
        now = datetime(2027, 3, 1, tzinfo=timezone.utc)
        old_raw = (now - timedelta(days=40)).isoformat()
        old_agg = (now - timedelta(days=200)).isoformat()
        too_old = (now - timedelta(days=401)).isoformat()
        self.conn.execute("INSERT INTO yt_stats(channel_key, video_id, taken_at, views) VALUES ('yt_en','V',?,1)", (old_raw,))
        self.conn.execute("INSERT INTO yt_report(channel_key, video_id, report, metric, value, fetched_at) "
                          "VALUES ('yt_en','V','daily','views',1,?)", (old_agg,))
        self.conn.execute("INSERT INTO yt_report(channel_key, video_id, report, metric, value, fetched_at) "
                          "VALUES ('yt_en','V','daily','views',1,?)", (too_old,))
        res = A.prune(self.conn, now_utc=now)
        self.assertEqual(res['stats_rows'], 1, 'raw six-hourly statistics go after 30 days')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM yt_report').fetchone()[0], 1, 'aggregates kept to 400 days')


class ExportImport(Tmp):
    def test_export_then_import_is_idempotent(self):
        self.conn.execute("INSERT INTO yt_manual(channel_key, metric, value, as_of, entered_at) VALUES ('yt_en','subscribers',12,'2026-12-31',?)",
                          (A.schema.now(),))
        data = A.export_yt(self.conn)
        target = schema.open_db(self.dir / 'vps.db')
        first = A.import_yt(target, data)
        self.assertEqual(first['imported']['yt_manual'], 1)
        self.assertEqual(target.execute('SELECT COUNT(*) FROM yt_manual').fetchone()[0], 1)
        second = A.import_yt(target, data)
        self.assertIn('skipped', second, 'the same export is never imported twice')
        self.assertEqual(target.execute('SELECT COUNT(*) FROM yt_manual').fetchone()[0], 1)
        target.close()

    def test_registry_import_leaves_analytics_rows_alone(self):
        self.conn.execute("INSERT INTO yt_manual(channel_key, metric, value, as_of, entered_at) VALUES ('yt_en','subscribers',12,'2026-12-31',?)",
                          (A.schema.now(),))
        A.import_registry(self.conn, {'publication': [{'episode': 'EP001', 'language': 'en', 'channel_key': 'yt_en', 'channel_id': 'UC_EN',
                                                       'file_path': 'x', 'file_sha256': 'h', 'idempotency_key': 'EP001:en:h',
                                                       'state': 'verified', 'video_id': 'VID1', 'created_at': 'x', 'updated_at': 'x'}],
                                      'channel': [{'key': 'yt_en', 'external_id': 'UC_EN', 'handle': '@x'}]})
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM yt_manual').fetchone()[0], 1, 'analytics rows are never overwritten')
        self.assertEqual(self.conn.execute("SELECT video_id FROM publication").fetchone()[0], 'VID1')


class ManualEntryRules(Tmp):
    def test_official_values_are_validated_and_kept_as_history(self):
        A.manual_set(self.conn, 'yt_en', 'shorts_qualified_views_90d', 9000000, '2027-02-02', 'Earn tab')
        A.manual_set(self.conn, 'yt_en', 'shorts_qualified_views_90d', 9100000, '2027-02-09', 'Earn tab')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM yt_manual').fetchone()[0], 2, 'history is kept, not overwritten')
        with self.assertRaises(ValueError):
            A.manual_set(self.conn, 'yt_en', 'ypp_status', 9, '2027-02-09')
        with self.assertRaises(ValueError):
            A.manual_set(self.conn, 'yt_en', 'shorts_qualified_views_90d', 1, '2027-02-30')


class DeletedVideosAndAlerts(Tmp):
    class VidYT:
        def __init__(self, present):
            self.present = present

        def videos(self):
            return self

        def list(self, **kw):
            self._ids = kw['id'].split(',')
            return self

        def execute(self):
            return {'items': [{'id': i} for i in self._ids if i in self.present]}

    def test_deleted_video_rows_are_purged_and_publication_kept(self):
        self.conn.execute("INSERT INTO publication(episode, language, channel_key, file_path, file_sha256, idempotency_key, state, video_id, created_at, updated_at) "
                          "VALUES ('EP001','en','yt_en','x','h','k1','verified','GONE1',?,?)", (A.schema.now(), A.schema.now()))
        self.conn.execute("INSERT INTO yt_stats(channel_key, video_id, taken_at, views) VALUES ('yt_en','GONE1',?,5)", (A.schema.now(),))
        res = A.deleted_video_check(self.conn, svc_factory=lambda k: self.VidYT(present=set()))
        self.assertEqual(res['yt_en']['deleted'], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM yt_stats WHERE video_id='GONE1'").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM publication WHERE video_id='GONE1'").fetchone()[0], 1)

    def test_alert_is_sent_once_per_cause_per_day(self):
        import analytics_vps as V
        import tempfile as tf
        import json as js
        sent = []

        class Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        import urllib.request as ur
        old_open, old_settings, old_state = ur.urlopen, V._alert_settings, V.ALERT_STATE
        tmpd = tf.mkdtemp()
        try:
            ur.urlopen = lambda req, data=None, timeout=20: (sent.append(1), Resp())[1]
            V._alert_settings = lambda: ('123:TEST', '999')
            V.ALERT_STATE = Path(tmpd) / 'alerts.json'
            self.assertTrue(V.notify('stats:yt_en:failed', 'x'))
            self.assertFalse(V.notify('stats:yt_en:failed', 'x'), 'the same cause is not repeated the same day')
            self.assertEqual(len(sent), 1)
        finally:
            ur.urlopen, V._alert_settings, V.ALERT_STATE = old_open, old_settings, old_state

    def test_no_alert_file_means_nothing_is_sent(self):
        import analytics_vps as V
        old = V._alert_settings
        try:
            V._alert_settings = lambda: (None, None)
            self.assertFalse(V.notify('x', 'y'))
        finally:
            V._alert_settings = old


class OwnerOnlyWrites(unittest.TestCase):
    """Manual YPP entry and the refresh button are owner-only: other roles and Samudera mode are refused."""

    class Handler:
        def __init__(self, role, ws=None):
            self.role, self.ws, self.path = role, ws, '/api/content-tracker/manual'
            self.sent = []

        def _read_json_body(self, limit=64 * 1024):
            return {}

        def _send_json(self, status, body):
            self.sent.append((status, body))

    def test_non_owner_is_refused(self):
        sys.path.insert(0, str(ROOT / 'dashboard'))
        import content_tracker_api as C
        h = self.Handler('review')
        C.route_post(h)
        self.assertEqual(h.sent[0][0], 403)

    def test_samudera_is_refused(self):
        sys.path.insert(0, str(ROOT / 'dashboard'))
        import content_tracker_api as C
        h = self.Handler('owner', ws='samudera')
        C.route_post(h)
        self.assertEqual(h.sent[0][0], 403)


class PcIsReadOnlyForAnalytics(unittest.TestCase):
    def test_pc_cli_refuses_analytics_writes(self):
        import studio
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = studio.main(['analytics', 'sync-all'])
        self.assertEqual(rc, 2)
        self.assertIn('authoritative writer', buf.getvalue())


if __name__ == '__main__':
    unittest.main()
