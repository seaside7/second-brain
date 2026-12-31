"""Monetization progress (phase F1): rules by date, assessment wording, forecasts, cadence, and the new sync inputs.
Fake APIs and a temporary database only; no network, no cost."""
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'))
sys.path.insert(0, str(ROOT / 'dashboard'))

import config  # noqa: E402
config.load_env()
import monetization as M  # noqa: E402
import analytics as A  # noqa: E402
import schema  # noqa: E402

CFG = M.load_config(ROOT / 'config' / 'youtube_monetization.json')
import copy  # noqa: E402
CFG_ON = copy.deepcopy(CFG)                       # same rules with the compliance switches on (tests the logic itself)
CFG_ON['compliance'] = {'forecasts_enabled': True, 'api_estimates_enabled': True, 'derived_stats_enabled': True}
TODAY = date(2026, 12, 31)
FEB = date(2027, 2, 1)


class RulesByDate(unittest.TestCase):
    def test_current_rule_applies_before_the_february_change(self):
        rule = M.rule_for(CFG['programs']['ypp_entry'], TODAY)
        self.assertEqual(rule['shorts_views_90d'], 10000000)
        self.assertEqual(rule['watch_hours_365d'], 4000)
        self.assertTrue(rule['verified'])

    def test_new_rule_applies_from_1_february_2027(self):
        rule = M.rule_for(CFG['programs']['ypp_entry'], FEB)
        self.assertEqual(rule['shorts_views_90d'], 20000000)
        self.assertEqual(rule['watch_hours_365d'], 8000)
        self.assertTrue(rule['verified'], 'confirmed on the official YouTube pages (answer 12843009)')

    def test_shorts_monthly_rule_has_no_effect_before_february(self):
        self.assertIsNone(M.rule_for(CFG['programs']['shorts_revenue_monthly'], TODAY))

    def test_config_thresholds_are_not_hard_coded(self):
        CFG['programs']['ypp_entry']['rules'][0]['subscribers'] = 999
        try:
            self.assertEqual(M.rule_for(CFG['programs']['ypp_entry'], TODAY)['subscribers'], 999)
        finally:
            CFG['programs']['ypp_entry']['rules'][0]['subscribers'] = 1000


class Assessment(unittest.TestCase):
    def evaluate(self, manual=None, api=None, history=None, today=TODAY, cfg=None):
        return M.evaluate_channel(cfg or CFG_ON, today, manual or {}, api or {}, history or {})

    def test_missing_data_is_never_reported_as_eligible(self):
        out = self.evaluate()
        assessment = out['programs']['ypp_entry']['assessment']
        self.assertEqual(assessment['status'], 'insufficient_data')
        self.assertEqual(out['ypp_status']['text'], 'Not entered. Enter the status shown in YouTube Studio.')

    def test_estimate_met_is_worded_as_estimate_and_never_as_monetized(self):
        api = {'subscribers': {'value': 1200, 'taken_at': '2026-12-31T00:00:00'},
               'shorts_views_90d': {'value': 11000000, 'taken_at': '2026-12-31T00:00:00'}}
        text = self.evaluate(api=api)['programs']['ypp_entry']['assessment']['text']
        self.assertIn('appear met (estimate)', text)
        self.assertNotIn('monetized', text.lower())

    def test_subscribers_alone_are_not_enough(self):
        api = {'subscribers': {'value': 5000, 'taken_at': 'x'}, 'shorts_views_90d': {'value': 10, 'taken_at': 'x'},
               'watch_hours_365d': {'value': 10, 'taken_at': 'x'}}
        self.assertEqual(self.evaluate(api=api)['programs']['ypp_entry']['assessment']['status'], 'not_met')

    def test_owner_entered_value_overrides_the_api_estimate(self):
        api = {'shorts_views_90d': {'value': 50, 'taken_at': 'x'}}
        manual = {'shorts_qualified_views_90d': {'value': 9000000, 'as_of': '2026-12-31'}}
        req = next(r for r in self.evaluate(manual=manual, api=api)['programs']['ypp_entry']['requirements']
                   if r['metric'] == 'shorts_views_90d')
        self.assertEqual(req['source'], 'official (owner-entered)')
        self.assertEqual(req['current'], 9000000)
        self.assertFalse(req['met'])

    def test_early_tier_needs_uploads_and_subscribers(self):
        api = {'subscribers': {'value': 600, 'taken_at': 'x'}, 'uploads_90d': {'value': 2, 'taken_at': 'x'},
               'shorts_views_90d': {'value': 4000000, 'taken_at': 'x'}}
        self.assertEqual(self.evaluate(api=api)['programs']['early_monetization']['assessment']['status'], 'not_met')
        api['uploads_90d']['value'] = 3
        self.assertEqual(self.evaluate(api=api)['programs']['early_monetization']['assessment']['status'], 'met_estimate')


