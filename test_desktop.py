from pathlib import Path
import tempfile, time, unittest
from types import SimpleNamespace
from desktop import NativeDialog
from app import Desk, adjacent_srt, MAX_SRT_BYTES
from html.parser import HTMLParser

class IDs(HTMLParser):
    def __init__(self):
        super().__init__();self.ids=[];self.screens=[]
    def handle_starttag(self,tag,attrs):
        props=dict(attrs)
        if 'id' in props:self.ids.append(props['id'])
        if 'data-screen' in props:self.screens.append(props['data-screen'])

class Desktop(unittest.TestCase):
    def test_screens_dom(self):
        p=IDs()
        p.feed(Path('ui/index.html').read_text(encoding='utf-8'))
        self.assertEqual(set(p.screens),{'create','library','trends','channel','more','plan','share'})
        self.assertEqual(len(p.ids),len(set(p.ids)))
        for x in ('make','video','pick','srt','go','clips','connect','publish-all','auto','demo','progress','notification'):
            self.assertIn(x,p.ids)
    def test_native_pick_preserves_original(self):
        with tempfile.TemporaryDirectory() as root:
            desk=Desk(root);video=Path(root)/'source.mp4';video.write_bytes(b'keep me')
            side=video.with_suffix('.srt');side.write_bytes(b'original captions')
            window=SimpleNamespace(create_file_dialog=lambda **kw:(str(video),))
            api=NativeDialog(desk,SimpleNamespace(FileDialog=SimpleNamespace(OPEN=1)))
            api._window=window
            self.assertIsNone(api.pick_video('invalid'))
            selected=api.pick_video(desk.secret)
            i=selected['id']
            self.assertEqual(desk.inputs[i][0],video)
            self.assertEqual(selected['sidecar'],side.name)
            job=desk.new_job('test',lambda p:{},[i])
            for _ in range(100):
                if desk.jobs[job]['state']=='done':break
                time.sleep(.02)
            self.assertNotIn(i,desk.inputs)
            self.assertEqual(video.read_bytes(),b'keep me')
            self.assertEqual(side.read_bytes(),b'original captions')
    def test_sidecar_only_direct_regular_file_with_matching_basename(self):
        with tempfile.TemporaryDirectory() as root:
            video=Path(root)/'Новая серия.mkv'
            video.touch()
            other=Path(root)/'Другая серия.srt'
            other.write_bytes(b'subtitle')
            self.assertIsNone(adjacent_srt(video))
            side=video.with_suffix('.srt')
            side.symlink_to(other)
            self.assertIsNone(adjacent_srt(video))
            side.unlink()
            side.touch()
            self.assertIsNone(adjacent_srt(video))
            with side.open('wb') as f:
                f.truncate(MAX_SRT_BYTES+1)
            self.assertIsNone(adjacent_srt(video))
            side.write_bytes(b'matching subtitle')
            self.assertEqual(adjacent_srt(video),side)

    def test_setup_no_powershell(self):
        self.assertNotIn(b'powershell',Path('SETUP.cmd').read_bytes().lower())
        self.assertFalse(Path('SETUP.ps1').exists())
        self.assertIn(b'desktop.py',Path('START.cmd').read_bytes())
