"""Zyabick Studio: local episode analysis and cross-platform entry point."""
from argparse import ArgumentParser
from bisect import bisect_right
from dataclasses import asdict,dataclass
from datetime import datetime
import errno, json, math, os, queue, re, shutil, statistics, subprocess, sys, threading, unicodedata
from pathlib import Path
import asr
import autocut
import studio
import styles
import titles

@dataclass
class Window:
    start: float
    end: float
    score: float
    motion: float
    speech: float

def quantile(x,q):
    a=sorted(x)
    return a[int((len(a)-1)*q)] if a else 0.

def find_scenes(duration,moves,cues,target=44,maximum=8,sensitivity='normal',width=60.):
    """Deterministic, non-overlapping windows; maximum is not a quota."""
    n=len(moves)
    width=min(width,math.floor(duration*30)/30)
    if width < target or not 1<=maximum<=20:
        return []
    fps=autocut.FPS
    motion=[max(0.,min(32.,float(m))) for m in moves]
    if n==0:
        n=max(1,int(duration*fps))
        motion=[0.]*n
    offsets=[0.]
    for x in motion:
        offsets.append(offsets[-1]+x)
    # Union of speech intervals, so overlapping speakers don't double the score.
    merged=[]
    for a,b in sorted((max(0,c.start),min(duration,c.end)) for c in cues):
        if b<=a:continue
        if merged and a<=merged[-1][1]+.10:merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
        else:merged.append((a,b))
    starts=[a for a,b in merged]
    ends=[b for a,b in merged]
    spoken_prefix=[0.]
    for a,b in merged:spoken_prefix.append(spoken_prefix[-1]+b-a)
    def spoken(t):
        k=bisect_right(ends,t)
        return spoken_prefix[k]+(max(0,t-starts[k]) if k<len(starts) else 0.)
    def avg(a,b):
        i=min(n,max(0,round(a*fps)));j=min(n,max(i,round(b*fps)))
        return (offsets[j]-offsets[i])/max(1,j-i)

    last=max(0,duration-width)
    grid=sorted(set([float(s) for s in range(0,int(last)+1,2)]+[last]))
    options=[]
    for start in grid:
        end=start+width
        m=avg(start,end)
        hits=max(avg(start+i*(width/3),start+(i+1)*(width/3)) for i in range(3))
        speech=max(0.,(spoken(end)-spoken(start))/width)
        # Reward dialogue and sustained action; isolated flashes barely move the window mean.
        score=.62*m+.38*hits+min(.70,speech)*10
        options.append(Window(start,end,score,m,speech))
    floor={'strict':5.2,'normal':3.1,'broad':1.8}[sensitivity]
    base=statistics.median(w.score for w in options)
    ceiling=max(w.score for w in options)
    spread=ceiling-base
    if ceiling<floor:
        return []
    if spread<.7 and len(options)>1:
        # No distinct peak: keep one representative rather than arbitrarily slicing a steady input.
        return [max(options,key=lambda w:(w.score,-w.start))]
    relative={'strict':.59,'normal':.42,'broad':.18}[sensitivity]
    gate=max(floor,base+spread*relative)
    chosen=[]
    for w in sorted(options,key=lambda w:(-w.score,w.start)):
        if w.score<gate:break
        if all(w.end<=p.start+.001 or w.start>=p.end-.001 for p in chosen):
            chosen.append(w)
            if len(chosen)==maximum:break
    return sorted(chosen,key=lambda w:w.start)

def hook_for(cues,scene_no,used):
    options=[]
    for c in cues:
        text=studio.clean(c.words)
        if not 12<=len(text)<=70 or len(text.split())<3:continue
        normalized=unicodedata.normalize('NFKC',text).casefold()
        key=re.sub(r'[^\w]','',normalized)
        if not key or key in used:continue
        later=c.start
        strength=(3 if '?' in text else 0)+(2 if '!' in text else 0)+(1 if '...' in text or '…' in text else 0)
        options.append((strength-.035*later,-abs(45-len(text)),key,text))
    if options:
        _,_,key,title=max(options)
        used.add(key)
        return title
    return f'Момент {scene_no:02d}'

