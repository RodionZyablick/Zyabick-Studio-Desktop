"""Local Zyablick Shorts packaging. No network publishing."""
import csv
from dataclasses import dataclass
import json
from pathlib import Path
import queue
import re
import threading
from datetime import datetime
import autocut

@dataclass
class Cue:
    start: float
    end: float
    words: str

STAMP = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{3})")
def read_srt(path):
    def sec(t):
        m = STAMP.fullmatch(t)
        if not m or int(m[2]) >= 60 or int(m[3]) >= 60:
            raise ValueError("Неверный таймкод SRT. Нужен формат 00:00:00,000.")
        h, m, s, ms = map(int, m.groups())
        return h * 3600 + m * 60 + s + ms / 1000
    try:
        s = Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("SRT не в UTF-8. Пересохрани субтитры в кодировке UTF-8 и выбери их снова.") from exc
    out = []
    for block in re.split(r'\n[ \t]*\n', s.strip()):
        lines = block.split('\n')
        k = next((i for i,r in enumerate(lines) if "-->" in r), -1)
        if k < 0 or not lines[k+1:]:
            continue
        parts = [x.split() for x in lines[k].split('-->')]
        if len(parts) != 2 or not all(parts):
            raise ValueError('В SRT есть неполный таймкод. Нужны начало и конец реплики.')
        a, b = (x[0] for x in parts)
        text = re.sub(r'<[^>]+>', '', ' '.join(lines[k+1:])).strip()
        a, b = sec(a), sec(b)
        if b > a and text:
            out.append(Cue(a,b,text))
    if not out:
        raise ValueError('В SRT нет читаемых реплик. Требуется UTF-8.')
    return sorted(out,key=lambda x:x.start)

def remap(cues, segments):
    result, position = [], 0.
    for start,end in segments:
        for c in cues:
            left,right = max(start,c.start), min(end,c.end)
            if right-left >= .15:
                result.append(Cue(position+left-start,position+right-start,c.words))
        position += end-start
    return result

def transcribe(video, model, lang):
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError('Для авто-субтитров выполни py -3 -m pip install faster-whisper или выбери готовый SRT.') from e
    model = WhisperModel(model, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(video), language=lang or None, vad_filter=True, word_timestamps=True)
    result = []
    for seg in segments:
        words = seg.words or []
        for i in range(0,len(words),4):
            g=words[i:i+4]
            text=' '.join(w.word.strip() for w in g if w.word.strip())
            if g[-1].end > g[0].start and text:
                result.append(Cue(g[0].start,g[-1].end,text))
    return result

def chunk(cues, max_chars=30):
    result = []
    for c in cues:
        words=c.words.split()
        if not words:
            continue
        groups=[[]]
        for w in words:
            if groups[-1] and (len(' '.join(groups[-1]+[w]))>max_chars or len(groups[-1])>=5):
                groups.append([])
            groups[-1].append(w)
        counts=[sum(len(w) for w in g) for g in groups]
        total=sum(counts)
        at=c.start
        for i,g in enumerate(groups):
            end=c.end if i==len(groups)-1 else at+(c.end-c.start)*counts[i]/total
            if end-at >= .10:
                result.append(Cue(at,end,' '.join(g)))
            at=end
    return result

def timefmt(t, ass=False):
    k=100 if ass else 1000
    n=max(0,round(t*k))
    h,n=divmod(n,k*3600); m,n=divmod(n,k*60); s,f=divmod(n,k)
    return f'{h}:{m:02}:{s:02}.{f:02}' if ass else f'{h:02}:{m:02}:{s:02},{f:03}'

