"""Pick FFmpeg, FFprobe and only the libraries they link to out of the Maven packages.

Usage: prepare_ffmpeg.py OUTPUT ABI[,ABI] FFMPEG.aar LIBRARY.aar
The result per ABI: libffmpeg.so and libffprobe.so (programs) and libffdeps.so (a ZIP of
shared libraries under their real sonames, unpacked by android_main.py on first start).
"""
import io, posixpath, shutil, stat, struct, sys, zipfile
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
    packages = [zipfile.ZipFile(p) for p in sys.argv[3:]]
    for abi in abis:
        prepare(output, abi, packages)


if __name__ == '__main__':
    main()
