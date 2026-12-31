"""Generic episode engine: plan validation, estimate rules, and a full local run with a fake provider client.
No network and no paid calls: images, animations and narration are produced locally by FFmpeg."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import config  # noqa: E402
config.load_env()
import artifacts  # noqa: E402
import episode_engine as EE  # noqa: E402
import gate  # noqa: E402
import production as P  # noqa: E402
import providers  # noqa: E402
import render  # noqa: E402
import schema  # noqa: E402
import state_machine as sm  # noqa: E402

NARR = {
    'en': ['Imagine a sea that opens before you and a dry path appears.', 'The wind pushes the water back all night.',
           'Some say a ship could cross such a path, and some say a miracle.', 'So which explanation do you find more plausible?'],
    'id': ['Bayangkan laut terbuka di hadapan Anda dan jalan kering muncul.', 'Angin mendorong air menjauh sepanjang malam.',
           'Ada yang berkata kapal bisa melintas, dan ada yang berkata mukjizat.', 'Menurut Anda, penjelasan mana yang paling masuk akal?'],
}


def make_script():
    return {'episode_code': 'EPTEST', 'working_title': 'Test episode', 'editorial_status': 'READY FOR PRODUCTION',
            'languages': {l: {'narration': list(NARR[l]), 'title': 'Test'} for l in NARR},
            'doc_id': 'doc', 'narration_sha256': 'x'}


def make_plan():
    return {
        'episode': 'EPTEST', 'title': {'en': 'Test', 'id': 'Tes'}, 'voices': {'en': 'en_eleven', 'id': 'id_eleven'},
        'budget': {'job_cap_idr': 30000, 'include_thumbnails': True, 'retake_reserve': False},
        'format': {'aspect': '9:16', 'target_seconds': [10, 60], 'max_seconds': 180},
        'cta': {'text': {'en': 'Share your answer in the comments!', 'id': 'Tulis jawabanmu di komentar!'}, 'seconds': 1.0},
        'beats': [
            {'beat': 1, 'paras': [0], 'type': 'image', 'motion': 'slow push-in', 'scene': 'sea opens',
             'prompt': 'Aerial view of a calm sea at dawn, no people.', 'label': None, 'card': None},
            {'beat': 2, 'paras': [1], 'type': 'animation', 'motion': 'wind on water', 'motion_reason': 'wind is storytelling-critical',
             'scene': 'wind on water', 'prompt': 'Slow wind over shallow water, no people.', 'label': None,
             'card': {'en': "Quran, Taha 20:77", 'id': 'QS Taha 20:77'}},
            {'beat': 3, 'paras': [2], 'type': 'image', 'motion': 'slow pan right', 'scene': 'hypothesis',
             'prompt': 'Wake of a wooden vessel on calm water, no people.',
             'label': {'en': 'Hypothetical comparison', 'id': 'Perbandingan hipotetis'}, 'card': None},
            {'beat': 4, 'paras': [3], 'type': 'image', 'motion': 'slow pull-out', 'scene': 'question',
             'prompt': 'Golden hour sea corridor, no people.', 'label': None, 'card': None},
        ],
        'thumbnails': {'concepts': {
            'A': {'text': {'en': 'TEST?', 'id': 'TES?'}, 'recommended': True, 'prompt': 'Dramatic sea at sunset, no people.'},
            'B': {'text': {'en': 'SHIP?', 'id': 'KAPAL?'}, 'recommended': False, 'prompt': 'Wooden boat on calm sea, no people.'}}},
        'evidence_boundary': {}, 'references': [], 'publishing': 'disabled',
    }


def ffmpeg(args, out):
    render.run(args + [str(out)], out.parent)


class FakeClient:
    """Stands in for the paid providers. Outputs are generated locally with FFmpeg; no network, no cost."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.kind = {}
        self.calls = {'image': 0, 'video': 0, 'tts': 0}

    def higgsfield_estimate(self, endpoint, body):
        return 0.05 if 'duration' not in body else 0.4

    def higgsfield_submit(self, endpoint, body, idempotency_key):
        self.calls['video' if 'duration' in body else 'image'] += 1
        key = f'job{len(self.kind)}'
        self.kind[key] = 'video' if 'duration' in body else 'image'
        if self.kind[key] == 'video':
            out = self.tmp / f'{key}.mp4'
            ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=size=540x960:rate=30', '-t', '2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p'], out)
        else:
            out = self.tmp / f'{key}.png'
            ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=size=675x1200', '-frames:v', '1'], out)
        return {'status_url': str(out), 'request_id': key}

    def higgsfield_wait(self, status_url, timeout_s=900):
        p = Path(status_url)
        return {'video': {'url': str(p)}} if p.suffix == '.mp4' else {'images': [{'url': str(p)}]}

    def download(self, url, timeout=300):
        return Path(url).read_bytes()

    def elevenlabs_tts(self, text, voice_id, *, previous_text='', next_text=''):
        self.calls['tts'] += 1
        dur = max(1.2, len(text.split()) / 2.6)
        out = self.tmp / f'tts{self.calls["tts"]}.mp3'
        ffmpeg(['-f', 'lavfi', '-i', f'sine=frequency=220:duration={dur:.2f}', '-c:a', 'libmp3lame', '-b:a', '64k'], out)
        return out.read_bytes(), len(text)