ASS_HEADER="""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Zyablick,Arial,54,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,5,2,2,85,135,322,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
def caption_files(folder, cues):
    srt,ass=[],[ASS_HEADER]
    for i,c in enumerate(cues,1):
        srt.append(f'{i}\n{timefmt(c.start)} --> {timefmt(c.end)}\n{c.words}\n\n')
        safe=c.words.upper().replace('\\','').replace('{','').replace('}','').split()
        if not safe: continue
        candidates=[j for j,w in enumerate(safe) if len(w.strip('.,!?:…'))>=4]
        if candidates:
            j=max(candidates,key=lambda j:len(safe[j]))
            safe[j]=r'{\c&H004DFAFF&}'+safe[j]+r'{\r}'
        ass.append(f"Dialogue: 0,{timefmt(c.start,True)},{timefmt(c.end,True)},Zyablick,,0,0,0,,{' '.join(safe)}\n")
    (folder/'Short.srt').write_text(''.join(srt),encoding='utf-8')
    (folder/'Short.ass').write_text(''.join(ass),encoding='utf-8')

def clean(s):
    return ' '.join(s.replace('<','').replace('>','').split())

def metadata(folder, work, event, entities, cues):
    work,event=clean(work),clean(event)
    entities=list(dict.fromkeys(clean(e) for e in entities.split(',') if clean(e)))
    if not event:
        event=next((clean(c.words) for c in cues if 12<=len(clean(c.words))<=65),'')
    if not work or not event:
        raise ValueError('Укажи название произведения и конкретное событие для заголовка.')
    event=event.rstrip('.!?…')[:75]
    hooks=[event.upper()+'?!',f'{event} | {work}'[:100]]
    if entities and len(entities[0])<=27:
        hooks.append(f'{entities[0].upper()}: {event.upper()}'[:100])
    hashtag=re.sub(r'[^\w]','',work.casefold())
    hashtags=[('#'+hashtag)] if 1<len(hashtag)<=32 else []
    hashtags+=['#zyablick','#shorts']
    description=f'{event}. Сцена из «{work}».'
    if entities:
        description+=' В кадре: '+', '.join(entities)+'.'
    description+='\n\n'+' '.join(hashtags)
    tags=[]
    for tag in [work,*entities,'Zyablick']:
        if len(tag)<=80 and tag.casefold() not in [t.casefold() for t in tags] and sum(len(t)+3 for t in tags)+len(tag)+3<=450:
            tags.append(tag)
    meta={'title':hooks[0],'title_candidates':hooks,'description':description,'tags':tags,'visibility':'private','review_required':True}
    (folder/'YouTube.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    (folder/'YouTube.txt').write_text('ЗАГОЛОВКИ НА ВЫБОР\n'+'\n'.join(hooks)+'\n\nОПИСАНИЕ\n'+description+'\n\nТЕГИ\n'+', '.join(tags)+'\n',encoding='utf-8')
    return meta

def finish(folder,work,event,entities,srt=None,model="small",lang="",progress=print):
    video=folder/'Short_Draft.mp4'
    if srt:
        with (folder/'montage.csv').open(encoding='utf-8-sig') as f:
            pairs=[(float(r['Source start (s)']),float(r['Source end (s)'])) for r in csv.DictReader(f)]
        cues=remap(read_srt(srt),pairs)
    else:
        progress('Распознаю речь (при первом запуске может скачиваться модель)…')
        cues=transcribe(video,model,lang)
    cues=chunk(cues)
    if not cues:
        raise ValueError('Не нашёл читаемых реплик в выбранных фрагментах. Укажи таймкод диалога или исходный SRT.')
    caption_files(folder,cues)
    metadata(folder,work,event,entities,cues)
    progress('Накладываю субтитры…')
    ff=autocut.binary('ffmpeg')
    autocut.run([ff,'-v','error','-nostdin','-i',video.name,'-vf','ass=Short.ass','-c:v','libx264','-preset','fast',
                '-crf','19','-threads','4','-c:a','copy','-movflags','+faststart','Short_Final.mp4'],folder)

def gui():
    import os
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog
    w=tk.Tk();w.title('Zyabick Studio 0.2');w.geometry('730x555');w.minsize(640,530)
    box=ttk.Frame(w,padding=18);box.pack(fill='both',expand=True);box.columnconfigure(1,weight=1)
    values={k:tk.StringVar(value=default) for k,default in dict(video='',out=str(Path.home()/'Zyabick-Exports'),work='',event='',entities='',srt='',language='',start='',seconds='44').items()}
    rights=tk.BooleanVar(); crop=tk.BooleanVar(); mute=tk.BooleanVar()
    q=queue.Queue(); result=[]
    ttk.Label(box,text='Zyabick Studio',font=('Segoe UI',24,'bold')).grid(row=0,columnspan=3,sticky='w',pady=(0,12))
    def pick(k):
        p=filedialog.askdirectory() if k=='out' else filedialog.askopenfilename()
        if p:values[k].set(p)
    labels={'video':'Видео','out':'Куда сохранить','work':'Аниме / фильм','event':'Что происходит','entities':'Персонажи (через запятую)','srt':'SRT исходного видео','language':'Язык речи (ru / ja / авто)','start':'Начало (пусто = авто)','seconds':'Длина 40–45 с'}
    for row,(k,label) in enumerate(labels.items(),1):
        ttk.Label(box,text=label).grid(row=row,column=0,sticky='w',padx=(0,10),pady=3)
        ttk.Entry(box,textvariable=values[k]).grid(row=row,column=1,sticky='ew',pady=3)
        if k in ('video','out','srt'):ttk.Button(box,text='Выбрать',command=lambda k=k:pick(k)).grid(row=row,column=2,padx=(8,0))
    for row,(v,label) in enumerate([(crop,'Обрезать по центру для заполнения 9:16'),(mute,'Убрать звук (потребуется свой SRT)'),(rights,'У меня есть право публиковать выбранные видео и звук')],10):
        ttk.Checkbutton(box,text=label,variable=v).grid(row=row,columnspan=3,sticky='w')
    status=tk.StringVar(value='SRT можно не указывать: тогда речь распознаётся локально.')
    def launch():
        if not rights.get():return messagebox.showwarning('Права','Подтверди права на публикацию материалов.')
        args={k:v.get().strip() for k,v in values.items()}
        if not args['video'] or not args['out'] or not args['work']:return messagebox.showwarning('Поля','Укажи видео, выходную папку и название произведения.')
        muted, cropping=mute.get(),crop.get()
        if muted and not args['srt']:return messagebox.showwarning('Субтитры','Для монтажа без звука выбери SRT исходника.')
        try:
            sec=int(args['seconds']); start=autocut.parse_stamp(args['start'])
            if not 40<=sec<=45:raise ValueError('Длина должна быть 40–45 секунд.')
            source_cues=read_srt(args['srt']) if args['srt'] else []
            if not args['srt']:__import__('faster_whisper')
        except ImportError:return messagebox.showerror('Распознавание','Установи faster-whisper по инструкции или укажи готовый SRT.')
        except Exception as e:return messagebox.showerror('Поля',str(e))
        go.configure(state='disabled'); show.configure(state='disabled')
        path=Path(args['out']).resolve()/datetime.now().strftime('Short_%Y%m%d_%H%M%S_%f')
        progress=lambda msg:q.put(('progress',msg))
        def job():
            try:
                autocut.cut(args['video'],path,sec,start,'crop' if cropping else 'fit',not muted,inform=progress,speech=[(c.start,c.end) for c in source_cues])
                lan=args['language'].lower()
                finish(path,args['work'],args['event'],args['entities'],args['srt'],lang=lan if lan not in ('авто','auto') else '',progress=progress)
                q.put(('done',path))
            except Exception as e:
                q.put(('error',str(e)))
        threading.Thread(target=job,daemon=True).start()
    def poll():
        try:
            while True:
                k,v=q.get_nowait()
                if k=='error':
                    go.configure(state='normal');status.set('Экспорт не завершён.');messagebox.showerror('Zyabick Studio',v)
                elif k=='done':
                    result[:]=[v];go.configure(state='normal');show.configure(state='normal')
                    status.set('Готово: Short_Final.mp4, субтитры и метаданные. YouTube не тронут.')
                else: status.set(v)
        except queue.Empty: pass
        w.after(120,poll)
    go=ttk.Button(box,text='Подготовить Short',command=launch);go.grid(row=13,column=0,sticky='w',pady=10)
    show=ttk.Button(box,text='Открыть результат',state='disabled',command=lambda:os.startfile(result[0]))
    show.grid(row=13,column=1,sticky='w')
    ttk.Label(box,textvariable=status,wraplength=650).grid(row=14,columnspan=3,sticky='w')
    poll();w.mainloop()
if __name__=='__main__':
    gui()
