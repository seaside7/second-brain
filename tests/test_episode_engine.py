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
import asset_catalog as AC  # noqa: E402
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


def make_shot_plan(aspect='9:16'):
    """Same episode as make_plan, written as explicit shots (one shot per paragraph, one with a cut inside a paragraph)."""
    plan = make_plan()
    plan['format']['aspect'] = aspect
    plan['shots'] = [
        {'id': 'sea', 'key': 'sea', 'paras': [0], 'cut_in': 0.0, 'cut_out': 1.0, 'type': 'image', 'subject': 'sea opening',
         'action': 'sea parting to reveal a dry path', 'prompt': 'Calm sea parting at dawn, no people.', 'motion': 'slow push-in',
         'subject_box': [0.3, 0.3, 0.7, 0.7], 'label': None, 'card': None},
        {'id': 'wind', 'key': 'wind', 'paras': [1], 'cut_in': 0.0, 'cut_out': 1.0, 'type': 'animation', 'subject': 'wind',
         'action': 'wind pushing water back', 'prompt': 'Slow wind over shallow water, no people.',
         'motion_reason': 'wind is storytelling-critical', 'video_model': 'meta/muse-video-2.0/text-to-video',
         'label': None, 'card': {'en': 'Quran, Taha 20:77', 'id': 'QS Taha 20:77'}},
        {'id': 'ship', 'key': 'ship', 'paras': [2], 'cut_in': 0.0, 'cut_out': 1.0, 'type': 'image', 'subject': 'ship crossing',
         'action': 'a ship could cross such a path', 'prompt': 'Wake of a wooden vessel on calm water, no people.',
         'label': {'en': 'Hypothetical comparison', 'id': 'Perbandingan hipotetis'}, 'card': None},
        {'id': 'question', 'key': 'question', 'paras': [3], 'cut_in': 0.0, 'cut_out': 1.0, 'type': 'image',
         'subject': 'explanation', 'action': 'golden hour corridor for the explanation',
         'prompt': 'Golden hour sea corridor, no people.', 'label': None, 'card': None},
    ]
    del plan['beats']
    return plan


class ShotPlanRules(unittest.TestCase):
    def test_valid_shot_plan_passes_coverage_and_semantics(self):
        self.assertEqual(EE.check_plan(make_shot_plan(), make_script()), [])

    def test_shot_plan_inherits_16x9_aspect(self):
        plan = make_shot_plan('16:9')
        self.assertTrue(all(s['aspect'] == '16:9' for s in EE.SH.shots_of(plan)))
        self.assertEqual(EE.check_plan(plan, make_script()), [])

    def test_unrelated_shot_blocks_the_plan(self):
        plan = make_shot_plan()
        plan['shots'][2].update(subject='mountain lake', action='sunset reflections on a lake', label=None)
        problems = EE.check_plan(plan, make_script())
        self.assertTrue(any('ship' in p and 'narrates' in p for p in problems), problems)

    def test_generic_placeholder_blocks_the_plan(self):
        plan = make_shot_plan()
        plan['shots'][3].update(subject='scene', action='generic related visual')
        self.assertTrue(any('generic placeholder' in p for p in EE.check_plan(plan, make_script())))

    def test_shot_gap_blocks_the_plan(self):
        plan = make_shot_plan()
        plan['shots'][1]['paras'] = [1]
        plan['shots'][1]['cut_out'] = 0.5
        self.assertTrue(any('shots:' in p for p in EE.check_plan(plan, make_script())))

    def test_beat_plans_skip_the_semantic_gate(self):
        # the approved EP002 beats carry scene text only; their semantic check stays off so the approval still holds
        self.assertEqual(EE.check_plan(make_plan(), make_script()), [])


