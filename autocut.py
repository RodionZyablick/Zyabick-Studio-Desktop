import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime
import sys

from styles import MIN_SECONDS, MAX_SECONDS

BASE = Path(__file__).resolve().parent
FLAGS = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
FPS = 2


def binary(name):
    # The Android app starts FFmpeg from its own native library folder.
    given = os.environ.get('ZYABICK_' + name.upper())
    if given and Path(given).is_file():
        return given
    for folder in (BASE / 'bin', BASE):
        for suffix in ('.exe', ''):
            path = folder / (name + suffix)
            if path.is_file():
                return str(path)
    found = shutil.which(name)
    if not found:
        raise ValueError(f'Не найден {name}. Положи ffmpeg.exe и ffprobe.exe в папку bin.')
    return found


class MediaCommandError(RuntimeError):
    pass


class Killed(MediaCommandError):
    pass


class Cancelled(Exception):
    pass


# One job runs at a time, so one flag and the programs of that job are enough.
_stop, _programs, _guard = threading.Event(), set(), threading.Lock()


def stop():
    """End the current FFmpeg or speech program and refuse to start the next one."""
    with _guard:
        _stop.set()
        for program in _programs:
            program.kill()


def allow():
    _stop.clear()


def check():
    if _stop.is_set():
        raise Cancelled('Монтаж остановлен.')


def run(cmd, path=None, env=None, tell=None):
    """_run(), once more when the system itself has killed the program: phones do it to save memory."""
    try:
        return _run(cmd, path, env, tell)
    except Killed:
        # The half of a file from the first time has to go: without -y FFmpeg leaves it and does not even complain.
        return _run([cmd[0], '-y', *cmd[1:]] if '-nostdin' in cmd and '-y' not in cmd else cmd, path, env, tell)


def _run(cmd, path=None, env=None, tell=None):
    """Output of a program. tell(line) gets every line at once instead."""
    with tempfile.TemporaryFile() as errors:
        with _guard:
            check()
            proc = subprocess.Popen(cmd, cwd=path, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, creationflags=FLAGS)
            _programs.add(proc)
        try:
            if tell:
                for line in proc.stdout:
                    tell(line)
                out = b''
            else:
                out = proc.stdout.read()
            proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            with _guard:
                _programs.discard(proc)
        if proc.returncode:
            check()
            errors.seek(0)
            if proc.returncode == -9:
                raise Killed('Телефону не хватило памяти. Закрой другие приложения и попробуй снова.')
            text = errors.read().decode('utf-8', errors='replace').strip()
            # The cause comes first, the last lines only say that nothing was written.
            raise MediaCommandError((text if len(text) <= 1800 else text[:1200] + '\n...\n' + text[-600:]) or f'FFmpeg остановился с кодом {proc.returncode}.')
    return out


COMMENTARY = re.compile(r'comment|коммент', re.I)
SIGNS = re.compile(r'sign|song|forced|надпис|форс|песн|karaoke|караоке', re.I)


def tag(stream, name):
    return next((str(v) for k, v in stream.get('tags', {}).items() if k.lower() == name), '')


def russian(stream):
    return tag(stream, 'language').lower() in ('ru', 'rus', 'ru-ru') or bool(re.search(r'\brus|русск', tag(stream, 'title'), re.I))


def own_subtitles(source, ffprobe, audio):
    """Number of the full Russian subtitles inside the file, or None.
    They are for another language's voices: under a Russian dub the words on screen must be the words that are heard."""
    streams = json.loads(run([ffprobe, '-v', 'error', '-show_streams', '-of', 'json', str(source)])).get('streams', [])
    voice = next((s for s in streams if s['index'] == audio), None)
    if voice and (russian(voice) or tag(voice, 'language').lower() in ('', 'und')):
        return None
    return next((s['index'] for s in streams if s.get('codec_type') == 'subtitle' and s.get('codec_name') in ('ass', 'ssa', 'subrip', 'mov_text', 'webvtt')
                 and russian(s) and not s.get('disposition', {}).get('forced') and not SIGNS.search(tag(s, 'title'))), None)


