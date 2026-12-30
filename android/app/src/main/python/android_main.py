"""Android host for the same local engine the desktop window uses."""
import json
import os
from pathlib import Path
import re
import shutil
import threading
import zipfile

import app
import autocut

# Some file providers return a name without an extension.
MIME_EXT = {'video/mp4': '.mp4', 'video/x-matroska': '.mkv', 'video/quicktime': '.mov', 'video/webm': '.webm',
            'video/x-msvideo': '.avi', 'video/avi': '.avi', 'video/mp2t': '.ts', 'video/x-m4v': '.m4v'}
# ApplicationExitInfo: only the reasons that are not the user's own will.
EXITS = {2: 'сигнал системы', 3: 'мало памяти', 4: 'вылет', 5: 'вылет в библиотеке', 6: 'приложение не отвечало', 9: 'слишком много ресурсов', 13: 'система, другая причина', 14: 'заморожено'}
CHOOSE = -3  # Moments are found, the user has to pick.
QUIET = -2  # Nothing to tell about: trends, texts, a job the user has stopped.
VIDEO = app.VIDEO
FONTS = """<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <dir>/system/fonts</dir>
  <cachedir>{cache}</cachedir>
  <alias binding="same"><family>Arial</family><prefer><family>Roboto</family></prefer></alias>
</fontconfig>
"""


def prepare_ffmpeg(native, files, cache, stamp):
    """Unpack FFmpeg's shared libraries once per installed APK and point the engine to it."""
    native, files, cache = Path(native), Path(files), Path(cache)
    libraries = files / 'ffmpeg-libs'
    marker = libraries / '.complete'
    if not marker.is_file() or marker.read_text() != stamp:
        shutil.rmtree(libraries, ignore_errors=True)
        libraries.mkdir(parents=True)
        with zipfile.ZipFile(native / 'libffdeps.so') as z:
            z.extractall(libraries)
        marker.write_text(stamp)
    fonts = files / 'fonts.conf'
    fonts.write_text(FONTS.format(cache=cache / 'fontconfig'), encoding='utf-8')
    os.environ.update(ZYABICK_FFMPEG=str(native / 'libffmpeg.so'), ZYABICK_FFPROBE=str(native / 'libffprobe.so'),
                      ZYABICK_ASR=str(native / 'libspeech.so'), ZYABICK_ASR_LIBS=str(native),
                      ZYABICK_TAGS=str(native / 'libtagging.so'), ZYABICK_TAGS_MODEL=str(native / 'libsoundmodel.so'), ZYABICK_TAGS_LABELS=str(native / 'libsoundnames.so'),
                      LD_LIBRARY_PATH=str(libraries), FONTCONFIG_FILE=str(fonts), TMPDIR=str(cache))


def check_ffmpeg():
    """Fail at start with the real reason; later it would look like a damaged video."""
    for name in ('ffmpeg', 'ffprobe'):
        try:
            autocut.run([autocut.binary(name), '-v', 'error', '-version'])
        except (OSError, RuntimeError) as exc:
            raise ValueError(f'{name} не запускается на этом телефоне: {exc}') from exc


class Progress:
    """File reader that reports whole percents while a picked video is copied."""
    def __init__(self, stream, size, report):
        self.stream, self.size, self.report = stream, size, report
        self.done, self.shown = 0, -1

    def read(self, n):
        part = self.stream.read(n)
        self.done += len(part)
        percent = self.done * 100 // self.size
        if percent != self.shown:
            self.shown = percent
            self.report(percent)
        return part


def file_name(title):
    """YouTube takes the title of a manual upload from the file name, where Android allows no «?», «:» or quotes."""
    text = title.replace('?', '\uff1f').replace('"', '\u2019\u2019')
    text = re.sub(r'[\\/:*<>|\x00-\x1f\x7f]', ' ', text)
    return re.sub(r'\s+(?=[!.,…\uff1f])', '', ' '.join(text.split())) or 'Short'


