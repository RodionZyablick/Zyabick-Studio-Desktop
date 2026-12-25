"""Local Zyablick Shorts packaging. No network publishing."""
import csv
from dataclasses import dataclass, replace
import json
from pathlib import Path
import queue
import re
import struct
import threading
from datetime import datetime
import autocut

@dataclass
class Cue:
    start: float
    end: float
    words: str
    marks: tuple = ()  # (start, end, word) when the time of every word is known

STAMP = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{3})")
def decode(raw):
    """Text of a subtitle file. Old Russian ones are in Windows-1251."""
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16')
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        try:
            s = raw.decode('cp1251')
        except UnicodeDecodeError:
            s = ''
        # Another encoding read as this one gives few ordinary Russian letters.
        if len(re.findall('[а-яё]', s)) < .6 * max(1, len(re.findall(r'[^\W\d_]', s))):
            raise
        return s


def read_ass(raw):
    """Spoken lines of ASS subtitles, without songs, signs and drawings."""
    def sec(t):
        h, m, s = t.split(':')
        return int(h) * 3600 + int(m) * 60 + float(s)
    out, fields = [], []
    for row in raw.decode('utf-8', 'replace').splitlines():
        if row.startswith('Format:'):
            fields = [x.strip().lower() for x in row[7:].split(',')]
        elif row.startswith('Dialogue:') and 'text' in fields:
            x = dict(zip(fields, row[9:].split(',', len(fields) - 1)))
            text = x.get('text', '')
            if autocut.SIGNS.search(x.get('style', '') + ' ' + x.get('name', '')) or re.search(r'\\(pos|move|p[1-9]|k[fo]?\d)', text):
                continue
            text = ' '.join(re.sub(r'\{[^}]*\}|<[^>]+>', '', text).replace('\\N', ' ').replace('\\n', ' ').replace('\\h', ' ').split())
            a, b = sec(x['start']), sec(x['end'])
            if b > a and text:
                out.append((a, b, text))
    return [Cue(*x) for x in sorted(set(out))]


def read_srt(path):
    def sec(t):
        m = STAMP.fullmatch(t)
        if not m or int(m[2]) >= 60 or int(m[3]) >= 60:
            raise ValueError("Неверный таймкод SRT. Нужен формат 00:00:00,000.")
        h, m, s, ms = map(int, m.groups())
        return h * 3600 + m * 60 + s + ms / 1000
    try:
        s = decode(Path(path).read_bytes()).replace('\r\n', '\n').replace('\r', '\n')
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
            if right-left >= .15 and c.marks:
                # A cut inside a line keeps only the words that are really heard.
                shift = position-start
                kept = tuple((max(a,left)+shift,min(b,right)+shift,w) for a,b,w in c.marks if left <= (a+b)/2 <= right)
                if kept:
                    result.append(Cue(kept[0][0],kept[-1][1],' '.join(w for _,_,w in kept),kept))
            elif right-left >= .15:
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
                result.append(Cue(g[0].start,g[-1].end,text,tuple((w.start,w.end,w.word.strip()) for w in g if w.word.strip())))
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

def spoken(cues):
    """Give every line word times. SRT has none, so share the line by word length."""
    result=[]
    for c in cues:
        if not c.marks and c.words.split():
            words=c.words.split();total=sum(len(w)+1 for w in words);at=c.start;marks=[]
            for w in words:
                end=at+(c.end-c.start)*(len(w)+1)/total
                marks.append((at,end,w));at=end
            c=replace(c,marks=tuple(marks))
        result.append(c)
    return result

def phrases(cues,most=3,max_chars=26):
    """Groups of one to three spoken words, without punctuation."""
    result=[]
    for c in cues:
        words=[]
        for a,b,w in c.marks:
            w=re.sub(r"[^\w*%+'’-]",'',w).strip("-_'’")
            if w:words.append((a,b,w))
        group=[]
        for x in words:
            if group and (len(group)==most or len(' '.join(w for *_,w in group+[x]))>max_chars):
                result.append(group);group=[]
            group.append(x)
        if group:result.append(group)
    return result

