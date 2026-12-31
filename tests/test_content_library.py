"""AI Content Studio - image library tests (no network, no paid calls)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'))

import config  # noqa: E402
config.load_env()
import library  # noqa: E402
import production  # noqa: E402
import render  # noqa: E402
import schema  # noqa: E402

HAVE_FFMPEG = Path(config.get('FFMPEG_PATH') or '').exists() or shutil.which('ffmpeg') is not None

DESC = {
    'desert': {'description': 'Wide aerial view of an ancient mudbrick settlement in a Near Eastern desert at dawn.',
               'subject': 'ancient desert settlement', 'period': 'Iron Age / antiquity', 'location': 'Near Eastern desert',
               'composition': 'wide aerial, vertical', 'style': 'photoreal, warm gold', 'keywords': ['desert', 'settlement', 'aerial', 'dawn', 'ancient']},
    'forge': {'description': 'Close-up of an anvil and hammer in a dark ancient forge with glowing embers.',
              'subject': 'ancient forge anvil', 'period': 'antiquity', 'location': 'workshop interior',
              'composition': 'close-up object, vertical', 'style': 'photoreal, ember orange', 'keywords': ['forge', 'anvil', 'iron', 'embers', 'metalwork']},
    'pendant': {'description': 'Gold pendant shaped like a flying fish on a black background.', 'subject': 'gold pendant',
                'period': 'pre-Columbian', 'location': 'Colombia (museum object)', 'composition': 'object on black',
                'style': 'museum photo', 'keywords': ['gold', 'pendant', 'colombia', 'tolima', 'artifact']},
}


def describe_exec(kind):
    return lambda module, prompt, jpeg: (json.dumps(DESC[kind]), {'input_tokens': 900, 'output_tokens': 150, 'model': 'gpt-5.6-luna'})


def judge_exec(score_by_subject):
    """Fake judge: score each candidate by a lookup on its subject text."""
    def ex(module, prompt, system, max_tokens, temperature, timeout):
        cands = [line for line in prompt.splitlines() if line.startswith('- image_id')]
        scores = []
        for line in cands:
            iid = int(line.split('image_id ')[1].split(':')[0])
            total = next((v for k, v in score_by_subject.items() if k in line), 10)
            scores.append({'image_id': iid, **{k: total for k in library.WEIGHTS}, 'reason': 'fake'})
        return True, json.dumps({'scores': scores}), {'input_tokens': 300, 'output_tokens': 80, 'model': 'deepseek-chat'}
    return ex


@unittest.skipUnless(HAVE_FFMPEG, 'ffmpeg not available')
class TestLibrary(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.w = Path(self._tmp.name)
        self.conn = schema.open_db(self.w / 'cs.db')
        self._env = {k: os.environ.get(k) for k in ('MAX_MONTHLY_BUDGET_IDR', 'MAX_RUN_COST_IDR')}
        os.environ.update({'MAX_MONTHLY_BUDGET_IDR': '1500000', 'MAX_RUN_COST_IDR': '10000'})
        self.img = {}
        for k in DESC:
            p = self.w / f'{k}.png'
            render.run(['-f', 'lavfi', '-i', 'testsrc2=s=576x1024:d=1', '-frames:v', '1', p.name], self.w)
            self.img[k] = p
        self.ids = {k: library.register(self.conn, self.img[k], source='photo' if k == 'pendant' else 'higgsfield',
                                        episode='EP001', beat=None, prompt=DESC[k]['description'], is_real_photo=(k == 'pendant'),
                                        executor=describe_exec(k)) for k in DESC}

    def tearDown(self):
        self.conn.close()
        for k, v in self._env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    def test_registration_stores_searchable_metadata(self):
        r = self.conn.execute('SELECT * FROM image_library WHERE id=?', (self.ids['forge'],)).fetchone()
        self.assertEqual(r['subject'], 'ancient forge anvil')
        self.assertIn('anvil', json.loads(r['keywords']))
        self.assertEqual(r['orientation'], 'portrait')
        self.assertEqual(library.register(self.conn, self.img['forge'], source='higgsfield', episode='EP001',
                                          executor=describe_exec('forge')), self.ids['forge'])        # no duplicate

    def test_reuse_only_at_or_above_80(self):
        row, dec = library.choose(self.conn, 'close-up of an ancient forge anvil with embers', episode='EP002', beat=3,
                                  executor=judge_exec({'forge': 86}))
        self.assertEqual(dec['decision'], 'reuse')
        self.assertEqual(row['id'], self.ids['forge'])
        row, dec = library.choose(self.conn, 'close-up of an ancient forge anvil with embers', episode='EP002', beat=9,
                                  executor=judge_exec({'forge': 79}))
        self.assertEqual(dec['decision'], 'generate')          # 79 is never forced
        self.assertIsNone(row)

    def test_no_candidates_means_generate(self):
        row, dec = library.choose(self.conn, 'snowy alpine glacier with skiers', episode='EP002', beat=1,
                                  executor=judge_exec({}))
        self.assertEqual(dec['decision'], 'generate')

    def test_repetition_limits(self):
        library.record_usage(self.conn, self.ids['forge'], episode='EP002', beat=3, kind='reused')
        row, dec = library.choose(self.conn, 'ancient forge anvil embers', episode='EP002', beat=5, executor=judge_exec({'forge': 95}))
        self.assertIsNone(row)                                   # too close to beat 3
        self.assertIn('beats away', dec['candidates'][0]['blocked'])
        library.record_usage(self.conn, self.ids['forge'], episode='EP002', beat=10, kind='reused')
        row, dec = library.choose(self.conn, 'ancient forge anvil embers', episode='EP002', beat=20, executor=judge_exec({'forge': 95}))
        self.assertIsNone(row)                                   # already twice in EP002
        for e in ('EP003', 'EP004'):
            library.record_usage(self.conn, self.ids['forge'], episode=e, beat=1, kind='reused')
        row, dec = library.choose(self.conn, 'ancient forge anvil embers', episode='EP005', beat=1, executor=judge_exec({'forge': 95}))
        self.assertIsNone(row)                                   # 4 placements overall

    def test_decisions_are_logged_with_scores(self):
        library.choose(self.conn, 'desert settlement aerial dawn', episode='EP002', beat=1, executor=judge_exec({'desert': 90}))
        d = self.conn.execute('SELECT * FROM library_decision ORDER BY id DESC LIMIT 1').fetchone()
        self.assertEqual(d['decision'], 'reuse')
        self.assertEqual(json.loads(d['candidates'])[0]['total'], 90.0)

    def test_image_beat_prefers_cache_then_library_then_generates_and_registers(self):
        os.environ['STUDIO_STORAGE_DIR'] = str(self.w / 'media')
        calls = {'gen': 0}

        class Client:
            def higgsfield_estimate(self, *a):
                return 0.01

            def higgsfield_submit(self, endpoint, body, idempotency_key):
                calls['gen'] += 1
                return {'status_url': 'fake://image/1', 'request_id': 'r1'}

            def higgsfield_wait(self, url):
                return {'status': 'completed', 'images': [{'url': url}]}

            def download(self, url):
                return self_img.read_bytes()
        self_img = self.img['desert']
        out = self.w / 'media' / 'EP002' / 'assets'
        out.mkdir(parents=True)
        job = self.conn.execute("INSERT INTO topic(title, created_at) VALUES ('t', ?)", (schema.now(),)).lastrowid
        jid = self.conn.execute("INSERT INTO job(topic_id, episode_code, state, budget_cap_idr, idempotency_key, created_at, updated_at) "
                                "VALUES (?, 'EP002', 'GENERATING_ASSETS', 30000, 'k', ?, ?)", (job, schema.now(), schema.now())).lastrowid
        os.environ['PILOT_BUDGET_IDR'] = '30000'
        # library hit (>= 80): no generation
        p = production.image_beat(self.conn, jid, {'beat': 1, 'type': 'image', 'prompt': 'ancient forge anvil embers close-up'},
                                  out, episode='EP002', client=Client(), judge_executor=judge_exec({'forge': 88}))
        self.assertEqual(p, self.img['forge'])
        self.assertEqual(calls['gen'], 0)
        # below threshold: generate once and auto-register with prompt + cost
        p2 = production.image_beat(self.conn, jid, {'beat': 6, 'type': 'image', 'prompt': 'bronze temple basin on oxen'},
                                   out, episode='EP002', client=Client(), judge_executor=judge_exec({}),
                                   describe_executor=describe_exec('desert'))
        self.assertEqual(calls['gen'], 1)
        reg = library.get(self.conn, p2)
        self.assertIsNotNone(reg)
        self.assertEqual(reg['prompt'], 'bronze temple basin on oxen')
        self.assertGreater(reg['cost_idr'], 0)
        # same prompt again: exact cache, no library call, no generation
        p3 = production.image_beat(self.conn, jid, {'beat': 12, 'type': 'image', 'prompt': 'bronze temple basin on oxen'},
                                   out, episode='EP002', client=Client(), judge_executor=None)
        self.assertEqual(p3, p2)
        self.assertEqual(calls['gen'], 1)


if __name__ == '__main__':
    unittest.main()
