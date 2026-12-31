"""AI Content Studio - YouTube private upload tests (fake API, no network)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts'))

import config  # noqa: E402
config.load_env()
import schema  # noqa: E402
import youtube as Y  # noqa: E402

DOC = """YouTube metadata
English
Description: Desc EN. References are listed in this episode document.
Hashtags: #AncientHistory #Solomon #Shorts
Keywords: Solomon, flying carpet, ancient technology
Indonesian
Description: Desc ID.
Hashtags: #SejarahKuno #Shorts
Keywords: Nabi Sulaiman, karpet terbang
"""
SCRIPT = {'languages': {'en': {'title': 'Did Solomon Have a Flying Machine?'}, 'id': {'title': 'Apakah Nabi Sulaiman Memiliki Mesin Terbang?'}}}


class Exec:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class FakeInsert:
    def __init__(self, yt, body):
        self.yt, self.body = yt, body

    def next_chunk(self):
        self.yt.inserts.append(self.body)
        vid = f'vid{len(self.yt.inserts)}'
        self.yt.videos_db[vid] = {'snippet': {**self.body['snippet'], 'channelId': self.yt.channel_id},
                                  'status': {**self.body['status'], 'uploadStatus': 'processed'}}
        return None, {'id': vid, 'status': self.body['status'], 'snippet': self.body['snippet']}


class FakeYT:
    def __init__(self, channel_id, thumb_denied=False):
        self.channel_id, self.thumb_denied = channel_id, thumb_denied
        self.inserts, self.videos_db, self.caps = [], {}, []

    def channels(self):
        yt = self

        class C:
            def list(self, **kw):
                return Exec(lambda: {'items': [{'id': yt.channel_id, 'contentDetails': {'relatedPlaylists': {'uploads': 'UU'}}}]})
        return C()

    def videos(self):
        yt = self

        class V:
            def insert(self, part, body, media_body, notifySubscribers):
                return FakeInsert(yt, body)

            def list(self, part, id):
                v = yt.videos_db[id]
                return Exec(lambda: {'items': [{'snippet': v['snippet'], 'status': v['status'], 'processingDetails': {'processingStatus': 'succeeded'},
                                                'contentDetails': {'duration': 'PT2M36S'},
                                                'fileDetails': {'videoStreams': [{'widthPixels': 1080, 'heightPixels': 1920}]}}]})
        return V()

    def thumbnails(self):
        yt = self

        class T:
            def set(self, videoId, media_body):
                def run():
                    if yt.thumb_denied:
                        raise Exception('HttpError 403: The authenticated user does not have permissions to upload custom thumbnails')
                    return {'items': [{}]}
                return Exec(run)
        return T()

    def captions(self):
        yt = self

        class Cp:
            def list(self, part, videoId):
                return Exec(lambda: {'items': [{'snippet': {'language': l, 'trackKind': 'standard'}} for l in yt.caps]})

            def insert(self, part, body, media_body):
                def run():
                    yt.caps.append(body['snippet']['language'])
                    return {'id': 'cap1'}
                return Exec(run)
        return Cp()

    def playlistItems(self):
        yt = self

        class Pl:
            def list(self, **kw):
                return Exec(lambda: {'items': [{'snippet': {'title': v['snippet']['title'], 'publishedAt': '2099-01-01T00:00:00Z'},
                                                'contentDetails': {'videoId': k}} for k, v in yt.videos_db.items()]})
        return Pl()


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.w = Path(self._tmp.name)
        self.conn = schema.open_db(self.w / 'cs.db')
        self.conn.execute("UPDATE channel SET external_id='UC_EN' WHERE key='yt_en'")
        self.video = self.w / 'EP001_EN.mp4'
        self.video.write_bytes(b'fake mp4 bytes')
        self.md = Y.build_metadata(SCRIPT, Y.doc_metadata(DOC), 'en')

    def tearDown(self):
        self.conn.close()
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    def up(self, yt):
        return Y.upload(self.conn, job_id=6, episode='EP001', lang='en', key='yt_en', video=self.video, md=self.md, svc=yt,
                        media_factory=lambda p: object(), out=lambda *a: None)


class TestUpload(Base):
    def test_body_is_private_not_for_kids_ai_disclosed_never_scheduled(self):
        yt = FakeYT('UC_EN')
        self.up(yt)
        st = yt.inserts[0]['status']
        self.assertEqual(st['privacyStatus'], 'private')
        self.assertIs(st['selfDeclaredMadeForKids'], False)
        self.assertIs(st['containsSyntheticMedia'], True)
        self.assertNotIn('publishAt', st)
        sn = yt.inserts[0]['snippet']
        self.assertEqual(sn['categoryId'], '27')
        self.assertEqual((sn['defaultLanguage'], sn['defaultAudioLanguage']), ('en', 'en'))
        self.assertIn('doi:10.2478/ama-2023-0046', sn['description'])
        self.assertTrue(sn['description'].endswith('#AncientHistory #Solomon #Shorts'))
        self.assertTrue(sn['description'].startswith('Desc EN. References are listed in this episode document.'))   # verbatim

    def test_retry_is_idempotent(self):
        yt = FakeYT('UC_EN')
        a = self.up(yt)
        b = self.up(yt)
        self.assertEqual(a['video_id'], b['video_id'])
        self.assertEqual(len(yt.inserts), 1)

    def test_cross_channel_guard_blocks_upload(self):
        yt = FakeYT('UC_SOMEONE_ELSE')
        with self.assertRaises(Y.AuthError):
            self.up(yt)
        self.assertEqual(yt.inserts, [])

    def test_interrupted_upload_is_reconciled_not_duplicated(self):
        yt = FakeYT('UC_EN')
        self.up(yt)
        self.conn.execute("UPDATE publication SET video_id=NULL, state='uploading', created_at='2000-01-01T00:00:00'")
        r = self.up(yt)
        self.assertEqual(r['video_id'], 'vid1')
        self.assertEqual(len(yt.inserts), 1)

    def test_thumbnail_denied_is_reported_not_worked_around(self):
        yt = FakeYT('UC_EN', thumb_denied=True)
        row = self.up(yt)
        r = Y.set_thumbnail(self.conn, yt, row['idempotency_key'], row['video_id'], self.video, media_factory=lambda p: object())
        self.assertFalse(r['applied'])
        self.assertIn('403', r['reason'])

    def test_verify_and_captions(self):
        yt = FakeYT('UC_EN')
        row = self.up(yt)
        Y.add_captions(self.conn, yt, row['idempotency_key'], row['video_id'], self.video, 'en', media_factory=lambda p: object())
        again = Y.add_captions(self.conn, yt, row['idempotency_key'], row['video_id'], self.video, 'en', media_factory=lambda p: object())
        self.assertFalse(again['added'])                            # no duplicate caption track
        v = Y.verify(self.conn, yt, row['idempotency_key'], row['video_id'],
                     expected={'channel_id': 'UC_EN', 'title': self.md['title'], 'description': self.md['description']})
        self.assertTrue(v['private_ok'] and v['channel_ok'] and v['title_ok'] and v['description_ok'] and v['category_ok'])
        self.assertEqual(v['resolution'], '1080x1920')
        self.assertEqual(v['duration_s'], 156)
        self.assertIs(v['synthetic_media'], True)
        self.assertEqual(self.conn.execute('SELECT state FROM publication').fetchone()[0], 'verified')

    def test_missing_token_is_a_clear_auth_error(self):
        orig = Y.token_path
        Y.token_path = lambda key: self.w / 'nope.json'
        try:
            with self.assertRaises(Y.AuthError):
                Y.service('yt_en')
        finally:
            Y.token_path = orig

    def test_no_public_code_path(self):
        src = (ROOT / '.agent' / 'skills' / 'content-studio' / 'scripts' / 'youtube.py').read_text(encoding='utf-8')
        self.assertNotIn("'public'", src)
        self.assertNotIn("'unlisted'", src)
        self.assertNotIn('publishAt\'', src.replace("not st.get('publishAt')", ''))


if __name__ == '__main__':
    unittest.main()