class Forecast(unittest.TestCase):
    def test_no_forecast_before_enough_history(self):
        pts = [(TODAY - timedelta(days=3), 100.0), (TODAY, 110.0)]
        f = M.forecast(110.0, 200.0, pts, TODAY, 14, enabled=True)
        self.assertIsNone(f['estimated_date'])
        self.assertIn('needs 14 days', f['reason'])

    def test_forecast_with_positive_growth_and_history(self):
        pts = [(TODAY - timedelta(days=20), 100.0), (TODAY, 140.0)]     # 2 per day
        f = M.forecast(140.0, 200.0, pts, TODAY, 14, enabled=True)
        self.assertEqual(f['daily_rate'], 2.0)
        self.assertEqual(f['estimated_date'], (TODAY + timedelta(days=30)).isoformat())

    def test_no_forecast_without_growth_or_when_reached(self):
        flat = [(TODAY - timedelta(days=20), 100.0), (TODAY, 100.0)]
        self.assertIsNone(M.forecast(100.0, 200.0, flat, TODAY, 14, enabled=True)['estimated_date'])
        self.assertEqual(M.forecast(250.0, 200.0, flat, TODAY, 14, enabled=True)['reason'], 'target already reached')


class Strategy(unittest.TestCase):
    def test_cadence_uses_the_classification_not_duration(self):
        uploads = [{'published_at': TODAY - timedelta(days=d), 'classification': 'shorts', 'views': 1000} for d in (1, 3, 5, 8, 10, 12, 15)]
        uploads += [{'published_at': TODAY - timedelta(days=6), 'classification': 'long_form', 'views': 300}]
        uploads += [{'published_at': TODAY - timedelta(days=2), 'classification': 'uncertain', 'views': 50}]
        s = M.strategy(uploads, CFG_ON, TODAY)
        self.assertEqual(s['types']['shorts']['uploads'], 7)
        self.assertEqual(s['types']['shorts']['per_week'], 1.75)
        self.assertFalse(s['types']['shorts']['on_target'])
        self.assertEqual(s['types']['long_form']['per_week'], 0.25)
        self.assertFalse(s['types']['long_form']['on_target'], 'one long-form video in four weeks is below 1 per week')
        self.assertEqual(s['uncertain'], 1, 'uncertain videos are counted separately, never as Shorts')
        self.assertEqual(s['types']['shorts']['median_views'], 1000)

    def test_median_views_hidden_while_derived_stats_are_off(self):
        uploads = [{'published_at': TODAY - timedelta(days=1), 'classification': 'shorts', 'views': 500}]
        self.assertIsNone(M.strategy(uploads, CFG, TODAY)['types']['shorts']['median_views'])

    def test_uploads_outside_the_window_are_ignored(self):
        s = M.strategy([{'published_at': TODAY - timedelta(days=60), 'classification': 'shorts', 'views': 1}], CFG_ON, TODAY)
        self.assertEqual(s['types']['shorts']['uploads'], 0)

    def test_classifier_never_uses_duration_alone(self):
        self.assertEqual(A.classify_upload(150, True), 'shorts')          # our production, 3 min or less
        self.assertEqual(A.classify_upload(150, False), 'uncertain')      # short but not confirmed as a Short
        self.assertEqual(A.classify_upload(600, False), 'long_form')      # above the 3-minute Shorts limit
        self.assertEqual(A.classify_upload(None, True), 'uncertain')


