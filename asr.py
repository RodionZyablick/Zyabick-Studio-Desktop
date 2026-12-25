"""Offline speech recognition: sherpa-onnx with GigaAM v4 (Russian and English, with punctuation).

The engine is started as a program, like FFmpeg. On Android it is part of the APK; on Windows it is
downloaded together with the model. Every download is pinned by its SHA-256.
"""
from array import array
import hashlib, json, os, re, shutil, sys, tarfile, tempfile, wave
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

import autocut

BASE = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/'
MODEL = (BASE + 'asr-models/sherpa-onnx-nemo-transducer-punct-giga-am-v4-ru-en-2026-11-28.tar.bz2',
         'e4221f872c942dd8b552df3c855eb7a7a01ab11893a0aceae7578bef2b5b2b23', 166)
ENGINE = (BASE + 'v2.0.4/sherpa-onnx-v2.0.4-win-x64-shared-MT-Release-no-tts.tar.bz2',
          '156c0bc9d11c2e487988af145b1884e52b407930e4fbe5f0ff16fb65c7a639a8', 32)
FILES = ('encoder.int8.onnx', 'decoder.onnx', 'joiner.onnx', 'tokens.txt', 'LICENSE')
PROGRAMS = ('sherpa-onnx-offline.exe', 'onnxruntime.dll')
RATE, STEP = 16000, 320        # 20 ms steps when looking for a quiet place to cut
SHORT, LONG = 10, 22           # seconds in one piece
BATCH = 14                     # pieces per run: the model is loaded once for about five minutes of sound


class SpeechError(ValueError):
    pass


class Speech:
    def __init__(self, folder):
        self.folder = Path(folder)

    def engine(self):
        given = os.environ.get('ZYABICK_ASR')
        for path in (given, self.folder / PROGRAMS[0], shutil.which('sherpa-onnx-offline')):
            if path and Path(path).is_file():
                return str(path)
        return None

    def ready(self):
        return (self.folder / 'model.ok').is_file() and self.engine() is not None

    def possible(self):
        return self.engine() is not None or sys.platform == 'win32'

    def download_size(self):
        return (0 if (self.folder / 'model.ok').is_file() else MODEL[2]) + (0 if self.engine() else ENGINE[2])

    def install(self, report=print):
        if not self.possible():
            raise SpeechError('Поставь sherpa-onnx-offline в PATH, готовой сборки для этой системы нет.')
        self.folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.folder).free < 700e6:
            raise SpeechError('Для распознавания речи нужно 700 МБ свободного места.')
        if self.engine() is None:
            self._fetch(ENGINE, PROGRAMS, 'Скачиваю движок речи', report)
        if not (self.folder / 'model.ok').is_file():
            self._fetch(MODEL, FILES, 'Скачиваю модель речи', report)
            (self.folder / 'model.ok').write_text(MODEL[1], encoding='utf-8')

    def _fetch(self, source, names, label, report):
        url, digest, _ = source
        archive = self.folder / 'download.part'
        try:
            check, done, shown = hashlib.sha256(), 0, -1
            try:
                with urlopen(Request(url, headers={'User-Agent': 'speech-setup'}), timeout=60) as r, archive.open('wb') as f:
                    size = int(r.headers.get('Content-Length') or source[2] * 1e6)
                    while part := r.read(1 << 20):
                        check.update(part)
                        f.write(part)
                        done += len(part)
                        if done * 100 // size != shown:
                            shown = done * 100 // size
                            report(f'{label} · {min(shown, 100)}%')
            except (URLError, OSError) as e:
                raise SpeechError('Не удалось скачать. Проверь интернет и место на диске, потом повтори.') from e
            if check.hexdigest() != digest:
                raise SpeechError('Скачанный файл повреждён. Повтори загрузку.')
            report('Распаковываю')
            wanted = set(names)
            with tarfile.open(archive, 'r|bz2') as tar:
                for item in tar:
                    # Only known names go to disk, and never by the path from the archive.
                    name = item.name.rsplit('/', 1)[-1]
                    if item.isfile() and name in wanted:
                        with tar.extractfile(item) as src, (self.folder / (name + '.tmp')).open('wb') as dst:
                            shutil.copyfileobj(src, dst, 1 << 20)
                        os.replace(self.folder / (name + '.tmp'), self.folder / name)
                        wanted.discard(name)
                        if not wanted:
                            break
            if wanted:
                raise SpeechError('В архиве нет нужных файлов.')
        finally:
            archive.unlink(missing_ok=True)

    def words(self, video, report=print, audio=None):
        """[(start, end, word with its punctuation)] for the whole video."""
        if not self.ready():
            raise SpeechError('Распознавание речи ещё не установлено.')
        report('Достаю звук')
        # The engine gets short ASCII names relative to its folder: any user name in the path is fine.
        with tempfile.TemporaryDirectory(dir=self.folder) as temporary:
            work = Path(temporary)
            sound = work / 'all.wav'
            autocut.run([autocut.binary('ffmpeg'), '-v', 'error', '-nostdin', '-i', str(video), '-vn', '-map', '0:a:0' if audio is None else f'0:{audio}', '-ac', '1',
                         '-ar', str(RATE), '-c:a', 'pcm_s16le', str(sound)])
            with wave.open(str(sound), 'rb') as w:
                total = w.getnframes()
                pieces = cuts(w)
                result = []
                for n in range(0, len(pieces), BATCH):
                    report(f'Распознаю речь · {pieces[n][0] * 100 // max(1, total)}%')
                    part = pieces[n:n + BATCH]
                    names = []
                    for i, (a, b) in enumerate(part):
                        w.setpos(a)
                        name = f'{work.name}/{i}.wav'
                        with wave.open(str(self.folder / name), 'wb') as out:
                            out.setparams((1, 2, RATE, 0, 'NONE', ''))
                            out.writeframes(w.readframes(b - a))
                        names.append(name)
                    answers = self._recognize(names)
                    for (a, b), answer in zip(part, answers):
                        result += join(answer, a / RATE, b / RATE)
        return result

    def _recognize(self, names):
        # On Android the engine needs a newer C++ runtime than FFmpeg: it has its own library folder.
        libraries = os.environ.get('ZYABICK_ASR_LIBS')
        env = {**os.environ, 'LD_LIBRARY_PATH': libraries} if libraries else None
        threads = str(max(2, min(4, os.cpu_count() or 2)))
        out = autocut.run([self.engine(), '--encoder=encoder.int8.onnx', '--decoder=decoder.onnx', '--joiner=joiner.onnx',
                           '--tokens=tokens.txt', '--model-type=nemo_transducer', '--num-threads=' + threads, *names], self.folder, env)
        answers = [json.loads(line) for line in out.decode('utf-8', 'replace').splitlines() if line.startswith('{"')]
        if len(answers) != len(names):
            raise SpeechError('Движок речи вернул неполный ответ. Повтори монтаж.')
        return answers

    def cues(self, video, report=print, audio=None):
        return phrases(self.words(video, report, audio))


