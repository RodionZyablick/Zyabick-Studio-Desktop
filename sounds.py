"""What is heard in a video besides words: songs, laughter, screams, blows. Works on the device, nothing is sent.

The model is CED-mini (GPL-3.0) with the 527 sounds of AudioSet; sherpa-onnx starts it as a program, like asr.py.
Android has both inside the APK. Without them the program works as before."""
from concurrent.futures import ThreadPoolExecutor
import os, re, shutil, tempfile, wave
from pathlib import Path

import autocut

STEP = 5                       # seconds in one piece
RATE = 16000
GROUPS = {
    'speech': {'Speech', 'Male speech, man speaking', 'Female speech, woman speaking', 'Child speech, kid speaking', 'Conversation', 'Narration, monologue'},
    'music': {'Music', 'Pop music', 'Rock music', 'Song', 'Theme music', 'Electronic music'},
    'song': {'Singing', 'Male singing', 'Female singing', 'Child singing', 'Synthetic singing', 'Vocal music', 'Choir', 'A capella'},
    'laugh': {'Laughter', 'Giggle', 'Belly laugh', 'Chuckle, chortle', 'Snicker', 'Baby laughter'},
    'scream': {'Screaming', 'Shout', 'Yell', 'Battle cry', 'Children shouting', 'Roar'},
    'cry': {'Crying, sobbing', 'Whimper', 'Wail, moan'},
    'fight': {'Explosion', 'Gunshot, gunfire', 'Bang', 'Boom', 'Slap, smack', 'Whack, thwack', 'Smash, crash', 'Whoosh, swoosh, swish', 'Thump, thud'},
}
NAMES = {'laugh': 'смех', 'scream': 'крики', 'cry': 'плач', 'fight': 'удары и взрывы'}
# Heard at all, and worth this much next to movement (see autocut.interest).
LEAST, WEIGHT = .12, {'laugh': 9., 'scream': 7., 'cry': 7., 'fight': 5.}


def ready():
    return all(files())


def files():
    """(program, model, labels), each '' when it is not there."""
    program = os.environ.get('ZYABICK_TAGS') or shutil.which('sherpa-onnx-offline-audio-tagging') or ''
    given = (program, *(os.environ.get(k, '') for k in ('ZYABICK_TAGS_MODEL', 'ZYABICK_TAGS_LABELS')))
    return tuple(x if x and Path(x).is_file() else '' for x in given)


def listen(video, audio, report=lambda text: None):
    """One {group: probability} for every STEP seconds, or [] when it cannot be done."""
    if not ready():
        return []
    try:
        return _listen(video, audio, report)
    except (autocut.MediaCommandError, OSError):
        return []   # Only a help: a montage goes on without it.


def _listen(video, audio, report):
    program, model, labels = files()
    libraries = os.environ.get('ZYABICK_ASR_LIBS')
    env = {**os.environ, 'LD_LIBRARY_PATH': libraries} if libraries else None
    with tempfile.TemporaryDirectory() as folder:
        sound = Path(folder) / 'all.wav'
        autocut.run([autocut.binary('ffmpeg'), '-v', 'error', '-nostdin', '-i', str(video), '-vn', '-map', f'0:{audio}', '-ac', '1', '-ar', str(RATE), '-c:a', 'pcm_s16le', str(sound)])
        done = [0]

        def one(n, frames):
            piece = Path(folder) / f'{n}.wav'
            with wave.open(str(piece), 'wb') as out:
                out.setparams((1, 2, RATE, 0, 'NONE', ''))
                out.writeframes(frames)
            try:
                text = autocut.run([program, f'--ced-model={model}', f'--labels={labels}', '--top-k=25', '--num-threads=1', str(piece)], env=env).decode('utf-8', 'replace')
            finally:
                piece.unlink(missing_ok=True)
            done[0] += 1
            if done[0] % 5 == 0:
                report(f'Слушаю музыку, смех и крики · {min(99, done[0] * 100 // count)}%')
            return groups(text)

        with wave.open(str(sound), 'rb') as w:
            count = max(1, -(-w.getnframes() // (RATE * STEP)))
            result = []
            with ThreadPoolExecutor(max(1, min(4, (os.cpu_count() or 2) // 2))) as pool:
                # A few at a time: the sound of a whole film does not have to be in memory.
                for first in range(0, count, 16):
                    autocut.check()
                    parts = [(n, w.readframes(RATE * STEP)) for n in range(first, min(count, first + 16))]
                    result += pool.map(lambda x: one(*x), [x for x in parts if x[1]])
        return result


def groups(text):
    found = dict.fromkeys(GROUPS, 0.)
    for name, prob in re.findall(r'name="([^"]+)", index=\d+, prob=([\d.e-]+)', text):
        for group, names in GROUPS.items():
            if name in names:
                found[group] = round(max(found[group], float(prob)), 3)
    return found


def songs(heard, duration):
    """Openings and endings: 70-115 seconds of music or singing without talk, near the ends of an episode."""
    if duration < 900:
        return []
    # Music under a conversation also is music: the talk has to be weaker.
    score = [max(x['music'], x['song']) + .5 * x['song'] - x['speech'] for x in heard]
    found = []
    for first, last in ((0, 480), (duration - 420, duration)):
        best = None
        for size in range(70 // STEP, 115 // STEP + 1):
            for a in range(max(0, int(first // STEP)), min(len(score), int(last // STEP) + 1) - size + 1):
                part = score[a:a + size]
                if sum(x > .1 for x in part) < .9 * size or min(part[0], part[-1]) <= .1:
                    continue
                # The length of a song is known; of the longer runs of music take the clearest 90 seconds.
                worth = sum(part) / size - .015 * abs(size - 90 // STEP)
                if best is None or worth > best[0]:
                    best = worth, a * STEP, (a + size) * STEP
        if best and best[0] > .3:
            # The edges fall inside a piece.
            found.append((float(max(0, best[1] - 2)), float(min(duration, best[2] + 2))))
    return found


def lift(heard, count, fps):
    """Extra interest for every step of autocut.scan()."""
    result = [0.] * count
    for n, x in enumerate(heard):
        value = max(w * min(1., x[k] / .5) for k, w in WEIGHT.items() if x[k] >= LEAST) if any(x[k] >= LEAST for k in WEIGHT) else 0.
        for i in range(n * STEP * fps, min(count, (n + 1) * STEP * fps)):
            result[i] = value
    return result


def inside(heard, spans):
    """The strongest sounds of these places, in words for people."""
    best = dict.fromkeys(WEIGHT, 0.)
    for a, b in spans:
        for n in range(int(a // STEP), min(len(heard), int(b // STEP) + 1)):
            if min(b, (n + 1) * STEP) - max(a, n * STEP) >= 2:
                for k in best:
                    best[k] = max(best[k], heard[n][k])
    return [NAMES[k] for k in sorted(best, key=best.get, reverse=True) if best[k] >= 2 * LEAST][:2]