class PlanRules(unittest.TestCase):
    def test_coverage_and_motion_rules(self):
        self.assertEqual(EE.check_plan(make_plan(), make_script()), [])
        bad = make_plan()
        bad['beats'][1].pop('motion_reason')
        self.assertTrue(any('motion_reason' in p for p in EE.check_plan(bad, make_script())))
        gap = make_plan()
        gap['beats'].pop(1)
        self.assertTrue(any('cover paragraphs' in p for p in EE.check_plan(gap, make_script())))

    def test_retake_reserve_must_stay_off(self):
        p = make_plan()
        p['budget']['retake_reserve'] = True
        self.assertTrue(any('retake' in x for x in EE.check_plan(p, make_script())))

    def test_ep002_plan_is_data_and_valid(self):
        real = json.loads((ROOT / 'episodes' / 'EP002' / 'plan.json').read_text(encoding='utf-8'))
        self.assertEqual(real['episode'], 'EP002')
        self.assertFalse(real['budget']['retake_reserve'])
        self.assertTrue(real['budget']['include_thumbnails'])
        self.assertEqual(real['budget']['job_cap_idr'], 30000)
        self.assertEqual(real['cta']['text']['en'], 'Share your answer in the comments!')
        self.assertEqual(real['cta']['text']['id'], 'Tulis jawabanmu di komentar!')


class FullLocalRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self._env = {k: os.environ.get(k) for k in ('STUDIO_STORAGE_DIR', 'LIBRARY_ENABLED')}
        os.environ['STUDIO_STORAGE_DIR'] = str(self.dir / 'media')
        os.environ['LIBRARY_ENABLED'] = 'false'
        self.conn = schema.open_db(self.dir / 'studio.db')
        self._send = gate.send_telegram
        self._file = providers.telegram_send_file
        gate.send_telegram = lambda text, reply_markup=None: {'sent': True}
        providers.telegram_send_file = lambda *a, **k: {'ok': True}

    def tearDown(self):
        gate.send_telegram = self._send
        providers.telegram_send_file = self._file
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.conn.close()
        self.tmp.cleanup()

    def test_gate1_then_full_run_shared_visuals_and_manifest(self):
        plan, script = make_plan(), make_script()
        plan_dry = EE.gate1(self.conn, plan, script, send=False)
        self.assertTrue(plan_dry['within_cap'])
        self.assertFalse(any('retake' in i['item'].lower() for i in plan_dry['items']))
        job_id = plan_dry['job_id']
        # Gate 1 approved (state machine path, as the Telegram approval would do)
        for st in ('STORYBOARDED', 'COST_APPROVAL_PENDING', 'GENERATING_ASSETS'):
            sm.transition(self.conn, job_id, st, reason='test approval path')
        client = FakeClient(self.dir / 'fake')
        (self.dir / 'fake').mkdir()
        summary = EE.run(self.conn, plan, script, client=client, out=lambda *a, **k: None, send_gate2=False)
        self.last_qa = {l: {'checks': {k: v for k, v in summary['results'][l].items() if k == 'passed'}}  for l in ('en', 'id')}
        d = Path(os.environ['STUDIO_STORAGE_DIR']) / 'EPTEST'
        for tag, lang in (('EN', 'en'), ('ID', 'id')):
            final = d / 'final' / f'EPTEST_{tag}.mp4'
            self.assertTrue(final.exists(), final)
            self.assertLessEqual(render.duration(final), 60)
            self.assertIn('passed', summary['results'][lang])
            print(tag, 'QA passed:', summary['results'][lang]['passed'],
                  [k for k, v in self.last_qa[lang]['checks'].items() if not v] if hasattr(self, 'last_qa') else '')
        # visuals and thumbnails generated once and shared by both languages
        self.assertEqual(client.calls['image'], 3 + 2, 'three image beats plus two thumbnail concepts, no duplicates')
        self.assertEqual(client.calls['video'], 1, 'one paid animation')
        self.assertEqual(client.calls['tts'], 8, 'every paragraph in both languages, once each')
        man = json.loads((d / 'final' / 'EPTEST_manifest.json').read_text(encoding='utf-8'))
        self.assertTrue(man['containsSyntheticMedia'])
        self.assertEqual(man['publishing'], 'disabled')
        self.assertEqual(man['scheduling'], 'disabled')
        st = self.conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
        self.assertEqual(st, 'VIDEO_APPROVAL_PENDING')

    def test_run_refuses_without_gate1_approval(self):
        plan, script = make_plan(), make_script()
        EE.gate1(self.conn, plan, script, send=False)
        with self.assertRaises(EE.EngineError):
            EE.run(self.conn, plan, script, client=FakeClient(self.dir), out=lambda *a, **k: None, send_gate2=False)


if __name__ == '__main__':
    unittest.main()
