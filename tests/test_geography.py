"""Audience geography: country sync, omitted countries, unavailable data, history across syncs, deletion, and endpoint rules.
Fake Analytics client and temporary database only; no network, no cost."""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'))
sys.path.insert(0, str(ROOT / 'dashboard'))

import config  # noqa: E402
config.load_env()
import analytics as A  # noqa: E402
import httplib2  # noqa: E402
from googleapiclient.errors import HttpError  # noqa: E402
import schema  # noqa: E402

END = date(2027, 1, 8)


class _Req:
    def __init__(self, fn):
        self._fn = fn

    def execute(self):
        return self._fn()


class FakeAn:
    """Country rows per window. Omitted countries are simply missing (privacy or small sample). `fail` = HTTP status."""

    def __init__(self, rows=None, fail=None):
        self.rows = rows if rows is not None else [('US', 500, 120.0, 40.0), ('GB', 80, 20.0, 35.0)]
        self.fail = fail
        self.calls = []

    def reports(self):
        return self

    def query(self, **kw):
        self.calls.append(kw)
        return _Req(lambda: self._resp(kw))

    def _resp(self, kw):
        if self.fail:
            raise HttpError(httplib2.Response({'status': self.fail}), b'{"error": "refused"}')
        if kw.get('dimensions') != 'country':
            raise AssertionError('geography must use the country dimension')
        return {'columnHeaders': [{'name': 'country'}, {'name': 'views'}, {'name': 'estimatedMinutesWatched'},
                                  {'name': 'averageViewDuration'}],
                'rows': [[c, v, m, a] for c, v, m, a in self.rows]}


class Geo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = schema.open_db(Path(self.tmp.name) / 'analytics.db')
        self.conn.execute("UPDATE channel SET external_id='UC_EN' WHERE key='yt_en'")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_country_rows_for_7_28_90_days_with_views_watch_time_and_duration(self):
        an = FakeAn()
        out = A.geo_sync(self.conn, an, 'yt_en', None, END, first_publish=date(2026, 12, 1))
        self.assertEqual(out, {7: 'ok', 28: 'ok', 90: 'ok'})
        us = self.conn.execute("SELECT views, watch_minutes, avg_view_duration FROM yt_geo WHERE country='US' AND period_days=28").fetchone()
        self.assertEqual((us[0], us[1], us[2]), (500, 120.0, 40.0))

    def test_omitted_country_is_absent_not_estimated(self):
        A.geo_sync(self.conn, FakeAn(rows=[('US', 500, 120.0, 40.0)]), 'yt_en', None, END, first_publish=date(2026, 12, 1))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM yt_geo WHERE country='GB' AND period_days=28").fetchone()[0], 0)
        status = self.conn.execute("SELECT status FROM yt_geo WHERE country IS NULL AND period_days=28").fetchone()[0]
        self.assertEqual(status, 'ok')

    def test_refused_request_is_unavailable_never_zero(self):
        out = A.geo_sync(self.conn, FakeAn(fail=403), 'yt_en', None, END, first_publish=date(2026, 12, 1))
        self.assertEqual(out[28], 'unavailable')
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM yt_geo WHERE country IS NOT NULL").fetchone()[0], 0)

    def test_history_keeps_every_snapshot(self):
        A.geo_sync(self.conn, FakeAn(), 'yt_en', None, date(2027, 1, 7), first_publish=date(2026, 12, 1))
        A.geo_sync(self.conn, FakeAn(rows=[('US', 610, 150.0, 41.0)]), 'yt_en', None, END, first_publish=date(2026, 12, 1))
        ends = {r[0] for r in self.conn.execute("SELECT window_end FROM yt_geo WHERE country='US' AND period_days=28")}
        self.assertEqual(ends, {'2027-01-07', '2027-01-08'}, 'older snapshots are kept for the change history')

    def test_video_scope_uses_video_filter(self):
        an = FakeAn()
        A.geo_sync(self.conn, an, 'yt_en', 'VID1', END, first_publish=date(2026, 12, 31))
        self.assertTrue(all('video==VID1' in (c.get('filters') or '') for c in an.calls))

    def test_purge_removes_geography_for_the_channel(self):
        A.geo_sync(self.conn, FakeAn(), 'yt_en', None, END, first_publish=date(2026, 12, 1))
        A.purge_channel(self.conn, 'yt_en', 'test')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM yt_geo').fetchone()[0], 0)

    def test_endpoint_gates_shares_while_derived_metrics_are_off(self):
        import content_tracker_api as C
        A.geo_sync(self.conn, FakeAn(), 'yt_en', None, END, first_publish=date(2026, 12, 1))
        g = C.geography(self.conn, 'yt_en', 'all', 28)
        sc = g['scopes'][0]
        self.assertEqual(sc['status'], 'ok')
        self.assertFalse(sc['derived_enabled'])
        self.assertTrue(all(c['share'] is None for c in sc['countries']))
        self.assertEqual(sc['highlight']['countries'], ['US', 'GB', 'CA', 'AU'])
        self.assertEqual(sc['countries'][0]['country'], 'US')

    def test_unavailable_status_is_reported_not_hidden(self):
        import content_tracker_api as C
        A.geo_sync(self.conn, FakeAn(fail=403), 'yt_en', None, END, first_publish=date(2026, 12, 1))
        sc = C.geography(self.conn, 'yt_en', 'all', 28)['scopes'][0]
        self.assertEqual(sc['status'], 'unavailable')


if __name__ == '__main__':
    unittest.main()
