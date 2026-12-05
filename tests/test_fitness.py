"""Fitness module: rolling rotation, recovery, double progression, reports.

Run with:  python -m unittest tests.test_fitness -v
"""
from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

_SKILL = Path(__file__).resolve().parent.parent / '.agent' / 'skills' / 'fitness' / 'scripts'
if str(_SKILL) not in sys.path:
    sys.path.insert(0, str(_SKILL))

from fitness import db, progression, schedule, service, workouts  # noqa: E402


def monday_on_or_after(d: date) -> date:
    return d + timedelta(days=(7 - d.weekday()) % 7)


MON = monday_on_or_after(date(2026, 11, 23))


def at(d: date, hh: int = 11, mm: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, hh, mm)


def day(n: int) -> date:
    return MON + timedelta(days=n)


def do_full_workout(conn, now: datetime, weight_for=lambda ex: 20.0, reps_for=lambda ex, i: ex['rep_min']):
    """Start today's workout, log every set, finish."""
    schedule.sync(conn, now)
    today = conn.execute('SELECT * FROM workouts WHERE date=?', (now.date().isoformat(),)).fetchone()
    workouts.start_workout(conn, today['id'], now)
    w = workouts.get_workout(conn, today['id'])
    for ex in w['exercises']:
        for i, s in enumerate(ex['sets']):
            workouts.update_set(conn, s['id'], {'weight_kg': weight_for(ex), 'reps': reps_for(ex, i), 'completed': True})
    return workouts.finish_workout(conn, today['id'], now=now + timedelta(minutes=60))