class SyncInputs(unittest.TestCase):
    """channel_overview and rolling_metrics on fake APIs: counts, durations and Shorts-feed split are stored."""

    class Chain:
        def __init__(self, fn):
            self.fn = fn

        def list(self, **kw):
            return type('R', (), {'execute': lambda _s, _f=self.fn, _k=kw: _f(_k)})()

    class FakeYT:
        def channels(self):
            return SyncInputs.Chain(lambda k: {'items': [{'statistics': {'subscriberCount': '1234', 'viewCount': '9999'},
                                                         'contentDetails': {'relatedPlaylists': {'uploads': 'UUxyz'}}}]})

        def playlistItems(self):
            now = datetime.now(timezone.utc)
            items = [{'contentDetails': {'videoId': 'NEW1', 'videoPublishedAt': (now - timedelta(days=2)).isoformat()}},
                     {'contentDetails': {'videoId': 'OLD1', 'videoPublishedAt': (now - timedelta(days=80)).isoformat()}},
                     {'contentDetails': {'videoId': 'ANC1', 'videoPublishedAt': (now - timedelta(days=200)).isoformat()}}]
            return SyncInputs.Chain(lambda k: {'items': items})

        def videos(self):
            det = {'NEW1': {'id': 'NEW1', 'contentDetails': {'duration': 'PT2M30S'}, 'statistics': {'viewCount': '77'},
                            'status': {'privacyStatus': 'public'}},
                   'OLD1': {'id': 'OLD1', 'contentDetails': {'duration': 'PT10M'}, 'statistics': {'viewCount': '5'},
                            'status': {'privacyStatus': 'public'}}}
            return SyncInputs.Chain(lambda k: {'items': [det[i] for i in k['id'].split(',') if i in det]})

    class FakeAn:
        def __init__(self):
            self.seen = []

        def reports(self):
            return self

        def query(self, **kw):
            self.seen.append(kw)
            if kw.get('dimensions') == 'insightPlaybackLocationType':
                resp = {'columnHeaders': [{'name': 'insightPlaybackLocationType'}, {'name': 'views'}, {'name': 'estimatedMinutesWatched'}],
                        'rows': [['SHORTS_FEED', 700, 90], ['WATCH', 300, 600]]}
            else:
                resp = {'columnHeaders': [{'name': 'estimatedMinutesWatched'}], 'rows': [[7200]]}
            return type('R', (), {'execute': lambda _s, _r=resp: _r})()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = schema.open_db(Path(self.tmp.name) / 'studio.db')

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_overview_stores_subscribers_uploads_and_durations(self):
        out = A.channel_overview(self.conn, 'yt_en', self.FakeYT())
        self.assertEqual(out['subscribers'], 1234)
        self.assertEqual(out['uploads_90d'], 2)                      # 80-day-old upload counts; 200-day-old does not
        self.assertEqual(self.conn.execute("SELECT value FROM yt_snapshot WHERE metric='subscribers'").fetchone()[0], 1234)
        rows = {r['video_id']: r['duration_s'] for r in self.conn.execute('SELECT video_id, duration_s FROM yt_upload')}
        self.assertEqual(rows, {'NEW1': 150}, 'only the last 30 days keep per-video rows')

    def test_rolling_metrics_split_shorts_feed_and_total_watch_hours(self):
        an = self.FakeAn()
        out = A.rolling_metrics(self.conn, 'yt_en', an, today=TODAY, first_publish=date(2026, 12, 1))
        self.assertEqual(out['shorts_views_90d'], 700)
        self.assertEqual(out['views_90d'], 1000)
        self.assertEqual(out['watch_hours_365d'], 120.0)
        self.assertIn('insightPlaybackLocationType', [c.get('dimensions') for c in an.seen])

    def test_no_rolling_values_before_any_upload(self):
        out = A.rolling_metrics(self.conn, 'yt_en', self.FakeAn(), today=TODAY, first_publish=date(2027, 1, 5))
        self.assertIn('delayed', out)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM yt_snapshot').fetchone()[0], 0)

    def test_no_monetary_scope_is_used(self):
        self.assertFalse(any('monetary' in s for s in A.Y.SCOPES))


class ComplianceSwitches(unittest.TestCase):
    def test_api_threshold_estimates_are_off_but_official_values_show(self):
        api = {'shorts_views_90d': {'value': 11000000, 'taken_at': 'x'}, 'subscribers': {'value': 1200, 'taken_at': 'x'}}
        manual = {'shorts_qualified_views_90d': {'value': 9000000, 'as_of': '2026-12-31'}}
        out = M.evaluate_channel(CFG, TODAY, manual, api, {})
        rows = {r['metric']: r for r in out['programs']['ypp_entry']['requirements']}
        self.assertEqual(rows['shorts_views_90d']['source'], 'official (owner-entered)')
        self.assertIn(rows['subscribers']['current'], (1200.0,), 'raw subscriber counts stay visible')
        api_only = M.evaluate_channel(CFG, TODAY, {}, {'shorts_views_90d': {'value': 11000000, 'taken_at': 'x'}}, {})
        r = next(x for x in api_only['programs']['ypp_entry']['requirements'] if x['metric'] == 'shorts_views_90d')
        self.assertIsNone(r['current'], 'an API-only threshold figure is not shown while estimates are off')
        self.assertEqual(api_only['programs']['ypp_entry']['assessment']['status'], 'insufficient_data')

    def test_forecasts_are_off_by_default(self):
        f = M.forecast(100.0, 200.0, [(TODAY - timedelta(days=20), 80.0), (TODAY, 100.0)], TODAY, 14)
        self.assertIsNone(f['estimated_date'])
        self.assertIn('switched off', f['reason'])


if __name__ == '__main__':
    unittest.main()