class AndroidDesk(app.Desk):
    def __init__(self, root, host):
        self.host = host
        self.picked = self.subtitles = None
        super().__init__(root)
        # The process has just started, so no import from an earlier run can be in use.
        for p in self.inbox.iterdir():
            if p.is_file():
                p.unlink(missing_ok=True)

    def device(self):
        return str(self.host.device() or 'Android')

    def look_back(self, files):
        """How the last runs ended goes to the diary: crashes, and the system stopping a montage."""
        try:
            crash = Path(files) / 'crash-seen.txt'
            if crash.is_file():
                self.journal.add('crash', text=crash.read_text(encoding='utf-8', errors='replace'))
                crash.unlink()
            known = {r.get('at') for r in self.journal.read() if r['k'] in ('killed', 'exit')}
            for x in reversed(json.loads(self.host.exits())):
                if x['at'] not in known:
                    # 125: a foreground service, that is a montage. An idle app is stopped all the time.
                    working = x['reason'] in (4, 5, 6) or x['reason'] in EXITS and x['importance'] <= 125
                    self.journal.add('killed' if working else 'exit', at=x['at'], why=EXITS.get(x['reason'], x['reason']), text=x['text'], importance=x['importance'], rss_mb=x['rss_mb'])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def dep(self):
        # Publishing uses youtube.py; the Google libraries are not part of the APK.
        return {**super().dep(), 'youtube': False}

    def new_job(self, label, fn, cleanup=(), keep_on_failure=()):
        def work(report):
            def tell(message):
                report(message)
                self.host.jobProgress(str(message))
            count = -1
            self.host.jobStarted(label)
            try:
                result = fn(tell)
                count = CHOOSE if result.get('planned') else result.get('count', QUIET)
                return result
            except autocut.Cancelled:
                count = QUIET
                raise
            finally:
                self.host.jobFinished(count)
        # Picked files are private copies: keep them for a retry, delete them after success.
        keep = tuple(keep_on_failure) + tuple(x for x in cleanup if x in (self.picked, self.subtitles))
        return super().new_job(label, work, cleanup, keep)

    def open_url(self, url):
        self.host.openUrl(url)

    def notify(self, text):
        self.host.alert(text)

    def keep(self, path, title):
        self.host.saveVideo(str(path), file_name(title))
        return True

    def reveal(self, b):
        raise ValueError('На Android сохраняй ролики в галерею.')

    def drop(self, ident):
        with self.lock:
            if self.active:
                raise ValueError('Дождись завершения текущей задачи.')
            old = self.inputs.pop(ident, None)
        if old:
            old[0].unlink(missing_ok=True)

    def pick_srt(self, fd, size, name):
        with os.fdopen(fd, 'rb') as stream:
            size = size if size > 0 else os.fstat(stream.fileno()).st_size
            self.drop(self.subtitles)
            self.subtitles = None
            self.subtitles = self.import_file(stream, size, name)
        return {'id': self.subtitles, 'name': self.inputs[self.subtitles][1]}

    def pick(self, fd, size, name, mime):
        """Copy the video behind an open file descriptor into the app and register it."""
        with os.fdopen(fd, 'rb') as stream:
            size = size if size > 0 else os.fstat(stream.fileno()).st_size
            if size <= 0:
                raise ValueError('Не удалось узнать размер файла. Сначала скачай видео на телефон.')
            if Path(name).suffix.lower() not in VIDEO:
                name += MIME_EXT.get(mime, '')
            if Path(name).suffix.lower() not in VIDEO:
                raise ValueError('Этот формат не поддерживается.')
            self.drop(self.picked)
            self.picked = None
            ident = self.import_file(Progress(stream, size, self.host.copyProgress), size, name)
        self.picked = ident
        return {'id': ident, 'name': self.inputs[ident][1], 'sidecar': None}


_server = None


def start(native, files, cache, stamp, host):
    """Start the loopback server once per process and return the address for the WebView."""
    global _server
    if _server is None:
        prepare_ffmpeg(native, files, cache, stamp)
        check_ffmpeg()
        _server = app.Server(AndroidDesk(Path(files) / 'Zyabick-Exports', host))
        _server.desk.look_back(files)
        threading.Thread(target=_server.serve_forever, daemon=True).start()
        _server.desk.watch()
    return f'http://{_server.host}/#{_server.desk.secret}'


def pick(fd, size, name, mime):
    return json.dumps(_server.desk.pick(fd, size, name, mime), ensure_ascii=False)


def pick_srt(fd, size, name):
    return json.dumps(_server.desk.pick_srt(fd, size, name), ensure_ascii=False)


def check_uploads():
    """Hourly work of CheckJob, also when the app is closed."""
    return str(len(_server.desk.check_uploads()[1]))


def save_clip(episode, clip):
    desk = _server.desk
    folder = desk.clip(episode, clip)
    desk.save_clip(folder, app.read_json(folder / 'YouTube.json'))
    return 'true'


def share_file(episode, clip, place):
    """The file for another platform: TikTok gets the one without the banner, «ad:…» the one with the advertiser's."""
    return clip_file(episode, clip, _server.desk.for_place(_server.desk.clip(episode, clip), 'ad' if place.startswith('ad:') else place)[0])


def save_report():
    path = next((_server.desk.root / '.report').glob('ShiroCut-report-*.txt'))
    _server.desk.host.saveText(str(path), path.name)
    return json.dumps(path.name)


def clip_file(episode, clip, name):
    """Checked path and texts of one finished clip, for the gallery and the share sheet."""
    if name not in app.MEDIA:
        raise ValueError('Файл не найден.')
    folder = _server.desk.clip(episode, clip)
    path = folder / name
    if not path.is_file():
        raise ValueError('Файл не найден.')
    meta = app.read_json(folder / 'YouTube.json')
    return json.dumps({'path': str(path), 'type': app.MEDIA[name].split(';')[0], 'title': meta['title'],
                       'description': meta['description']}, ensure_ascii=False)