KARAOKE_HEADER="""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Zyablick,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,{bold},0,0,0,100,100,0,0,1,2.2,0,2,0,0,{margin},1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
HEADLINE=2.8
def headline(text,font,size,height):
    """Big words at the top of the first seconds: they work with the sound off."""
    lines=[[]];words=text.replace('\\','').replace('{','').replace('}','').split()
    for w in words:
        if lines[-1] and len(' '.join([*lines[-1],w]))>17:lines.append([])
        lines[-1].append(w)
    lines=[' '.join(x) for x in lines]
    if not 1<=len(lines)<=3 or not words:return ''
    big=round(size*1.55,1);wide=max(font.width(x,big)+len(x) if font else 52*len(x) for x in lines)
    fit=rf'\fscx{int(98000/wide)}' if wide>980 else ''
    return f"Dialogue: 1,0:00:00.00,{timefmt(HEADLINE,True)},Zyablick,,0,0,{round(height*.11)},,{{\\an8\\fs{big}{fit}\\bord4\\fad(0,250)}}"+r'\N'.join(lines)+'\n'

def karaoke_files(folder,cues,height=1080,accent='#FFFF00',font=None,top=''):
    """Channel captions: capitals, up to three words, the spoken word in the accent colour."""
    accent='&H00'+accent[5:7]+accent[3:5]+accent[1:3]+'&'
    # Capitals 32.4 px high on a line 917 px from the top, measured on the channel's videos.
    size=round(font.size(32.4),1) if font else 45
    margin=round(height*163/1080-(font.below(size) if font else 10))
    srt=[];ass=[KARAOKE_HEADER.format(height=height,font=font.family if font else 'Arial',size=size,bold=-1 if font is None or font.bold else 0,margin=margin)]
    for n,group in enumerate(phrases(spoken(cues)),1):
        words=[w.upper() for *_,w in group]
        srt.append(f"{n}\n{timefmt(group[0][0])} --> {timefmt(group[-1][1])}\n{' '.join(w for *_,w in group)}\n\n")
        # Long groups get narrower letters instead of leaving the frame.
        text=' '.join(words);wide=font.width(text,size)+len(text) if font else 34*len(text)
        fit=rf'{{\fscx{int(103000/wide)}}}' if wide>1030 else ''
        for i,(a,b,_) in enumerate(group):
            end=group[i+1][0] if i+1<len(group) else b
            if timefmt(a,True)==timefmt(end,True):continue
            line=' '.join((rf'{{\1c{accent}}}{w}{{\1c&H00FFFFFF&}}' if j==i else w) for j,w in enumerate(words))
            ass.append(f'Dialogue: 0,{timefmt(a,True)},{timefmt(end,True)},Zyablick,,0,0,0,,{fit}{line}\n')
    if top:ass.append(headline(top,font,size,height))
    (folder/'Short.srt').write_text(''.join(srt),encoding='utf-8')
    (folder/'Short.ass').write_text(''.join(ass),encoding='utf-8')

@dataclass(frozen=True)
class Font:
    """What captions need to know about a TTF or OTF file."""
    path: Path
    family: str
    bold: bool
    ascent: int
    descent: int
    capital: int
    unit: int
    widths: dict

    def size(self,capital):
        """ASS font size that makes capitals this many pixels high."""
        return capital*(self.ascent+self.descent)/self.capital
    def below(self,size):
        return size*self.descent/(self.ascent+self.descent)
    def width(self,text,size):
        usual=self.widths.get(ord('О'),self.unit)
        return sum(self.widths.get(ord(c),usual) for c in text)*size/(self.ascent+self.descent)

def read_font(path):
    data=Path(path).read_bytes()
    tables={data[o:o+4]:struct.unpack_from('>II',data,o+8) for o in range(12,12+16*struct.unpack_from('>H',data,4)[0],16)}
    base,_=tables[b'name'];_,count,strings=struct.unpack_from('>HHH',data,base)
    names={}
    for i in range(count):
        platform,_,lang,name,length,offset=struct.unpack_from('>6H',data,base+6+12*i)
        if platform==3 and name in (1,2) and (lang==0x409 or name not in names):
            start=base+strings+offset
            names[name]=data[start:start+length].decode('utf-16-be')
    unit=struct.unpack_from('>H',data,tables[b'head'][0]+18)[0]
    os2=tables[b'OS/2'][0]
    ascent,descent=struct.unpack_from('>HH',data,os2+74)
    capital=struct.unpack_from('>h',data,os2+88)[0] if struct.unpack_from('>H',data,os2)[0]>=2 else 0
    many=struct.unpack_from('>H',data,tables[b'hhea'][0]+34)[0]
    advance=lambda g:struct.unpack_from('>H',data,tables[b'hmtx'][0]+4*min(g,many-1))[0]
    widths={};cmap=tables[b'cmap'][0]
    for i in range(struct.unpack_from('>H',data,cmap+2)[0]):
        platform,_,offset=struct.unpack_from('>HHI',data,cmap+4+8*i)
        t=cmap+offset
        if platform not in (0,3) or struct.unpack_from('>H',data,t)[0]!=4:continue
        n=struct.unpack_from('>H',data,t+6)[0]//2
        ends,starts,deltas,ranges=(struct.unpack_from(f'>{n}H',data,t+o) for o in (14,16+2*n,16+4*n,16+6*n))
        for k in range(n):
            for c in range(starts[k],min(ends[k],0x4FF)+1):
                if ranges[k]:
                    g=struct.unpack_from('>H',data,t+16+6*n+2*k+ranges[k]+2*(c-starts[k]))[0]
                    g=(g+deltas[k])&0xFFFF if g else 0
                else:g=(c+deltas[k])&0xFFFF
                if g:widths[c]=advance(g)
        break
    return Font(Path(path),names[1],'bold' in names.get(2,'').lower(),ascent,descent,capital if capital>0 else round(unit*.7),unit,widths)

FONTS=Path(__file__).resolve().parent/'fonts'
CAPS='ZyablickCaps.ttf'
def fonts(folder=None):
    """Caption fonts by file name, the drawn one first. Files put there by the user count too."""
    found={}
    for path in sorted(Path(folder or FONTS).glob('*'),key=lambda p:(p.name!=CAPS,p.name)):
        if path.suffix.lower() in ('.ttf','.otf'):
            try:found[path.name]=read_font(path)
            except (KeyError,struct.error,UnicodeDecodeError,OSError,ZeroDivisionError):continue
    return found

def pick_font(name='',folder=None):
    have=fonts(folder)
    return have.get(name) or next(iter(have.values()),None)

def write_texts(folder,meta):
    (folder/'YouTube.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    (folder/'YouTube.txt').write_text('ЗАГОЛОВКИ НА ВЫБОР\n'+'\n'.join(meta['title_candidates'])+'\n\nОПИСАНИЕ\n'+meta['description']+'\n\nТЕГИ\n'+', '.join(meta['tags'])+'\n',encoding='utf-8')
    return meta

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
    return write_texts(folder,meta)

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
