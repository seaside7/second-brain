"""AI Content Studio - YouTube analytics (Phase F1) tests: fake APIs, temp DB, no network, no cost."""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'))

import config  # noqa: E402
config.load_env()
import httplib2  # noqa: E402
from googleapiclient.errors import HttpError  # noqa: E402
import analytics as A  # noqa: E402
import schema  # noqa: E402
import youtube as Y  # noqa: E402

VID = 'AAAAAAAAAA1'
VID_ID = 'BBBBBBBBBB2'


def http_error(status: int) -> HttpError:
    return HttpError(httplib2.Response({'status': status}), b'{"error": {"message": "rejected"}}')


class FakeYT:
    """Enough of the Data API for sync_stats and assert_channel."""
    def __init__(self, channel_id, items, missing=()):
        self.channel_id, self.items, self.missing = channel_id, items, set(missing)

    def channels(self):
        return self

    def videos(self):
        return self

    def list(self, **kw):
        self._kw = kw
        return self

    def execute(self):
        if 'mine' in getattr(self, '_kw', {}):
            return {'items': [{'id': self.channel_id}]}
        ids = self._kw['id'].split(',')
        out = [i for i in self.items if i['id'] in ids and i['id'] not in self.missing]
        self._kw = {}
        return {'items': out}


class _Request:
    """Like the real client: query() returns a request object, and execute() performs it."""
    def __init__(self, fn):
        self._fn = fn

    def execute(self):
        return self._fn()


