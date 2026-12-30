"""Zyabick Studio: local episode analysis and cross-platform entry point."""
from argparse import ArgumentParser
from bisect import bisect_right
from dataclasses import asdict,dataclass
from datetime import datetime
import array, errno, hashlib, json, math, os, queue, re, shutil, statistics, subprocess, sys, threading, unicodedata
from pathlib import Path
import asr
import autocut
import studio
import sounds
import styles
import taste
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

MOST=50

def find_scenes(duration,moves,cues,target=44,maximum=8,sensitivity='normal',width=60.,tight=None,shown=(),every=False,worth=None):
    """The best `maximum` windows that do not overlap; fewer only if the video has no more room.

    'strict' keeps just the scenes that stand out. tight: how narrow a window may get so that all of them fit.
    shown: [(start,end)] of earlier clips of this video; fresh places win over them.
    worth: window -> extra points for what movement and sound do not tell.
    every: all the windows of this width instead, for harvest()."""
    n=len(moves)
    width=min(width,math.floor(duration*30)/30)
    if width < target or not 1<=maximum<=MOST:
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

    strict=sensitivity=='strict'
    # Neither a word nor a movement: a song of the opening, a black screen.
    empty=[0]
    for i in range(n):empty.append(empty[-1]+(motion[i]<=.01 and spoken((i+1)/fps)-spoken(i/fps)<=0))

    def windows(width):
        last=max(0,duration-width)
        for start in sorted(set([float(s) for s in range(0,int(last)+1,2)]+[last])):
            end=start+width
            m=avg(start,end)
            hits=max(avg(start+i*(width/3),start+(i+1)*(width/3)) for i in range(3))
            speech=max(0.,(spoken(end)-spoken(start))/width)
            i,j=min(n,round(start*fps)),min(n,round(end*fps))
            if not strict and (len(moves) and empty[j]-empty[i]>.4*(j-i) or merged and speech<.05):continue
            seen=sum(max(0.,min(end,b)-max(start,a)) for a,b in shown)
            # Reward dialogue and sustained action; isolated flashes barely move the window mean.
            w=Window(start,end,.62*m+.38*hits+min(.70,speech)*10-12*min(1.,seen/32),m,speech)
            if worth and not strict:w.score+=worth(w)
            yield w

    if every:return list(windows(width))
    if strict:return standouts(list(windows(width)),maximum)
    # Room to choose from inside every scene, but not so much that the scenes take the whole video.
    tight=min(width,max(target,tight or target))
    width=max(tight,min(width,.7*(n-empty[-1])/fps/maximum))
    while True:
        chosen=best_set(list(windows(width)),maximum)
        if len(chosen)==maximum or width<=tight:return chosen
        width=max(tight,width*.85)

def standouts(options,maximum):
    """Only the scenes that are clearly above the rest of the video."""
    base=statistics.median(w.score for w in options)
    ceiling=max(w.score for w in options)
    if ceiling<5.2:return []
    if ceiling-base<.7 and len(options)>1:
        # No distinct peak: keep one representative rather than arbitrarily slicing a steady input.
        return [max(options,key=lambda w:(w.score,-w.start))]
    gate=max(5.2,base+(ceiling-base)*.59)
    chosen=[]
    for w in sorted(options,key=lambda w:(-w.score,w.start)):
        if w.score<gate or len(chosen)==maximum:break
        if all(w.end<=p.start+.001 or w.start>=p.end-.001 for p in chosen):chosen.append(w)
    return sorted(chosen,key=lambda w:w.start)

def best_set(options,maximum):
    """`maximum` windows in a row with the highest total score, or as many as fit."""
    ends=[w.end for w in options]
    before=[bisect_right(ends,w.start+.001) for w in options]
    chain=[(0.,None)]*(len(options)+1)
    for _ in range(maximum):
        longer=[None]
        for i,w in enumerate(options):
            old=chain[before[i]]
            new=(old[0]+w.score,(w,old[1])) if old else None
            longer.append(max((x for x in (longer[-1],new) if x),key=lambda x:x[0],default=None))
        if longer[-1] is None:break
        chain=longer
    chosen=[];link=chain[-1][1]
    while link:chosen.append(link[0]);link=link[1]
    return chosen[::-1]

