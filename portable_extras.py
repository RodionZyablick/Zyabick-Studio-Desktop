"""Install pinned application libraries, not a system Python or pip."""
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.request import Request,urlopen
from urllib.parse import urlsplit
from hashlib import sha256
from zipfile import ZipFile
import json, re, shutil, sys

ROOT=Path(__file__).resolve().parent
HOST='files.pythonhosted.org'

def install_wheel(archive,stage):
    with ZipFile(archive) as z:
        for entry in z.infolist():
            if entry.is_dir():continue
            p=PurePosixPath(entry.filename)
            if p.is_absolute() or not p.parts or any(k in ('.','..') or ':' in k or '\\' in k for k in p.parts):
                raise ValueError('Unexpected wheel path.')
            parts=p.parts
            if parts[0].endswith('.data'):
                if len(parts)<3 or parts[1] not in ('purelib','platlib'):continue
                parts=parts[2:]
            out=stage.joinpath(*parts)
            out.parent.mkdir(parents=True,exist_ok=True)
            # All wheel contents are hash-pinned and unpacked in a fresh staging directory.
            with z.open(entry) as inp,out.open('xb') as dst:shutil.copyfileobj(inp,dst)

def good_url(url):
    u=urlsplit(url)
    return u.scheme=='https' and u.netloc==HOST and u.path.startswith('/packages/')

def download(record,archive,fetch=urlopen):
    url=record['url'];size=record['bytes'];digest=record['sha256']
    if not good_url(url) or not 0<size<=75*(1<<20) or not re.fullmatch('[0-9a-f]{64}',digest):
        raise ValueError('Invalid wheel manifest.')
    h=sha256();total=0
    with fetch(Request(url,headers={'User-Agent':'Zyabick-Studio/0.5.2'}),timeout=60) as r,archive.open('xb') as f:
        if not good_url(r.geturl()):raise ValueError('Unexpected download mirror.')
        while block:=r.read(1<<20):
            total+=len(block)
            if total>size:raise ValueError('Downloaded wheel is larger than expected.')
            h.update(block);f.write(block)
    if total!=size or h.hexdigest()!=digest:raise ValueError('Wheel checksum mismatch.')

def main():
    if sys.platform!='win32' or sys.version_info[:2]!=(3,13):
        raise ValueError('Use the bundled Windows x64 runtime.')
    runtime=ROOT/'runtime';dest=runtime/'extras'
    if dest.is_dir():
        print('Optional components already installed.');return
    manifest=json.loads((ROOT/'OPTIONAL-WHEELS.json').read_text(encoding='utf-8'))
    if manifest.get('runtime')!='win_amd64_cp313' or not 1<=len(manifest['wheels'])<=60:
        raise ValueError('Invalid lock manifest.')
    with TemporaryDirectory(prefix='.extras-',dir=runtime) as t:
        temp=Path(t);stage=temp/'ready';stage.mkdir()
        for i,w in enumerate(manifest['wheels'],1):
            print(f"{i}/{len(manifest['wheels'])}: {w['name']} {w['version']}",flush=True)
            archive=temp/'current.whl'
            download(w,archive)
            install_wheel(archive,stage)
            archive.unlink()
        if not (stage/'faster_whisper').is_dir() or not (stage/'googleapiclient').is_dir():
            raise ValueError('Incomplete optional components.')
        stage.rename(dest)
    print('Ready. Restart Zyabick. The speech model downloads on the first recognition run.')

if __name__=='__main__':
    try:main()
    except Exception as e:sys.exit(f'Optional package setup: {e}')