def burn(folder,width):
    ff=autocut.binary('ffmpeg')
    autocut.run([ff,'-v','error','-nostdin','-i','Short_Draft.mp4','-vf','ass=Short.ass'+(':fontsdir=fonts' if (folder/'fonts').is_dir() else ''),'-c:v','libx264',
                '-preset','fast','-crf','19','-threads','4','-c:a','copy','-movflags','+faststart','Short_Pending.mp4'],folder)

def media_check(folder,target,width,filename='Short_Final.mp4',height=None):
    d=json.loads(autocut.run([autocut.binary('ffprobe'),'-v','error','-show_streams','-show_format','-of','json',str(folder/filename)]))
    v=next((s for s in d['streams'] if s['codec_type']=='video'),{})
    a=next((s for s in d['streams'] if s['codec_type']=='audio'),{})
    if v.get('codec_name')!='h264' or v.get('pix_fmt')!='yuv420p' or (v.get('width'),v.get('height'))!=(width,height or width*16//9):
        raise ValueError('Финальное видео не прошло проверку размера кадра / H.264.')
    if a.get('codec_name')!='aac':
        raise ValueError('В финальном видео нет аудиодорожки AAC.')
    actual=float(d['format']['duration'])
    if not math.isfinite(actual) or abs(actual-target)>.15:raise ValueError(f'Длина финального ролика отличается от цели: {actual:.2f} с.')
    return round(actual,3)

def write_json(path,obj):
    t=path.with_suffix(path.suffix+'.tmp')
    t.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
    os.replace(t,path)

def teaser(segments,cues):
    """Open with the strongest later line, then play the scene from its start."""
    start,length=segments[0]
    if len(segments)>1:
        # Takes stay whole: the opening is added in front of them, from a later take.
        later=[c for c in cues if any(a<=c.start and c.end<=a+n for a,n in segments[1:]) and c.end-c.start>=.5 and titles.strength(c.words)>=2]
    else:later=[c for c in cues if start+length*.4<=c.start and c.end<=start+length-1 and c.end-c.start>=.5 and titles.strength(c.words)>=2]
    if not later:return segments
    best=max(later,key=lambda c:titles.strength(c.words))
    first=math.floor(max(start,best.start-.12)*30)/30
    piece=round(min(2.6,max(1.2,best.end-first+.15))*30)/30
    return [(first,piece),*segments] if len(segments)>1 else [(first,piece),(start,length-piece)]

def captions(folder,cues,style,accent,font='',top=''):
    """Write Short.srt and Short.ass, with the chosen font beside them."""
    if not style.karaoke:return studio.caption_files(folder,studio.chunk(cues))
    chosen=studio.pick_font(font)
    if chosen:
        (folder/'fonts').mkdir()
        shutil.copyfile(chosen.path,folder/'fonts'/chosen.path.name)
    studio.karaoke_files(folder,cues,1080*style.height//style.width,accent,chosen,top)

def process(source,out,work,entities='',srt=None,lang='',maximum=8,target=None,
            sensitivity='normal',crop=False,mute=False,model='small',width=1080,progress=print,demo=False,edit_style='montage',
            look='classic',event='',part=None,speech=None,font='',trends=None,opening='line',top=True,write=None,takes=0):
    """takes: number of takes in a montage, 0 decides by the scene. A montage ignores target."""
    source,out=Path(source).resolve(),Path(out).resolve()
    if not source.is_file() or not studio.clean(work):
        raise ValueError('Нужны локальный файл и название произведения.')
    style=styles.get(look)
    target=target or style.seconds
    height=width*style.height//style.width
    if not styles.MIN_SECONDS<=target<=styles.MAX_SECONDS or not 1<=maximum<=20:
        raise ValueError(f'Длительность {styles.MIN_SECONDS}–{styles.MAX_SECONDS} с, максимум от 1 до 20 роликов.')
    if edit_style not in ('continuous','montage'):
        raise ValueError('Неизвестный режим монтажа.')
    montage=edit_style=='montage'
    if takes and takes not in autocut.TAKES:raise ValueError('В ролике может быть от 2 до 4 фрагментов.')
    if mute and not srt:raise ValueError('Для отключённого звука понадобится SRT исходника.')
    duration,vid,audio=autocut.probe(source,autocut.binary('ffprobe'))
    if montage and duration<autocut.SHORTEST:raise ValueError(f'Для монтажа из фрагментов нужно видео от {autocut.SHORTEST:.0f} секунд.')
    if not montage and duration<target:raise ValueError('Исходник короче выбранной длительности.')
    progress('Читаю субтитры исходника…' if srt else 'Распознаю речь один раз для всего исходника…')
    if not srt and audio is None:raise ValueError('У видео нет звука. Выбери SRT исходника.')
    cues=studio.read_srt(srt) if srt else speech.cues(source,progress) if speech and speech.ready() else studio.transcribe(source,model,lang)
    if style.karaoke:cues=studio.spoken(cues)
    if not cues:raise ValueError('Не нашёл реплик. Для обязательных субтитров добавь свой SRT.')
    progress('Анализирую движение и речевые окна…')
    try:
        motion=autocut.scan(autocut.binary('ffmpeg'),source,vid,0,duration)
    except autocut.MediaCommandError as exc:
        raise ValueError('Видео открылось, но не удалось прочитать кадры. Попробуй другую копию исходника.') from exc
    if montage:
        progress('Слушаю, где накал…')
        levels=autocut.loudness(autocut.binary('ffmpeg'),source,audio) if audio is not None else []
        motion=autocut.interest(motion,levels,[(c.start,c.end) for c in cues],duration)
    # A montage needs room for what is skipped between the takes.
    windows=find_scenes(duration,motion,cues,autocut.SHORTEST,maximum,sensitivity,{2:50.,3:70.,4:90.}.get(takes,75.)) if montage else find_scenes(duration,motion,cues,target,maximum,sensitivity)
    out.mkdir(parents=True,exist_ok=False)
    manifest={'source':source.name,'title':work,'privacy':'demo_only' if demo else 'local_only','results':[],'source_seconds':duration,'edit_style':edit_style,'look':look}
    used=set()
    def save():write_json(out/'queue.json',manifest)
    save()
    for i,w in enumerate(windows,1):
        folder=out/f'Short_{i:02d}'
        row={'folder':folder.name,'window':asdict(w),'state':'rendering'}
        manifest['results'].append(row);save()
        progress(f'Сцена {i}/{len(windows)} · {w.start:.1f}–{w.end:.1f} с')
        stage='нарезать исходник'
        try:
            cutspeech=[(c.start,c.end) for c in cues if c.start<w.end and c.end>w.start]
            if montage:
                changes=autocut.shots(autocut.binary('ffmpeg'),source,vid,w.start,w.end-w.start)
                segments=autocut.montage_plan(duration,w.start,w.end,motion,[(c.start,c.end,c.words) for c in cues],changes,takes,titles.strength)
            else:segments=autocut.continuous_plan(duration,target,w.start,w.end,motion,cutspeech,
                [(c.start,titles.strength(c.words)) for c in cues if w.start<=c.start<w.end] if style.karaoke else ())
            if style.karaoke and opening=='teaser':segments=teaser(segments,cues)
            length=sum(n for _,n in segments)
            autocut.cut(source,folder,length,w.start,'crop' if crop or style.crop else 'fit',not mute,width,progress,
                        speech=cutspeech,segments=segments,height=height,fps=style.fps,draft=style.karaoke)
            import csv
            with (folder/'montage.csv').open(encoding='utf-8-sig') as f:
                pairs=[(float(r['Source start (s)']),float(r['Source end (s)'])) for r in csv.DictReader(f)]
            row['source_spans']=pairs
            timed=studio.remap(cues,pairs)
            if not timed:
                row.update(state='needs_subtitles',reason='У выбранных фрагментов нет совпадающих реплик.')
                save();continue
            stage='подготовить субтитры и описание'
            headline=''
            if style.karaoke:
                # Whole lines make better titles than lines cut by the edge of the clip.
                whole=[c for c in cues if any(a-.05<=c.start and c.end<=b+.05 for a,b in pairs)]
                share=part+i-1 if part else None
                meta=titles.compose(work,whole,i,event,share,entities,used,trends)
                if write:
                    progress(f'Сцена {i}/{len(windows)} · пишу тексты')
                    meta=write(meta,work,whole or timed,i,event,share)
                # Captions are cut into short pieces; whole lines are needed to write the texts again.
                meta['lines']=[[round(c.start,2),round(c.end,2),c.words] for c in whole]
                studio.write_texts(folder,meta)
                opened=titles._key(' '.join(c.words for c in timed if c.start<studio.HEADLINE))
                # The words that are heard at once are already in the captions.
                if top:headline=next((h for h in ([titles.shout(event)] if event.strip() else meta['hooks']) if titles._key(h) not in opened),'')
            else:
                meta=studio.metadata(folder,work,event or hook_for(timed,i,used),entities,timed)
            captions(folder,timed,style,titles.find(work)['accent'],font,headline)
            stage='сохранить MP4 с субтитрами'
            burn(folder,width)
            stage='проверить финальный MP4'
            seconds=media_check(folder,length,width,'Short_Pending.mp4',height)
            (folder/'Short_Pending.mp4').replace(folder/'Short_Final.mp4')
            if style.karaoke:
                # Large working files would only fill a phone.
                shutil.rmtree(folder/'fonts',ignore_errors=True)
                for used_up in folder.glob('Clip_*.mp4'):used_up.unlink()
                (folder/'Short_Draft.mp4').unlink(missing_ok=True)
            row.update(state='ready_for_review',title=meta['title'],seconds=seconds)
        except Exception as exc:
            try:
                (folder/'Short_Pending.mp4').unlink(missing_ok=True)
            except OSError:
                pass
            if isinstance(exc,OSError) and exc.errno == errno.ENOSPC:
                reason='Недостаточно места для экспорта. Освободи место и повтори.'
            elif isinstance(exc,autocut.MediaCommandError) and 'no space left' in str(exc).lower():
                reason='Недостаточно места для экспорта. Освободи место и повтори.'
            else:
                reason=f'Не удалось {stage}. Проверь исходник, доступ к папке и свободное место.'
            row.update(state='failed',reason=reason)
        save()
    ready=sum(r['state']=='ready_for_review' for r in manifest['results'])
    progress(f'Готово к проверке: {ready} из {len(windows)}. Ничего не загружено.')
    return ready

def open_folder(p):
    if sys.platform=='win32':os.startfile(p)
    else:subprocess.Popen(['open' if sys.platform=='darwin' else 'xdg-open',str(p)])

def gui():
    import tkinter as tk
    from tkinter import filedialog,messagebox,ttk
    w=tk.Tk();w.title('Zyabick Studio 0.3 · Серия → Shorts');w.minsize(720,540)
    panel=ttk.Frame(w,padding=18);panel.pack(expand=True,fill='both');panel.columnconfigure(1,weight=1)
    ttk.Label(panel,text='Серия → Shorts',font=('TkDefaultFont',22,'bold')).grid(row=0,columnspan=3,sticky='w',pady=(0,8))
    fields=[('source','Локальный видеофайл',''),('out','Папка экспорта',str(Path.home()/'Zyabick-Exports')),
            ('work','Аниме / фильм / сериал',''),('entities','Персонажи (необязательно)',''),
            ('srt','SRT исходника (необязательно)',''),('lang','Язык речи (ru / ja / пусто = авто)',''),
            ('maximum','Макс. роликов, не квота','8'),('target','Секунд на один ролик','44'),
            ('sensitivity','Отбор сцен','normal')]
    values={k:tk.StringVar(value=d) for k,_,d in fields}
    def choose(k):
        path=filedialog.askdirectory() if k=='out' else filedialog.askopenfilename()
        if path:values[k].set(path)
    for i,(k,label,_) in enumerate(fields,1):
        ttk.Label(panel,text=label).grid(row=i,column=0,sticky='w',pady=3,padx=(0,12))
        field=ttk.Combobox(panel,textvariable=values[k],values=('strict','normal','broad'),state='readonly') if k=='sensitivity' else ttk.Entry(panel,textvariable=values[k])
        field.grid(row=i,column=1,sticky='ew',pady=3)
        if k in ('source','out','srt'):ttk.Button(panel,text='Выбрать',command=lambda k=k:choose(k)).grid(row=i,column=2,padx=(8,0))
    crop, mute, rights = tk.BooleanVar(),tk.BooleanVar(),tk.BooleanVar()
    for i,(v,label) in enumerate([(crop,'Заполнить 9:16, обрезая кадр по центру'),(mute,'Отключить исходный звук (нужен SRT)'),
                                  (rights,'У меня есть права публиковать исходное видео и используемый звук')],10):
        ttk.Checkbutton(panel,variable=v,text=label).grid(row=i,columnspan=3,sticky='w')
    status=tk.StringVar(value='Локальная обработка. Публикация выключена.')
    events=queue.Queue();result=[]
    def start():
        if not rights.get():return messagebox.showwarning('Права','Обрабатывай только материалы, которые можно публиковать.')
        data={k:v.get().strip() for k,v in values.items()}
        if any(not data[k] for k in ('source','out','work')):return messagebox.showwarning('Поля','Укажи видео, папку и название произведения.')
        try:
            data['maximum']=int(data['maximum']);data['target']=int(data['target'])
        except ValueError:return messagebox.showwarning('Поля','Максимум и длительность должны быть целыми числами.')
        data['out']=Path(data['out']).expanduser()/datetime.now().strftime('Episode_%Y%m%d_%H%M%S_%f')
        data.update(edit_style='continuous',crop=crop.get(),mute=mute.get(),progress=lambda m:events.put(('progress',m)))
        go.config(state='disabled');show.config(state='disabled')
        def job():
            try:events.put(('done',(data['out'],process(**data))))
            except Exception as exc:events.put(('error',str(exc)))
        threading.Thread(target=job,daemon=True).start()
    def poll():
        try:
            while True:
                kind,item=events.get_nowait()
                if kind=='progress':status.set(item)
                elif kind=='done':
                    result[:]=[item[0]];go.config(state='normal');show.config(state='normal')
                    status.set(f'Роликов для просмотра: {item[1]}. Открой папку результата и queue.json.')
                else:
                    go.config(state='normal');status.set('Обработка остановилась.');messagebox.showerror('Ошибка',item)
        except queue.Empty:pass
        w.after(125,poll)
    go=ttk.Button(panel,text='Обработать серию',command=start);go.grid(row=13,column=0,sticky='w',pady=10)
    show=ttk.Button(panel,text='Открыть результаты',state='disabled',command=lambda:open_folder(result[0]));show.grid(row=13,column=1,sticky='w',pady=10)
    ttk.Label(panel,textvariable=status,wraplength=670).grid(row=14,columnspan=3,sticky='w')
    poll();w.mainloop()

def main():
    if len(sys.argv)==1:return gui()
    p=ArgumentParser(description='Серия → несколько Shorts, локально. Без загрузки.')
    p.add_argument('source');p.add_argument('out');p.add_argument('--work',required=True)
    p.add_argument('--entities',default='');p.add_argument('--srt');p.add_argument('--lang',default='')
    p.add_argument('--max',dest='maximum',type=int,default=8);p.add_argument('--seconds',dest='target',type=int)
    p.add_argument('--look',choices=tuple(styles.STYLES),default='zyablick')
    p.add_argument('--event',default='');p.add_argument('--part',type=int)
    p.add_argument('--sensitivity',choices=('strict','normal','broad'),default='normal')
    p.add_argument('--edit-style',choices=('continuous','montage'),default='montage')
    p.add_argument('--takes',type=int,choices=(0,*autocut.TAKES),default=0)
    p.add_argument('--crop',action='store_true');p.add_argument('--mute',action='store_true')
    p.add_argument('--rights-confirmed',action='store_true');p.add_argument('--model',default='small')
    p.add_argument('--resolution',dest='width',type=int,choices=(720,1080),default=1080)
    opt=vars(p.parse_args())
    if not opt.pop('rights_confirmed'):p.error('Только исходники, на публикацию которых есть права; требуется --rights-confirmed.')
    process(**opt)

if __name__=='__main__':
    try:main()
    except Exception as e:sys.exit(str(e))