def fingerprint(source):
    """Tells one video from another without reading all of it."""
    size=Path(source).stat().st_size;digest=hashlib.sha256(str(size).encode())
    with open(source,'rb') as f:
        for at in (0,size//2,max(0,size-2**20)):
            f.seek(at);digest.update(f.read(2**20))
    return digest.hexdigest()[:24]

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

def burn(folder,width,place=None):
    ff=autocut.binary('ffmpeg')
    ass='ass=Short.ass'+(':fontsdir=fonts' if (folder/'fonts').is_dir() else '')
    autocut.run([ff,'-v','error','-nostdin','-i','Short_Draft.mp4',*autocut.banner_input(place),'-filter_complex',autocut.banner_graph('0:v',1,place,ass),'-map','[v]','-map','0:a','-c:v','libx264',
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
            look='classic',event='',part=None,speech=None,font='',trends=None,opening='line',top=True,write=None,takes=0,skip='smooth',shown=(),energy='off',banner=None,
            songs=(),heard=(),known=None,scout=None,marks=(),info=None,texts=None,choose=False,planned=None,about=None,clean=False):
    """takes: number of takes in a montage, 0 decides by the scene. skip: how much is left out between them. A montage ignores target.
    shown: [(start,end)] of this video in earlier montages, to be avoided.
    energy: a key of autocut.ENERGY. banner: a prepared PNG, shown once in every clip where it covers least. clean: keep the same clip without the banner too.
    songs: [(start,end)] never to be used, on top of what is found here. heard: loudness curves of other episodes of this title.
    known: a file that keeps the slow analysis of this video for the next time.
    scout(vid,duration,cues) -> mind.checked(...) or None. marks: examples for taste.judge.
    info: season, episode and so on for the texts. texts(work) -> (trends, write), when the title may still change.
    choose: stop before cutting, with the clips in state "planned". planned(): called at that point; may return a new path of the source.
    about: more fields for queue.json."""
    source,out=Path(source).resolve(),Path(out).resolve()
    if not source.is_file() or not studio.clean(work):
        raise ValueError('Нужны локальный файл и название произведения.')
    style=styles.get(look)
    target=target or style.seconds
    height=width*style.height//style.width
    if not styles.MIN_SECONDS<=target<=styles.MAX_SECONDS or not 1<=maximum<=MOST:
        raise ValueError(f'Длительность {styles.MIN_SECONDS}–{styles.MAX_SECONDS} с, максимум от 1 до {MOST} роликов.')
    if energy not in autocut.ENERGY:raise ValueError('Неизвестная динамика.')
    if edit_style not in ('continuous','montage'):
        raise ValueError('Неизвестный режим монтажа.')
    montage=edit_style=='montage'
    if takes and takes not in autocut.TAKES:raise ValueError('В ролике может быть от 2 до 4 фрагментов.')
    if skip not in autocut.SKIPS:raise ValueError('Неизвестный размер пропусков.')
    if mute and not srt:raise ValueError('Для отключённого звука понадобится SRT исходника.')
    duration,vid,audio=autocut.probe(source,autocut.binary('ffprobe'))
    if montage and duration<autocut.SHORTEST:raise ValueError(f'Для монтажа из фрагментов нужно видео от {autocut.SHORTEST:.0f} секунд.')
    if not montage and duration<target:raise ValueError('Исходник короче выбранной длительности.')
    kept=recall(known)
    if kept:
        progress('Эта серия уже разобрана, беру готовое')
        cues,motion,levels,noises=kept
    else:
        inside=None if srt else autocut.own_subtitles(source,autocut.binary('ffprobe'),audio)
        own=studio.read_ass(autocut.run([autocut.binary('ffmpeg'),'-v','error','-nostdin','-i',str(source),'-map',f'0:{inside}','-f','ass','-'])) if inside is not None else []
        progress('Читаю субтитры исходника…' if srt or own else 'Распознаю речь один раз для всего исходника…')
        if not srt and not own and audio is None:raise ValueError('У видео нет звука. Выбери SRT исходника.')
        cues=studio.read_srt(srt) if srt else own or speech.cues(source,progress,audio) if own or speech and speech.ready() else studio.transcribe(source,model,lang)
        progress('Анализирую движение и речевые окна…')
        try:
            motion=autocut.scan(autocut.binary('ffmpeg'),source,vid,0,duration)
        except autocut.MediaCommandError as exc:
            raise ValueError('Видео открылось, но не удалось прочитать кадры. Попробуй другую копию исходника.') from exc
        levels=[]
        if montage and audio is not None:
            progress('Слушаю, где накал…')
            levels=autocut.loudness(autocut.binary('ffmpeg'),source,audio)
        noises=sounds.listen(source,audio,progress) if montage and audio is not None else []
        if known and cues and montage:
            Path(known).parent.mkdir(exist_ok=True)
            write_json(known,{'cues':[[c.start,c.end,c.words,c.marks] for c in cues],'motion':[round(x,2) for x in motion],'levels':[round(x,1) for x in levels],'noises':noises})
    if style.karaoke:cues=studio.spoken(cues)
    if not cues:raise ValueError('Не нашёл реплик. Для обязательных субтитров добавь свой SRT.')
    songs=[tuple(x) for x in songs];by={}
    if montage:
        progress('Ищу опенинг и эндинг')
        by={'author':list(songs),'chapters':autocut.chapters(source) if not demo else [],'same':[x for other in heard for x in autocut.same_sound(levels,other)]}
        songs+=by['chapters']+by['same']
        half=lambda x:(x[0]+x[1])/2<duration/2
        by['sound']=sounds.songs(noises,duration) if noises else autocut.music(levels,(),duration)
        songs+=[x for x in by['sound'] if not any(half(x)==half(y) for y in songs)]
    found=None
    if scout:
        progress('Gemini смотрит серию')
        found=scout(vid,duration,cues)
    if found:songs+=found['songs'];by['gemini']=found['songs']
    songs=united(songs,duration)
    # Words of a song are neither a reason to choose a place nor captions.
    cues=[c for c in cues if shared([(c.start,c.end)],songs)<.5*(c.end-c.start)]
    if not cues:raise ValueError('Кроме песен, реплик не нашлось. Проверь, какие места вырезаны.')
    if montage:
        motion=autocut.interest(motion,levels,[(c.start,c.end) for c in cues],duration)
        motion=[x+y for x,y in zip(motion,sounds.lift(noises,len(motion),autocut.FPS))]
        for a,b in songs:
            for i in range(round(a*autocut.FPS),min(len(motion),round(b*autocut.FPS))):motion[i]=0.
    info=dict(info or {})
    if found:
        # What the user or the name of the file says is stronger than a guess.
        info={**{k:found[k] for k in ('season','episode','original','characters') if found[k]},**{k:v for k,v in info.items() if v}}
        if found['sure'] and info.pop('guess',False) and found['name']:work=found['name']
    info.pop('guess',None)
    if texts:trends,write=texts(work)
    moments=found['moments'] if found else []
    liking=taste.judge(marks) if marks else None
    strong=[(c.start,min(4,titles.strength(c.words))) for c in cues if titles.strength(c.words)>=2]
    def worth(w):
        points=min(4,.25*sum(s for t,s in strong if w.start<=t<w.end)*60/(w.end-w.start))
        # The whole moment has to fit: half of a joke is not a joke.
        points+=max((1.6*(m['score']-3)*(max(0,min(w.end,m['end'])-max(w.start,m['start']))/(m['end']-m['start']))**2 for m in moments),default=0)
        return points+(liking(taste.features(w,cues,noises)) if liking else 0)
    if not montage:worth=None
    # A montage needs room for what is skipped between the takes.
    windows=find_scenes(duration,motion,cues,autocut.SHORTEST,maximum,sensitivity,ROOM[skip][takes],TIGHT[skip][takes],shown,worth=worth) if montage else find_scenes(duration,motion,cues,target,maximum,sensitivity,shown=shown)
    out.mkdir(parents=True,exist_ok=False)
    manifest={'source':source.name,'title':work,'privacy':'demo_only' if demo else 'local_only','results':[],'source_seconds':duration,'edit_style':edit_style,'look':look,'wanted':maximum,
              'songs':[[round(a,1),round(b,1)] for a,b in songs],**(about or {}),**({'choosing':True} if choose else {})}
    avoid=[(a,b,4) for a,b in shown]
    p={'work':work,'entities':entities,'event':event,'part':part,'look':look,'width':width,'crop':crop,'mute':mute,'font':font,'opening':opening,'top':top,
       'energy':energy,'banner':BANNER if banner else '','clean':clean,'takes':takes,'skip':skip,'target':target,'montage':montage,'duration':duration,'vid':vid,'audio':audio,
       'songs':songs,'moments':moments,'info':info,'noises':noises,'songs_by':by}
    if banner:shutil.copyfile(banner,out/BANNER)
    if montage and not demo:
        # Everything render_planned() and remix() need without listening to the whole video again.
        write_json(out/PROJECT,{**p,'levels':[round(x) for x in levels],'motion':[round(x,2) for x in motion],'cues':[[c.start,c.end,c.words,c.marks] for c in cues]})
    p.update(motion=motion,cues=cues)
    write_json(out/'queue.json',manifest)
    try:
        plans=[]
        for n,w in enumerate(windows,1):
            autocut.check()
            progress(f'Выбираю фрагменты: {n} из {len(windows)}')
            try:segments=plan_scene(p,source,w.start,w.end,avoid)
            except ValueError:segments=None   # The clip itself will tell what is wrong.
            if not segments or shared([(a,a+n) for a,n in segments],songs)<=1:plans.append((w,segments))
        if montage and sensitivity!='strict' and len(plans)<maximum:
            # Separate scenes have run out: neighbours share a scene, but not the takes.
            progress('Ищу ещё моменты…')
            options=find_scenes(duration,motion,cues,autocut.SHORTEST,maximum,sensitivity,ROOM[skip][3],shown=shown,every=True,worth=worth)
            p['changes']=autocut.shots(autocut.binary('ffmpeg'),source,vid,0,duration)
            more=harvest(p,source,options,maximum,avoid,lambda n:progress(f'Ищу моменты: {n} из {maximum}'))
            if len(more)>len(plans):plans=more
        strongest=sorted(range(len(plans)),key=lambda n:-plans[n][0].score)
        for i,(w,segments) in enumerate(plans,1):
            row={'folder':f'Short_{i:02d}','window':asdict(w),'rank':strongest.index(i-1)+1,'state':'planned','plan':segments}
            if montage:row.update(features=taste.features(w,cues,noises),sounds=sounds.inside(noises,[(a,a+n) for a,n in segments or ()]))
            best=max(moments,key=lambda m:shared([(m['start'],m['end'])],[(a,a+n) for a,n in segments or ()])/(m['end']-m['start']),default=None)
            if best and segments and shared([(best['start'],best['end'])],[(a,a+n) for a,n in segments])>=.4*(best['end']-best['start']):row['why']=best['why']
            manifest['results'].append(row)
        write_json(out/'queue.json',manifest)
        if planned:source=Path(planned() or source)
        if choose:
            for n,row in enumerate(manifest['results'],1):
                progress(f'Готовлю список: {n} из {len(plans)}')
                preview(p,source,out,row)
            write_json(out/'queue.json',manifest)
            return len(plans)
    except autocut.Cancelled:
        manifest['results']=[];write_json(out/'queue.json',manifest)
        raise
    return render_planned(out,source,None,trends,write,progress,p)

def united(spans,duration):
    joined=[]
    for a,b in sorted((max(0.,float(a)),min(duration,float(b))) for a,b in spans):
        if b<=a:continue
        if joined and a<=joined[-1][1]+1:joined[-1]=(joined[-1][0],max(b,joined[-1][1]))
        else:joined.append((a,b))
    return joined

def recall(known):
    """The analysis of this very video from an earlier montage: (cues, motion, levels, noises) or None."""
    try:
        x=json.loads(Path(known).read_text(encoding='utf-8'))
        return [studio.Cue(a,b,w,tuple(tuple(m) for m in marks)) for a,b,w,marks in x['cues']],x['motion'],x['levels'],x['noises']
    except (OSError,ValueError,KeyError,TypeError):return None

def load_project(out):
    p=json.loads((Path(out)/PROJECT).read_text(encoding='utf-8'))
    p['cues']=[studio.Cue(a,b,w,tuple(tuple(m) for m in marks)) for a,b,w,marks in p['cues']]
    return p

def whole_lines(cues,pairs):
    """Whole lines make better titles than lines cut by the edge of the clip."""
    return [c for c in cues if any(a-.05<=c.start and c.end<=b+.05 for a,b in pairs)]

def preview(p,source,out,row):
    """What the list before cutting shows: a frame, the first lines and the time."""
    segments=row['plan'] or [(row['window']['start'],30)]
    (out/PREVIEWS).mkdir(exist_ok=True)
    style=styles.get(p['look']);at=segments[0][0]+min(1.5,segments[0][1]/3);early=autocut.lead(source,at)
    try:
        autocut.run([autocut.binary('ffmpeg'),'-v','error','-nostdin','-y','-ss',f'{at-early:.3f}','-i',str(source),'-map',f'0:{p["vid"]}','-an','-vf',
                     f'trim=start={early:.3f},'+autocut.framing(240,240*style.height//style.width//2*2,p['crop'] or style.crop),'-frames:v','1','-q:v','5',str(out/PREVIEWS/(row['folder']+'.jpg'))])
    except autocut.MediaCommandError:pass
    row['source_spans']=[[round(a,3),round(a+n,3)] for a,n in segments]
    row['lines']=[c.words for c in whole_lines(p['cues'],row['source_spans'])][:4]

def render_planned(out,source,clips=None,trends=None,write=None,progress=print,p=None):
    """Cut the planned clips; only `clips` when given, the other plans are dropped. Goes on where an interrupted montage stopped."""
    out=Path(out);manifest=json.loads((out/'queue.json').read_text(encoding='utf-8'));p=p or load_project(out)
    def save():write_json(out/'queue.json',manifest)
    manifest.pop('choosing',None)
    if clips is not None:manifest['results']=[r for r in manifest['results'] if r['state']!='planned' or r['folder'] in clips]
    waiting=[r for r in manifest['results'] if r['state']=='planned'];used=used_hooks(out,manifest)
    avoid=[(a,b,4) for r in manifest['results'] if r['state']=='ready_for_review' for a,b in r['source_spans']]
    save()
    if hasattr(write,'prepare'):
        write.prepare({int(r['folder'][-2:]):whole_lines(p['cues'],[(a,a+n) for a,n in r['plan']]) for r in waiting if r['plan']})
    for i,row in enumerate(waiting,1):
        name=f'Сцена {i} из {len(waiting)}';folder=out/row['folder'];segments=row['plan'] and [tuple(x) for x in row['plan']];w=row['window']
        row['state']='rendering';save()
        progress(name)
        shutil.rmtree(folder,ignore_errors=True)
        try:
            autocut.check()
            result=make_clip(p,Path(source),folder,int(row['folder'][-2:]),lambda:segments or plan_scene(p,source,w['start'],w['end'],avoid),used,trends,write,lambda m:progress(f'{name} · {m}'))
        except autocut.Cancelled:
            # Finished clips stay, the others go.
            manifest['results']=[r for r in manifest['results'] if r['state'] not in ('planned','rendering')];save()
            shutil.rmtree(folder,ignore_errors=True)
            raise
        row.pop('plan',None);row.pop('lines',None);row.update(result);save()
    shutil.rmtree(out/PREVIEWS,ignore_errors=True)
    ready=sum(r['state']=='ready_for_review' for r in manifest['results'])
    progress(f'Готово к проверке: {ready} из {len(manifest["results"])}. Ничего не загружено.')
    return ready

def used_hooks(out,manifest,but=None):
    used=set()
    for r in manifest['results']:
        if r is not but:
            try:used.add(titles._key(json.loads((out/r['folder']/'YouTube.json').read_text(encoding='utf-8'))['hooks'][0]))
            except (OSError,ValueError,KeyError,IndexError):pass
    return used

PREVIEWS='previews'
PROJECT='project.json'
BANNER='banner.png';CLEAN='Short_Clean.mp4';AD='Short_Ad.mp4';AD_TAG='Short_Ad.txt'
# How many seconds of a clip its neighbours may have shown: first none, then a little if the clips do not add up.
REPEATS=(1.,4.,8.,12.)

def dull(motion,cues,duration):
    """Stretches with neither a word nor a movement, such as the song of the opening."""
    talk=sorted((c.start,c.end) for c in cues);found=[];begin=None;k=0
    for i in range(min(len(motion),int(duration*autocut.FPS))+1):
        t=i/autocut.FPS
        while k<len(talk) and talk[k][1]<=t:k+=1
        if i<len(motion) and motion[i]<=.01 and not (k<len(talk) and talk[k][0]<t+1/autocut.FPS):
            begin=t if begin is None else begin
        else:
            if begin is not None and t-begin>=6:found.append((begin,t))
            begin=None
    return found

def shared(spans,taken):
    return sum(max(0.,min(b,y)-max(a,x)) for a,b in spans for x,y in taken)

def harvest(p,source,options,maximum,avoid=(),tell=lambda n:None):
    """Up to `maximum` clips from the whole video as [(window, segments)] in its order.
    Windows may overlap, the takes of different clips (almost) do not."""
    options=[w for i,w in enumerate(sorted(options,key=lambda w:w.start)) if i%5==0]
    empty=united([*dull(p['motion'],p['cues'],p['duration']),*p.get('songs',())],p['duration']);taken=[];found=[];least={}
    for limit in REPEATS:
        # What a window could not avoid repeating before, it will not avoid now: more is taken since.
        live=[w for w in options if least.get(w.start,0)<=limit]
        while live and len(found)<maximum:
            autocut.check()
            left=lambda w:w.end-w.start-shared([(w.start,w.end)],empty+taken)
            live=[w for w in live if left(w)>=autocut.TOTAL-4-limit]
            if not live:break
            w=max(live,key=lambda w:w.score-12*(1-left(w)/(w.end-w.start)))
            for skip in dict.fromkeys((p['skip'],'close')):
                try:segments=plan_scene({**p,'skip':skip},source,w.start,w.end,[*avoid,*((a,b,9) for a,b in empty+taken)])
                except ValueError:continue
                spans=[(a,a+n) for a,n in segments];again=shared(spans,empty+taken)
                least[w.start]=min(again,least.get(w.start,again)) if skip!=p['skip'] else again
                if again<=limit and sum(n for _,n in segments)>=26:break
            else:
                live.remove(w);continue
            taken+=spans;found.append((w,segments));tell(len(found))
    return sorted(found,key=lambda x:x[1][-1][0])
# Seconds of a scene to choose takes from, by the number of takes.
ROOM={'close':{0:75.,2:50.,3:70.,4:90.},'smooth':{0:75.,2:50.,3:70.,4:90.},'wide':{0:105.,2:65.,3:95.,4:125.}}
# The least that still leaves a choice, when many clips are wanted from one video.
TIGHT={'close':{0:45.,2:38.,3:45.,4:50.},'smooth':{0:48.,2:40.,3:48.,4:58.},'wide':{0:55.,2:42.,3:55.,4:65.}}

def plan_scene(p,source,start,end,avoid=()):
    cues=p['cues'];karaoke=styles.get(p['look']).karaoke
    if p['montage']:
        # Songs never, praised moments with pleasure.
        avoid=[*avoid,*((a,b,40) for a,b in p.get('songs',())),*((m['start'],m['end'],-.35*max(0,m['score']-3)) for m in p.get('moments',()))]
        changes=p['changes'] if 'changes' in p else autocut.shots(autocut.binary('ffmpeg'),source,p['vid'],start,end-start)
        segments=autocut.montage_plan(p['duration'],start,end,p['motion'],[(c.start,c.end,c.words) for c in cues],changes,p['takes'],titles.strength,avoid,p.get('skip','close'))
    else:segments=autocut.continuous_plan(p['duration'],p['target'],start,end,p['motion'],[(c.start,c.end) for c in cues if c.start<end and c.end>start],
        [(c.start,titles.strength(c.words)) for c in cues if start<=c.start<end] if karaoke else ())
    return teaser(segments,cues) if karaoke and p['opening']=='teaser' else segments

def make_clip(p,source,folder,number,plan,used,trends,write,progress):
    """Cut one scene and write everything about it. Returns the result for the queue."""
    style=styles.get(p['look']);cues=p['cues'];work,event,width=p['work'],p['event'],p['width']
    height=width*style.height//style.width;crop=p['crop'] or style.crop
    row={};stage='нарезать исходник'
    try:
        segments=plan()
        length=sum(n for _,n in segments)
        pairs=row['source_spans']=[(round(a,3),round(a+n,3)) for a,n in segments]
        timed=studio.remap(cues,pairs)
        if not timed:return {**row,'state':'needs_subtitles','reason':'У выбранных фрагментов нет совпадающих реплик.'}
        if style.karaoke:folder.mkdir()
        else:autocut.cut(source,folder,length,segments[0][0],'crop' if crop else 'fit',not p['mute'],width,progress,segments=segments,height=height,fps=style.fps)
        stage='подготовить субтитры и описание'
        headline=''
        if style.karaoke:
            whole=whole_lines(cues,pairs)
            share=p['part']+number-1 if p['part'] else None
            meta=titles.compose(work,whole,number,event,share,p['entities'],used,trends,p.get('info'))
            if write:
                progress('пишу тексты')
                meta=write(meta,work,whole or timed,number,event,share)
            # Captions are cut into short pieces; whole lines are needed to write the texts again.
            meta['lines']=[[round(c.start,2),round(c.end,2),c.words] for c in whole]
            studio.write_texts(folder,meta)
            opened=titles._key(' '.join(c.words for c in timed if c.start<studio.HEADLINE))
            # The words that are heard at once are already in the captions.
            if p['top']:headline=next((h for h in ([titles.shout(event)] if event.strip() else meta['hooks']) if titles._key(h) not in opened),'')
        else:
            meta=studio.metadata(folder,work,event or hook_for(timed,number,used),p['entities'],timed)
        captions(folder,timed,style,titles.find(work)['accent'],p['font'],headline)
        punches=autocut.punches(segments,[(c.start,titles.strength(c.words)) for c in timed],p.get('energy','off'),p.get('skip')!='smooth') if style.karaoke else ()
        joins=autocut.joints(source,p['vid'],segments,[(c.start,c.end) for c in cues],p['duration']) if style.karaoke and p.get('skip')=='smooth' and len(segments)>1 else ()
        place=None
        if p.get('banner'):
            stage='поставить баннер';picture=folder.parent/p['banner']
            place=autocut.banner_place(source,segments,p['vid'],crop,width,height,picture,[(c.start,c.end,titles.strength(c.words)) for c in timed],style.karaoke)
            row['banner']={'at':round(place[3],2),'seconds':autocut.BANNER_SECONDS}
        stage='сохранить MP4 с субтитрами'
        clean=CLEAN if place and p.get('clean') else None
        if style.karaoke:autocut.render(source,folder,segments,p['vid'],None if p['mute'] else p['audio'],width,height,style.fps,crop,'Short_Pending.mp4',lambda n:progress(f'{n}%'),punches,place,joins,clean)
        else:
            if clean:burn(folder,width);(folder/'Short_Pending.mp4').replace(folder/clean)
            burn(folder,width,place)
        stage='проверить финальный MP4'
        seconds=media_check(folder,length,width,'Short_Pending.mp4',height)
        if clean:media_check(folder,length,width,clean,height)
        (folder/'Short_Pending.mp4').replace(folder/'Short_Final.mp4')
        shutil.rmtree(folder/'fonts',ignore_errors=True)
        return {**row,'state':'ready_for_review','title':meta['title'],'seconds':seconds}
    except autocut.Cancelled:raise
    except Exception as exc:
        try:
            (folder/'Short_Pending.mp4').unlink(missing_ok=True)
        except OSError:
            pass
        if isinstance(exc,OSError) and exc.errno==errno.ENOSPC or isinstance(exc,autocut.MediaCommandError) and 'no space left' in str(exc).lower():
            reason='Недостаточно места для экспорта. Освободи место и повтори.'
        else:
            # The real cause: without it nobody can help. FFmpeg names it first, then come its consequences.
            why=(str(exc).strip().splitlines() or [type(exc).__name__])[0]
            reason=f'Не удалось {stage}. Причина: {why[:300]}'
        return {**row,'state':'failed','reason':reason,'error':f'{type(exc).__name__}: {exc}'[:2500]}

UNVOICED='Short_Unvoiced.mp4'

def same_sound(folder):
    """The clip without the banner gets the sound of the finished one: a voice is added or taken off in both."""
    clean=folder/CLEAN;new=folder/'Short_Clean.new.mp4'
    if not clean.is_file():return
    try:
        autocut.run([autocut.binary('ffmpeg'),'-v','error','-nostdin','-y','-i',CLEAN,'-i','Short_Final.mp4','-map','0:v:0','-map','1:a:0','-map_metadata','-1','-c','copy','-movflags','+faststart',new.name],folder)
        new.replace(clean)
    except BaseException:
        # Without its own sound it must not go anywhere.
        clean.unlink(missing_ok=True);raise
    finally:new.unlink(missing_ok=True)

def ad_ready(folder,base,picture,tag=''):
    ad=folder/AD
    try:return ad.stat().st_mtime>max((folder/base).stat().st_mtime,Path(picture).stat().st_mtime) and ((folder/AD_TAG).read_text() if (folder/AD_TAG).is_file() else '')==tag
    except OSError:return False

def put_ad(folder,base,picture,seconds=0,tag=''):
    """A separate copy with somebody else's banner: only for accounts that the author has given to ads. The finished clip stays as it is.
    seconds: how long an order wants its logo on the screen, more than the clip means all of it. tag: whose banner it is."""
    folder=Path(folder);ad=folder/AD;source=folder/base;picture=Path(picture)
    if ad_ready(folder,base,picture,tag):return
    d=json.loads(autocut.run([autocut.binary('ffprobe'),'-v','error','-select_streams','v:0','-show_entries','stream=width,height:format=duration','-of','json',str(source)]))
    width,height,length=d['streams'][0]['width'],d['streams'][0]['height'],float(d['format']['duration'])
    if length<autocut.BANNER_SECONDS+2:raise ValueError('Ролик слишком короткий для рекламного баннера.')
    try:lines=[(a,b,titles.strength(t)) for a,b,t in json.loads((folder/'YouTube.json').read_text(encoding='utf-8')).get('lines') or []]
    except (OSError,ValueError,TypeError):lines=[]
    place=autocut.banner_place(source,[(0,length)],0,False,width,height,picture,lines,width==height);new=folder/'Short_Ad.new.mp4'
    if seconds>autocut.BANNER_SECONDS:
        # A logo that stays for long is smaller, so that it does not cover the picture.
        name,w,h,at,x,y=place;small=lambda n:max(2,round(n*.35)*2);seconds=min(seconds,length)
        place=(name,small(w),small(h),min(at,length-seconds),x+(w-small(w))//2,y,seconds)
    try:
        autocut.run([autocut.binary('ffmpeg'),'-v','error','-nostdin','-y','-i',str(source),*autocut.banner_input(place),'-filter_complex',autocut.banner_graph('0:v',1,place,'null'),'-map','[v]','-map','0:a','-map_metadata','-1',
                     '-c:v','libx264','-preset','fast','-crf','19','-threads','4','-c:a','copy','-movflags','+faststart',str(new)])
        media_check(folder,length,width,new.name,height);ad.unlink(missing_ok=True);(folder/AD_TAG).write_text(tag);new.replace(ad)
    finally:new.unlink(missing_ok=True)

def add_voice(folder,recording):
    """Mix the user's voice into a finished clip. The clip's own sound steps back while they speak; the picture is not encoded again."""
    folder=Path(folder);ff=autocut.binary('ffmpeg');final=folder/'Short_Final.mp4';base=folder/UNVOICED;mixed=folder/'Short_Voiced.mp4'
    source=base if base.is_file() else final
    try:pcm=array.array('h',autocut.run([ff,'-v','error','-nostdin','-i',str(recording),'-map','0:a:0','-ac','1','-ar','8000','-c:a','pcm_s16le','-f','s16le','-']))
    except autocut.MediaCommandError:raise ValueError('Не удалось прочитать запись голоса.') from None
    if len(pcm)<4000 or max(max(pcm),-min(pcm))<330:raise ValueError('На записи не слышно голоса. Проверь микрофон и запиши ещё раз.')
    info=json.loads(autocut.run([autocut.binary('ffprobe'),'-v','error','-show_streams','-of','json',str(source)]))['streams']
    picture=next(s for s in info if s['codec_type']=='video');seconds=float(picture['duration'])
    same='aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo'
    graph=(f'[1:a:0]aresample=48000:async=1:first_pts=0,highpass=f=80,loudnorm=I=-15:TP=-1.5:LRA=7,{same},apad,atrim=0:{seconds:.6f},asplit[voice][key];'
           f'[0:a:0]{same}[clip];[clip][key]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=450[low];'
           '[low][voice]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.94:level=0[a]')
    try:
        autocut.run([ff,'-v','error','-nostdin','-y','-i',str(source),'-i',str(recording),'-filter_complex',graph,'-map','0:v:0','-map','[a]','-map_metadata','-1',
            '-c:v','copy','-c:a','aac','-b:a','192k','-t',f'{seconds:.6f}','-movflags','+faststart',mixed.name],folder)
        media_check(folder,seconds,picture['width'],mixed.name,picture['height'])
        if source is final:
            # A copy first: the finished clip is in its place at every moment.
            shutil.copyfile(final,folder/'Short_Unvoiced.tmp');(folder/'Short_Unvoiced.tmp').replace(base)
        mixed.replace(final);same_sound(folder)
    finally:
        mixed.unlink(missing_ok=True);(folder/'Short_Unvoiced.tmp').unlink(missing_ok=True)

def drop_voice(folder):
    base=Path(folder)/UNVOICED
    if not base.is_file():raise ValueError('У этого ролика нет твоей озвучки.')
    base.replace(Path(folder)/'Short_Final.mp4');same_sound(Path(folder))

SWAPPED=('source_spans','title','seconds','banner')

def remix(out,clip,source,trends=None,write=None,progress=print):
    """Another version of a finished clip from the same scene. The present one stays beside it as "<clip>.old"."""
    out=Path(out);manifest=json.loads((out/'queue.json').read_text(encoding='utf-8'));p=load_project(out)
    row=next(r for r in manifest['results'] if r['folder']==clip)
    seen=row.get('seen') or [row['source_spans']]
    # What this clip has shown weighs less than what the neighbours show.
    avoid=[(a,b,4.5) for spans in seen for a,b in spans]+[(a,b,4) for r in manifest['results'] if r is not row for a,b in r.get('source_spans',[])]
    start,end=max(0,row['window']['start']-20),min(p['duration'],row['window']['end']+20)
    segments=plan_scene(p,source,start,end,avoid)
    spans=[[round(a,3),round(a+n,3)] for a,n in segments]
    if any(len(s)==len(spans) and all(abs(x-y)<1 for m,n in zip(s,spans) for x,y in zip(m,n)) for s in seen):raise ValueError('Других удачных вариантов в этой сцене нет.')
    used=used_hooks(out,manifest,row)
    new=out/(clip+'.new');shutil.rmtree(new,ignore_errors=True)
    try:
        result=make_clip(p,Path(source),new,int(clip[-2:]),lambda:segments,used,trends,write,progress)
        if result['state']!='ready_for_review':raise ValueError(result['reason'])
        shutil.rmtree(out/(clip+'.old'),ignore_errors=True)
        (out/clip).replace(out/(clip+'.old'));new.replace(out/clip)
    finally:shutil.rmtree(new,ignore_errors=True)
    row.update({**result,'previous':{k:row[k] for k in SWAPPED if k in row},'seen':[*seen,spans]})
    write_json(out/'queue.json',manifest)

def swap(out,clip):
    """Bring the previous version back; the present one takes its place."""
    out=Path(out);manifest=json.loads((out/'queue.json').read_text(encoding='utf-8'))
    row=next(r for r in manifest['results'] if r['folder']==clip);old=out/(clip+'.old')
    if 'previous' not in row or not old.is_dir():raise ValueError('Прежнего варианта нет.')
    (out/clip).replace(out/(clip+'.new'));old.replace(out/clip);(out/(clip+'.new')).replace(old)
    row.update({**row['previous'],'previous':{k:row[k] for k in SWAPPED if k in row}})
    write_json(out/'queue.json',manifest)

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
            ('maximum','Сколько роликов','8'),('target','Секунд на один ролик','44'),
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
    p.add_argument('--skip',choices=tuple(autocut.SKIPS),default='smooth')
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