class TestRotation(unittest.TestCase):

    def setUp(self):
        self.conn = db.connect(':memory:')

    def codes(self, start: int, n: int, now: datetime):
        return [(u['label'], u['code']) for u in schedule.project(self.conn, n, now)]

    def test_seed_defaults(self):
        c = self.conn
        self.assertEqual(db.get_setting(c, 'rotation'), ['push', 'pull', 'legs', 'upper', 'lower'])
        self.assertEqual(len(db.template_by_code(c, 'push')['exercises']), 6)
        self.assertEqual(len(db.template_by_code(c, 'upper')['exercises']), 7)
        base = c.execute('SELECT * FROM body_scans WHERE is_baseline=1').fetchone()
        self.assertEqual((base['weight_kg'], base['smm_kg'], base['bf_pct'], base['visceral_area_cm2']),
                         (76.5, 37.4, 12.6, 57))
        self.assertEqual(db.get_setting(c, 'schedule')['training_days'], [0, 1, 2, 3, 4])

    def test_spec_example_skip_shifts_rotation(self):
        c = self.conn
        # Monday: Push completed
        r = do_full_workout(c, at(day(0)))
        self.assertEqual(r['status'], 'completed')
        self.assertEqual(schedule.next_code(c), 'pull')
        # Tuesday: Pull skipped
        now = at(day(1), 10)
        schedule.sync(c, now)
        row = c.execute('SELECT * FROM workouts WHERE date=?', (day(1).isoformat(),)).fetchone()
        self.assertEqual(row['template_code'], 'pull')
        out = schedule.skip(c, row['id'], 'tired', now)
        self.assertIn('Pull', out['explanation'])
        self.assertIn('Wed', out['explanation'])
        self.assertEqual(schedule.next_code(c), 'pull')           # deferred workout preserved
        # Wednesday Pull, Thursday Legs, Friday Upper
        for n, code in ((2, 'pull'), (3, 'legs'), (4, 'upper')):
            now = at(day(n))
            schedule.sync(c, now)
            row = c.execute('SELECT * FROM workouts WHERE date=?', (day(n).isoformat(),)).fetchone()
            self.assertEqual(row['template_code'], code, f'day {n}')
            self.assertEqual(do_full_workout(c, now)['status'], 'completed')
        # weekend has no workout, next Monday is Lower Body
        sat = at(day(5))
        schedule.sync(c, sat)
        self.assertIsNone(c.execute('SELECT 1 FROM workouts WHERE date=?', (day(5).isoformat(),)).fetchone())
        nxt = at(day(7), 9)
        schedule.sync(c, nxt)
        row = c.execute('SELECT * FROM workouts WHERE date=?', (day(7).isoformat(),)).fetchone()
        self.assertEqual(row['template_code'], 'lower')
        # history preserved: the skipped Tuesday record still exists
        self.assertEqual(c.execute('SELECT status FROM workouts WHERE date=?', (day(1).isoformat(),)).fetchone()[0], 'skipped')

    def test_default_rotation_has_no_recovery_conflict(self):
        c = self.conn
        do_full_workout(c, at(day(0)))
        up = schedule.project(c, 8, at(day(1), 9))
        self.assertTrue(all(not u['conflicts'] for u in up), [(u['label'], u['conflicts']) for u in up])

    def test_missed_days_are_recorded_individually_not_combined(self):
        c = self.conn
        schedule.sync(c, at(day(0), 9))
        schedule.sync(c, at(day(3), 9))          # app not opened Mon..Wed
        rows = c.execute("SELECT date, status, template_code FROM workouts ORDER BY date").fetchall()
        self.assertEqual([r['status'] for r in rows], ['skipped', 'skipped', 'skipped', 'scheduled'])
        self.assertEqual({r['template_code'] for r in rows}, {'push'})   # still pending, never advanced
        self.assertEqual(schedule.next_code(c), 'push')

    def test_unstarted_session_becomes_skipped_next_day(self):
        c = self.conn
        schedule.sync(c, at(day(0), 9))
        schedule.sync(c, at(day(1), 9))
        self.assertEqual(c.execute('SELECT status FROM workouts WHERE date=?', (day(0).isoformat(),)).fetchone()[0], 'skipped')

    def test_manual_override_keeps_pending_workout(self):
        c = self.conn
        now = at(day(0), 9)
        schedule.sync(c, now)
        row = c.execute('SELECT id FROM workouts WHERE date=?', (day(0).isoformat(),)).fetchone()
        schedule.change_template(c, row['id'], 'legs', now)
        self.assertEqual(do_full_workout(c, at(day(0)))['status'], 'completed')
        self.assertEqual(schedule.next_code(c), 'push')           # Push still pending

    def test_weekend_only_on_request(self):
        c = self.conn
        sat = day(5)
        out = schedule.add_workout(c, sat.isoformat(), 'pull', at(day(4), 9))
        self.assertIn('weekend', out['explanation'])
        self.assertEqual(c.execute('SELECT origin FROM workouts WHERE date=?', (sat.isoformat(),)).fetchone()[0], 'manual')

    def test_reschedule_preserves_original_record(self):
        c = self.conn
        now = at(day(0), 9)
        schedule.sync(c, now)
        row = c.execute('SELECT id FROM workouts WHERE date=?', (day(0).isoformat(),)).fetchone()
        schedule.reschedule(c, row['id'], day(2).isoformat(), None, now)
        old = c.execute('SELECT * FROM workouts WHERE id=?', (row['id'],)).fetchone()
        self.assertEqual((old['status'], old['rescheduled_to']), ('skipped', day(2).isoformat()))
        new = c.execute('SELECT * FROM workouts WHERE date=?', (day(2).isoformat(),)).fetchone()
        self.assertEqual((new['template_code'], new['origin']), ('push', 'rescheduled'))
        self.assertEqual(schedule.next_code(c), 'push')

    def test_recovery_conflict_suggests_alternative(self):
        c = self.conn
        now = at(day(0))
        schedule.sync(c, now)
        row = c.execute('SELECT id FROM workouts WHERE date=?', (day(0).isoformat(),)).fetchone()
        schedule.change_template(c, row['id'], 'legs', now)
        do_full_workout(c, now)
        # Lower Body the very next morning trains quads/hamstrings/glutes again
        nxt = at(day(1), 11)
        conflicts = schedule.recovery_check(c, 'lower', nxt)
        self.assertTrue(conflicts)
        alt = schedule.alternative_for(c, 'lower', nxt)
        self.assertEqual(alt['type'], 'workout')
        self.assertFalse(schedule.recovery_check(c, alt['code'], nxt))

    def test_partial_under_threshold_does_not_advance(self):
        c = self.conn
        now = at(day(0))
        schedule.sync(c, now)
        row = c.execute('SELECT id FROM workouts WHERE date=?', (day(0).isoformat(),)).fetchone()
        workouts.start_workout(c, row['id'], now)
        w = workouts.get_workout(c, row['id'])
        s = w['exercises'][0]['sets'][0]
        workouts.update_set(c, s['id'], {'weight_kg': 60, 'reps': 5, 'completed': True})
        out = workouts.finish_workout(c, row['id'], now=now + timedelta(minutes=20))
        self.assertEqual(out['status'], 'partial')
        self.assertEqual(schedule.next_code(c), 'push')
        self.assertIn('stays pending', out['explanation'])


