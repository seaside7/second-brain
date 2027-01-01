"""Cost ledger rules for the Content Tracker: research excluded, free quota separate, verified billing separate,
series grouping, approved budgets from the latest approved job, stale data flagged."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'dashboard'))
import cost_ledger as CL  # noqa: E402

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


def usage(i, episode, stage, provider, cost, created='2027-01-01T09:00:00+00:00', units='{}', job=None):
    return {'id': i, 'episode': episode, 'stage': stage, 'provider': provider, 'cost_idr': cost,
            'created_at': created, 'units_json': units, 'job_id': job, 'model': 'm', 'kind': 'actual'}


def job(i, episode, state, cap):
    return {'id': i, 'episode_code': episode, 'state': state, 'budget_cap_idr': cap}


def build(usage_rows, jobs, billing=(), pubs=None, live=None, db_updated_at='2027-01-01T11:30:00+00:00'):
    return CL.build(usage_rows, jobs, list(billing), pubs or {}, live or {}, {'MAX_MONTHLY_BUDGET_IDR': 1500000},
                    16500.0, now=NOW, db_updated_at=db_updated_at)


class ResearchExcluded(unittest.TestCase):
    def test_research_stages_never_enter_production_totals(self):
        rows = [usage(1, 'EP001', 'research_web', 'openai-web-search', 5000),
                usage(2, 'EP001', 'image', 'higgsfield', 330)]
        d = build(rows, [job(5, 'EP001', 'VIDEO_APPROVAL_PENDING', 30000)])
        ep1 = [s for s in d['series'] if s['series'] == 'EP001'][0]
        self.assertEqual(ep1['production_estimated_idr'], 330)
        self.assertEqual(ep1['research_excluded_idr'], 5000)
        self.assertEqual(d['overview']['research_excluded_idr'], 5000)
        self.assertEqual(d['overview']['production_estimated_idr'], 330)

    def test_research_excluded_from_monthly_spend(self):
        rows = [usage(1, 'EP001', 'script_qa', 'deepseek', 1000), usage(2, 'EP001', 'image', 'higgsfield', 330)]
        d = build(rows, [job(5, 'EP001', 'PREVIEWS_DELIVERED', 30000)])
        self.assertEqual(d['month_estimated_idr'], 330)


class FreeQuota(unittest.TestCase):
    def test_first_million_chars_are_free_and_tracked_gross(self):
        rows = [usage(1, 'EP003-LF', 'tts_preview', 'google-tts', 10.0, units='{"characters": 600000}', job=9),
                usage(2, 'EP003-LF', 'tts_preview', 'google-tts', 10.0, units='{"characters": 600000}', job=9)]
        d = build(rows, [job(9, 'EP003-LF', 'GENERATING_ASSETS', 40260)])
        s = d['series'][0]
        self.assertEqual(s['free_quota_chars'], 1_000_000)
        # the second call straddles the free tier: 400,000 free, 200,000 billable
        self.assertAlmostEqual(s['free_quota_gross_idr'], 10.0 + 10.0 * 400000 / 600000, places=2)
        self.assertAlmostEqual(s['production_estimated_idr'], 10.0 * 200000 / 600000, places=2)

    def test_free_month_does_not_carry_into_next_month(self):
        rows = [usage(1, 'EP003-LF', 'tts', 'google-tts', 30.0, created='2026-12-31T10:00:00+00:00',
                      units='{"characters": 900000}'),
                usage(2, 'EP003-LF', 'tts', 'google-tts', 30.0, created='2027-01-01T10:00:00+00:00',
                      units='{"characters": 200000}')]
        d = build(rows, [job(9, 'EP003-LF', 'GENERATING_ASSETS', 40260)])
        self.assertEqual(d['series'][0]['free_quota_chars'], 900_000 + 200_000)


class VerifiedBilling(unittest.TestCase):
    def test_billing_is_not_added_to_production_cost(self):
        billing = [{'provider': 'higgsfield', 'kind': 'net_usage_usd', 'amount_usd': 12.84, 'as_of': '2027-01-01',
                    'source': 'owner', 'note': ''},
                   {'provider': 'higgsfield', 'kind': 'balance_usd', 'amount_usd': 7.16, 'as_of': '2027-01-01',
                    'source': 'owner', 'note': ''}]
        d = build([usage(1, 'EP002', 'image', 'higgsfield', 330)], [job(8, 'EP002', 'APPROVED_FOR_PUBLICATION', 30000)],
                  billing)
        self.assertEqual(d['overview']['production_estimated_idr'], 330)
        self.assertEqual(d['overview']['actual_billed_verified_idr'], round(12.84 * 16500, 2))
        hig = d['billing'][0]
        self.assertEqual(hig['balance_usd'], 7.16)          # shown as a balance, not an expense
        self.assertIsNone(d['series'][0]['actual_billed_idr'])   # never shown as zero per episode

    def test_no_billing_means_no_verified_figure_not_zero(self):
        d = build([usage(1, 'EP002', 'image', 'higgsfield', 330)], [job(8, 'EP002', 'APPROVED_FOR_PUBLICATION', 30000)])
        self.assertEqual(d['billing'], [])
        self.assertEqual(d['overview']['actual_billed_verified_idr'], 0)  # total of verified entries (none)


class SeriesAndBudgets(unittest.TestCase):
    def test_ep003_units_group_under_one_series_with_both_languages(self):
        jobs = [job(9, 'EP003-LF', 'GENERATING_ASSETS', 40260), job(10, 'EP003-S01', 'GENERATING_ASSETS', 9075),
                job(11, 'EP003-S02', 'GENERATING_ASSETS', 8910), job(12, 'EP003-S03', 'GENERATING_ASSETS', 8910)]
        d = build([usage(1, 'EP003-LF', 'image', 'higgsfield', 330, job=9)], jobs)
        ep3 = [s for s in d['series'] if s['series'] == 'EP003']
        self.assertEqual(len(ep3), 1)
        self.assertEqual(ep3[0]['videos_total'], 8)              # four units x EN and ID
        self.assertEqual(ep3[0]['approved_budget_idr'], 40260 + 9075 + 8910 + 8910)

    def test_budget_comes_from_latest_approved_job_not_cancelled_research_attempts(self):
        jobs = [job(1, 'EP001', 'CANCELLED', 75000), job(2, 'EP001', 'CANCELLED', 75000),
                job(5, 'EP001', 'PREVIEWS_DELIVERED', 30000), job(6, 'EP001', 'VIDEO_APPROVAL_PENDING', 30000)]
        d = build([], jobs)
        ep1 = [s for s in d['series'] if s['series'] == 'EP001'][0]
        self.assertEqual(ep1['approved_budget_idr'], 30000)
        self.assertEqual(ep1['status'], 'Gate 2 preview ready')

    def test_status_uses_latest_job_of_each_unit(self):
        jobs = [job(7, 'EP002', 'IMPORTED', 30000), job(8, 'EP002', 'APPROVED_FOR_PUBLICATION', 30000)]
        d = build([], jobs)
        ep2 = [s for s in d['series'] if s['series'] == 'EP002'][0]
        self.assertEqual(ep2['status'], 'Approved, not published')
        self.assertEqual(ep2['approved_budget_idr'], 30000)

    def test_unit_without_approved_job_marks_budget_incomplete_not_zero(self):
        jobs = [job(9, 'EP003-LF', 'GENERATING_ASSETS', 40260), job(10, 'EP003-S01', 'STORYBOARDED', 9075)]
        d = build([], jobs)
        ep3 = [s for s in d['series'] if s['series'] == 'EP003'][0]
        self.assertTrue(ep3['budget_incomplete'])
        self.assertIsNone(ep3['remaining_budget_idr'])

    def test_cost_per_finished_video_is_none_without_finished_videos(self):
        d = build([usage(1, 'EP003-LF', 'image', 'higgsfield', 330, job=9)], [job(9, 'EP003-LF', 'GENERATING_ASSETS', 40260)])
        self.assertIsNone(d['series'][0]['cost_per_finished_video_idr'])


class RevenueAndStale(unittest.TestCase):
    def test_revenue_is_not_recorded_rather_than_zero(self):
        d = build([], [job(8, 'EP002', 'APPROVED_FOR_PUBLICATION', 30000)])
        self.assertEqual(d['overview']['revenue']['status'], 'not recorded')
        self.assertIsNone(d['overview']['revenue']['idr'])
        self.assertIsNone(d['series'][0]['revenue']['idr'])

    def test_old_snapshot_is_marked_stale_with_wib_time(self):
        d = build([], [], db_updated_at='2027-01-01T05:00:00+00:00')
        self.assertTrue(d['snapshot']['stale'])
        self.assertEqual(d['snapshot']['synced_at_wib'], '2027-01-01 12:00 WIB')

    def test_recent_snapshot_is_current(self):
        d = build([], [], db_updated_at='2027-01-01T11:30:00+00:00')
        self.assertFalse(d['snapshot']['stale'])

    def test_missing_snapshot_time_is_stale_not_zero(self):
        d = build([], [], db_updated_at=None)
        self.assertTrue(d['snapshot']['stale'])
        self.assertIsNone(d['snapshot']['synced_at_wib'])


class Unassigned(unittest.TestCase):
    def test_unlinked_usage_is_kept_for_audit_and_not_counted_as_videos(self):
        d = build([usage(1, 'Unassigned', 'image', 'higgsfield', 100)], [])
        un = [s for s in d['series'] if s['series'] == 'Unassigned']
        self.assertEqual(un[0]['videos_total'], 0)
        self.assertEqual(un[0]['status'], 'Not linked to an episode (audit only)')


if __name__ == '__main__':
    unittest.main()


class UnreconciledGap(unittest.TestCase):
    def test_provider_gap_is_reported_once_and_never_added_to_production(self):
        billing = [{'provider': 'higgsfield', 'kind': 'net_usage_usd', 'amount_usd': 12.84, 'as_of': '2027-01-01',
                    'source': 'owner', 'note': ''}]
        d = build([usage(1, 'EP002', 'image', 'higgsfield', 330)], [job(8, 'EP002', 'APPROVED_FOR_PUBLICATION', 30000)],
                  billing)
        hig = d['billing'][0]
        self.assertEqual(hig['ledger_estimate_idr'], 330)
        self.assertEqual(hig['unreconciled_idr'], round(12.84 * 16500 - 330, 2))
        self.assertEqual(d['overview']['unreconciled_idr'], hig['unreconciled_idr'])
        self.assertEqual(d['overview']['production_estimated_idr'], 330)   # the gap is not added to production
        self.assertEqual(d['series'][0]['production_estimated_idr'], 330)  # nor distributed to episodes
