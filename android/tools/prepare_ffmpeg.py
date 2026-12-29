"""Pick FFmpeg, FFprobe and only the libraries they link to out of the Maven packages.

Usage: prepare_ffmpeg.py OUTPUT ABI[,ABI] FFMPEG.aar LIBRARY.aar [SPEECH.tar.bz2]
The result per ABI: libffmpeg.so and libffprobe.so (programs) and libffdeps.so (a ZIP of
shared libraries under their real sonames, unpacked by android_main.py on first start).
For arm64 also libspeech.so (sherpa-onnx-offline) with its libonnxruntime.so and libc++_shared.so,
and libtagging.so with the model of sounds.py.
"""
import hashlib, io, posixpath, shutil, stat, struct, sys, tarfile, zipfile
from pathlib import Path

# Provided by every Android version.
SYSTEM = {'libc.so', 'libm.so', 'libdl.so', 'liblog.so'}


def needed(blob):
    """DT_NEEDED entries of a 64-bit little-endian ELF file."""
    if blob[:6] != b'\x7fELF\x02\x01':
        raise ValueError('not a 64-bit ELF file')
    offset, = struct.unpack_from('<Q', blob, 32)
    count, = struct.unpack_from('<H', blob, 56)
    headers = [struct.unpack_from('<IIQQQQQQ', blob, offset + i * 56) for i in range(count)]
    dynamic = next(h for h in headers if h[0] == 2)
    entries = []
    for i in range(0, dynamic[5], 16):
        tag, value = struct.unpack_from('<QQ', blob, dynamic[2] + i)
        if tag == 0:
            break
        entries.append((tag, value))
    address = dict(entries)[5]
    strings = next(h[2] + address - h[3] for h in headers if h[0] == 1 and h[3] <= address < h[3] + h[6])
    return [blob[strings + v:blob.index(b'\0', strings + v)].decode() for t, v in entries if t == 1]


class Libraries:
    def __init__(self, blob):
        self.zip = zipfile.ZipFile(io.BytesIO(blob))
        self.items = {posixpath.basename(i.filename): i for i in self.zip.infolist()
                      if posixpath.dirname(i.filename) == 'usr/lib' and not i.is_dir()}

    def read(self, name):
        item = self.items[name]
        while stat.S_ISLNK(item.external_attr >> 16):
            item = self.items[posixpath.basename(self.zip.read(item).decode())]
        return self.zip.read(item)


SPEECH_SHA256 = '3f4332795bed6fccc0984fc19f715bf6858f0155d285148aa6a3158d6a0a6c31'
SPEECH = {'bin/sherpa-onnx-offline': 'libspeech.so', 'lib/libonnxruntime.so': 'libonnxruntime.so',
          'bin/sherpa-onnx-offline-audio-tagging': 'libtagging.so'}
SOUNDS_SHA256 = 'bec8bfa0af2c20ec3a9e7c6dd6c92d0fb6e96d6b25370ebe7a48e7283a60a02c'
# Not libraries: Android unpacks to a readable folder only what looks like one.
SOUNDS = {'model.int8.onnx': 'libsoundmodel.so', 'class_labels_indices.csv': 'libsoundnames.so'}


def unpack(folder, archive, digest, wanted):
    if hashlib.sha256(Path(archive).read_bytes()).hexdigest() != digest:
        raise SystemExit(f'{archive} is not the expected archive')
    left = dict(wanted)
    with tarfile.open(archive) as tar:
        for item in tar:
            target = left.pop('/'.join(item.name.split('/')[1:]), None)
            if target:
                (folder / target).write_bytes(tar.extractfile(item).read())
    if left:
        raise SystemExit(f'Missing in {archive}: {list(left)}')


def prepare_speech(folder, archive, packages):
    unpack(folder, archive, SPEECH_SHA256, SPEECH)
    runtime = [p for p in packages if 'jni/arm64-v8a/libmmkv.so' in p.namelist()]
    (folder / 'libc++_shared.so').write_bytes(runtime[0].read('jni/arm64-v8a/libc++_shared.so'))


def prepare(output, abi, packages):
    folder = output / abi
    folder.mkdir(parents=True)
    pools, waiting = [], []
    for package in packages:
        for name in package.namelist():
            if name.startswith(f'jni/{abi}/') and name.endswith('.zip.so'):
                pools.append(Libraries(package.read(name)))
            elif name in (f'jni/{abi}/libffmpeg.so', f'jni/{abi}/libffprobe.so'):
                blob = package.read(name)
                (folder / posixpath.basename(name)).write_bytes(blob)
                waiting.append(blob)
    if len(waiting) != 2:
        raise SystemExit(f'FFmpeg for {abi} was not found in the packages')
    libraries = {}
    while waiting:
        for name in needed(waiting.pop()):
            if name in SYSTEM or name in libraries:
                continue
            pool = next((p for p in pools if name in p.items), None)
            if pool is None:
                raise SystemExit(f'{abi}: missing library {name}')
            libraries[name] = pool.read(name)
            waiting.append(libraries[name])
    with zipfile.ZipFile(folder / 'libffdeps.so', 'w', zipfile.ZIP_DEFLATED) as out:
        for name in sorted(libraries):
            out.writestr(zipfile.ZipInfo(name), libraries[name], zipfile.ZIP_DEFLATED)
    print(f'{abi}: {len(libraries)} libraries, {sum(map(len, libraries.values())) / 1e6:.0f} MB unpacked')


def main():
    output, abis = Path(sys.argv[1]), sys.argv[2].split(',')
    if output.exists():
        shutil.rmtree(output)
    packages = [zipfile.ZipFile(p) for p in sys.argv[3:] if p.endswith('.aar')]
    for abi in abis:
        prepare(output, abi, packages)
        for archive in sys.argv[3:]:
            if archive.endswith('.tar.bz2') and abi == 'arm64-v8a':
                if 'ced-mini' in archive:
                    unpack(output / abi, archive, SOUNDS_SHA256, SOUNDS)
                else:
                    prepare_speech(output / abi, archive, packages)


if __name__ == '__main__':
    main()
