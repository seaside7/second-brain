"""AI Content Studio - production pilot tests (no network, no paid calls; FFmpeg required for the e2e test)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'))

import config  # noqa: E402
config.load_env()
import artifacts  # noqa: E402
import budget  # noqa: E402
import gate  # noqa: E402
import production  # noqa: E402
import render  # noqa: E402
import schema  # noqa: E402

HAVE_FFMPEG = shutil.which(config.get('FFMPEG_PATH') or 'ffmpeg') is not None or \
    Path(config.get('FFMPEG_PATH') or '').exists()

EN = ["Imagine completing a month's journey in a single morning.",
      'The Quran describes just such a journey by Prophet Solomon, millennia before modern aircraft.',
      'We know the tale of the flying carpet. But was it really a carpet?',
      "Let's begin with his father, Prophet David.",
      'In Surah Saba, verses 10 and 11, iron is softened for David to make armor.',
      'The next verse describes Solomon receiving a spring of molten copper.',
      'The Old Testament also describes David gathering iron and bronze.']
ID = ['Bayangkan menempuh perjalanan sebulan hanya dalam satu pagi.',
      "Itulah perjalanan Nabi Sulaiman yang dikisahkan dalam Al-Qur'an, ribuan tahun sebelum pesawat modern.",
      'Kita mengenalnya sebagai kisah karpet terbang. Namun, apakah bentuknya benar-benar seperti karpet?',
      'Untuk memahami misteri ini, mari kembali kepada ayahnya, Nabi Daud.',
      "Surah Saba' ayat 10 dan 11 menceritakan besi yang dilunakkan untuk Daud dan perintah membuat baju besi.",
      'Ayat berikutnya menyebut aliran tembaga cair yang dianugerahkan kepada Sulaiman.',
      'Perjanjian Lama juga menyinggung logam.']


def doc_text(status='READY FOR PRODUCTION', en=EN):
    return '\n'.join(['EP001 \u2014 Did Solomon Have a Flying Machine?', 'AI Content Studio | Bilingual episode',
                      'Episode ID: EP001', f'Editorial status: {status}',
                      'Indonesian \u2014 Tabir Peradaban', 'YouTube title: Apakah Nabi Sulaiman Memiliki Mesin Terbang?',
                      'Full narration', *ID, 'Ending direction', 'Jeda dua detik.',
                      'English \u2014 Ancient Unveiled', 'YouTube title: Did Solomon Have a Flying Machine?',
                      'Full narration', *en, 'Ending direction', 'Pause for two seconds.',
                      'Production instructions and shared scene plan',
                      '00:00\u201300:15 | Opening hook: sweeping aerial view of an ancient landscape.',
                      '00:15\u201300:57 | Metalworking: iron forge, armor links, molten copper.'])


def fetcher(text):
    return lambda code: (text, {'id': 'doc1', 'name': 'EP001 \u2014 test', 'modifiedTime': '2026-12-30T00:00:00Z',
                                'headRevisionId': 'r1'})


def sb_executor(*a, **k):
    beats = [{'beat': i + 1, 'type': 'animation' if i in (0, 2) else 'image', 'prompt': f'scene {i + 1} landscape',
              'motion': 'slow push-in', 'sfx': 'whoosh' if i == 2 else ('metal' if i == 4 else 'none')} for i in range(6)]
    return True, json.dumps({'beats': beats}), {'input_tokens': 500, 'output_tokens': 400, 'model': 'deepseek-chat',
                                                'provider': 'deepseek'}


class FakeClient:
    """Stands in for providers.*: returns real (tiny) media made by FFmpeg, counts calls."""

    def __init__(self, work: Path):
        self.work, self.calls = work, {'image': 0, 'video': 0, 'google': 0, 'eleven': 0, 'telegram': 0}

    def _ff(self, args, name):
        p = self.work / name
        render.run([*args, p.name], self.work)
        return p.read_bytes()

    def higgsfield_submit(self, endpoint, body, idempotency_key):
        kind = 'video' if 'video' in endpoint else 'image'
        self.calls[kind] += 1
        return {'status_url': f'fake://{kind}/{self.calls[kind]}', 'request_id': f'r{self.calls[kind]}'}

    def higgsfield_wait(self, url):
        return {'status': 'completed', 'video': {'url': url}} if '/video/' in url else \
            {'status': 'completed', 'images': [{'url': url}]}

    def download(self, url):
        if '/video/' in url:
            return self._ff(['-f', 'lavfi', '-i', 'mandelbrot=s=360x640:r=24', '-t', '5', '-pix_fmt', 'yuv420p'], 'v.mp4')
        return self._ff(['-f', 'lavfi', '-i', 'testsrc2=s=576x1024:d=1', '-frames:v', '1'], 'i.png')

    def google_tts(self, text, voice):
        self.calls['google'] += 1
        return self._ff(['-f', 'lavfi', '-i', f'sine=f=300:d={max(1.0, len(text.split()) * 0.38):.2f}', '-ar', '24000'], 'g.wav')

    def elevenlabs_tts(self, text, voice_id, previous_text='', next_text=''):
        self.calls['eleven'] += 1
        return self._ff(['-f', 'lavfi', '-i', f'sine=f=440:d={max(1.0, len(text.split()) * 0.40):.2f}', '-b:a', '128k'],
                        'e.mp3'), len(text)

    def telegram_send_file(self, chat, path, caption, method):
        self.calls['telegram'] += 1
        return {'ok': True}


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._env = {k: os.environ.get(k) for k in ('STUDIO_STORAGE_DIR', 'PILOT_BUDGET_IDR', 'STUDIO_TELEGRAM_ALLOWED_USER_IDS',
                                                    'STUDIO_TELEGRAM_ALLOWED_CHAT_IDS', 'MAX_MONTHLY_BUDGET_IDR')}
        self._env['LIBRARY_ENABLED'] = os.environ.get('LIBRARY_ENABLED')
        os.environ.update({'LIBRARY_ENABLED': 'false', 'STUDIO_STORAGE_DIR': str(self.tmp / 'media'), 'PILOT_BUDGET_IDR': '30000',
                           'STUDIO_TELEGRAM_ALLOWED_USER_IDS': '111', 'STUDIO_TELEGRAM_ALLOWED_CHAT_IDS': '222',
                           'MAX_MONTHLY_BUDGET_IDR': '1500000'})
        self.conn = schema.open_db(self.tmp / 'cs.db')
        (self.tmp / 'fake').mkdir()
        self.client = FakeClient(self.tmp / 'fake')
        self._orig = (gate.send_telegram, gate.poll_callbacks)
        self.cards = []
        gate.send_telegram = lambda text, kb=None: (self.cards.append((text, kb)) or {'sent': True})
        gate._offline = True

    def tearDown(self):
        gate.send_telegram, gate.poll_callbacks = self._orig
        gate._offline = False
        self.conn.close()
        for k, v in self._env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    def approve_on_poll(self, user=111, chat=222):
        def poll(conn, minutes, until=None):
            kb = next(kb for _, kb in reversed(self.cards) if kb)
            data = kb['inline_keyboard'][0][0]['callback_data']
            return [gate.handle_callback(conn, data, user_id=user, chat_id=chat, callback_id=f'cb{len(self.cards)}')]
        gate.poll_callbacks = poll

    def run_pilot(self, text=None):
        return production.run_pilot(self.conn, 'EP001', wait_minutes=0, doc_fetcher=fetcher(text or doc_text()),
                                    executor=sb_executor, client=self.client, out=lambda *a: None)


class TestApprovalAndIntegrity(Base):
    def test_unapproved_doc_is_refused_before_any_spend(self):
        with self.assertRaises(production.StopRun):
            self.run_pilot(doc_text('AWAITING APPROVAL'))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM job').fetchone()[0], 0)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM usage_event').fetchone()[0], 0)

    def test_gate_not_approved_stops_before_paid_media(self):
        gate.poll_callbacks = lambda conn, minutes, until=None: []
        with self.assertRaises(production.StopRun) as cm:
            self.run_pilot()
        self.assertIn('Gate 1 not approved', str(cm.exception))
        self.assertEqual(sum(self.client.calls.values()), 0)
        card = self.cards[-1][0]
        self.assertIn('Estimated', card)
        self.assertIn('Higgsfield images x4', card)

    def test_unauthorized_tap_does_not_start_generation(self):
        self.approve_on_poll(user=999)
        with self.assertRaises(production.StopRun):
            self.run_pilot()
        self.assertEqual(sum(self.client.calls.values()), 0)

    def test_changed_narration_needs_reapproval(self):
        gate.poll_callbacks = lambda conn, minutes, until=None: []
        with self.assertRaises(production.StopRun):
            self.run_pilot()
        changed = [EN[0].replace('morning', 'evening')] + EN[1:]
        with self.assertRaises(production.StopRun) as cm:
            self.run_pilot(doc_text(en=changed))
        self.assertIn('changed', str(cm.exception))
        self.assertEqual(self.conn.execute('SELECT state FROM job').fetchone()[0], 'NEEDS_REAPPROVAL')

    def test_excerpt_uses_exact_text_in_both_languages(self):
        import episode_import
        s = episode_import.parse_text(doc_text())
        ex = production.excerpt(s, 30)
        self.assertEqual(len(ex['en']), len(ex['id']))
        self.assertEqual(ex['en'], EN[:len(ex['en'])])

    def test_budget_pause_before_paid_call(self):
        os.environ['PILOT_BUDGET_IDR'] = '100'
        self.approve_on_poll()
        with self.assertRaises(production.StopRun) as cm:
            self.run_pilot()
        self.assertIn('does not fit', str(cm.exception))
        self.assertEqual(sum(self.client.calls.values()), 0)


@unittest.skipUnless(HAVE_FFMPEG, 'ffmpeg not available')
class TestOpeningAudio(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.w = Path(self._tmp.name)

    def tearDown(self):
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    def tone(self, name, args):
        render.run(['-f', 'lavfi', '-i', args, '-t', '4', '-ar', '48000', '-ac', '2', name], self.w)
        return self.w / name

    def test_loud_opening_background_fails_quiet_bed_passes(self):
        voice = self.tone('v.wav', 'sine=f=220')
        loud = self.tone('loud.wav', 'anoisesrc=c=pink:a=0.9')
        quiet = self.tone('quiet.wav', 'anoisesrc=c=pink:a=0.01')
        self.assertFalse(render.opening_intelligibility(voice, loud)['passed'])
        self.assertTrue(render.opening_intelligibility(voice, quiet)['passed'])

    def test_background_is_ducked_under_voice(self):
        narr = self.tone('n.wav', 'sine=f=300')
        silent = self.tone('s.wav', 'anullsrc=r=48000:cl=stereo')
        render.voice_stem(narr, self.w / 'voice.wav')
        render.run(['-i', 's.wav', '-af', 'adelay=250|250,apad=pad_dur=0.1', 'silent_voice.wav'], self.w)
        music = self.tone('m.wav', 'anoisesrc=c=pink:a=0.05')          # realistic bed level (about -30 dB)
        render.background_stem(self.w / 'voice.wav', music, [], self.w / 'bg.wav')
        render.background_stem(self.w / 'silent_voice.wav', music, [], self.w / 'bg_free.wav')
        ducked = sum(render.window_levels(self.w / 'bg.wav', 3)) / 6
        free = sum(render.window_levels(self.w / 'bg_free.wav', 3)) / 6
        self.assertGreaterEqual(free - ducked, 8)                         # music dips while the voice speaks
        r = render.opening_intelligibility(self.w / 'voice.wav', self.w / 'bg.wav')
        self.assertTrue(r['passed'], r)


@unittest.skipUnless(HAVE_FFMPEG, 'ffmpeg not available')
class TestPilotEndToEnd(Base):
    def test_four_previews_shared_assets_and_no_duplicate_spend(self):
        self.approve_on_poll()
        res = self.run_pilot()
        self.assertEqual(self.client.calls['image'], 4)
        self.assertEqual(self.client.calls['video'], 2)
        self.assertEqual(self.client.calls['google'], 12)        # 6 paragraphs x 2 voices
        self.assertEqual(self.client.calls['eleven'], 12)
        self.assertEqual(len(res['previews']), 4)
        for k, q in res['qa'].items():
            self.assertTrue(q['checks']['resolution_1080x1920'], (k, q))
            self.assertTrue(q['checks']['has_audio'], (k, q))
            self.assertIn('opening_intelligibility', q['checks'])
        # free re-render from existing assets: no provider calls, no new spend
        calls_before, spent_before = dict(self.client.calls), budget.committed(self.conn, job_id=res['job_id'])
        rr = production.rerender(self.conn, res['job_id'], ['en_eleven'], out=lambda *a: None)
        self.assertEqual(self.client.calls, calls_before)
        self.assertEqual(budget.committed(self.conn, job_id=res['job_id']), spent_before)
        self.assertIn('opening', rr['qa']['en_eleven'])
        spent = budget.committed(self.conn, job_id=res['job_id'])
        self.assertLessEqual(spent, 30000)
        # resume / rerun: nothing is paid twice
        before = dict(self.client.calls)
        self.run_pilot()
        self.assertEqual({k: v for k, v in self.client.calls.items() if k != 'telegram'},
                         {k: v for k, v in before.items() if k != 'telegram'})
        self.assertEqual(budget.committed(self.conn, job_id=res['job_id']), spent)
        production.deliver(self.conn, res, client=self.client)
        self.assertEqual(self.client.calls['telegram'], 4)
        self.assertEqual(self.conn.execute('SELECT state FROM job WHERE id=?', (res['job_id'],)).fetchone()[0],
                         'PREVIEWS_DELIVERED')
        stages = {r[0] for r in self.conn.execute('SELECT DISTINCT stage FROM usage_event')}
        self.assertTrue({'storyboard', 'image', 'video', 'tts_preview'} <= stages)


if __name__ == '__main__':
    unittest.main()
