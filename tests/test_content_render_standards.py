"""AI Content Studio - rendering standards regression tests (EDITORIAL_RULES 21-25).

Pure-logic tests run everywhere. The two FFmpeg tests render short clips (no network, no paid calls).
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'))

import config  # noqa: E402
config.load_env()
import render as R  # noqa: E402
import visual_qa as VQ  # noqa: E402


class SubtitleRules(unittest.TestCase):
    TEXT = ('Solomon was said to command the wind, and a flying machine that carried his court across the desert '
            'in a single morning, according to a later tradition.')

    def test_lines_are_short_and_words_are_kept_in_order(self):
        lines = R.subtitle_lines(self.TEXT)
        self.assertTrue(all(len(x) <= R.LINE_CHARS for x in lines), lines)
        self.assertEqual(' '.join(lines).split(), self.TEXT.split())

    def test_each_event_has_at_most_two_lines(self):
        for ev in R.subtitle_events(self.TEXT):
            self.assertLessEqual(len(ev), R.SUB_LINES)
            self.assertGreaterEqual(len(ev), 1)

    def test_written_ass_has_two_line_events_and_one_layer(self):
        d = Path(tempfile.mkdtemp())
        out = d / 'subs.ass'
        events = R.write_ass([self.TEXT], [(0.0, 8.0)], out)
        body = out.read_text(encoding='utf-8')
        dialogue = [l for l in body.splitlines() if l.startswith('Dialogue:')]
        self.assertEqual(len(dialogue), len(events))
        for line in dialogue:
            text = line.split(',,', 1)[1]
            self.assertLessEqual(text.count('\\N') + 1, R.SUB_LINES, text)
        self.assertEqual(len([l for l in body.splitlines() if l.startswith('Style:')]), 1,
                         'one burned-in subtitle style only')
        for t0, t1, ev in events:
            self.assertGreater(t1, t0)

    def test_srt_uses_the_same_events(self):
        d = Path(tempfile.mkdtemp())
        out = d / 'subs.srt'
        R.write_srt([self.TEXT], [(0.0, 8.0)], out)
        blocks = [b for b in out.read_text(encoding='utf-8').split('\n\n') if b.strip()]
        for b in blocks:
            text_lines = b.splitlines()[2:]
            self.assertLessEqual(len(text_lines), R.SUB_LINES)


class ShortTailMerge(unittest.TestCase):
    def test_no_event_is_shorter_than_the_minimum(self):
        # A short tail is held for the minimum; the time is taken from the longer events of the same paragraph.
        text = 'One two three four five six seven eight nine ten eleven twelve thirteen fourteen. Tail word.'
        spans = [(0.0, 4.0)]
        events = R._event_spans([text], spans)
        for t0, t1, lines in events:
            if len(events) > 1:
                self.assertGreaterEqual(t1 - t0, R.SUB_MIN_S_RULE - 1e-6, (t0, t1, lines))
        self.assertEqual(' '.join(' '.join(l) for _, _, l in events).split(), text.split())


class CrossfadePlan(unittest.TestCase):
    def test_total_length_equals_the_narration_beats(self):
        beats = [3.0, 4.5, 2.2, 5.0]
        lens, offsets = R.xfade_plan(beats)
        # Each xfade removes R.XFADE seconds, so the chain must end exactly at the sum of the beats.
        total = sum(lens) - R.XFADE * (len(beats) - 1)
        self.assertAlmostEqual(total, sum(beats), places=6)

    def test_crossfades_start_on_the_beat_boundaries(self):
        beats = [3.0, 4.5, 2.2]
        _, offsets = R.xfade_plan(beats)
        self.assertEqual([round(o, 6) for o in offsets], [3.0, 7.5])

    def test_single_beat_has_no_crossfade(self):
        lens, offsets = R.xfade_plan([6.0])
        self.assertEqual((lens, offsets), ([6.0], []))


class CameraMoves(unittest.TestCase):
    def test_every_move_builds_a_zoompan_for_the_frame_count(self):
        for style in R.STYLES:
            expr = R.kenburns_expr(90, style)
            self.assertTrue(expr.startswith('zoompan='), style)
            self.assertIn('d=90', expr)

    def test_unknown_move_is_refused(self):
        with self.assertRaises(R.RenderError):
            R.kenburns_expr(30, 'shake')

    def test_moves_rotate_so_neighbours_differ(self):
        self.assertNotEqual(R.style_for(0), R.style_for(1))
        self.assertEqual(R.style_for(0), R.style_for(len(R.STYLES)))


class OverlayRules(unittest.TestCase):
    def test_label_and_fact_form_one_two_line_block(self):
        lines = R.overlay_lines('Illustrative reconstruction', 'SAQQARA BIRD — 2,000 YEARS AGO')
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[1][0], 'SAQQARA BIRD — 2,000 YEARS AGO')
        self.assertLess(lines[0][1], lines[1][1], 'the disclosure is smaller than the fact')
        self.assertEqual(R.overlay_lines(None, None), [])
        self.assertEqual(R.overlay_filters(Path(tempfile.mkdtemp()), 'x'), '')

    def test_layout_flags_overlap_and_ui_zones(self):
        a = {'name': 'label', 't0': 0, 't1': 4, 'x0': 200, 'y0': 200, 'x1': 700, 'y1': 260}
        b = {'name': 'fact', 't0': 1, 't1': 3, 'x0': 200, 'y0': 220, 'x1': 700, 'y1': 280}
        self.assertFalse(VQ.check_layout([a, b])['passed'])
        c = {'name': 'late', 't0': 10, 't1': 12, 'x0': 200, 'y0': 200, 'x1': 700, 'y1': 260}
        self.assertTrue(VQ.check_layout([a, c])['passed'])
        wide = {'name': 'wide', 't0': 0, 't1': 2, 'x0': -20, 'y0': 200, 'x1': 1100, 'y1': 260}
        self.assertFalse(VQ.check_layout([wide])['passed'])
        under_ui = {'name': 'credit', 't0': 0, 't1': 2, 'x0': 300, 'y0': 1600, 'x1': 700, 'y1': 1650}
        self.assertFalse(VQ.check_layout([under_ui])['passed'])
        in_column = {'name': 'side', 't0': 0, 't1': 2, 'x0': 900, 'y0': 1100, 'x1': 1080, 'y1': 1200}
        self.assertFalse(VQ.check_layout([in_column])['passed'])

    def test_subtitles_are_inside_the_safe_band(self):
        self.assertTrue(VQ.SUB_BAND[1] <= VQ.SHORTS_BOTTOM_UI)


class VisualMeasures(unittest.TestCase):
    def test_frozen_hold_over_limit_fails_but_closing_fade_is_allowed(self):
        self.assertFalse(VQ.check_frozen([(10.0, 12.5)], total=60.0)['passed'])
        self.assertTrue(VQ.check_frozen([(59.2, 60.0)], total=60.0)['passed'])

    def test_dip_to_black_between_beats_is_caught(self):
        fps = 30
        luma = [120.0] * (fps * 10)
        for i in range(fps * 4, fps * 4 + 9):          # 0.3 s near-black in the middle
            luma[i] = 2.0
        self.assertFalse(VQ.check_transitions(luma)['passed'])
        clean = [120.0] * (fps * 10)
        self.assertTrue(VQ.check_transitions(clean)['passed'])

    def test_brightness_range(self):
        self.assertTrue(VQ.check_brightness([120.0] * 100)['passed'])
        self.assertFalse(VQ.check_brightness([250.0] * 100)['passed'])
        self.assertFalse(VQ.check_brightness([5.0] * 100)['passed'])

    def test_subtitle_timing_and_lines(self):
        ok = [(0.0, 2.0, ['ONE LINE']), (2.0, 4.0, ['A', 'B'])]
        self.assertTrue(VQ.check_subtitles(ok)['passed'])
        too_many = [(0.0, 2.0, ['a', 'b', 'c'])]
        self.assertFalse(VQ.check_subtitles(too_many)['passed'])
        fast = [(0.0, 0.3, ['x'])]
        self.assertFalse(VQ.check_subtitles(fast)['passed'])

    def test_sync_tolerance(self):
        tl = {'beat_starts': [0.0, 3.0, 7.5]}
        spans = [(0.0, 0.0), (3.0, 6.0), (7.5, 9.0)]
        self.assertTrue(VQ.check_sync(tl, spans)['passed'])
        self.assertFalse(VQ.check_sync({'beat_starts': [0.0, 3.4, 7.5]}, spans)['passed'])


@unittest.skipUnless(R.ffmpeg_bin() and os.path.exists(R.ffmpeg_bin()) or True, 'ffmpeg')
class FfmpegRenderRegression(unittest.TestCase):
    """Real renders of short clips. The animation is shorter than its beat, as in EP001."""

    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.src = cls.dir / 'anim.mp4'
        R.run(['-f', 'lavfi', '-i', 'testsrc2=size=1080x1920:rate=30', '-t', '1.0', '-c:v', 'libx264',
               '-pix_fmt', 'yuv420p', cls.src.name], cls.dir)

    def freezes(self, path):
        return VQ.freeze_spans(path)

    def test_short_animation_is_followed_by_camera_move_not_a_frozen_frame(self):
        out = self.dir / 'beat.mp4'
        R.video_clip(self.src, 4.0, out, style='push')
        self.assertAlmostEqual(R.duration(out), 4.0, delta=0.1)
        holds = [(s, e) for s, e in self.freezes(out) if (e - s) > VQ.MAX_HOLD_S]
        self.assertEqual(holds, [], 'the tail must move')

    def test_detector_catches_the_old_frozen_clone(self):
        out = self.dir / 'old_clone.mp4'
        R.run(['-i', self.src.name, '-vf', 'setpts=1.25*PTS,scale=1080:1920,fps=30,tpad=stop_mode=clone:stop_duration=2.75',
               '-t', '4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', out.name], self.dir)
        holds = [(s, e) for s, e in self.freezes(out) if (e - s) > VQ.MAX_HOLD_S]
        self.assertTrue(holds, 'a cloned last frame must be reported as a freeze')

    def test_still_image_clip_moves(self):
        img = self.dir / 'still.png'
        R.run(['-f', 'lavfi', '-i', 'testsrc2=size=1080x1920', '-frames:v', '1', img.name], self.dir)
        out = self.dir / 'still_move.mp4'
        R.image_clip(img, 3.0, out, style='pan_lr')
        holds = [(s, e) for s, e in self.freezes(out) if (e - s) > VQ.MAX_HOLD_S]
        self.assertEqual(holds, [])


if __name__ == '__main__':
    unittest.main()