def probe(source, ffprobe):
    try:
        data = json.loads(run([ffprobe, '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(source)]))
    except (MediaCommandError, json.JSONDecodeError) as exc:
        raise ValueError('Не удалось прочитать видео. Файл повреждён или формат не поддерживается. Выбери другую копию.') from exc
    vid = next((s for s in data.get('streams', []) if s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic')), None)
    if vid is None:
        raise ValueError('В файле нет видеодорожки.')
    # Releases often carry the original first and the Russian voices second.
    audio = max((s for s in data['streams'] if s.get('codec_type') == 'audio'), default=None, key=lambda s: (
        not COMMENTARY.search(tag(s, 'title')), russian(s), s.get('disposition', {}).get('default', 0), -s['index']))
    duration = next((float(v) for v in (vid.get('duration'), data['format'].get('duration')) if v not in (None, 'N/A')), 0)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('Не удалось определить длительность видео.')
    return duration, vid['index'], audio['index'] if audio else None


def parse_stamp(s):
    if not s.strip():
        return None
    parts = s.strip().replace(',', '.').split(':')
    if not 1 <= len(parts) <= 3 or any(not re.fullmatch(r'\d+(?:\.\d+)?', p) for p in parts):
        raise ValueError('Укажи начало в секундах или в формате ММ:СС (например 2:14).')
    values = [float(p) for p in parts]
    if not all(math.isfinite(v) for v in values) or any(v >= 60 for v in values[1:]):
        raise ValueError('Некорректное время начала.')
    return sum(v * 60 ** i for i, v in enumerate(reversed(values)))


def scan(ff, source, vid, start, length):
    raw = run([ff, '-v', 'error', '-nostdin', '-ss', f'{start:.3f}', '-i', str(source), '-t', f'{length:.3f}',
               '-map', f'0:{vid}', '-an', '-vf', 'fps=2,scale=64:36:flags=area,format=gray',
               '-threads', '1', '-pix_fmt', 'gray', '-f', 'rawvideo', 'pipe:1'])
    size = 64 * 36
    prev = None
    scores = []
    for offset in range(0, len(raw) - size + 1, size):
        frame = raw[offset:offset + size]
        if prev is None:
            scores.append(0)
        else:
            dif = sum(abs(a - b) for a, b in zip(prev, frame)) / size
            # Cap isolated flashes; prefer windows with sustained activity.
            scores.append(min(24, dif) + min(8, max(0, dif - 12)))
        prev = frame
    return scores


def plan(duration, target, movement, scan_start=0, manual=None, speech=()):
    end = math.floor(duration * 30) / 30
    if end + 1e-6 < target:
        raise ValueError(f'Видео короче цели ({target} с). Выбери более длинный исходник.')
    window = min(60.0, end)
    prefix = [0.0]
    for value in movement:
        prefix.append(prefix[-1] + value)

    def score(start, length):
        a = min(len(movement), max(0, round((start - scan_start) * FPS)))
        b = min(len(movement), max(a, round((start + length - scan_start) * FPS)))
        return (prefix[b] - prefix[a]) / max(1, b - a)

    if manual is not None:
        start = math.floor(manual * 30 + 1e-6) / 30
        if start + target > end + 1e-6:
            raise ValueError('После указанного таймкода недостаточно видео для выбранной длины.')
        window = min(window, end - start)
    else:
        candidates = sorted(set([end - window] + [n / FPS for n in range(0, int((end - window) * FPS) + 1)]))
        start = max(candidates, key=lambda k: score(k, window))
    total_frames = target * 30
    length_frames = [round(total_frames * .29), round(total_frames * .33)]
    length_frames += [total_frames - sum(length_frames)]
    base_frame = round(start * 30)
    window_frames = min(math.floor(window * 30 + 1e-6), round(end * 30) - base_frame)
    extra = max(0, window_frames - total_frames)
    slack = [extra // 3, extra // 3, extra - 2 * (extra // 3)]
    out = []
    speech = [(a,b) for a,b in speech if b>=start and a<=start+window]
    def mid_phrase(t):
        return any(a+.10<t<b-.10 for a,b in speech)
    for i, size in enumerate(length_frames):
        options = set(range(0, slack[i] + 1, 3 if speech else 15)) | {slack[i]}
        for a,b in speech:
            for boundary in (a,b):
                frame=round(boundary*30)-base_frame
                for d in (frame,frame-size):
                    if 0<=d<=slack[i]:
                        options.add(d)
        def rank(d):
            a=(base_frame+d)/30
            return (-(mid_phrase(a)+mid_phrase(a+size/30)),score(a,size/30),-d)
        shift = max(options, key=rank)
        out.append(((base_frame + shift) / 30, size / 30))
        base_frame += size + slack[i]
    return out


def continuous_plan(duration, target, start, end, movement, speech, lead=()):
    """Choose the best whole take inside a ranked scene, with unbroken timeline.

    lead: [(time, strength)] of lines; prefer a take that opens with a strong one."""
    first = max(0, math.ceil(start * 30 - 1e-6))
    last = math.floor(min(duration, end) * 30 + 1e-6) - target * 30
    if last < first:
        # A source exactly target-long can carry rounding at the decoded edge.
        if first > last + 1 or last < 0:
            raise ValueError('Не хватает кадров для выбранной длительности.')
        first = last
    speech = sorted((a,b) for a,b in speech if a < end and b > start)
    merged = []
    for a,b in speech:
        if merged and a <= merged[-1][1]:
            merged[-1]=(merged[-1][0], max(b,merged[-1][1]))
        else:
            merged.append((a,b))
    prefix = [0.]
    for v in movement:
        prefix.append(prefix[-1]+v)

    def rank(frame):
        a = frame/30
        b = a+target
        cuts = sum(any(x+.05<t<y-.05 for x,y in merged) for t in (a,b))
        i,j = (min(len(movement), max(0, round(t*FPS))) for t in (a,b))
        motion = (prefix[j]-prefix[i])/max(1,j-i)
        dialogue = sum(max(0.,min(b,y)-max(a,x)) for x,y in merged)/target
        # Whole steps, so that motion still decides between equally good openings.
        opens = max((1+max(0,min(3,round(power))) for x,power in lead if -.05 <= x-a <= .7), default=0)
        return (dialogue>=.02,-cuts,opens,motion+7*min(.65,dialogue),-frame)

    starts = set(range(first,last+1,6)) | {last}
    starts |= {f for a,b in merged for t in (a,b) for f in (math.floor(t*30)+1,math.ceil((t-target)*30)-1,math.floor((t-.25)*30))
               if first<=f<=last} if lead else {f for a,b in merged for t in (a,b) for f in (math.floor(t*30)+1,math.ceil((t-target)*30)-1)
               if first<=f<=last}
    starts |= {f for x,_ in lead for f in (math.ceil((x-.25)*30),) if first<=f<=last}
    return [(max(starts,key=rank)/30,float(target))]


def loudness(ff, source, audio):
    """Sound level in dB for every step of scan(). Empty when the sound cannot be measured."""
    try:
        raw = run([ff, '-v', 'error', '-nostdin', '-i', str(source), '-map', f'0:{audio}', '-vn', '-af',
                   f'aresample=8000:async=1:first_pts=0,aformat=channel_layouts=mono,asetnsamples={8000 // FPS},astats=metadata=1:reset=1,'
                   'ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=-', '-f', 'null', '-'])
    except MediaCommandError:
        return []
    return [max(-90., float(x)) if x != b'nan' else -90. for x in re.findall(rb'RMS_level=(-?[\d.]+|-?inf|nan)', raw)]


def interest(movement, levels, lines, duration):
    """Movement plus shouts, blows and music peaks; the opening and ending songs count as nothing.

    lines: [(start, end)] of speech."""
    result = [float(x) for x in movement]
    heard = sorted(x for x in levels if x > -60)
    if heard:
        usual = heard[len(heard) // 2]
        for i, level in enumerate(levels[:len(result)]):
            # Sound twice as loud as usual (6 dB) weighs as much as lively movement.
            result[i] += 5 * min(2., max(0., level - usual) / 6)
    if duration >= 600:
        at = 0.
        for a, b in [*sorted(lines), (duration, duration)]:
            # A song of an episode takes about 90 seconds, without a single line.
            if 75 <= a - at <= 115:
                for i in range(round(at * FPS), min(len(result), round(a * FPS))):
                    result[i] = 0.
            at = max(at, b)
    return result


SONG = re.compile(r'^\W*(?:op(?:ening)?|ed|ending|intro|outro|credits|опенинг|эндинг|заставка|титры|интро)(?:\W|\d|$)', re.I)


def chapters(source):
    """Opening and ending as the file itself marks them."""
    try:
        found = json.loads(run([binary('ffprobe'), '-v', 'error', '-show_chapters', '-of', 'json', str(source)])).get('chapters') or []
        spans = [(float(c['start_time']), float(c['end_time'])) for c in found if SONG.search(str((c.get('tags') or {}).get('title', '')))]
    except (MediaCommandError, ValueError, KeyError, TypeError):
        return []
    return [(a, b) for a, b in spans if 20 <= b - a <= 200]


def same_sound(levels, other, least=50):
    """Stretches of `levels` that sound like a stretch of another episode: its opening and ending.

    The loudness curves are compared at every shift, smoothed, so a different encoder does not matter."""
    def curve(x):   # One value a second, without the overall volume.
        return [sum(x[i:i + FPS]) / FPS for i in range(0, len(x) - FPS + 1, FPS)]
    a, b = curve(levels), curve(other)
    best = {}
    for shift in range(-600, 601):
        first, last = max(0, -shift), min(len(a), len(b) - shift)
        if last - first < least:
            continue
        sx = sy = xx = yy = xy = 0.
        for i in range(first, last):
            x, y = a[i], b[i + shift]
            sx += x; sy += y; xx += x * x; yy += y * y; xy += x * y
            if i - first >= least:
                p, q = a[i - least], b[i - least + shift]
                sx -= p; sy -= q; xx -= p * p; yy -= q * q; xy -= p * q
            if i - first >= least - 1:
                vx, vy = xx - sx * sx / least, yy - sy * sy / least
                # Silence is alike everywhere: a song has a curve of its own.
                if vx > .8 * least and vy > .8 * least and xy - sx * sy / least > .93 * math.sqrt(vx * vy):
                    best.setdefault(shift, []).append(i - least + 1)
    spans = []
    for starts in best.values():
        begin = previous = starts[0]
        for t in [*starts[1:], None]:
            if t is None or t > previous + 3:
                spans.append((float(begin), float(previous + least)))
                begin = t
            previous = t
    joined = []
    for a, b in sorted(spans):
        if joined and a <= joined[-1][1] + 3:
            joined[-1] = (joined[-1][0], max(b, joined[-1][1]))
        else:
            joined.append((a, b))
    return [(a, b) for a, b in joined if b - a <= 240]


def music(levels, lines, duration):
    """An opening or ending by its sound alone: about 90 seconds of louder sound without a pause, near the ends of an episode."""
    heard = sorted(x for x in levels if x > -60)
    if duration < 1080 or not heard:
        return []
    size, usual, found = 87 * FPS, heard[len(heard) // 2], []
    quiet, total = [0], [0.]
    for x in levels:
        quiet.append(quiet[-1] + (x < usual))
        total.append(total[-1] + max(-60., x))
    for first, last in ((0, 420), (duration - 330, duration)):
        best = None
        for i in range(max(0, int(first * FPS)), min(len(levels) - size, int(last * FPS))):
            loud = (total[i + size] - total[i]) / size - usual
            if quiet[i + size] - quiet[i] <= .04 * size and loud >= 3 and (best is None or loud > best[0]):
                best = loud, i / FPS
        if best:
            found.append((best[1], best[1] + size / FPS))
    return found


def shots(ff, source, vid, start, length):
    """Times when the picture changes to another shot. Without them the plan still works from speech."""
    early = lead(source, start)
    try:
        raw = run([ff, '-v', 'error', '-nostdin', '-ss', f'{start - early:.3f}', '-i', str(source), '-t', f'{early + length:.3f}',
                   '-map', f'0:{vid}', '-an', '-vf', 'scale=160:90,scdet=t=9,metadata=mode=print:key=lavfi.scd.time:file=-',
                   '-f', 'null', '-'])
    except MediaCommandError:
        return []
    found = (start - early + float(x) for x in re.findall(rb'lavfi\.scd\.time=([\d.]+)', raw))
    return [t for t in found if t >= start]


# The channel's manual editing: two to four takes of up to 14 seconds, at least 3 seconds skipped between them.
TAKE_MIN, TAKE_MAX = 7.0, 14.0
TOTAL = 32.0  # The channel's own Shorts last 31-33 seconds, however many takes they have.
# Seconds left out between takes: least, most, and from where a longer jump begins to cost.
SKIPS = {'close': (3.0, 20.0, 8.0), 'smooth': (5.0, 10.0, 8.0), 'wide': (8.0, 35.0, 20.0)}
TAKES = (2, 3, 4)
SHORTEST = 2 * TAKE_MIN + SKIPS['close'][0]


def montage_plan(duration, start, end, movement, lines, changes=(), takes=0, strength=None, avoid=(), skip='close'):
    """Choose takes of one scene so that every join falls between phrases.

    lines: [(start, end, text)]; changes: shot changes; takes: 2-4, 0 decides by the scene.
    A scene too short for the requested number gets fewer takes.
    avoid: [(start, end, weight)] that another version or another clip has already shown.
    skip: a key of SKIPS; a video too short for wide jumps gets close ones."""
    least, most, free = SKIPS[skip]
    first, last = math.ceil(max(0, start) * 30 - 1e-6), math.floor(min(duration, end) * 30 + 1e-6)
    lines = sorted(x for x in lines if x[0] < end + 3 and x[1] > start - 3)
    changes = sorted(x for x in changes if start <= x <= end)
    # A join on a change of the picture looks like an ordinary cut of the episode itself.
    hidden = 1.8 if skip == 'smooth' else .6
    prefix = [0.0]
    for value in movement:
        prefix.append(prefix[-1] + value)

    def moved(a, b):
        i, j = (min(len(movement), max(0, round(t * FPS))) for t in (a, b))
        return (prefix[j] - prefix[i]) / max(1, j - i)

    usual = moved(first / 30, last / 30) + 1
    merged = []
    for a, b, _ in lines:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(b, merged[-1][1])
        else:
            merged.append([a, b])

    def broken(t):
        """How badly a join at this moment tears the speech."""
        if any(a + .05 < t < b - .05 for a, b, _ in lines):
            return 6.0
        before = max((x for x in lines if x[1] <= t + .05), key=lambda x: x[1], default=None)
        after = next((x for x in lines if x[0] >= t - .05), None)
        if before and after and after[0] - before[1] < .6 and not re.search(r'[.!?…]["»”)]*\s*$', before[2]):
            return 2.5
        return 0.0

    def enter(frame):
        t = frame / 30
        cost = broken(t)
        if any(-.01 <= t - x <= .04 for x in changes):
            cost -= hidden
        elif any(.01 < x - t < .4 for x in changes):
            cost += 1  # A flash of the previous shot.
        return cost

    def leave(frame):
        t = frame / 30
        cost = broken(t)
        if any(-.01 <= x - t <= .04 for x in changes):
            cost -= hidden
        elif any(.01 < t - x < .4 for x in changes):
            cost += 1
        return cost

    def unanswered(frame):
        """A question right before a skip loses its answer; at the very end it is a good cliffhanger."""
        t = frame / 30
        before = max((x for x in lines if x[1] <= t + .05), key=lambda x: x[1], default=None)
        return 1.0 if before and '?' in before[2][-3:] and any(0 <= x[0] - before[1] < 2.5 for x in lines) else 0.0

    def opening(frame):
        t = frame / 30
        return max((.6 * (1 + max(0, min(3, round(strength(w) if strength else 0)))) for a, _, w in lines if -.05 <= a - t <= .7), default=0)

    def power(text):
        return max(0, min(3, strength(text))) if strength else 0

    def waiting(frame):
        """Seconds of nothing at the start of a take: no line and no action."""
        t = frame / 30
        delay = max(0, min((max(0, x[0] - t) for x in lines if x[1] > t + .1), default=4) - 1)
        return .3 * min(3, delay) if moved(t, t + 2) < usual else 0

    def ending(frame):
        """The last words stay with the viewer: a question or a shout makes them want more."""
        t = frame / 30
        return max((.5 * (1 + power(w)) for _, b, w in lines if -.05 <= t - b <= .7), default=0)

    grid = set(range(first, last + 1, 30)) | {last}
    begins, ends = set(grid), set(grid)
    for a, b, _ in lines:
        quiet = max((y for _, y, _ in lines if y <= a + .05), default=0)
        begins.add(math.ceil(max(a - .15, min(quiet, a)) * 30 - 1e-6))
        loud = min((x for x, _, _ in lines if x >= b - .05), default=duration)
        ends.add(math.floor(min(b + .25, max(loud, b)) * 30 + 1e-6))
    begins |= {math.ceil(x * 30 - 1e-3) for x in changes}
    ends |= {math.floor(x * 30 + 1e-3) for x in changes}
    begins, ends = ({f for f in group if first <= f <= last} for group in (begins, ends))

    costs = {f: leave(f) for f in ends}
    options = []
    for a in sorted(begins):
        cost = enter(a) + waiting(a)
        for b in ends:
            length = (b - a) / 30
            if not TAKE_MIN - 1e-6 <= length <= TAKE_MAX + 1e-6:
                continue
            seen = sum(weight * max(0., min(b / 30, y) - max(a / 30, x)) for x, y, weight in avoid) / length
            best = max((power(w) for x, y, w in lines if a / 30 <= x + .05 and y <= b / 30 + .05), default=0)
            spoken = sum(max(0., min(b / 30, y) - max(a / 30, x)) for x, y in merged) / length
            options.append((a, b, 2 * min(2, moved(a / 30, b / 30) / usual) + 4 * min(.65, spoken) + .5 * best
                            - .5 * max(0, 9 - length) - cost - costs[b] - seen))
    # The best chain of n takes for every possible end of the last one and every total length in seconds.
    chain = {}
    for a, b, value in options:
        value += opening(a)
        key = b, round((b - a) / 30)
        if key not in chain or value > chain[key][0]:
            chain[key] = (value, [(a, b)])
    starts = {}
    for a, b, value in options:
        starts.setdefault(a, []).append((b, value))
    found = {}
    questions = {f: unanswered(f) for f in ends}
    for n in TAKES:
        links = {}
        for a in starts:
            best = links[a] = {}
            for (b, total), (value, _) in chain.items():
                if least - 1e-6 <= (a - b) / 30 <= most:
                    value -= questions[b] + .12 * max(0, (a - b) / 30 - free)
                    if total not in best or value > best[total][0]:
                        best[total] = (value, b)
        longer = {}
        for a, best in links.items():
            for total, (before, joint) in best.items():
                for b, value in starts[a]:
                    key = b, total + round((b - a) / 30)
                    if key[1] <= TOTAL + 8 and (key not in longer or before + value > longer[key][0]):
                        longer[key] = (before + value, (joint, total), a)
        chain = {key: (value, chain[old][1] + [(a, key[0])]) for key, (value, old, a) in longer.items()}
        if not chain:
            break
        goal = min(TOTAL, n * (TAKE_MAX - 1))  # Two takes are not stretched to reach the usual length.
        value, spans = max((((v + ending(x[-1][1])) / n - .6 * max(0, abs(sum(b - a for a, b in x) / 30 - goal) - 1), x) for v, x in chain.values()), key=lambda x: (x[0], -x[1][0][0]))
        found[n] = (value - .6 * (TOTAL - goal), spans)
    if not found and skip != 'close':
        return montage_plan(duration, start, end, movement, lines, changes, takes, strength, avoid)
    if not found:
        raise ValueError('Не хватает видео хотя бы на два фрагмента.')
    count = min(takes, max(found)) if takes else max(found, key=lambda n: found[n][0])
    return [(a / 30, (b - a) / 30) for a, b in found[count][1]]


def framing(width, height, crop):
    if crop:
        return f'scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,crop={width}:{height}'
    return f'scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2'


def lead(source, start):
    """Seconds to read before a cut, so that its first picture is already decoded.
    A .ts file has no index: after a seek there is no picture until the next key frame, which can take ten seconds."""
    return min(start, 12.0 if Path(source).suffix.lower() == '.ts' else .5)


# Short pushes towards the picture: how far, and the least seconds between two of them.
ENERGY = {'off': (0, 0), 'soft': (.06, 4.0), 'strong': (.11, 2.5)}
PUSH = .45


def punches(segments, lines, energy, joined=True):
    """[(second, size)]: at the start, at every join (unless it has to stay unnoticed) and on the strongest lines. lines: [(start, strength)]."""
    size, apart = ENERGY[energy]
    if not size:
        return []
    joins, t = [], 0
    for _, length in segments:
        joins.append(round(t, 3))
        t += length
    chosen = list(joins) if joined else joins[:1]
    for power, start in sorted(((s, a) for a, s in lines if s >= 2), key=lambda x: (-x[0], x[1])):
        if all(abs(start - x) >= apart for x in chosen + joins) and start < t - 1:
            chosen.append(round(start, 3))
    return [(x, size) for x in sorted(chosen)]


def pushed(moments, width, height, fps):
    """The picture jumps closer and glides back. Captions are drawn later and stay still."""
    zoom = '+'.join(f'{size}*between(on,{round(at * fps)},{round((at + PUSH) * fps)})*(1-(on-{round(at * fps)})/{round(PUSH * fps)})' for at, size in moments)
    return f"zoompan=z='1+{zoom}':d=1:x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':s={width}x{height}:fps={fps}"


BANNER_SECONDS = 5.0


def banner_size(picture, width, height, low):
    info = json.loads(run([binary('ffprobe'), '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'json', str(picture)]))['streams'][0]
    scale = min(width * .6 / info['width'], height * (.115 if low else .16) / info['height'])
    return max(2, round(info['width'] * scale / 2) * 2), max(2, round(info['height'] * scale / 2) * 2)


def banner_place(source, segments, vid, crop, width, height, picture, lines, karaoke):
    """(picture, w, h, second, x, y): five seconds in the middle of the clip, over the emptiest part of the picture,
    not over a join, the headline, the captions or, when possible, a strong line."""
    total = sum(n for _, n in segments)
    side = 40
    rows = []   # One small grey picture per second of the clip.
    joins, t = [], 0
    for start, length in segments:
        if t:
            joins.append(t)
        early = lead(source, start)
        raw = run([binary('ffmpeg'), '-v', 'error', '-nostdin', '-ss', f'{start - early:.3f}', '-t', f'{early + length:.3f}', '-i', str(source), '-map', f'0:{vid}', '-an',
                   '-vf', f'{framing(width // 4 * 2, height // 4 * 2, crop)},trim=start={early:.3f},setpts=PTS-STARTPTS,fps=1,scale={side}:{side}:flags=area,format=gray', '-f', 'rawvideo', '-'])
        rows += [(t + n, raw[n * side * side:(n + 1) * side * side]) for n in range(len(raw) // (side * side))]
        t += length
    w, h = banner_size(picture, width, height, False)
    gap = round(width * .035)
    places = [(w, h, x, gap) for x in dict.fromkeys(((width - w) // 2, gap, width - w - gap))]
    if karaoke:   # Below the captions there is a free strip.
        lw, lh = banner_size(picture, width, height, True)
        places.append((lw, lh, (width - lw) // 2, height - lh - round(height * .012)))

    def busy(frame, x, y, w, h):
        left, right = x * side // width, min(side - 1, -(-(x + w) * side // width))
        top, bottom = y * side // height, min(side - 1, -(-(y + h) * side // height))
        cells = [abs(frame[j * side + i] - frame[j * side + i + 1]) + abs(frame[j * side + i] - frame[j * side + side + i])
                 for j in range(top, bottom) for i in range(left, right)]
        return sum(cells) / max(1, len(cells))

    best = None
    for n in range(math.ceil(max(4, total * .3) * 2), int(max(4, min(total * .8, total - 2) - BANNER_SECONDS) * 2) + 1):
        at = n / 2
        cost = 6 * any(at - .3 < x < at + BANNER_SECONDS + .3 for x in joins) + 2 * max((s for a, b, s in lines if a < at + 2 and b > at), default=0)
        frames = [f for s, f in rows if at - .5 <= s <= at + BANNER_SECONDS]
        for pw, ph, x, y in places:
            value = cost + sum(busy(f, x, y, pw, ph) for f in frames) / max(1, len(frames))
            if best is None or value < best[0]:
                best = value, (str(Path(picture).resolve()), pw, ph, at, x, y)
    return best[1]


def shown_for(place):
    return place[6] if len(place) > 6 else BANNER_SECONDS


def banner_input(place):
    return ['-loop', '1', '-framerate', '30', '-t', f'{shown_for(place)}', '-i', place[0]] if place else []


def banner_graph(video, number, place, ass, clean=False):
    """Captions over [video], and over them the banner from input `number`, as [v]. clean: the same without the banner as [clean]."""
    if not place:
        return f'[{video}]{ass}[v]'
    _, w, h, at, x, y = place[:6]
    long = shown_for(place)
    return (f'[{number}:v]scale={w}:{h},format=yuva420p,fade=t=in:d=0.3:alpha=1,fade=t=out:st={long - .3:.3f}:d=0.3:alpha=1,setpts=PTS+{at}/TB[banner];'
            f"[{video}]{ass}{',split[text][plain];[plain]format=yuv420p[clean]' if clean else '[text]'};[text][banner]overlay={x}:{y}:eof_action=pass:enable='between(t,{at},{at + long:.3f})',format=yuv420p[v]")


def joints(source, vid, segments, lines, duration):
    """[(seconds of common sound on each side, seconds of a dissolve)] for every join, so that it is hardly noticed.

    The sound of one take flows into the next where nobody speaks. The picture dissolves only
    when the shot itself does not change there: a cut between two shots is already natural."""
    found = []
    for (a, n), (b, _) in zip(segments, segments[1:]):
        end = a + n
        if b < end:   # The best moment in front of its own scene: an honest cut.
            found.append((.05, 0))
            continue
        after = min((x for x, y in lines if y > end + .05), default=duration) - end
        before = b - max((y for x, y in lines if x < b - .05), default=0)
        side = round(max(.06, min(.45, after, before, duration - end, b, lead(source, b) - .02)), 3)
        cut = lambda t: any(abs(x - t) <= .07 for x in shots(binary('ffmpeg'), source, vid, max(0, t - .3), .6))
        found.append((side, 0 if cut(b) and cut(end) else .2))
    return found


# (threads of every decoder, threads of the filters, threads of the encoder, pictures it looks ahead). The second is for a phone that could not do the first.
USUAL, LIGHT = (2, 2, 4, 15), (1, 1, 2, 10)


def render(source, folder, segments, vid, audio, width, height, fps, crop, name, tell=lambda percent: None, moments=(), banner=None, joins=(), clean=None):
    """One finished clip. A phone may have no memory for it: then once more, slower and with much less at a time."""
    same = (source, folder, segments, vid, audio, width, height, fps, crop)
    clean = clean if banner else None
    try:
        return _render(*same, name, tell, moments, banner, joins, clean, USUAL)
    except MediaCommandError as e:
        if 'no space left' in str(e).lower():
            raise
        first = e
    # Without dissolves too, if it was not about memory: a plain join is better than no clip.
    if not isinstance(first, Killed):
        joins = [(side, 0) for side, _ in joins]
    try:
        if not clean:
            return _render(*same, name, tell, moments, banner, joins, None, LIGHT)
        # Two files one after the other instead of both at once.
        _render(*same, clean, tell, moments, None, joins, None, LIGHT)
        _run([binary('ffmpeg'), '-v', 'error', '-nostdin', '-y', '-threads', '1', '-i', clean, *banner_input(banner), '-filter_complex', banner_graph('0:v', 1, banner, 'null'), '-map', '[v]', '-map', '0:a',
              '-map_metadata', '-1', *_picture(LIGHT), '-c:a', 'copy', '-movflags', '+faststart', name], folder)
    except MediaCommandError as e:
        raise type(e)(str(e) if str(e) == str(first) else f'{e}\nПервая попытка: {first}') from None


def _picture(load):
    return ['-c:v', 'libx264', '-preset', 'fast', '-crf', '19', '-threads', str(load[2]), '-rc-lookahead', str(load[3]), '-pix_fmt', 'yuv420p']


def _render(source, folder, segments, vid, audio, width, height, fps, crop, name, tell, moments, banner, joins, clean, load):
    """Cut, join and burn Short.ass in one pass: faster than three encodes, and nothing is lost between them.
    clean: a second file, the same clip without the banner."""
    inputs, chains = [], []
    joins = list(joins) or [(0, 0)] * (len(segments) - 1)
    # FFmpeg 7, the one in the phone, forgets the rate after trim and setpts, and xfade refuses to start without it. 6.1 and 9 do not mind.
    steady = f',fps={fps}'
    for n, (start, length) in enumerate(segments):
        early = math.floor(lead(source, start) * fps) / fps
        # What the neighbours share: sound on both sides of a join, pictures of a dissolve.
        (before, melt), (after, melted) = joins[n - 1] if n else (0, 0), joins[n] if n < len(joins) else (0, 0)
        ahead, behind = min(round(melt / 2 * fps), round(early * fps)), round(melted / 2 * fps)
        inputs += ['-threads', str(load[0]), '-ss', f'{start - early:.6f}', '-t', f'{early + length + 1:.6f}', '-i', str(source)]
        chains.append(f'[{n}:{vid}]{framing(width, height, crop)},setsar=1,fps={fps}:start_time=0,trim=start_frame={round(early * fps) - ahead},tpad=stop_mode=clone:stop_duration=2,'
                      f'setpts=PTS-STARTPTS,trim=end_frame={round(length * fps) + ahead + behind},setpts=PTS-STARTPTS,settb=1/{fps}{steady}[v{n}]')
        sound = f'[{n}:{audio}]aresample=48000:async=1:first_pts=0,atrim=start_sample={round((early - before) * 48000)},asetpts=PTS-STARTPTS,' if audio is not None else 'anullsrc=r=48000:cl=stereo,'
        fade = f',afade=t=in:d=0.05,afade=t=out:st={length - .15:.6f}:d=0.15' if len(segments) > 1 and not before and not after else ''
        chains.append(f'{sound}aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=end_sample={round((length + before + after) * 48000)},asetpts=PTS-STARTPTS{fade}[a{n}]')
    fonts = ':fontsdir=fonts' if (Path(folder) / 'fonts').is_dir() else ''
    video, heard, played = 'v0', 'a0', round(segments[0][1] * fps)
    for n, (side, melt) in enumerate(joins, 1):
        frames = 2 * round(melt / 2 * fps)
        if frames:
            # Both sides give half of the dissolve, so its middle stays where the cut would be.
            chains.append(f'[{video}][v{n}]xfade=transition=fade:duration={frames / fps:.6f}:offset={(played - frames // 2) / fps:.6f},settb=1/{fps}{steady}[p{n}]')
        else:
            chains.append(f'[{video}][v{n}]concat=n=2:v=1:a=0,settb=1/{fps}{steady}[p{n}]')
        chains.append(f'[{heard}][a{n}]acrossfade=d={2 * side:.6f}:c1=qsin:c2=qsin[s{n}]' if side else f'[{heard}][a{n}]concat=n=2:v=0:a=1[s{n}]')
        video, heard, played = f'p{n}', f's{n}', played + round(segments[n][1] * fps)
    chains.append(f'[{video}]null[joined];[{heard}]anull[a]')
    zoom = pushed(moments, width, height, fps) + ',' if moments else ''
    inputs += banner_input(banner)
    chains.append(banner_graph('joined', len(segments), banner, f'{zoom}ass=Short.ass{fonts}', bool(clean)))
    total, shown = sum(n for _, n in segments), [-2]

    def progress(line):
        if line.startswith(b'out_time_us=') and line[12:].strip().isdigit():
            percent = min(99, int(int(line[12:]) / 1e4 / total))
            if percent >= shown[0] + 2:
                shown[0] = percent
                tell(percent)
    if clean:
        chains[-2] = chains[-2].replace('anull[a]', 'asplit[a][same]')
    out = lambda video, sound, file: ['-map', video, '-map', sound,
         '-map_metadata', '-1', '-map_chapters', '-1', *_picture(load),
         '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', file]
    _run([binary('ffmpeg'), '-v', 'error', '-nostdin', '-y', '-progress', 'pipe:1', '-filter_complex_threads', str(load[1]), *inputs, '-filter_complex', ';'.join(chains),
         *out('[v]', '[a]', name), *(out('[clean]', '[same]', clean) if clean else [])], folder, None, progress)


def cut(source, output, target=44, start=None, mode='fit', keep_audio=True, width=1080, inform=print, speech=(), segments=None, height=None, fps=30):
    quality = ['-preset', 'fast', '-crf', '20']
    source = Path(source).resolve()
    ff, fp = binary('ffmpeg'), binary('ffprobe')
    if not source.is_file():
        raise ValueError('Выбери локальный видеофайл.')
    duration, vid, audio = probe(source, fp)
    if segments is None and not MIN_SECONDS <= target <= MAX_SECONDS:
        raise ValueError(f'Длительность должна быть от {MIN_SECONDS} до {MAX_SECONDS} секунд.')
    if duration + 1e-6 < target or (segments is None and start is not None and start + target > duration + 1e-6):
        raise ValueError('Недостаточно видео для выбранной длины.')
    if segments is None:
        scan_start = start or 0
        inform('Анализирую движение в кадре…')
        moves = scan(ff, source, vid, scan_start, min(60, duration - scan_start) if start is not None else duration)
        segments = plan(duration, target, moves, scan_start, start, speech)
    if (not segments or abs(sum(n for _,n in segments)-target)>1e-6 or
            any(t<0 or n<=0 or t+n>duration+1e-6 for t,n in segments)):
        raise ValueError('Некорректный диапазон сцены.')
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    h = height or width * 16 // 9
    vf = framing(width, h, mode == 'crop')
    # Joins without clicks: every take fades in quickly and out a little longer, so music does not break off.
    soft = lambda length: f',afade=t=in:d=0.05,afade=t=out:st={length-.15:.6f}:d=0.15' if len(segments) > 1 else ''
    names = []
    for n, (t, length) in enumerate(segments, 1):
        inform(f'Вырезаю фрагмент {n}/{len(segments)} с {t:.2f} с…')
        name = f'Clip_{n:02}.mp4'
        early = math.floor(lead(source, t) * fps) / fps
        cmd = [ff, '-v', 'error', '-nostdin', '-ss', f'{t - early:.6f}', '-i', str(source)]
        if audio is None or not keep_audio:
            cmd += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
        cmd += ['-map', f'0:{vid}', '-map', f'0:{audio}' if audio is not None and keep_audio else '1:a:0',
                '-t', f'{length:.6f}', '-map_metadata', '-1', '-map_chapters', '-1',
                '-vf', vf + f',setsar=1,fps={fps}:start_time=0,trim=start_frame={round(early * fps)},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=0.1',
                '-c:v', 'libx264', '-threads', '4', *quality, '-pix_fmt', 'yuv420p',
                '-af', (f'aresample=48000:async=1:first_pts=0,atrim=start_sample={round(early * 48000)},asetpts=PTS-STARTPTS,apad' if audio is not None and keep_audio else 'apad') + soft(length), '-c:a', 'aac', '-ar', '48000', '-ac', '2',
                '-b:a', '160k', '-movflags', '+faststart', name]
        run(cmd, output)
        names.append(name)
    with (output / 'montage.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(['Clip', 'Source start (s)', 'Source end (s)', 'Duration (s)'])
        for name, (t, length) in zip(names, segments):
            writer.writerow([name, f'{t:.3f}', f'{t+length:.3f}', f'{length:.3f}'])
    if len(names)==1:
        shutil.copyfile(output/names[0],output/'Short_Draft.mp4')
        return output
    inputs = [x for name in names for x in ('-i', name)]
    vf_join = ''.join(f'[{i}:v][{i}:a]' for i in range(len(names))) + f'concat=n={len(names)}:v=1:a=1[v][a]'
    inform('Склеиваю черновик…')
    run([ff, '-v', 'error', '-nostdin', '-filter_complex_threads', '1', *inputs, '-filter_complex', vf_join,
         '-map', '[v]', '-map', '[a]', '-c:v', 'libx264', '-threads', '4', *quality,
         '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart', 'Short_Draft.mp4'], output)
    return output


def gui():
    import os
    import queue
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    w = tk.Tk()
    w.title('Zyabick AutoCut')
    w.geometry('660x420')
    w.minsize(560, 400)
    pane = ttk.Frame(w, padding=20)
    pane.pack(fill='both', expand=True)
    pane.columnconfigure(1, weight=1)
    src, out = tk.StringVar(), tk.StringVar(value=str(Path.home() / 'Zyabick-Exports'))
    seconds, start = tk.StringVar(value='44'), tk.StringVar()
    crop, audio, rights = tk.BooleanVar(), tk.BooleanVar(value=True), tk.BooleanVar()
    status = tk.StringVar(value='Выбери исходник. Монтаж выполняется локально.')
    result = [None]
    events = queue.Queue()
    ttk.Label(pane, text='Zyabick AutoCut', font=('Segoe UI', 23, 'bold')).grid(row=0, column=0, columnspan=3, sticky='w', pady=(0, 16))
    def source_dialog():
        p = filedialog.askopenfilename(filetypes=[('Видео', '*.mp4 *.mov *.mkv *.webm *.avi *.m4v'), ('Все файлы', '*.*')])
        if p:
            src.set(p)
    def folder_dialog():
        p = filedialog.askdirectory()
        if p:
            out.set(p)
    for row, label, var, func in [(1, 'Видео', src, source_dialog), (2, 'Куда сохранить', out, folder_dialog)]:
        ttk.Label(pane, text=label).grid(row=row, column=0, sticky='w', padx=(0, 12))
        ttk.Entry(pane, textvariable=var).grid(row=row, column=1, sticky='ew', pady=4)
        ttk.Button(pane, text='Выбрать', command=func).grid(row=row, column=2, padx=(8, 0))
    ttk.Label(pane, text='Длина, секунд').grid(row=3, column=0, sticky='w')
    ttk.Spinbox(pane, from_=40, to=45, width=10, textvariable=seconds).grid(row=3, column=1, sticky='w', pady=4)
    ttk.Label(pane, text='Начало окна').grid(row=4, column=0, sticky='w')
    ttk.Entry(pane, textvariable=start).grid(row=4, column=1, sticky='ew', pady=4)
    ttk.Label(pane, text='Пусто = авто').grid(row=4, column=2, padx=(8, 0))
    for i, (v, label) in enumerate([(crop, 'Заполнить 9:16 обрезкой по центру (по умолчанию кадр целиком)'),
                                     (audio, 'Оставить исходный звук, если есть права на него'),
                                     (rights, 'Использую материал, который могу публиковать на YouTube')], 5):
        ttk.Checkbutton(pane, variable=v, text=label).grid(row=i, column=0, columnspan=3, sticky='w', pady=3)
    def finish():
        try:
            while True:
                kind, item = events.get_nowait()
                status.set(str(item))
                if kind == 'done':
                    result[0] = item
                    status.set('Готово: черновик MP4 и три отдельных клипа для CapCut.')
                    show.configure(state='normal')
                if kind in ('done', 'error'):
                    go.configure(state='normal')
                    if kind == 'error':
                        messagebox.showerror('Zyabick AutoCut', str(item))
        except queue.Empty:
            pass
        w.after(120, finish)
    def launch():
        if not rights.get():
            messagebox.showwarning('Права', 'Подтверди право на публикацию исходных видео и звука.')
            return
        if not src.get().strip() or not out.get().strip():
            messagebox.showwarning('Файлы', 'Выбери видео и папку для результата.')
            return
        try:
            args = (src.get(), Path(out.get()).expanduser() / datetime.now().strftime('Short_%Y%m%d_%H%M%S_%f'),
                    int(seconds.get()), parse_stamp(start.get()), 'crop' if crop.get() else 'fit', audio.get())
        except ValueError as e:
            messagebox.showerror('Настройки', str(e))
            return
        go.configure(state='disabled')
        show.configure(state='disabled')
        def work():
            try:
                events.put(('done', cut(*args, inform=lambda x: events.put(('progress', x)))))
            except Exception as e:
                events.put(('error', e))
        threading.Thread(target=work, daemon=True).start()
    go = ttk.Button(pane, text='Сделать Short', command=launch)
    go.grid(row=8, column=0, sticky='w', pady=12)
    show = ttk.Button(pane, text='Открыть папку', state='disabled',
                      command=lambda: os.startfile(result[0]) if sys.platform == 'win32' else subprocess.Popen(['xdg-open', str(result[0])]))
    show.grid(row=8, column=1, sticky='w', padx=8)
    ttk.Label(pane, textvariable=status, wraplength=575).grid(row=9, column=0, columnspan=3, sticky='w')
    finish()
    w.mainloop()


if __name__ == '__main__':
    if len(sys.argv) == 1:
        gui()
    else:
        p = argparse.ArgumentParser()
        p.add_argument('video')
        p.add_argument('output')
        p.add_argument('--seconds', type=int, default=44)
        p.add_argument('--start', default='')
        p.add_argument('--crop', action='store_true')
        p.add_argument('--mute', action='store_true')
        p.add_argument('--resolution', choices=(720, 1080), type=int, default=1080)
        p.add_argument('--rights-confirmed', action='store_true')
        a = p.parse_args()
        if not a.rights_confirmed:
            p.error('Use --rights-confirmed only for footage you have permission to publish.')
        try:
            print(cut(a.video, a.output, a.seconds, parse_stamp(a.start), 'crop' if a.crop else 'fit', not a.mute, a.resolution))
        except Exception as e:
            sys.exit(str(e))
