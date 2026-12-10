"""Install only an exact, hash-verified Windows FFmpeg CLI into this app."""
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from hashlib import sha256
from zipfile import ZipFile
import re
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parent
URL="https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.0.2-essentials_build.zip"
SHA256="60f467265b1e312373dbcd92200c2618a74850f98d3d078e94296bb3fa2047ba"
BIN=("ffmpeg.exe","ffprobe.exe")
MAX_DOWNLOAD=200*1024*1024

def download(url,target,digest,fetch=urlopen):
    got=sha256()
    total=0
    request=Request(url,headers={"User-Agent":"Zyabick-Studio-Setup/0.5.1"})
    with fetch(request,timeout=60) as response, target.open("xb") as f:
        while True:
            block=response.read(1<<20)
            if not block: break
            total+=len(block)
            if total>MAX_DOWNLOAD: raise ValueError("Download exceeds expected size.")
            got.update(block);f.write(block)
    if got.hexdigest()!=digest:raise ValueError("FFmpeg SHA-256 mismatch; nothing extracted. Do not run this download.")

def extract_bins(archive,stage):
    with ZipFile(archive) as z:
        # Never extract arbitrary names. Only exact entries from one expected release folder.
        for name in BIN:
            matches=[i for i in z.infolist() if re.fullmatch(r"ffmpeg-9\.0\.2-essentials_build/bin/"+re.escape(name),i.filename)]
            if len(matches)!=1 or not (1<<20)<matches[0].file_size<200*(1<<20):
                raise ValueError("Unexpected FFmpeg archive layout.")
            with z.open(matches[0]) as src,(stage/name).open("xb") as dst:
                shutil.copyfileobj(src,dst,1<<20)

def verify(paths):
    ff,fp=map(Path,paths)
    for path in (ff,fp):
        p=subprocess.run([str(path),"-version"],capture_output=True,timeout=15)
        if p.returncode: raise ValueError(f"{path.name} did not start.")
    enc=subprocess.check_output([str(ff),"-hide_banner","-encoders"],timeout=15)
    filters=subprocess.check_output([str(ff),"-hide_banner","-filters"],timeout=15)
    if b'libx264 ' not in enc or not re.search(rb'\bass\s+V->V',filters):
        raise ValueError("FFmpeg must include the libx264 encoder and libass (ass filter).")

def main(check_only=False):
    dest=ROOT/'bin';dest.mkdir(exist_ok=True)
    local=[dest/name for name in BIN]
    if all(p.is_file() for p in local):
        verify(local)
        print("Local FFmpeg ready.")
        return
    found=[shutil.which(x) for x in BIN]
    if all(found) and not any(p.is_file() for p in local):
        try:
            verify(found)
            print("Existing FFmpeg ready.")
            return
        except (ValueError,OSError,subprocess.SubprocessError):
            print("Existing FFmpeg is incompatible; preparing the app-local copy.")
    if check_only:raise SystemExit(1)
    print("Downloading FFmpeg once from Gyan.dev (about 109 MB)...",flush=True)
    with TemporaryDirectory(prefix=".setup-",dir=dest) as td:
        stage=Path(td);archive=stage/'release.zip'
        download(URL,archive,SHA256)
        print("FFmpeg download verified. Checking the binaries...",flush=True)
        extract_bins(archive,stage)
        verify([stage/name for name in BIN])
        for name in BIN:(stage/name).replace(dest/name)
    print("Local FFmpeg ready.")

if __name__=="__main__":
    try:main("--check" in sys.argv[1:])
    except Exception as exc:raise SystemExit(f"FFmpeg setup: {exc}")
