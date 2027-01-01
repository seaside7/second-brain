"""Shot model, semantic check, framing and reuse gates. Pure logic: no network, no paid calls, no FFmpeg."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import asset_catalog as AC  # noqa: E402
import episode_shots as SH  # noqa: E402

NARR_EN = [
    'The Antikythera mechanism was found in a shipwreck off a Greek island.',
    'Bronze gears tracked the movement of the sun and moon.',
    'Some scholars say it predicted eclipses.',
]


def shot(id_, paras, cut_in=0.0, cut_out=1.0, **kw):
    base = {'id': id_, 'paras': paras, 'cut_in': cut_in, 'cut_out': cut_out, 'type': 'image',
            'subject': 'bronze gears', 'action': 'turning slowly', 'scene': 'bronze gears turning slowly'}
    base.update(kw)
    return base


class ShotBounds(unittest.TestCase):
    def test_contiguous_shots_cover_narration(self):
        shots = [shot('a', [0]), shot('b', [1, 2])]
        self.assertEqual(SH.shot_bounds(shots, 3), [(0.0, 1.0), (1.0, 3.0)])

    def test_gap_is_rejected(self):
        shots = [shot('a', [0], cut_out=0.5), shot('b', [1, 2])]
        with self.assertRaises(SH.ShotError):
            SH.shot_bounds(shots, 3)

    def test_overlap_is_rejected(self):
        shots = [shot('a', [0, 1]), shot('b', [1, 2])]
        with self.assertRaises(SH.ShotError):
            SH.shot_bounds(shots, 3)

    def test_non_consecutive_paragraphs_are_rejected(self):
        with self.assertRaises(SH.ShotError):
            SH.shot_bounds([shot('a', [0, 2]), shot('b', [1])], 3)

    def test_short_coverage_is_rejected(self):
        with self.assertRaises(SH.ShotError):
            SH.shot_bounds([shot('a', [0]), shot('b', [1])], 3)

    def test_cut_inside_a_paragraph_is_allowed(self):
        shots = [shot('a', [0], cut_out=0.5), shot('b', [0, 1, 2], cut_in=0.5)]
        self.assertEqual(SH.shot_bounds(shots, 3)[0][1], 0.5)


class Timeline(unittest.TestCase):
    SPANS = [(0.5, 3.0), (3.6, 6.0), (7.0, 9.0)]

    def test_beat_plan_matches_the_approved_beat_timing(self):
        # beats before this change started at the first paragraph's speech start; the shot timeline must agree
        plan = {'beats': [{'beat': 1, 'paras': [0, 1], 'type': 'image', 'prompt': 'p', 'scene': 's'},
                          {'beat': 2, 'paras': [2], 'type': 'image', 'prompt': 'p', 'scene': 's'}]}
        timeline = SH.shot_timeline(SH.shots_of(plan), self.SPANS, 10.0)
        self.assertEqual(timeline, [(0.0, 7.0), (7.0, 10.0)])

    def test_cut_inside_paragraph_is_linear_in_speech(self):
        shots = [shot('a', [0], cut_out=0.5), shot('b', [0, 1, 2], cut_in=0.5)]
        timeline = SH.shot_timeline(shots, self.SPANS, 10.0)
        self.assertAlmostEqual(timeline[0][1], 0.5 + 0.5 * (3.0 - 0.5))
        self.assertEqual(timeline[1][0], timeline[0][1])

    def test_shots_inherit_the_plan_format(self):
        plan = {'format': {'aspect': '16:9'}, 'shots': [shot('a', [0, 1, 2])]}
        self.assertEqual(SH.shots_of(plan)[0]['aspect'], '16:9')
        self.assertEqual(SH.shots_of(plan)[0]['key'], 'a')


class SemanticCheck(unittest.TestCase):
    def test_related_concrete_shot_passes(self):
        shots = [shot('a', [1], subject='bronze gears', action='gears turning slowly', scene='')]
        self.assertEqual(SH.semantic_check(shots, NARR_EN), [])

    def test_missing_subject_fails(self):
        problems = SH.semantic_check([shot('a', [1], subject='', action='turning')], NARR_EN)
        self.assertIn('missing subject', [p['issue'] for p in problems])

    def test_generic_placeholder_action_fails(self):
        problems = SH.semantic_check([shot('a', [1], subject='scene', action='generic related visual', scene='')], NARR_EN)
        self.assertIn('generic placeholder action', [p['issue'] for p in problems])

    def test_unrelated_shot_fails_even_if_concrete(self):
        problems = SH.semantic_check([shot('a', [1], subject='mountain lake', action='sunset reflections', scene='')], NARR_EN)
        self.assertIn('shot does not show what it narrates (no shared content words)', [p['issue'] for p in problems])

    def test_reconstruction_needs_a_label(self):
        problems = SH.semantic_check([shot('a', [1], evidence='reconstruction', label=None)], NARR_EN)
        self.assertIn('reconstruction shot needs an on-screen label', [p['issue'] for p in problems])

    def test_unknown_type_fails(self):
        problems = SH.semantic_check([shot('a', [1], type='video')], NARR_EN)
        self.assertTrue(any('unknown type' in p['issue'] for p in problems))


class Framing(unittest.TestCase):
    def test_916_window_from_1080p_169_is_about_a_third_of_the_width(self):
        win = AC.crop_window(1920, 1080, '9:16')
        self.assertAlmostEqual(win['width_frac'], (1080 * 9 / 16) / 1920, places=4)
        self.assertAlmostEqual(win['x0'], (1920 - win['w']) / 2)

    def test_same_aspect_window_is_the_whole_frame(self):
        self.assertAlmostEqual(AC.crop_window(1920, 1080, '16:9')['width_frac'], 1.0)

    def test_subject_too_wide_for_the_crop_is_rejected(self):
        check = AC.framing_check(1920, 1080, '9:16', (0.1, 0.2, 0.9, 0.8))
        self.assertFalse(check['ok'])
        self.assertIn('wider', check['reason'])

    def test_centred_subject_fits_a_static_crop(self):
        check = AC.framing_check(1920, 1080, '9:16', (0.46, 0.3, 0.54, 0.7))
        self.assertTrue(check['ok'])
        self.assertTrue(check['static'])

    def test_off_centre_subject_needs_a_pan(self):
        check = AC.framing_check(1920, 1080, '9:16', (0.05, 0.3, 0.12, 0.7))
        self.assertTrue(check['ok'])
        self.assertFalse(check['static'])

    def test_missing_subject_box_is_never_reused_across_formats(self):
        check = AC.framing_check(1920, 1080, '9:16', None)
        self.assertFalse(check['ok'])

    def test_bad_subject_box_is_an_error(self):
        with self.assertRaises(AC.CatalogError):
            AC.framing_check(1920, 1080, '9:16', (0.5, 0.2, 0.4, 0.8))


class Reuse(unittest.TestCase):
    def setUp(self):
        self.shot = {'type': 'image', 'subject_box': (0.46, 0.3, 0.54, 0.7)}
        self.asset = {'type': 'image', 'aspect': '16:9', 'width': 1920, 'height': 1080, 'relevance': 90}

    def test_unjudged_asset_is_never_reused(self):
        ok, why = AC.reuse_decision(self.shot, {**self.asset, 'relevance': None}, '9:16')
        self.assertFalse(ok)
        self.assertIn('no judge score', why)

    def test_low_relevance_is_not_reused(self):
        ok, _ = AC.reuse_decision(self.shot, {**self.asset, 'relevance': 79}, '9:16')
        self.assertFalse(ok)

    def test_relevant_centred_asset_is_reused_across_formats(self):
        ok, _ = AC.reuse_decision(self.shot, self.asset, '9:16')
        self.assertTrue(ok)

    def test_same_aspect_needs_no_framing(self):
        ok, why = AC.reuse_decision({'type': 'image'}, {**self.asset, 'aspect': '9:16'}, '9:16')
        self.assertTrue(ok)
        self.assertEqual(why, 'same aspect')

    def test_type_mismatch_is_not_reused(self):
        ok, _ = AC.reuse_decision({'type': 'animation', 'subject_box': (0.46, 0.3, 0.54, 0.7)}, self.asset, '9:16')
        self.assertFalse(ok)

    def test_candidates_sorted_by_relevance_and_filtered(self):
        cat = {'assets': [{**self.asset, 'id': 'a', 'relevance': 85}, {**self.asset, 'id': 'b', 'relevance': 95},
                          {**self.asset, 'id': 'c', 'relevance': 60}]}
        got = AC.candidates(cat, self.shot, '9:16')
        self.assertEqual([a['id'] for a in got], ['b', 'a'])


class CatalogFile(unittest.TestCase):
    def test_register_judge_save_and_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / AC.CATALOG_NAME
            cat = AC.load(path)
            AC.register(cat, asset_id='ep003-s01', path='x.png', type_='image', aspect='16:9', width=1920, height=1080,
                        subject_box=(0.4, 0.3, 0.6, 0.7), episode='EP003', shot='s01')
            with self.assertRaises(AC.CatalogError):
                AC.register(cat, asset_id='ep003-s01', path='y.png', type_='image', aspect='16:9', width=1, height=1)
            AC.record_relevance(cat, 'ep003-s01', 88, requirement='gears')
            AC.save(path, cat)
            again = AC.load(path)
            self.assertEqual(again['assets'][0]['relevance'], 88)
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['assets'][0]['judged_for'], 'gears')

    def test_judging_an_unknown_asset_is_an_error(self):
        with self.assertRaises(AC.CatalogError):
            AC.record_relevance({'assets': []}, 'nope', 90, requirement='x')


if __name__ == '__main__':
    unittest.main()
