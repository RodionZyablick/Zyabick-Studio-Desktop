import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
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


def run(cmd, path=None, env=None):
    proc = subprocess.run(cmd, cwd=path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=FLAGS)
    if proc.returncode:
        raise MediaCommandError(proc.stderr.decode('utf-8', errors='replace').strip()[-1800:] or 'Ошибка обработки видео.')
    return proc.stdout


def probe(source, ffprobe):
    try:
        data = json.loads(run([ffprobe, '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(source)]))
    except (MediaCommandError, json.JSONDecodeError) as exc:
        raise ValueError('Не удалось прочитать видео. Файл повреждён или формат не поддерживается. Выбери другую копию.') from exc
    vid = next((s for s in data.get('streams', []) if s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic')), None)
    if vid is None:
        raise ValueError('В файле нет видеодорожки.')
    audio = next((s for s in data['streams'] if s.get('codec_type') == 'audio'), None)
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


def cut(source, output, target=44, start=None, mode='fit', keep_audio=True, width=1080, inform=print, speech=(), segments=None, height=None, fps=30, draft=False):
    # draft: the result is encoded once more with captions, so make it quick and nearly lossless.
    quality = ['-preset', 'ultrafast', '-crf', '12'] if draft else ['-preset', 'fast', '-crf', '20']
    source = Path(source).resolve()
    ff, fp = binary('ffmpeg'), binary('ffprobe')
    if not source.is_file():
        raise ValueError('Выбери локальный видеофайл.')
    duration, vid, audio = probe(source, fp)
    if not MIN_SECONDS <= target <= MAX_SECONDS:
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
    if mode == 'crop':
        vf = f'scale={width}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2,crop={width}:{h}'
    else:
        vf = f'scale={width}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={width}:{h}:(ow-iw)/2:(oh-ih)/2'
    names = []
    for n, (t, length) in enumerate(segments, 1):
        inform(f'Вырезаю фрагмент {n}/{len(segments)} с {t:.2f} с…')
        name = f'Clip_{n:02}.mp4'
        cmd = [ff, '-v', 'error', '-nostdin', '-ss', f'{t:.6f}', '-i', str(source)]
        if audio is None or not keep_audio:
            cmd += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
        cmd += ['-map', f'0:{vid}', '-map', f'0:{audio}' if audio is not None and keep_audio else '1:a:0',
                '-t', f'{length:.6f}', '-map_metadata', '-1', '-map_chapters', '-1',
                '-vf', vf + f',setsar=1,fps={fps},tpad=stop_mode=clone:stop_duration=0.1',
                '-c:v', 'libx264', '-threads', '4', *quality, '-pix_fmt', 'yuv420p',
                '-af', 'aresample=async=1:first_pts=0,apad', '-c:a', 'aac', '-ar', '48000', '-ac', '2',
                '-b:a', '160k', '-movflags', '+faststart', name]
        run(cmd, output)
        names.append(name)
    with (output / 'montage.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(['Clip', 'Source start (s)', 'Source end (s)', 'Duration (s)'])
        for name, (t, length) in zip(names, segments):
            writer.writerow([name, f'{t:.3f}', f'{t+length:.3f}', f'{length:.3f}'])
    if len(names)==1:
        (output/names[0]).replace(output/'Short_Draft.mp4') if draft else shutil.copyfile(output/names[0],output/'Short_Draft.mp4')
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