def cuts(w):
    """Split sound at the quietest places. Silent pieces are left out."""
    total = w.getnframes()
    level = []
    while data := w.readframes(STEP * 500):
        samples = array('h', data)
        if sys.byteorder == 'big':
            samples.byteswap()
        # Every eighth sample is enough to tell a pause from speech.
        for i in range(0, len(samples), STEP):
            part = samples[i:i + STEP:8]
            level.append(sum(map(abs, part)) / len(part))
    per, result, at = RATE // STEP, [], 0
    while at < len(level):
        end = min(len(level), at + LONG * per)
        if end < len(level):
            first = at + SHORT * per
            around = [sum(level[k:k + 10]) for k in range(first, end - 10)]
            end = first + min(range(len(around)), key=lambda k: (around[k], -k)) + 5
        if max(level[at:end]) > 60:
            result.append((at * STEP, min(total, end * STEP)))
        at = end
    return result


def join(answer, start, end):
    """Tokens of one piece to words. A token that begins with a space begins a word."""
    result = []
    for token, moment in zip(answer.get('tokens') or [], answer.get('timestamps') or []):
        moment += start
        if token.startswith((' ', '▁')) or not result:
            result.append([moment, moment, token.lstrip(' ▁')])
        else:
            result[-1][2] += token
            if any(c.isalnum() for c in token):
                result[-1][1] = moment
    words = [r for r in result if any(c.isalnum() for c in r[2])]
    for n, r in enumerate(words):
        following = words[n + 1][0] if n + 1 < len(words) else end
        # The model marks where a syllable begins; the last one lasts a little longer.
        r[1] = max(r[0] + .08, min(following, r[1] + .28))
    return [tuple(r) for r in words]


def phrases(words, most=12, pause=.7):
    """Words to lines at the end of a sentence, at a pause, or when a line gets long."""
    from studio import Cue
    result, line = [], []
    for n, word in enumerate(words):
        line.append(word)
        following = words[n + 1] if n + 1 < len(words) else None
        comma = len(line) >= 7 and word[2].endswith((',', ';', ':'))
        if following is None or re.search(r'[.!?…]["»]?$', word[2]) or following[0] - word[1] > pause or len(line) >= most or comma:
            result.append(Cue(line[0][0], line[-1][1], ' '.join(w for *_, w in line), tuple(line)))
            line = []
    return result