class TestConcurrentFirstUse(unittest.TestCase):
    """The Fitness tab fires several requests at once on a brand-new database."""

    def test_parallel_first_connections_do_not_fail_or_double_seed(self):
        import tempfile
        import threading
        path = str(Path(tempfile.mkdtemp()) / 'fresh.db')
        errors, barrier = [], threading.Barrier(8)

        def worker():
            try:
                barrier.wait()
                c = db.connect(path)
                c.execute('SELECT COUNT(*) FROM exercises').fetchone()
                c.close()
            except Exception as exc:     # noqa: BLE001
                errors.append(repr(exc))

        threads = [threading.Thread(target=worker) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        c = db.connect(path)
        self.assertEqual(c.execute('SELECT COUNT(*) FROM body_scans WHERE is_baseline=1').fetchone()[0], 1)
        self.assertEqual(c.execute('SELECT COUNT(*) FROM templates').fetchone()[0], 5)
        c.close()


class TestProgression(unittest.TestCase):

    def S(self, w, reps, rir=None, tech=None, pain=0):
        return {'date': '2026-11-01', 'target_sets': 3, 'rep_min': 5, 'rep_max': 8, 'technique_ok': tech, 'pain': pain,
                'sets': [{'weight': w, 'reps': r, 'rir': rir, 'side': 'both', 'set_no': i + 1} for i, r in enumerate(reps)]}

    def sug(self, sessions, lo=5, hi=8):
        return progression.suggest(sessions, lo, hi, 3, 2.5, 'barbell_total')

    def test_spec_example_table(self):
        self.assertEqual(self.sug([self.S(60, [6, 5, 5])])['action'], progression.INCREASE_REPS)   # maintain weight
        self.assertEqual(self.sug([self.S(60, [6, 5, 5])])['suggested_weight'], 60)
        self.assertEqual(self.sug([self.S(60, [7, 6, 6])])['suggested_weight'], 60)
        r = self.sug([self.S(60, [8, 8, 8])])
        self.assertEqual((r['action'], r['suggested_weight']), (progression.INCREASE_WEIGHT, 62.5))
        self.assertTrue(r['needs_confirmation'])                  # RIR / technique missing
        self.assertEqual(r['weight'], 60)                         # prefill stays until confirmed
        self.assertEqual(self.sug([self.S(62.5, [6, 5, 5])])['suggested_weight'], 62.5)

    def test_confirmed_increase_when_rir_and_technique_known(self):
        r = self.sug([self.S(60, [8, 8, 8], rir=2, tech=1)])
        self.assertEqual((r['action'], r['needs_confirmation'], r['weight']), (progression.INCREASE_WEIGHT, False, 62.5))

    def test_failure_sets_do_not_increase(self):
        r = self.sug([self.S(60, [8, 8, 8], rir=0, tech=1)])
        self.assertEqual(r['action'], progression.MAINTAIN)

    def test_pain_or_poor_technique_blocks_increase(self):
        self.assertEqual(self.sug([self.S(60, [8, 8, 8], rir=2, tech=1, pain=1)])['action'], progression.MAINTAIN)
        self.assertEqual(self.sug([self.S(60, [8, 8, 8], rir=2, tech=0)])['action'], progression.MAINTAIN)

    def test_single_poor_session_never_reduces_weight(self):
        r = self.sug([self.S(60, [4, 4, 3])])
        self.assertEqual((r['action'], r['suggested_weight']), (progression.MAINTAIN, 60))
        self.assertTrue(r['flags'])                                # flagged for review

    def test_repeated_poor_sessions_consider_reducing(self):
        r = self.sug([self.S(60, [4, 4, 3]), self.S(60, [4, 3, 3])])
        self.assertEqual((r['action'], r['suggested_weight']), (progression.CONSIDER_REDUCING, 57.5))

    def test_no_history_is_insufficient(self):
        self.assertEqual(self.sug([])['action'], progression.INSUFFICIENT)

    def test_repeated_decrease_flag(self):
        r = self.sug([self.S(60, [8, 8, 7]), self.S(60, [7, 7, 6]), self.S(60, [6, 6, 5])])
        self.assertTrue(any('dropped' in f for f in r['flags']))

    def test_assisted_progress_reduces_assistance(self):
        s = [{'date': 'd', 'target_sets': 3, 'rep_min': 6, 'rep_max': 10, 'technique_ok': 1, 'pain': 0,
              'sets': [{'weight': 30, 'reps': 10, 'rir': 1, 'side': 'both', 'set_no': i} for i in (1, 2, 3)]}]
        r = progression.suggest(s, 6, 10, 3, 2.5, 'assisted')
        self.assertEqual((r['action'], r['suggested_weight']), (progression.INCREASE_WEIGHT, 27.5))

    def test_prefill_uses_last_session_same_equipment(self):
        c = db.connect(':memory:')
        do_full_workout(c, at(day(0)), weight_for=lambda ex: 40.0, reps_for=lambda ex, i: ex['rep_min'] + 1)
        nxt = at(day(1), 9)
        schedule.sync(c, nxt)
        # Push again on a later day after the rotation wraps is not needed: preview exercises carry history
        plan = workouts.plan_exercises(c, 'push')
        bench = [e for e in plan if e['name'] == 'Barbell Bench Press'][0]
        self.assertEqual(bench['previous']['sets'][0]['weight'], 40.0)
        self.assertEqual(bench['suggestion']['weight'], 40.0)


if __name__ == '__main__':
    unittest.main()
