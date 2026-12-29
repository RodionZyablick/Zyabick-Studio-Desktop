"""PC tests for the Android host. Run from the repository root: python -m unittest android/test_android_host.py"""
import json, os, sys, tempfile, time, unittest, zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'android/app/src/main/python')]
import android_main
import autocut

READY = {'ffmpeg': True, 'ffprobe': True}


class Host:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *args: self.calls.append((name, *args))


class AndroidHostTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.host = Host()
        self.desk = android_main.AndroidDesk(self.root / 'Zyabick-Exports', self.host)

    def pick(self, name='Серия 01.mp4', mime='video/mp4', data=b'video' * 100, size=None):
        source = self.root / 'source.bin'
        source.write_bytes(data)
        fd = os.open(source, os.O_RDONLY | getattr(os, 'O_BINARY', 0))
        return self.desk.pick(fd, len(data) if size is None else size, name, mime)

    def subtitles(self):
        source = self.root / 'a.srt'
        source.write_bytes(b'srt')
        with source.open('rb') as f:
            return self.desk.import_file(f, 3, 'a.srt')

    def run_job(self, picked, process):
        with patch('episode.process', process), patch('app.Desk.dep', return_value=READY):
            job = self.desk.process({'video': picked['id'], 'srt': self.subtitles(), 'title': 'T', 'rights': True})
            for _ in range(200):
                state = self.desk.state()['jobs'][job]
                if state['state'] != 'running' and self.desk.active is None:
                    return state
                time.sleep(.02)
        self.fail('Job did not finish')

    def test_pick_copies_and_reports_progress(self):
        picked = self.pick()
        self.assertEqual(picked['name'], 'Серия 01.mp4')
        self.assertIsNone(picked['sidecar'])
        self.assertEqual(self.desk.inputs[picked['id']][0].read_bytes(), b'video' * 100)
        self.assertEqual(self.host.calls[-1], ('copyProgress', 100))

    def test_the_diary_learns_how_the_last_run_ended(self):
        (self.root / 'crash-seen.txt').write_text('java.lang.Error: x', encoding='utf-8')
        self.host.exits = lambda: json.dumps([
            {'at': 3, 'reason': 3, 'importance': 125, 'rss_mb': 900, 'text': 'low memory'},
            {'at': 2, 'reason': 3, 'importance': 400, 'rss_mb': 90, 'text': 'cached'},
            {'at': 1, 'reason': 10, 'importance': 100, 'rss_mb': 90, 'text': 'user'}])
        self.desk.look_back(self.root)
        self.desk.look_back(self.root)
        rows = [r for r in self.desk.journal.read() if r['k'] in ('crash', 'killed', 'exit')]
        self.assertEqual([(r['k'], r.get('at')) for r in rows], [('crash', None), ('exit', 1), ('exit', 2), ('killed', 3)])
        self.assertEqual(rows[-1]['why'], 'мало памяти')
        self.assertFalse((self.root / 'crash-seen.txt').exists())

    def test_report_goes_to_downloads(self):
        name = self.desk.report({'note': 'проверка'})['name']
        with patch.object(android_main, '_server', type('S', (), {'desk': self.desk})):
            self.assertEqual(json.loads(android_main.save_report()), name)
        self.assertEqual(self.host.calls[-1][0], 'saveText')
        self.assertEqual(self.host.calls[-1][2], name)

    def test_name_without_extension_and_unknown_size(self):
        picked = self.pick('1000012345', 'video/x-matroska', size=-1)
        self.assertEqual(self.desk.inputs[picked['id']][0].suffix, '.mkv')

    def test_rejects_other_files(self):
        for name, mime in (('a.pdf', 'application/pdf'), ('a.srt', 'application/x-subrip')):
            with self.assertRaises(ValueError):
                self.pick(name, mime)
        self.assertFalse(list(self.desk.inbox.iterdir()))

    def test_new_pick_replaces_old_copy(self):
        self.pick()
        second = self.pick()
        self.assertEqual([p.stem for p in self.desk.inbox.iterdir()], [second['id']])

    def test_copy_survives_failure_and_goes_after_success(self):
        picked = self.pick()

        def fail(*args, **kwargs):
            raise ValueError('Неверный SRT')

        def succeed(source, out, *args, progress, **kwargs):
            progress('Сцена 1/1')
            out.mkdir()
            (out / 'queue.json').write_text(json.dumps({'results': []}))
            return 3
        self.assertEqual(self.run_job(picked, fail)['message'], 'Неверный SRT')
        self.assertEqual(self.host.calls[-1], ('jobFinished', -1))
        self.assertEqual([p.stem for p in self.desk.inbox.iterdir()], [picked['id']])
        self.assertEqual(self.run_job(picked, succeed)['state'], 'done')
        self.assertIn(('jobProgress', 'Сцена 1/1'), self.host.calls)
        self.assertEqual(self.host.calls[-1], ('jobFinished', 3))
        self.assertFalse(list(self.desk.inbox.iterdir()))

    def test_video_and_subtitles_survive_a_failed_job(self):
        picked = self.pick()
        source = self.root / 's.srt'
        source.write_bytes(b'srt')
        srt = self.desk.pick_srt(os.open(source, os.O_RDONLY | getattr(os, 'O_BINARY', 0)), 3, 'Серия 01.srt')
        self.assertEqual(srt['name'], 'Серия 01.srt')

        def fail(*args, **kwargs):
            raise ValueError('Нет места')

        def succeed(source, out, *args, **kwargs):
            out.mkdir()
            (out / 'queue.json').write_text(json.dumps({'results': []}))
            return 1
        with patch.object(self, 'subtitles', return_value=srt['id']):
            self.run_job(picked, fail)
            self.assertEqual({p.stem for p in self.desk.inbox.iterdir()}, {picked['id'], srt['id']})
            self.assertEqual(self.run_job(picked, succeed)['state'], 'done')
        self.assertFalse(list(self.desk.inbox.iterdir()))

    def test_notifies_only_about_montages(self):
        for result, told in (({'trends': 1}, -2), ({'count': 2}, 2), (autocut.Cancelled('x'), -2), (ValueError('x'), -1)):
            def work(report):
                if isinstance(result, Exception):
                    raise result
                return result
            self.desk.new_job('x', work)
            for _ in range(200):
                if self.desk.active is None:
                    break
                time.sleep(.01)
            self.assertEqual(self.host.calls[-1], ('jobFinished', told))

    def test_job_permissions_are_declared(self):
        # Without them JobScheduler throws and the app closes at start. Lint does not notice.
        main = Path(__file__).parent / 'app/src/main'
        job = (main / 'java/com/zyabick/studio/CheckJob.java').read_text(encoding='utf-8')
        manifest = (main / 'AndroidManifest.xml').read_text(encoding='utf-8')
        for call, permission in (('setRequiredNetworkType', 'ACCESS_NETWORK_STATE'), ('setPersisted(true)', 'RECEIVE_BOOT_COMPLETED')):
            self.assertIn(call, job)
            self.assertIn(f'android.permission.{permission}"', manifest)

    def test_background_check_reaches_the_phone(self):
        with patch.object(self.desk, 'check_uploads', return_value=(1, ['x'])), patch.object(android_main, '_server', type('S', (), {'desk': self.desk})):
            self.assertEqual(android_main.check_uploads(), '1')
        self.desk.notify('Текст')
        self.assertEqual(self.host.calls[-1], ('alert', 'Текст'))

    def test_file_name_keeps_the_title(self):
        for title, name in (('ПРОИСХОДИТ?! 👺 #аниме', 'ПРОИСХОДИТ\uff1f! 👺 #аниме'), ('Кто: я / ты ?', 'Кто я ты\uff1f'), ('***', 'Short')):
            self.assertEqual(android_main.file_name(title), name)
        self.desk.keep('x.mp4', 'ЧТО?!')
        self.assertEqual(self.host.calls[-1], ('saveVideo', 'x.mp4', 'ЧТО\uff1f!'))

    def test_restart_removes_stale_copies(self):
        self.pick()
        android_main.AndroidDesk(self.desk.root, self.host)
        self.assertFalse(list(self.desk.inbox.iterdir()))

    def test_speech_needs_the_model(self):
        with patch('app.autocut.binary', return_value='x'):
            self.assertEqual(self.desk.dep(), {**READY, 'asr': False, 'youtube': False})

    def test_ffmpeg_failure_shows_the_reason(self):
        with patch('autocut.binary', return_value='x'), patch('autocut.run', side_effect=autocut.MediaCommandError('library "libass.so" not found')):
            with self.assertRaisesRegex(ValueError, 'ffmpeg не запускается.*libass.so'):
                android_main.check_ffmpeg()

    def test_ffmpeg_is_unpacked_once_per_version(self):
        native = self.root / 'lib'
        native.mkdir()
        for name in ('libffmpeg.so', 'libffprobe.so'):
            (native / name).write_bytes(b'x')
        with zipfile.ZipFile(native / 'libffdeps.so', 'w') as z:
            z.writestr('libass.so', b'one')
        library = self.root / 'files/ffmpeg-libs/libass.so'
        (self.root / 'files').mkdir()
        with patch.dict(os.environ):
            for stamp, expected in (('1', b'one'), ('1', b'changed'), ('2', b'one')):
                android_main.prepare_ffmpeg(native, self.root / 'files', self.root / 'cache', stamp)
                self.assertEqual(library.read_bytes(), expected)
                library.write_bytes(b'changed')
            self.assertEqual(autocut.binary('ffmpeg'), str(native / 'libffmpeg.so'))
            self.assertEqual(autocut.binary('ffprobe'), str(native / 'libffprobe.so'))


if __name__ == '__main__':
    unittest.main()