class ReuseAndBudget(unittest.TestCase):
    """Offline rules: no judge call before approval, reuse only when geometry and relevance pass, series cap."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self._env = {k: os.environ.get(k) for k in ('STUDIO_STORAGE_DIR', 'LIBRARY_ENABLED')}
        os.environ['STUDIO_STORAGE_DIR'] = str(self.dir / 'media')
        os.environ['LIBRARY_ENABLED'] = 'false'
        self.conn = schema.open_db(self.dir / 'studio.db')

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.conn.close()
        self.tmp.cleanup()

    def _source(self, relevance=None, box=(0.36, 0.3, 0.64, 0.7)):
        cat_path = self.dir / 'media' / 'EP003' / 'assets' / 'catalog.json'
        cat = AC.load(cat_path)
        AC.register(cat, asset_id='EP003-LF:lf02', path=str(self.dir / 'lf02.png'), type_='image', aspect='16:9',
                    width=1920, height=1080, subject_box=box, episode='EP003-LF', shot='lf02', description='bronze gears')
        if relevance is not None:
            AC.record_relevance(cat, 'EP003-LF:lf02', relevance, requirement='x')
        AC.save(cat_path, cat)
        (self.dir / 'lf02.png').write_bytes(b'x')
        return cat_path

    def _plan(self):
        plan = make_shot_plan()
        plan['series'] = 'EP003'
        plan['shots'][0].update(key='sh1', reuse_from='EP003-LF:lf02', reuse_source_aspect='16:9',
                                subject_box=[0.36, 0.3, 0.64, 0.7], type='image', subject='bronze gears', action='gears turning')
        plan['shots'][0].pop('motion_reason', None)
        return plan

    def test_no_judge_call_before_approval(self):
        plan, script = self._plan(), make_script()
        self._source()
        real = EE.judge_relevance
        EE.judge_relevance = lambda *a, **k: (_ for _ in ()).throw(AssertionError('judge called before approval'))
        try:
            rows = EE.reuse_report(self.conn, None, plan)
            items = EE.estimate(self.conn, plan, script, rows)
        finally:
            EE.judge_relevance = real
        self.assertTrue(rows[0]['planned'])
        self.assertTrue(any('judge' in i['item'] for i in items))

    def test_reuse_needs_geometry_then_relevance(self):
        plan = self._plan()
        shot = EE.SH.shots_of(plan)[0]
        calls = []

        def judge(module, prompt, system, max_tokens, temperature, timeout):
            calls.append(prompt)
            return True, json.dumps({'relevance': self.score, 'reason': 'test'}), {}
        self.score = 91
        self._source()
        path, why = EE.try_reuse(self.conn, plan, make_script(), shot, None, judge_executor=judge)
        self.assertEqual(path, self.dir / 'lf02.png')
        self.assertEqual(len(calls), 1)
        # judged once; the score is stored, so a second run makes no new judge call
        path, why = EE.try_reuse(self.conn, plan, make_script(), shot, None, judge_executor=judge)
        self.assertEqual(len(calls), 1)

    def test_low_relevance_falls_back_to_generation(self):
        plan = self._plan()
        shot = EE.SH.shots_of(plan)[0]
        self._source()
        self.score = 60
        judge = lambda *a, **k: (True, json.dumps({'relevance': self.score}), {})
        path, why = EE.try_reuse(self.conn, plan, make_script(), shot, None, judge_executor=judge)
        self.assertIsNone(path)
        self.assertIn('relevance', why)

    def test_wide_subject_never_reused_and_never_judged(self):
        plan = self._plan()
        shot = EE.SH.shots_of(plan)[0]
        shot['subject_box'] = [0.1, 0.3, 0.9, 0.7]
        self._source()
        judge = lambda *a, **k: self.fail('judge must not run when framing fails')
        path, why = EE.try_reuse(self.conn, plan, make_script(), shot, None, judge_executor=judge)
        self.assertIsNone(path)
        self.assertIn('framing', why)

    def test_unknown_source_falls_back(self):
        plan, shot = self._plan(), self._plan()['shots'][0]
        path, why = EE.try_reuse(self.conn, plan, make_script(), shot, None, judge_executor=None)
        self.assertIsNone(path)
        self.assertIn('not generated', why)

    def test_series_cap_is_enforced_on_worst_case(self):
        plan, script = make_plan(), make_script()
        plan['budget'].update(series_cap_idr=80000, retake_reserve_idr=3630, job_cap_idr=30000)
        ok = EE.series_budget(self.conn, [(plan, script)])
        self.assertTrue(ok['within_cap'])
        plan['budget']['series_cap_idr'] = 1000
        self.assertFalse(EE.series_budget(self.conn, [(plan, script)])['within_cap'])


class PerShotModelDB(unittest.TestCase):
    """Database-level: each shot's model and aspect become their own paid asset, cached by key."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self._env = {k: os.environ.get(k) for k in ('STUDIO_STORAGE_DIR', 'LIBRARY_ENABLED')}
        os.environ['STUDIO_STORAGE_DIR'] = str(self.dir / 'media')
        os.environ['LIBRARY_ENABLED'] = 'false'
        self.conn = schema.open_db(self.dir / 'studio.db')

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.conn.close()
        self.tmp.cleanup()

    def test_per_shot_models_are_separate_cached_assets(self):
        plan, script = make_shot_plan('16:9'), make_script()
        job_id = EE.get_or_create_job(self.conn, plan, script)
        client = FakeClient(self.dir / 'fake')
        (self.dir / 'fake').mkdir()
        out = self.dir / 'assets'
        out.mkdir()
        default_img = {'type': 'image', 'key': 'a', 'beat': 'a', 'prompt': 'Calm sea, no people.', 'aspect': '16:9'}
        alt_img = {**default_img, 'key': 'b', 'beat': 'b', 'model': 'meta/alt-image-model'}
        P.higgsfield_asset(self.conn, job_id, default_img, out, client=client)
        P.higgsfield_asset(self.conn, job_id, alt_img, out, client=client)
        self.assertEqual(client.calls['image'], 2)
        # the same shot again is cached: no second paid call
        P.higgsfield_asset(self.conn, job_id, alt_img, out, client=client)
        self.assertEqual(client.calls['image'], 2)
        models = [r[0] for r in self.conn.execute("SELECT model FROM asset WHERE job_id=? AND kind='image' ORDER BY id", (job_id,))]
        self.assertEqual(models, [config.get('HIGGSFIELD_IMAGE_MODEL'), 'meta/alt-image-model'])
        aspects = [json.loads(r[0])['aspect_ratio'] for r in self.conn.execute("SELECT params_json FROM asset WHERE job_id=? ORDER BY id", (job_id,))]
        self.assertEqual(aspects, ['16:9', '16:9'])

    def test_video_model_override_is_its_own_asset(self):
        plan, script = make_shot_plan(), make_script()
        job_id = EE.get_or_create_job(self.conn, plan, script)
        client = FakeClient(self.dir / 'fake')
        (self.dir / 'fake').mkdir()
        out = self.dir / 'assets'
        out.mkdir()
        anim = {'type': 'animation', 'key': 'v', 'beat': 'v', 'prompt': 'Slow wind, no people.', 'aspect': '9:16',
                'video_model': 'meta/alt-video-model'}
        P.higgsfield_asset(self.conn, job_id, anim, out, client=client)
        models = [r[0] for r in self.conn.execute("SELECT model FROM asset WHERE job_id=? AND kind='video'", (job_id,))]
        self.assertEqual(models, ['meta/alt-video-model'])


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

    def test_shot_plan_16x9_local_run_renders_both_languages(self):
        plan, script = make_shot_plan('16:9'), make_script()
        plan_dry = EE.gate1(self.conn, plan, script, send=False)
        job_id = plan_dry['job_id']
        for st in ('STORYBOARDED', 'COST_APPROVAL_PENDING', 'GENERATING_ASSETS'):
            sm.transition(self.conn, job_id, st, reason='test approval path')
        client = FakeClient(self.dir / 'fake')
        (self.dir / 'fake').mkdir()
        summary = EE.run(self.conn, plan, script, client=client, out=lambda *a, **k: None, send_gate2=False)
        d = Path(os.environ['STUDIO_STORAGE_DIR']) / 'EPTEST'
        for tag, lang in (('EN', 'en'), ('ID', 'id')):
            final = d / 'final' / f'EPTEST_{tag}.mp4'
            self.assertTrue(final.exists(), final)
            v = next(x for x in render.probe(final)['streams'] if x.get('codec_type') == 'video')
            self.assertEqual((int(v['width']), int(v['height'])), (1920, 1080))
            self.assertIn('passed', summary['results'][lang])
        self.assertEqual(client.calls['video'], 1, 'one paid animation shot')
        self.assertEqual(client.calls['tts'], 8, 'every paragraph in both languages, once each')

    def test_run_refuses_without_gate1_approval(self):
        plan, script = make_plan(), make_script()
        EE.gate1(self.conn, plan, script, send=False)
        with self.assertRaises(EE.EngineError):
            EE.run(self.conn, plan, script, client=FakeClient(self.dir), out=lambda *a, **k: None, send_gate2=False)


if __name__ == '__main__':
    unittest.main()