class FakeAnalytics:
    """reports().query(...) fixtures. `reject` = metric names the API refuses with 400; `forbid` = 403 for all."""
    def __init__(self, reject=(), forbid=False):
        self.reject, self.forbid, self.calls = set(reject), forbid, []

    def reports(self):
        return self

    def query(self, **kw):
        self.calls.append(kw)
        return _Request(lambda: self._respond(kw))

    def _respond(self, kw):
        metrics = kw['metrics'].split(',')
        if self.forbid:
            raise http_error(403)
        if any(m in self.reject for m in metrics):
            raise http_error(400)
        dims = kw.get('dimensions', '')
        headers = ([{'name': d} for d in dims.split(',')] if dims else []) + [{'name': m} for m in metrics]
        rows = []
        if dims == 'day':
            d0 = date.fromisoformat(kw['startDate'])
            d1 = date.fromisoformat(kw['endDate'])
            d = d0
            while d <= d1:
                rows.append([d.isoformat()] + [1.0] * len(metrics))
                d = date.fromordinal(d.toordinal() + 1)
        elif dims:
            rows.append(['IN'] + [5.0] * len(metrics))
        else:
            rows.append([100.0] * len(metrics))
        return {'columnHeaders': headers, 'rows': rows}


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = schema.open_db(Path(self.tmp.name) / 'studio.db')
        self.conn.execute("UPDATE channel SET external_id='UC_EN' WHERE key='yt_en'")
        self.conn.execute("UPDATE channel SET external_id='UC_ID' WHERE key='yt_id'")
        for ep_lang, ch, vid in [('en', 'yt_en', VID), ('id', 'yt_id', VID_ID)]:
            self.conn.execute(
                'INSERT INTO publication(episode, language, channel_key, file_path, file_sha256, idempotency_key, '
                'state, video_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
                ('EP001', ep_lang, ch, 'x.mp4', 'sha', f'EP001:{ep_lang}:sha', 'verified', vid, schema.now(), schema.now()))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def stats_items(self):
        return [{'id': VID, 'statistics': {'viewCount': '12', 'likeCount': '3', 'commentCount': '1'},
                 'status': {'privacyStatus': 'public'}, 'snippet': {'publishedAt': '2026-12-31T10:00:00Z'}},
                {'id': VID_ID, 'statistics': {'viewCount': '4'}, 'status': {'privacyStatus': 'public'},
                 'snippet': {'publishedAt': '2026-12-31T11:00:00Z'}}]

    def fake_yt(self, key):
        cid = {'yt_en': 'UC_EN', 'yt_id': 'UC_ID'}[key]
        return FakeYT(cid, self.stats_items())

    def test_scopes_include_read_only_analytics_and_no_monetary_scope(self):
        self.assertIn('https://www.googleapis.com/auth/yt-analytics.readonly', Y.SCOPES)
        self.assertIn('https://www.googleapis.com/auth/youtube.readonly', Y.SCOPES)
        self.assertIn('https://www.googleapis.com/auth/youtube.upload', Y.SCOPES)
        self.assertFalse(any('monetary' in s for s in Y.SCOPES), 'monetary scope is phase F2')

    def test_stats_stores_each_live_video_and_checks_channel(self):
        res = A.sync_stats(self.conn, svc_factory=self.fake_yt)
        self.assertEqual(res, {'yt_en': 'ok', 'yt_id': 'ok'})
        rows = self.conn.execute('SELECT video_id, views, likes, privacy, published_at FROM yt_stats ORDER BY video_id').fetchall()
        self.assertEqual([tuple(r) for r in rows], [(VID, 12, 3, 'public', '2026-12-31T10:00:00Z'),
                                                    (VID_ID, 4, None, 'public', '2026-12-31T11:00:00Z')])

    def test_stats_missing_video_marks_run_partial(self):
        def factory(key):
            items = self.stats_items()
            return FakeYT({'yt_en': 'UC_EN', 'yt_id': 'UC_ID'}[key], items, missing=[VID])
        res = A.sync_stats(self.conn, svc_factory=factory)
        self.assertEqual(res['yt_en'], 'partial')

    def test_wrong_channel_is_refused_and_stores_nothing(self):
        def factory(key):
            return FakeYT('UC_WRONG', self.stats_items())
        res = A.sync_stats(self.conn, svc_factory=factory)
        self.assertEqual(res['yt_en'], 'failed')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM yt_stats').fetchone()[0], 0)

    def seed_stats(self):
        A.sync_stats(self.conn, svc_factory=self.fake_yt)

    def test_reports_store_totals_and_skip_only_the_rejected_metric(self):
        self.seed_stats()
        an = FakeAnalytics(reject={'engagedViews'})
        res = A.sync_reports(self.conn, an_factory=lambda key: an, today=date(2027, 1, 10))
        self.assertEqual(res['yt_en'], 'partial')
        metrics = {r['metric'] for r in self.conn.execute(
            "SELECT metric FROM yt_report WHERE channel_key='yt_en' AND video_id=? AND report='totals'", (VID,))}
        self.assertIn('views', metrics)
        self.assertIn('averageViewPercentage', metrics)
        self.assertNotIn('engagedViews', metrics)
        run = self.conn.execute("SELECT detail FROM yt_sync_run WHERE kind='reports' AND channel_key='yt_en' "
                                "ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertIn('engagedViews', run)

    def test_daily_series_re_pulls_only_the_last_seven_days(self):
        self.seed_stats()
        self.conn.execute("INSERT INTO yt_report(channel_key, video_id, report, dim_value, metric, value, fetched_at) "
                          "VALUES ('yt_en', ?, 'daily', '2026-12-31', 'views', 9, ?)", (VID, schema.now()))
        an = FakeAnalytics()
        A.sync_reports(self.conn, an_factory=lambda key: an, today=date(2027, 1, 10))
        daily_call = [c for c in an.calls if c.get('dimensions') == 'day' and VID in c.get('filters', '')][0]
        self.assertEqual(daily_call['startDate'], '2027-01-02')   # window: 7 days ending 2027-01-08 (2-day lag)
        self.assertEqual(daily_call['endDate'], '2027-01-08')
        kept = self.conn.execute("SELECT value FROM yt_report WHERE video_id=? AND report='daily' AND dim_value='2026-12-31'",
                                 (VID,)).fetchone()
        self.assertIsNotNone(kept, 'days older than the re-pull window are kept until retention purges them')

    def test_retention_curve_and_geography_are_stored_per_video(self):
        self.seed_stats()
        an = FakeAnalytics()
        A.sync_reports(self.conn, an_factory=lambda key: an, today=date(2027, 1, 10))
        for rep in ('country', 'traffic', 'retention'):
            n = self.conn.execute("SELECT COUNT(*) FROM yt_report WHERE video_id=? AND report=?", (VID, rep)).fetchone()[0]
            self.assertGreater(n, 0, rep)
        ret_call = [c for c in an.calls if c.get('dimensions') == 'elapsedVideoTimeRatio'][0]
        self.assertIn(f'video=={VID}', ret_call['filters'])

    def test_forbidden_scope_is_recorded_not_fatal(self):
        self.seed_stats()
        res = A.sync_reports(self.conn, an_factory=lambda key: FakeAnalytics(forbid=True), today=date(2027, 1, 10))
        self.assertEqual(res, {'yt_en': 'partial', 'yt_id': 'partial'})
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM yt_report').fetchone()[0], 0)

    def test_revoked_token_purges_that_channel_api_data_only(self):
        self.seed_stats()
        self.conn.execute("INSERT INTO yt_report(channel_key, video_id, report, dim_value, metric, value, fetched_at) "
                          "VALUES ('yt_en', ?, 'totals', '', 'views', 1, ?)", (VID, schema.now()))
        A.manual_set(self.conn, 'yt_en', 'qualified_views', 500, '2026-12-31', 'from Earn tab')

        def factory(key):
            if key == 'yt_en':
                raise Y.AuthError('revoked', revoked=True)
            return self.fake_yt(key)
        res = A.sync_stats(self.conn, svc_factory=factory)
        self.assertEqual(res['yt_en'], 'auth_revoked')
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM yt_stats WHERE channel_key='yt_en'").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM yt_report WHERE channel_key='yt_en'").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM yt_stats WHERE channel_key='yt_id'").fetchone()[0], 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM yt_manual").fetchone()[0], 1, 'owner figures are not API data')
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM publication").fetchone()[0], 2, 'upload records stay')

    def test_prune_removes_only_rows_older_than_retention(self):
        self.conn.execute("INSERT INTO yt_stats(channel_key, video_id, taken_at, views) VALUES ('yt_en', ?, '2026-10-01T00:00:00+00:00', 1)", (VID,))
        self.conn.execute("INSERT INTO yt_stats(channel_key, video_id, taken_at, views) VALUES ('yt_en', ?, '2026-12-30T00:00:00+00:00', 2)", (VID,))
        from datetime import datetime, timezone
        res = A.prune(self.conn, days=30, now_utc=datetime(2027, 1, 10, tzinfo=timezone.utc))
        self.assertEqual(res['stats_rows'], 1)
        self.assertEqual(self.conn.execute('SELECT views FROM yt_stats').fetchone()[0], 2)

    def test_manual_figures_are_validated(self):
        with self.assertRaises(ValueError):
            A.manual_set(self.conn, 'yt_en', 'estimated_revenue', 1, '2026-12-31')   # not a manual metric
        with self.assertRaises(ValueError):
            A.manual_set(self.conn, 'yt_en', 'subscribers', 1, '2026-02-30')        # not a calendar date
        with self.assertRaises(ValueError):
            A.manual_set(self.conn, 'yt_en', 'subscribers', -1, '2026-12-31')
        with self.assertRaises(ValueError):
            A.manual_set(self.conn, 'yt_xx', 'subscribers', 1, '2026-12-31')
        A.manual_set(self.conn, 'yt_en', 'subscribers', 42, '2026-12-31', 'Studio')
        self.assertEqual(self.conn.execute('SELECT value, as_of FROM yt_manual').fetchone()[:], (42.0, '2026-12-31'))


if __name__ == '__main__':
    unittest.main()
