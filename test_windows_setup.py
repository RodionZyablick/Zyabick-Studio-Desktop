from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import re
import windows_setup as w

class Setup(TestCase):
    def test_verified_download(self):
        b=b'fixture'
        with TemporaryDirectory() as t:
            p=Path(t)/"release.zip"
            w.download(w.URL,p,sha256(b).hexdigest(),fetch=lambda *args,**kw: BytesIO(b))
            self.assertEqual(p.read_bytes(), b)
            with self.assertRaisesRegex(ValueError,'SHA-256 mismatch'):
                w.download(w.URL,p.with_suffix('.bad'),'0'*64,fetch=lambda *args,**kw: BytesIO(b))
    def test_extraction_ignores_unexpected_names(self):
        with TemporaryDirectory() as t:
            root=Path(t);p=root/'z.zip';stage=root/'out';stage.mkdir()
            with ZipFile(p,'w') as z:
                for name in w.BIN:z.writestr('ffmpeg-9.0.2-essentials_build/bin/'+name,b'Z'*(1024**2+1))
                z.writestr('../../escape.exe',b'bad')
            w.extract_bins(p,stage)
            self.assertEqual({f.name for f in stage.iterdir()},set(w.BIN))
            self.assertFalse((root/'escape.exe').exists())
    def test_cmd_no_package_manager_or_ps(self):
        cmd=Path('SETUP.cmd').read_bytes()+Path('START.cmd').read_bytes()
        self.assertNotIn(b'winget',cmd.lower())
        self.assertNotIn(b'powershell',cmd.lower())
        self.assertNotIn(b'python.org',cmd.lower())
        self.assertIn(b'runtime\\python.exe',cmd)
        self.assertTrue(Path('runtime/python.exe').read_bytes().startswith(b'MZ'))
