import errno
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import episode
import studio

class RecoveryTests(unittest.TestCase):
    def test_srt_errors_are_localized(self):
        inputs = [
            (b'\xff\xfe\x80', 'не в UTF-8'),
            (b'1\n00:00:01,000 -->\nText', 'неполный таймкод'),
            (b'1\n00:00:67,000 --> 00:01:11,000\nText', 'Неверный таймкод'),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'Bad.srt'
            for payload, err in inputs:
                with self.subTest(err=err):
                    path.write_bytes(payload)
                    with self.assertRaisesRegex(ValueError,err):
                        studio.read_srt(path)

    def test_export_failure_does_not_leave_final_or_remove_successful_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/'source.mp4'
            source.touch()
            srt=root/'source.srt'
            srt.write_text('1\n00:00:01,000 --> 00:00:04,000\nDemo first\n\n2\n00:00:51,000 --> 00:00:54,000\nDemo second')
            def fake_cut(_source, folder, _target, start, *args, **kwargs):
                folder.mkdir()
                (folder/'montage.csv').write_text(f'Source start (s),Source end (s)\n{start},{start+40}\n')
            def fake_burn(folder, width, place=None):
                (folder/'Short_Pending.mp4').write_bytes(b'partial')
                if folder.name=='Short_01':
                    raise OSError(errno.ENOSPC,'No space left')
            out=root/'output'
            with patch('autocut.binary',return_value='unused'),patch('autocut.probe',return_value=(100,0,1)),patch('autocut.scan',return_value=[]),patch('episode.find_scenes',return_value=[episode.Window(0,40,1,0,0),episode.Window(50,90,1,0,0)]),patch('autocut.cut',fake_cut),patch('episode.burn',fake_burn),patch('episode.media_check',return_value=40):
                self.assertEqual(episode.process(source,out,'Demo',srt=srt,target=40,edit_style='continuous',progress=lambda _:None),1)
            manifest=json.loads((out/'queue.json').read_text())
            self.assertIn('Недостаточно места',manifest['results'][0]['reason'])
            self.assertEqual(manifest['results'][1]['state'],'ready_for_review')
            self.assertFalse((out/'Short_01/Short_Final.mp4').exists())
            self.assertTrue((out/'Short_02/Short_Final.mp4').is_file())
            self.assertFalse(list(out.rglob('Short_Pending.mp4')))
