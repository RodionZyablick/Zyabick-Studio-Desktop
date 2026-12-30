"""Single-user, loopback-only local review desk."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, unquote
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec
import argparse, hmac, json, math, os, re, secrets, shutil, stat, subprocess, sys, threading, time, webbrowser

import asr, autocut, episode, growth, journal, mind, orders, poster, studio, styles, titles, trends, writer, youtube, batch_upload, schedule_release
from upload_private import selected_channel

VERSION = '1.10.0'
HOME = Path(__file__).resolve().parent
UI = HOME / 'ui'
ASSETS = {'/':'index.html','/cat.svg':'cat.svg','/app.js':'app.js','/style.css':'style.css'}
EP = re.compile(r'Episode_[0-9]{8}_[0-9]{6}_[0-9a-f]{6}')
SHORT = re.compile(r'Short_(?:0[1-9]|[1-4][0-9]|50)')
VID = re.compile(r'[A-Za-z0-9_-]{11}')
CH = re.compile(r'UC[A-Za-z0-9_-]{22}')
VIDEO = frozenset('.mp4 .mkv .mov .avi .m4v .webm .ts'.split())
VOICE = frozenset('.webm .mp4 .m4a .mp3 .wav .ogg .opus .aac'.split())
PICTURE = frozenset('.png .jpg .jpeg .webp'.split())
EXT = VIDEO | VOICE | PICTURE | {'.srt','.json'}
MEDIA = {'Short_Final.mp4':'video/mp4','Short_Clean.mp4':'video/mp4','Short_Ad.mp4':'video/mp4','Short.srt':'application/x-subrip','YouTube.txt':'text/plain; charset=utf-8',
         'YouTube.json':'application/json'}
GB = 1024**3
SETTINGS = {'save':True,'auto':False,'mode':'schedule','times':['12:00','16:00','20:00'],'kids':None,'synthetic':None,'font':studio.CAPS,'opening':'line','headline':True,'limit':8,'energy':'soft','banner':True,'probe':True,'review':False,'goal':growth.GOAL,'accounts':[],'each':3,'ahead':1}
MAX_SRT_BYTES = 32*1024**2

def adjacent_srt(video):
    """Only the direct, unlinked, same-basename SRT next to a chosen video."""
    candidate = video.with_suffix('.srt')
    try:
        info = candidate.lstat()
    except OSError:
        return None
    if stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_SRT_BYTES:
        return candidate
    return None


def as_str(x, n=300):
    if not isinstance(x,str) or len(x)>n: raise ValueError('Неверное или слишком длинное текстовое поле.')
    return x.strip()

def read_json(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))

def public_error(e):
    if hasattr(e,'resp'): return f'YouTube API: HTTP {e.resp.status}. Проверь Studio перед повтором.'
    value=str(e)
    return value.replace('\x00','')[-1500:] if value else type(e).__name__

def spans(text):
    """«1:20-2:50, 22:00-23:30» -> [(80,170),(1320,1410)]"""
    found=[]
    for piece in as_str(text,200).replace(';',',').split(','):
        if not piece.strip():continue
        m=re.fullmatch(r'\s*(?:(\d{1,2}):)?(\d{1,3}):(\d{2})\s*[-–—]\s*(?:(\d{1,2}):)?(\d{1,3}):(\d{2})\s*',piece)
        if not m:raise ValueError('Время пиши так: 1:20-2:50, 22:00-23:30.')
        a,b=(int(m[i] or 0)*3600+int(m[i+1])*60+int(m[i+2]) for i in (1,4))
        if b<=a:raise ValueError('Конец куска раньше начала: '+piece.strip())
        found.append((a,b))
    return found

class Desk:
    def __init__(self,root):
        self.root=Path(root).resolve()
        self.root.mkdir(parents=True,exist_ok=True)
        self.inbox=self.root/'.imports'
        self.inbox.mkdir(exist_ok=True)
        self.secret=secrets.token_urlsafe(32)
        self.inputs={}
        self.native_inputs=set()
        self.jobs={}
        self.lock=threading.RLock()
        self.active=None
        self.can_stop=False
        self.alerts=[]
        self.checking=threading.Lock()
        self.sources=self.root/'.sources'
        self.api=None
        self.channel=None
        self.can_schedule=False
        self.fonts=studio.fonts()
        self.account=youtube.Account(self.root/'.youtube.json')
        self.trends=trends.Trends(self.root,self.account)
        self.writer=writer.Writer(self.root)
        self.mind=mind.Mind(self.root)
        self.poster=poster.Poster(self.root)
        self.unfinished='';self.briefs={};self.covers=threading.Semaphore(2)
        self.journal=journal.Journal(self.root)
        self.speech=asr.Speech(self.root/'.speech')
        self.settings=dict(SETTINGS)
        try:self.settings.update({k:v for k,v in read_json(self.root/'.settings.json').items() if k in SETTINGS})
        except (OSError,ValueError,AttributeError):pass
        self.journal.add('start',version=VERSION,device=self.device())
        self.recover()
        self.catch_up()
        self.mend()

    def device(self):
        import platform
        return f'{platform.system()} {platform.release()}'
    def recover(self):
        # Only our import copies; never touch original files.
        for p in self.inbox.iterdir():
            if re.fullmatch(r'[0-9a-f]{24}',p.stem) and p.suffix in EXT:
                if p.is_file() and not p.is_symlink() and (p.suffix=='.json' or time.time()-p.stat().st_mtime>86400):
                    p.unlink(missing_ok=True)
        for p in self.root.glob('Episode_*/queue.json'):
            if not EP.fullmatch(p.parent.name) or p.parent.resolve().parent!=self.root or p.is_symlink():
                continue
            try:
                data=read_json(p)
                changed=False
                for row in data['results']:
                    if row['state']=='rendering':
                        # The plan is kept, so the montage can go on. A clip that has stopped it twice is left out.
                        row['tries']=row.get('tries',0)+1
                        if row.get('plan') and row['tries']<3 and self.source_of(p.parent):row['state']='planned'
                        else:row.update(state='failed',reason='Программа была закрыта во время монтажа. Запусти обработку ещё раз.')
                        changed=True
                if any(r['state']=='planned' for r in data['results']) and not data.get('choosing') and self.source_of(p.parent):self.unfinished=max(self.unfinished,p.parent.name)
                if changed:
                    episode.write_json(p,data)
                    self.journal.add('killed',text='Программа закрылась во время рендера.',episode=p.parent.name,clips=[x['folder'] for x in data['results'] if x.get('tries')])
            except (OSError,ValueError,KeyError,TypeError):
                continue

    def dep(self):
        result={}
        for name in ('ffmpeg','ffprobe'):
            try:result[name]=bool(autocut.binary(name))
            except ValueError:result[name]=False
        result['asr']=self.speech.ready() or find_spec('faster_whisper') is not None
        result['youtube']=find_spec('googleapiclient') is not None and find_spec('google_auth_oauthlib') is not None
        return result

    def ep(self,name):
        if not isinstance(name,str) or not EP.fullmatch(name):raise ValueError('Очередь не найдена.')
        p=(self.root/name).resolve()
        if p.parent!=self.root or not (p/'queue.json').is_file():raise ValueError('Очередь не найдена.')
        return p

    def clip(self,ename,name,ready=True):
        p=self.ep(ename)
        if not isinstance(name,str) or not SHORT.fullmatch(name):raise ValueError('Ролик не найден.')
        q=(p/name).resolve()
        if q.parent!=p or not q.is_dir():raise ValueError('Ролик не найден.')
        if ready and not any(x['folder']==name and x['state']=='ready_for_review' for x in read_json(p/'queue.json')['results']):
            raise ValueError('Этот ролик ещё не готов.')
        return q

    def state(self):
        with self.lock:
            return {'settings':self.settings,'banner':self.banner.stat().st_mtime_ns if self.banner.is_file() else 0,'vidiq':bool(self.trends.key),'writer':bool(self.writer.key),'gemini':bool(self.mind.key),'zernio':bool(self.poster.key),'ad':self.ad.stat().st_mtime_ns if self.ad.is_file() else 0,'unfinished':self.unfinished,'fonts':{k:v.family for k,v in self.fonts.items()},
                    'speech':{'ready':self.speech.ready(),'possible':self.speech.possible(),'size':self.speech.download_size()},'youtube':self.account.channel,'manage':self.account.manage,'alerts':self.alerts[-5:],'dependencies':self.dep(),'active':self.active,'can_stop':self.can_stop,'jobs':self.jobs.copy(),
                    'queues':[x.name for x in sorted(self.root.glob('Episode_*'),reverse=True) if EP.fullmatch(x.name) and (x/'queue.json').is_file()][:80],
                    'channel':{'id':self.channel['id'],'title':self.channel['snippet']['title'],'can_schedule':self.can_schedule} if self.channel else None}

    def inspect(self,name):
        p=self.ep(name)
        info=read_json(p/'queue.json');marks=self.taste()['marks'];used={growth.hook(x['title']) for x in self.published()}
        for r in info['results']:
            try:q=self.clip(name,r['folder'],ready=False)
            except ValueError:continue
            for filename,key in [('YouTube.json','meta'),('upload-receipt.json','upload'),('publish-receipt.json','schedule'),('saved.json','saved'),('check.json','check'),('complaint.json','complaint')]:
                fp=q/filename
                if fp.is_file() and fp.resolve().parent==q:r[key]=read_json(fp)
            r['mark']={1:1,-1:-1}.get(marks.get(f'{name}/{r["folder"]}',{}).get('mark'),0)
            r['pending']=(q/'upload-pending.json').exists()
            if 'meta' in r:r['warnings']=titles.warnings(r['meta'])
            if 'meta' in r and not r.get('upload'):r['tips']=growth.advise(r['meta'],used)
            r['place']=self.place(p,r,info['results'])
            r['previous']='previous' in r and (p/(r['folder']+'.old')).is_dir()
            r.pop('seen',None)
            r['voiced']=(q/episode.UNVOICED).is_file()
        source=self.source_of(p)
        info['remix']=source is not None
        # Only a copy inside the program takes the user's space.
        info['source_bytes']=source.stat().st_size if source and source.parent==self.sources else 0
        info['bytes']=sum(f.stat().st_size for f in p.rglob('*') if f.is_file())
        return info

    def import_file(self,stream,length,filename):
        ext=Path(filename).suffix.lower()
        if ext not in EXT or not 0<length<=(1024*1024 if ext=='.json' else 20*1024**2 if ext in PICTURE else MAX_SRT_BYTES if ext=='.srt' else 8*GB):
            raise ValueError('Формат или размер файла не поддерживается.')
        if length>shutil.disk_usage(self.root).free-64*1024**2:self.forget_source()
        if length>shutil.disk_usage(self.root).free-64*1024**2:raise ValueError('Недостаточно свободного места.')
        ident=secrets.token_hex(12)
        # The source name is never used as a path.
        path=self.inbox/(ident+ext)
        try:
            with path.open('xb') as f:
                while length:
                    part=stream.read(min(length,1024**2))
                    if not part:raise ValueError('Передача не завершена.')
                    f.write(part);length-=len(part)
            with self.lock:self.inputs[ident]=(path,Path(filename).name[:210])
            return ident
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def new_job(self,label,fn,cleanup=(),keep_on_failure=()):
        with self.lock:
            if self.active:raise ValueError('Дождись завершения текущей задачи.')
            if len(self.jobs)>30:
                self.jobs.pop(next(iter(self.jobs)))
            jid=secrets.token_hex(6)
            self.jobs[jid]={'state':'running','message':label}
            self.active=jid
            autocut.allow()
        stages=journal.Stages();began=time.monotonic()
        def update(s):
            stages.see(s)
            with self.lock:self.jobs[jid]={'state':'running','message':str(s)}
        def work():
            done=False
            try:
                result=fn(update)
                final={'state':'done','message':'Готово','result':result}
                self.wrote(label,result,round(time.monotonic()-began,1),stages.done())
                done=True
            except Exception as e:
                if isinstance(e,autocut.Cancelled):self.journal.add('stopped',job=label,stages=stages.done())
                else:self.journal.error(label,e,stages=stages.done())
                final={'state':'failed','message':public_error(e),**({'stopped':True} if isinstance(e,autocut.Cancelled) else {})}
            finally:
                for item in cleanup:
                    if not done and item in keep_on_failure:
                        continue
                    with self.lock:
                        value=self.inputs.pop(item,None)
                        native=item in self.native_inputs
                        self.native_inputs.discard(item)
                    if value and not native and (value[0].parent==self.inbox or value[0].parent==self.sources and not (self.root/value[0].stem).is_dir()):
                        try:value[0].unlink(missing_ok=True)
                        except OSError:pass
            with self.lock:
                self.jobs[jid]=final;self.active=None;self.can_stop=False
        threading.Thread(target=work,daemon=True).start()
        return jid

    def wrote(self,label,result,seconds,stages):
        """A line of the diary about a finished job; a montage is described in detail."""
        result=result if isinstance(result,dict) else {}
        try:data=read_json(self.root/result['episode']/'queue.json') if result.get('episode') and ('count' in result or 'planned' in result) else None
        except (OSError,ValueError):data=None
        if data is None:return self.journal.add('job',job=label,seconds=seconds,stages=stages,notice=result.get('notice'))
        rows=data['results']
        self.journal.add('montage',job=label,seconds=seconds,stages=stages,notice=result.get('notice'),episode=result['episode'],work=data.get('title'),file=data.get('source'),length=data.get('source_seconds'),
            wanted=data.get('wanted'),clips=result.get('count',0),planned=result.get('planned'),songs=data.get('songs'),
            failed=[[x['folder'],x.get('reason'),x.get('error')] for x in rows if x['state'] in ('failed','needs_subtitles')],
            picked=[[x['folder'],round(x['window']['score'],1),x.get('source_spans')] for x in rows if x.get('window')])
    def told(self,action,b,error=None):
        """Every button of the interface goes through here."""
        if error is not None:self.journal.error(action,error,asked=b)
        elif action not in ('/api/mark','/api/edit','/api/delete','/api/complain','/api/note','/api/report'):self.journal.add('action',action=action,asked=b)
    def note(self,b):
        """An error of the page itself."""
        self.journal.add('error',where='интерфейс',type='JavaScript',text=as_str(b.get('text',''),3000))
    def complain(self,b):
        """What is wrong with a clip, in the words of the author. A dull one also teaches the choice."""
        q=self.clip(b.get('episode'),b.get('clip'));reasons=b.get('reasons');text=as_str(b.get('text',''),1000)
        if not isinstance(reasons,list) or any(x not in journal.REASONS for x in reasons) or not (reasons or text):raise ValueError('Отметь, что не так, или напиши словами.')
        data=read_json(q.parent/'queue.json');row=next(x for x in data['results'] if x['folder']==q.name)
        episode.write_json(q/'complaint.json',{'reasons':reasons,'text':text})
        self.journal.add('complaint',episode=q.parent.name,clip=q.name,work=data.get('title'),reasons=reasons,text=text,spans=row.get('source_spans'),songs=data.get('songs'),
            features=row.get('features'),sounds=row.get('sounds'),window=row.get('window'),title=read_json(q/'YouTube.json').get('title'))
        if 'boring' in reasons:self.mark({**b,'mark':-1})
    def report(self,b):
        """The file for a developer. Returns its name."""
        text=journal.report(self.journal,self.root,self.about(),as_str(b.get('note',''),3000))
        folder=self.root/'.report';folder.mkdir(exist_ok=True)
        for p in folder.iterdir():p.unlink(missing_ok=True)
        path=folder/f'ShiroCut-report-{datetime.now():%Y-%m-%d-%H%M}.txt'
        path.write_text(text,encoding='utf-8')
        return {'name':path.name,'bytes':path.stat().st_size}
    def about(self):
        import sounds
        return {'version':VERSION,'device':self.device(),'settings':self.settings,'speech':self.speech.ready(),'sounds':sounds.ready(),'gemini':self.mind.model if self.mind.key else '','claude':bool(self.writer.key),'vidiq':bool(self.trends.key),
                'channel':bool(self.account.channel),'free_gb':round(shutil.disk_usage(self.root).free/GB,1)}
    def given(self,obj,key,optional=False,allow=None):
        name=as_str(obj.get(key,''),50)
        if optional and not name:return '',None
        with self.lock:value=self.inputs.get(name)
        if not value or (allow is not None and value[0].suffix.lower() not in allow):
            raise ValueError('Не приложен нужный файл.')
        return name,value

    def process(self,b):
        if b.get('rights') is not True:raise ValueError('Подтверди права на публикацию.')
        key,src=self.given(b,'video',allow=VIDEO)
        srtkey,srt=self.given(b,'srt',optional=True,allow={'.srt'})
        subtitle_source='selected' if srt else 'speech'
        if srt is None and b.get('sidecar') is True:
            with self.lock:
                is_native=key in self.native_inputs
            side=adjacent_srt(src[0]) if is_native else None
            if side is None:
                raise ValueError('SRT рядом с видео больше недоступен. Выбери другой SRT или отключи автоматический выбор.')
            srt=(side,side.name)
            subtitle_source='adjacent'
        work=as_str(b.get('title'),120)
        if not work:raise ValueError('Введи название исходника.')
        entities=as_str(b.get('entities',''),200);lang=as_str(b.get('language',''),8)
        mode=b.get('sensitivity','normal')
        if mode not in ('strict','normal','broad'):raise ValueError('Неверная чувствительность.')
        look=b.get('look','classic');event=as_str(b.get('event',''),60);part=b.get('part') or None
        preset=styles.get(look)
        try:maximum=int(b.get('limit',8));secs=int(b.get('seconds') or preset.seconds);part=int(part) if part else None
        except (ValueError,TypeError):raise ValueError('Неверное количество или длительность.')
        if not 1<=maximum<=episode.MOST or not styles.MIN_SECONDS<=secs<=styles.MAX_SECONDS:raise ValueError(f'Максимум 1–{episode.MOST}, длина {styles.MIN_SECONDS}–{styles.MAX_SECONDS} секунд.')
        if part is not None and not 1<=part<=999:raise ValueError('Номер части должен быть от 1 до 999.')
        if '<' in event or '>' in event:raise ValueError('Убери знаки < и > из общего заголовка.')
        style=b.get('edit_style','montage')
        if style not in ('continuous','montage'):raise ValueError('Неизвестный режим монтажа.')
        try:takes=int(b.get('takes') or 0)
        except (ValueError,TypeError):raise ValueError('Неверное число фрагментов.')
        if takes and takes not in autocut.TAKES:raise ValueError('В ролике может быть от 2 до 4 фрагментов.')
        skip=b.get('skip','smooth')
        if skip not in autocut.SKIPS:raise ValueError('Неизвестный размер пропусков.')
        fresh=b.get('fresh') is not False;choose=b.get('review') is True and style=='montage'
        cut=spans(b.get('cut',''))
        info={'guess':b.get('title_auto') is True}
        for k,most in (('season',30),('episode',2000)):
            try:info[k]=int(b.get(k) or 0)
            except (ValueError,TypeError):raise ValueError('Сезон и серия — это числа.')
            if not 0<=info[k]<=most:raise ValueError('Проверь номер сезона и серии.')
        mute=b.get('mute') is True;crop=b.get('crop') is True
        if mute and srt is None:raise ValueError('Если отключён источник звука, приложи SRT.')
        dep=self.dep()
        if not dep['ffmpeg'] or not dep['ffprobe']:raise ValueError('Сначала установи FFmpeg и FFprobe.')
        if srt is None and not dep['asr']:raise ValueError('Приложи SRT или установи распознавание речи.')
        dest=self.root/('Episode_'+datetime.now().strftime('%Y%m%d_%H%M%S_')+secrets.token_hex(3))
        def workfn(report):
            if subtitle_source=='adjacent' and adjacent_srt(src[0])!=srt[0]:
                raise ValueError('SRT рядом с видео недоступен. Выбери другой файл субтитров.')
            report=self.stoppable(report)
            self.keep_up(report)
            ident=episode.fingerprint(src[0]);shown=self.shown().get(ident,[]) if fresh else []
            if shown:report('Эта серия уже была, ищу новые моменты')
            words=episode.fingerprint(srt[0]) if srt else 'own' if self.speech.ready() else 'other'
            missed=[]
            def scout(vid,duration,cues):
                marks=self.taste()['marks'].values();hits,flops=self.reactions()
                seen=self.mind.watch(src[0],vid,duration,cues,src[1],work,[x['text'] for x in marks if x['mark']>0],[x['text'] for x in marks if x['mark']<0],self.own_best(),hits,flops)
                if not seen:missed.append('Моменты выбраны без Gemini. '+self.mind.problem)
                return seen
            def texts(name):
                found=self.look_around(name,report)
                return found,self.author(found)
            def planned():
                self.keep_source(key,dest)
                return self.source_of(dest) or src[0]
            about={'source':src[1],'subtitle_source':subtitle_source,'source_id':ident,'wanted':maximum}
            key_=titles._key(work)
            try:count=episode.process(src[0],dest,work,entities,srt[0] if srt else None,lang,min(episode.MOST,maximum*2) if choose else maximum,secs,mode,crop,mute,progress=report,edit_style=style,look=look,event=event,part=part,speech=self.speech,font=self.settings['font'],
                opening=self.settings['opening'],top=self.settings['headline'],takes=takes,skip=skip,shown=shown,
                energy=self.settings['energy'],banner=self.banner if self.settings['banner'] and self.banner.is_file() else None,
                songs=cut,heard=[x for k,x in self.heard().get(key_,{}).items() if k!=ident],known=self.known(ident,words),scout=scout if self.mind.key else None,marks=self.examples(),
                info=info,texts=texts,choose=choose,planned=planned,about=about,clean=any(a['place']=='tiktok' or a.get('ad') for a in self.settings['accounts']))
            except autocut.Cancelled:self.stopped(dest,ident)
            finally:self.hear(key_,ident,dest)
            self.unstoppable()
            data=read_json(dest/'queue.json')
            data.update(about)
            episode.write_json(dest/'queue.json',data)
            if choose:return {'episode':dest.name,'planned':count,**({'notice':missed[0]} if missed else {})}
            return self.finish(dest,report,count,mode!='strict',missed)
        return self.new_job('Анализирую видео…',workfn,[x for x in [key,srtkey] if x],
                            keep_on_failure=(key,) if key in self.native_inputs else ())

    def stopped(self,dest,ident=None):
        self.remember(dest,ident)
        done=sum(1 for _ in self.ready(dest)) if (dest/'queue.json').is_file() else 0
        if not done:shutil.rmtree(dest,ignore_errors=True)
        raise autocut.Cancelled('Монтаж остановлен.'+(f' Готовые ролики остались: {done}.' if done else '')) from None
    def finish(self,dest,report,count,exact=True,missed=()):
        """Everything after the last clip: the gallery, YouTube and what the user should know."""
        self.remember(dest)
        done=self.after(dest,report);data=read_json(dest/'queue.json');said=[done.get('notice'),*missed]
        if exact and 0<len(data['results'])<data.get('wanted',0):said.append(f'Просил {data["wanted"]}, без повторов в этом видео набралось {len(data["results"])}.')
        fate=self.fates().get(titles._key(data.get('title','')),{});blocked,fine=len(fate.get('blocked',[])),len(fate.get('ok',[]))
        if blocked:said.append(f'По этому тайтлу YouTube уже блокировал ролики: {blocked} из {blocked+fine}.')
        if self.problem() and not missed:said.append(('Часть текстов собрана по шаблону: ' if self.writer.key else '')+self.problem())
        said=' '.join(x for x in said if x)
        return {**done,**({'notice':said} if said else {}),'episode':dest.name,'count':count,'partial':sum(row.get('state') in {'failed','needs_subtitles'} for row in data['results'])}
    def render(self,b):
        """Cut what was chosen from the list, or go on with an interrupted montage."""
        dest=self.ep(b.get('episode'));data=read_json(dest/'queue.json');clips=b.get('clips')
        planned={r['folder'] for r in data['results'] if r['state']=='planned'}
        if clips is not None and (not isinstance(clips,list) or not clips or not all(isinstance(c,str) and c in planned for c in clips)):raise ValueError('Выбери хотя бы один момент.')
        if not planned:raise ValueError('Здесь уже нечего монтировать.')
        source=self.source_of(dest)
        if source is None:raise ValueError('Исходника этой серии уже нет. Собери её заново.')
        if clips is not None:
            # Only a tick that the author has changed says something: the rest is the program's own choice.
            for row in data['results']:
                if row['state']=='planned' and (row['folder'] in clips)!=(row.get('rank',0)<=data.get('wanted',0)):self.remember_mark(dest.name,row,.5 if row['folder'] in clips else -.5,' '.join(row.get('lines') or []))
        def run(report):
            report=self.stoppable(report)
            found=self.look_around(data['title'],report)
            try:count=episode.render_planned(dest,source,clips,found,self.author(found),report)
            except autocut.Cancelled:self.stopped(dest)
            self.unstoppable()
            return self.finish(dest,report,count,clips is None)
        if self.unfinished==dest.name:self.unfinished=''
        return self.new_job('Монтирую выбранное' if clips else 'Продолжаю монтаж',run)

    # The slow analysis of the latest videos, and how every episode sounds.
    def known(self,ident,words):
        folder=self.root/'.analysis'
        if folder.is_dir():
            for p in sorted(folder.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)[7:]:p.unlink(missing_ok=True)
        return folder/f'{ident}-{words}.json'
    def heard(self):
        try:
            found=read_json(self.root/'.sounds.json')
            return found if isinstance(found,dict) else {}
        except (OSError,ValueError):return {}
    def hear(self,title,ident,dest):
        try:levels=read_json(dest/episode.PROJECT)['levels']
        except (OSError,ValueError,KeyError):return
        if not title or len(levels)<600*autocut.FPS:return   # Not a whole episode.
        have=self.heard();one=have.pop(title,{});one.pop(ident,None);one[ident]=levels
        have[title]=dict(list(one.items())[-3:])
        try:(self.root/'.sounds.json').write_text(json.dumps(dict(list(have.items())[-40:])),encoding='utf-8')
        except OSError:pass

    # What the author likes: marks under clips and views of the channel.
    def taste(self):
        try:found=read_json(self.root/'.taste.json')
        except (OSError,ValueError):found={}
        return {'marks':{},'clips':{},'views':[],**(found if isinstance(found,dict) else {})}
    def examples(self):
        known=self.taste()
        return [x for x in [*known['marks'].values(),*known['views']] if x.get('features')]
    def mark(self,b):
        q=self.clip(b.get('episode'),b.get('clip'));value=b.get('mark')
        if value not in (1,0,-1):raise ValueError('Неизвестная оценка.')
        self.journal.add('mark',episode=q.parent.name,clip=q.name,mark=value)
        with self.lock:
            row=next(r for r in read_json(q.parent/'queue.json')['results'] if r['folder']==q.name)
            self.remember_mark(q.parent.name,row,value,' '.join(x[2] for x in (read_json(q/'YouTube.json').get('lines') or [])[:4]))
    def remember_mark(self,ep,row,value,text=''):
        with self.lock:
            known=self.taste();name=f'{ep}/{row["folder"]}';known['marks'].pop(name,None)
            if value and row.get('features'):
                known['marks'][name]={'mark':value,'features':row['features'],'text':text[:200]}
                known['marks']=dict(list(known['marks'].items())[-200:])
            episode.write_json(self.root/'.taste.json',known)
    def stats(self,b):
        if not self.account.channel:raise ValueError('Сначала подключи канал YouTube.')
        def run(report):
            self.study(report)
            return {'stats':self.growing()}
        return self.new_job('Смотрю статистику канала',run)
    def study(self,report):
        """Read the channel again and learn from its views."""
        videos=trends.channel(self.account);found=trends.digest(videos)
        with self.lock:
            known=self.taste();known['views']=[]
            now=datetime.now().astimezone()
            for v in videos:
                if found['usual'] and v['id'] in known['clips'] and (now-datetime.fromisoformat(v['at'].replace('Z','+00:00'))).days>=2:
                    share=v['views']/found['usual']
                    if share>=1.5 or share<=.5:known['views'].append({'mark':.5 if share>1 else -.5,'features':known['clips'][v['id']]})
            known['learned']=len(known['views'])
            episode.write_json(self.root/'.taste.json',known)
        have=self.growth();stamp=now.isoformat(timespec='seconds');counts=have.get('counts',[]);total=trends.counter(self.account)
        if total is not None:counts=[*(x for x in counts if x['at'][:10]!=stamp[:10]),{'at':stamp,'views':total}][-90:]
        report('Смотрю удержание')
        exact=kept=None;problem='';found['burst']=growth.burst(videos)
        try:exact,kept=trends.analytics(self.account)
        except ValueError as e:problem=str(e)
        episode.write_json(self.root/'.growth.json',{'at':stamp,'videos':videos,'found':found,'lessons':growth.lessons(videos),'counts':counts,'exact':exact,'kept':kept,'kept_problem':problem,'learned':len(known['views'])})
    def keep_up(self,report):
        """The channel teaches the choice of moments without a button: its numbers are read again before a montage, once a day."""
        if not self.account.channel:return
        try:
            if datetime.now().astimezone()-datetime.fromisoformat(self.growth()['at'])<timedelta(days=1):return
        except (KeyError,ValueError,TypeError):pass
        report('Смотрю, что зашло на канале')
        try:self.study(report)
        except autocut.Cancelled:raise
        except Exception as e:self.journal.error('Просмотры канала',e)
    def reactions(self):
        have=self.growth()
        try:return growth.reactions(have['videos'],have['found']['usual'],self.published())
        except (KeyError,TypeError,ValueError):return [],[]

    # A montage can be stopped until its clips begin to leave the program.
    def stoppable(self,report):
        with self.lock:self.can_stop=True
        def tell(text):
            autocut.check()
            report(text)
        return tell
    def unstoppable(self):
        with self.lock:
            autocut.check()
            self.can_stop=False
    def stop(self,b):
        with self.lock:
            if not self.active or not self.can_stop:raise ValueError('Сейчас нечего останавливать.')
            autocut.stop()

    # What earlier clips of every video have shown, so that the next montage takes other moments.
    def shown(self):
        try:return {k:[(float(a),float(b)) for a,b in v] for k,v in read_json(self.root/'.shown.json').items()}
        except (OSError,ValueError,TypeError,AttributeError):return {}
    def remember(self,dest,ident=None):
        try:
            data=read_json(dest/'queue.json');ident=ident or data.get('source_id')
            if not ident:return
            have=self.shown();spans=have.pop(ident,[])
            for r in data['results']:
                if r['state']=='ready_for_review':spans+=[tuple(x) for one in r.get('seen') or [r['source_spans']] for x in one]
            if spans:have[ident]=sorted(set(spans))
            episode.write_json(self.root/'.shown.json',dict(list(have.items())[-100:]))
        except (OSError,ValueError,KeyError,TypeError):pass

    # The last video stays, so that a clip can be made again in another way.
    def keep_source(self,key,dest):
        path=dest/episode.PROJECT
        if not path.is_file():return
        with self.lock:video=self.inputs.get(key,(None,))[0];native=key in self.native_inputs
        if video is None:return
        if native:episode.write_json(dest/'source.json',{'path':str(video)})
        else:
            try:
                self.sources.mkdir(exist_ok=True)
                new=self.sources/(dest.name+video.suffix)
                if shutil.disk_usage(self.root).free>GB:
                    os.replace(video,new)
                    # A failed montage can be started again with the same file.
                    with self.lock:self.inputs[key]=(new,*self.inputs[key][1:])
                for p in self.sources.iterdir():
                    if p!=new:p.unlink(missing_ok=True)
            except OSError:pass
    def forget_source(self,b=None):
        if b is not None and self.active:raise ValueError('Дождись завершения текущей задачи.')
        if self.sources.is_dir():
            for p in self.sources.iterdir():p.unlink(missing_ok=True)
    def source_of(self,dest):
        if not (dest/episode.PROJECT).is_file():return None
        try:return next(p for p in self.sources.glob(dest.name+'.*') if p.is_file())
        except StopIteration:pass
        try:path=Path(read_json(dest/'source.json')['path'])
        except (OSError,ValueError,KeyError):return None
        return path if path.is_file() else None
    def unsent(self,b):
        q=self.clip(b.get('episode'),b.get('clip'))
        if any((q/f).exists() for f in ('upload-receipt.json','upload-pending.json')):raise ValueError('Ролик уже отправлен на YouTube, менять его нельзя.')
        return q
    def remix(self,b):
        q=self.unsent(b);dest=q.parent;source=self.source_of(dest)
        if source is None:raise ValueError('Исходника этой серии уже нет. Собери её заново.')
        rows=read_json(dest/'queue.json')['results'];shelf=self.place(dest,next(x for x in rows if x['folder']==q.name),rows)
        def run(report):
            report=self.stoppable(report)
            found=self.look_around(read_json(dest/'queue.json')['title'],report)
            episode.remix(dest,q.name,source,found,self.author(found),lambda m:report('Новый вариант · '+m))
            self.unstoppable();self.put(q,shelf)
            self.remember(dest)
            done={'episode':dest.name,'count':1}
            if self.settings['save']:
                try:self.save_clip(q,read_json(q/'YouTube.json'))
                except Exception as e:done['notice']='Не удалось сохранить в галерею: '+public_error(e)
            return done
        return self.new_job('Ищу другой вариант',run)
    def voice(self,b):
        """Put the user's own commentary over a clip, or take it off when no recording is given."""
        q=self.unsent(b);key,sound=self.given(b,'voice',optional=True,allow=VOICE)
        def run(report):
            if sound:episode.add_voice(q,sound[0])
            else:episode.drop_voice(q)
            done={'episode':q.parent.name}
            (q/'saved.json').unlink(missing_ok=True)
            if self.settings['save']:
                try:self.save_clip(q,read_json(q/'YouTube.json'))
                except Exception as e:done['notice']='Не удалось сохранить в галерею: '+public_error(e)
            return done
        return self.new_job('Накладываю голос' if sound else 'Убираю голос',run,[key] if key else ())
    def swap(self,b):
        q=self.unsent(b)
        with self.lock:
            if self.active:raise ValueError('Дождись завершения текущей задачи.')
            rows=read_json(q.parent/'queue.json')['results'];shelf=self.place(q.parent,next(x for x in rows if x['folder']==q.name),rows)
            episode.swap(q.parent,q.name);self.put(q,shelf)
    def delete(self,b):
        """Remove a clip or a whole episode from the program. The gallery and YouTube keep their copies."""
        with self.lock:
            if self.active:raise ValueError('Дождись завершения текущей задачи.')
            dest=self.ep(b.get('episode'))
            if b.get('clip') is None:gone=[p for p in dest.glob('Short_*') if p.is_dir()]
            else:gone=[self.clip(b['episode'],b['clip'],ready=False)]
            # The time of a clip that is not out yet stays taken.
            times=[]
            for q in gone:
                try:times.append(read_json(q/'publish-receipt.json')['publish_at'])
                except (OSError,ValueError,KeyError):pass
            if times:episode.write_json(self.root/'.taken.json',[*self.taken(),*times][-300:])
            data=read_json(dest/'queue.json')
            lost=[x for x in data['results'] if b.get('clip') is None or x['folder']==b['clip']]
            self.journal.add('delete',episode=dest.name,clip=b.get('clip'),work=data.get('title'),clips=[[x['folder'],x.get('source_spans'),x.get('features')] for x in lost])
            if b.get('clip') is not None and not any((gone[0]/f).exists() for f in ('upload-receipt.json','saved.json')) and f'{dest.name}/{b["clip"]}' not in self.taste()['marks']:self.remember_mark(dest.name,lost[0],-.5)
            data['results']=[] if b.get('clip') is None else [r for r in data['results'] if r['folder']!=b['clip']]
            if data['results']:
                episode.write_json(dest/'queue.json',data)
                for q in gone:
                    shutil.rmtree(q);shutil.rmtree(q.with_name(q.name+'.old'),ignore_errors=True)
            else:
                shutil.rmtree(dest)
                if self.sources.is_dir():
                    for p in self.sources.glob(dest.name+'.*'):p.unlink(missing_ok=True)
    def taken(self):
        try:return [x for x in read_json(self.root/'.taken.json') if isinstance(x,str)]
        except (OSError,ValueError,TypeError):return []

    # Automation: what happens to finished clips without another tap.
    def open_url(self,url):webbrowser.open(url)
    def keep(self,path,title):
        """Copy a finished clip outside the program. On a PC the export folder is already open to the user."""
        return False
    # What comes out and what waits. Every clip that is not on YouTube is either in the queue or in the archive.
    def brief(self,dest):
        """The few facts about an episode that are needed often; project.json itself is large."""
        path=dest/episode.PROJECT
        try:stamp=path.stat().st_mtime_ns
        except OSError:return {}
        if self.briefs.get(dest.name,(0,))[0]!=stamp:
            try:data=read_json(path);self.briefs[dest.name]=(stamp,{'part':data.get('part'),'info':data.get('info') or {}})
            except (OSError,ValueError,AttributeError):return {}
        return self.briefs[dest.name][1]
    def place(self,dest,row,rows):
        try:
            kept=read_json(dest/row['folder']/'shelf.json')['place']
            if kept in ('queue','archive'):return kept
        except (OSError,ValueError,KeyError,TypeError):pass
        # The strongest clips fill one day; the rest wait. Numbered parts are one story and stay together.
        return 'queue' if len(rows)<=len(self.settings['times']) or self.brief(dest).get('part') or 0<row.get('rank',0)<=len(self.settings['times']) else 'archive'
    def put(self,folder,place):episode.write_json(folder/'shelf.json',{'place':place})
    def item(self,dest,data,row,marks):
        info=self.brief(dest).get('info') or {};mark=marks.get(f'{dest.name}/{row["folder"]}',{}).get('mark',0)
        return {'episode':dest.name,'clip':row['folder'],'work':data.get('title') or '','source_id':data.get('source_id'),'season':info.get('season'),'number':info.get('episode'),'spans':row.get('source_spans') or [],
                'rank':row.get('rank',0),'of':len(data['results']),'part':bool(self.brief(dest).get('part')),'mark':mark if mark in (1,-1) else 0}
    def published(self):
        """Everything this program has sent, also after its files are gone."""
        try:return [x for x in read_json(self.root/'.history.json') if isinstance(x,dict) and x.get('title') is not None]
        except (OSError,ValueError,TypeError):return []
    def note_published(self,folder,video,meta):
        data=read_json(folder.parent/'queue.json');row=next(x for x in data['results'] if x['folder']==folder.name)
        one={**self.item(folder.parent,data,row,{}),'video_id':video,'title':meta['title'],'text':' '.join(str(x[2]) for x in (meta.get('lines') or [])[:4])[:200],'at':datetime.now().astimezone().isoformat(timespec='seconds')}
        with self.lock:episode.write_json(self.root/'.history.json',[*(x for x in self.published() if x.get('video_id')!=video),one][-3000:])
    def catch_up(self):
        """Clips sent before 1.7.0 join the history once."""
        known={x.get('video_id') for x in self.published()}
        for p in sorted(self.root.glob('Episode_*/Short_*/upload-receipt.json')):
            try:
                video=read_json(p)['video_id']
                if video not in known:self.note_published(p.parent,video,read_json(p.parent/'YouTube.json'))
            except (OSError,ValueError,KeyError,TypeError,StopIteration):continue
    def mend(self):
        """Clips that wait since before 1.7.1 may carry a file name instead of the anime: «2 сезо ниме сериал онлайн». Their texts are made again; what the author wrote stays."""
        for p in sorted(self.root.glob('Episode_*/Short_*/YouTube.json')):
            try:
                q=p.parent;meta=read_json(p);work=meta.get('work') or ''
                if any((q/f).exists() for f in ('upload-receipt.json','upload-pending.json')) or meta.get('mended') or meta['title'] not in (meta.get('title_candidates') or []) or not meta.get('lines'):continue
                named=re.search(r'Сцена из «(.+?)»\.',meta['description'])
                if not named or named[1]==titles.find(work)['name'] or titles.find(named[1])['name']==named[1]:continue
                try:info=read_json(q.parent/episode.PROJECT).get('info')
                except (OSError,ValueError):info=None
                part=re.search(r'ЧАСТЬ (\d+)',meta['title'])
                new=titles.compose(work,[studio.Cue(*x) for x in meta['lines']],int(q.name[-2:]),'',int(part[1]) if part else None,info=info)
                new['title']=next((t for t in new['title_candidates'] if growth.hook(t)==growth.hook(meta['title'])),new['title'])
                studio.write_texts(q,{**meta,**new,'mended':True})
            except (OSError,ValueError,KeyError,TypeError):continue
    def sort_out(self,dest):
        """A finished montage: the best go to the queue, repeats and the rest to the archive, and every title is chosen by what works on the channel."""
        data=read_json(dest/'queue.json');rows=data['results'];past=self.published();used={growth.hook(x['title']) for x in past};known=self.growth().get('lessons',{})
        for folder,meta in self.ready(dest):
            row=next(x for x in rows if x['folder']==folder.name)
            if not (folder/'shelf.json').is_file():self.put(folder,'archive' if growth.repeats(self.item(dest,data,row,{}),past) else self.place(dest,row,rows))
            title=growth.best_title(meta,known,used);used.add(growth.hook(title))
            if title!=meta['title']:studio.write_texts(folder,{**meta,'title':title})
    def board(self):
        """All clips of all episodes for the plan."""
        marks=self.taste()['marks'];past=self.published();sent={(x['episode'],x['clip']):x for x in past};found=[];views={v['id']:v['views'] for v in self.growth().get('videos',[])}
        for path in sorted(self.root.glob('Episode_*/queue.json'),reverse=True):
            dest=path.parent
            if not EP.fullmatch(dest.name):continue
            try:data=read_json(path);rows=data['results']
            except (OSError,ValueError,KeyError):continue
            if data.get('privacy')!='local_only':continue
            for row in rows:
                q=dest/row['folder']
                try:
                    if row['state']!='ready_for_review':continue
                    one=self.item(dest,data,row,marks);one.update(title=read_json(q/'YouTube.json')['title'],bytes=(q/'Short_Final.mp4').stat().st_size,why=row.get('why') or '')
                    receipt=read_json(q/'upload-receipt.json') if (q/'upload-receipt.json').is_file() else None
                    if receipt:
                        one.update(place='out',video_id=receipt['video_id'],views=views.get(receipt['video_id']),at=read_json(q/'publish-receipt.json')['publish_at'] if (q/'publish-receipt.json').is_file() else receipt['created_at'],
                            check=read_json(q/'check.json') if (q/'check.json').is_file() else None,private=receipt.get('privacy')!='public' and not (q/'publish-receipt.json').is_file())
                    else:
                        twin=growth.repeats(one,past)
                        one.update(place=self.place(dest,row,rows),pending=(q/'upload-pending.json').exists(),repeat=twin['title'] if twin else '')
                    one['top']=one['mark']==1 or one['mark']==0 and len(rows)>=4 and 0<one['rank']<=math.ceil(len(rows)/4)
                    found.append(one)
                except (OSError,ValueError,KeyError,TypeError):continue
        return found
    def busy_times(self):
        taken=self.taken()
        for p in self.root.glob('Episode_*/Short_*/publish-receipt.json'):
            try:taken.append(read_json(p)['publish_at'])
            except (OSError,ValueError,KeyError):continue
        return taken
    def week(self,days=7):
        """[{'day', 'taken', 'free'}] in local time."""
        now=datetime.now().astimezone();busy=set()
        for x in self.busy_times():
            try:busy.add(datetime.fromisoformat(x.replace('Z','+00:00')))
            except ValueError:continue
        result=[]
        for n in range(days):
            day=now.date()+timedelta(days=n);moments=[datetime.fromisoformat(f'{day}T{t}').astimezone() for t in self.settings['times']]
            result.append({'day':str(day),'taken':sum(x.astimezone().date()==day for x in busy),'free':sum(m not in busy and m>=now+youtube.LEAD for m in moments)})
        return result
    def plan(self):
        rows=self.board();queue=growth.order([x for x in rows if x['place']=='queue' and not x['pending']])
        stock=growth.order([x for x in rows if x['place']=='archive'])
        return {'queue':queue+[x for x in rows if x['place']=='queue' and x['pending']],'archive':stock,'out':sorted((x for x in rows if x['place']=='out'),key=lambda x:x['at'],reverse=True)[:200],'week':self.week(),'daily':len(self.settings['times'])}
    def picked(self,b):
        items=b.get('items')
        if not isinstance(items,list) or not 0<len(items)<=1000 or not all(isinstance(x,dict) for x in items):raise ValueError('Выбери ролики.')
        return items
    def shelf(self,b):
        """Move clips between the queue and the archive."""
        if b.get('place') not in ('queue','archive'):raise ValueError('Неизвестная полка.')
        folders=[self.unsent(x) for x in self.picked(b)]
        for q in folders:self.put(q,b['place'])
    def fill(self,b):
        """Take the best of the archive into the free moments of the nearest days. Repeats and blocked anime stay."""
        days=b.get('days')
        if type(days)!=int or not 1<=days<=14:raise ValueError('Дней может быть от 1 до 14.')
        rows=self.board();queue=[x for x in rows if x['place']=='queue'];need=sum(x['free'] for x in self.week(days))-len(queue)
        if need<=0:raise ValueError('На эти дни роликов уже хватает.')
        shut=self.shut();known=self.published()+queue;moved=0
        for x in growth.order([x for x in rows if x['place']=='archive' and x['mark']!=-1 and titles._key(x['work']) not in shut]):
            if moved==need:break
            if growth.repeats(x,known):continue
            self.put(self.root/x['episode']/x['clip'],'queue');known.append(x);moved+=1
        if not moved:raise ValueError('В архиве нет подходящих роликов: остались повторы, скучные или заблокированные тайтлы.')
        return {'moved':moved,'need':need}
    # Other platforms. The program deals the clips out and opens the right app; the author presses the last button there.
    def handed(self):
        try:return [x for x in read_json(self.root/'.handed.json') if isinstance(x,dict) and x.get('place') in growth.PLACES]
        except (OSError,ValueError,TypeError):return []
    def share(self):
        rows=self.board();shut=self.shut();moods={}
        for x in rows:
            try:meta=read_json(self.root/x['episode']/x['clip']/'YouTube.json')
            except (OSError,ValueError):continue
            x['mood']=titles.mood([studio.Cue(*c) for c in meta.get('lines') or []]);moods[x['mood']]=moods.get(x['mood'],0)+1
            x.update(text=growth.caption(meta),banner=self.for_place(self.root/x['episode']/x['clip'],'tiktok')[1])
        handed=self.handed();today=str(datetime.now().astimezone().date())
        blocked=lambda x:titles._key(x['work']) in shut or (x.get('check') or {}).get('state','ok')!='ok'
        rows=[x for x in rows if not blocked(x)];every=self.settings['accounts'];byself=[a for a in every if self.holds(a)=='']
        table=growth.timetable(rows,byself,handed,self.settings['each'],self.settings['ahead'],datetime.now().astimezone())
        dealt=growth.deal(rows,[a for a in every if not (self.poster.key and a.get('link')) or a.get('ad') and a['place']=='tiktok'],[*handed,*table],self.settings['each'],today)
        count=lambda a,test:sum(x['account']==a['id'] and not x.get('skip') and test(x) for x in handed);views=self.views();out=[x for x in handed if not x.get('skip')]
        show=lambda x:{k:x.get(k) for k in ('account','name','place','episode','clip','title','day','when','state','url','text')}
        def card(a):
            seen=views.get('accounts',{}).get(a['id']);made=[x for x in dealt.get(a['id'],[])]
            if a.get('ad'):made=[{**x,'ad':self.has_ad(x,a)} for x in made]
            order=self.order_for(a) if a.get('ad') else None
            return {**a,'holds':self.holds(a),'order':order and order['name'],'picture':bool(a.get('ad') and self.picture_for(a)),'clips':made,'today':count(a,lambda x:x['day']==today),'all':count(a,lambda x:True),'views':seen,
                    'money':round(seen*a.get('rate',0)/1000,2) if seen is not None and a.get('ad') and a.get('rate') and not order else None}
        texts={(x['episode'],x['clip']):x for x in rows}
        return {'accounts':[card(a) for a in every],'ads':self.ads(),'zernio':bool(self.poster.key),'ahead':self.settings['ahead'],'views_at':views.get('at'),'views_problem':views.get('problem',''),
                'timetable':[{**{k:x[k] for k in ('account','episode','clip','day','when','work')},'title':texts[x['episode'],x['clip']]['title'],
                              'file':self.for_place(self.root/x['episode']/x['clip'],x['place'])[0]} for x in table],
                'waiting':sorted((show(x) for x in out if x.get('state') in ('sending','scheduled')),key=lambda x:x['when']),
                'each':self.settings['each'],'works':sorted({x['work'] for x in rows if x['work']}),'moods':sorted(moods,key=lambda k:-moods[k]),'recent':[show(x) for x in out if x.get('state') not in ('sending','scheduled')][:-31:-1]}

    # Publishing through the service: the author looks through the timetable once, then the clips come out without the phone.
    def holds(self,a):
        """Why an account does not publish by itself, '' when it does."""
        if not self.poster.key or not a.get('link'):return 'Выкладываешь сам'
        if a.get('off'):return 'Вход в аккаунт слетел. Подключи его заново на сайте Zernio.'
        if a['place']=='tiktok':
            # The rules of TikTok do not let programs publish clips with a logo or an ad on them.
            if a.get('ad'):return 'Рекламу в TikTok программам выкладывать нельзя, поэтому открой ролик сам и включи в TikTok «Раскрытие коммерческого контента».'
            if not (a.get('tik') or {}).get('privacy'):return 'Выбери, кто увидит ролики.'
        if a.get('ad') and not self.picture_for(a):return 'Добавь рекламный баннер.'
        return ''
    def zernio(self,b):
        if self.active:raise ValueError('Дождись завершения текущей задачи.')
        key=as_str(b.get('key',''),512)
        if key:self.link(self.poster.connect(key))
        else:
            if any(x.get('state')=='sending' for x in self.handed()):raise ValueError('Ролик ещё отправляется. Попробуй через несколько минут.')
            self.poster.disconnect()
    def sync(self,b):
        """Look at the accounts and their views again."""
        if not self.poster.key:raise ValueError('Сначала подключи Zernio.')
        def run(report):
            self.link(self.poster.accounts());report('Смотрю просмотры');self.check_posts();self.look_at_views()
            return {'accounts':sum(bool(a.get('link')) for a in self.settings['accounts'])}
        return self.new_job('Смотрю аккаунты…',run)
    def link(self,found):
        """The accounts of the service join the list by themselves; those added by hand are recognised by name."""
        mine=[dict(a) for a in self.settings['accounts']];ids={x['link'] for x in found}
        for a in mine:
            if a.get('link') and a['link'] not in ids:a.pop('link');a.pop('off',None)
        for x in found:
            a=next((a for a in mine if a.get('link')==x['link']),None) or next((a for a in mine if not a.get('link') and (a['place'],a['name'].casefold())==(x['place'],x['name'].casefold())),None)
            if a is None:
                if len(mine)>=20:break
                a={'id':secrets.token_hex(4),'theme':'','about':''};mine.append(a)
            a.update(x)
            if a['place']=='tiktok' and not a['off']:
                try:a.update(self.poster.options(a['link']))
                except poster.PosterError as e:self.journal.error('Настройки TikTok',e)
        self.set_accounts(mine)
    def tune(self,b):
        """The author's own choices for an account. TikTok wants them made by a person: nothing is chosen in advance."""
        accounts=[dict(a) for a in self.settings['accounts']];a=next((a for a in accounts if a['id']==b.get('id')),None)
        if a is None:raise ValueError('Аккаунт не найден.')
        if 'privacy' in b:
            if a['place']!='tiktok' or b['privacy'] not in a.get('levels',[]):raise ValueError('Выбери, кто увидит ролики.')
            a['tik']={'privacy':b['privacy'],**{k:b.get(k) is True and k in a.get('may',[]) for k in ('comment','duet','stitch')}}
        if 'ad' in b:
            if type(b['ad'])!=bool:raise ValueError('Неизвестная настройка.')
            a['ad']=b['ad']
        if 'rate' in b:
            if type(b['rate']) not in (int,float) or not 0<=b['rate']<=1000:raise ValueError('Ставка — это доллары за 1000 просмотров.')
            a['rate']=round(float(b['rate']),3)
        self.set_accounts(accounts)
    def ad_base(self,folder):
        name,own=self.for_place(folder,'tiktok')
        if own:raise ValueError('На этом ролике уже есть твой баннер, рекламу поверх не ставлю.')
        return name
    def has_ad(self,x,a=None):
        folder=self.root/x['episode']/x['clip'];found=self.picture_for(a or {'place':'tiktok'})
        try:return bool(found) and episode.ad_ready(folder,self.ad_base(folder),found[0],found[2])
        except (OSError,ValueError):return False
    def draw_ad(self,q,a):
        """The order whose logo is now on the clip, None for the author's own picture."""
        found=self.picture_for(a)
        if not found:raise ValueError('Сначала добавь рекламный баннер.')
        episode.put_ad(q,self.ad_base(q),*found);return self.order_for(a)
    def make_ad(self,b):
        q=self.clip(b.get('episode'),b.get('clip'))
        a=next((a for a in self.settings['accounts'] if a['id']==b.get('account')),None) or {'place':'tiktok'}
        if not self.picture_for(a):raise ValueError('Сначала добавь рекламный баннер.')
        def run(report):
            self.draw_ad(q,a)
            return {'ad':True}
        return self.new_job('Ставлю рекламный баннер…',run)
    def note_handed(self,one):
        """Write a line about a clip on another platform in place of the old one."""
        with self.lock:
            episode.write_json(self.root/'.handed.json',[*(x for x in self.handed() if (x['account'],x['episode'],x['clip'])!=(one['account'],one['episode'],one['clip'])),one][-5000:])
    def forget_handed(self,one):
        with self.lock:episode.write_json(self.root/'.handed.json',[x for x in self.handed() if (x['account'],x['episode'],x['clip'])!=(one['account'],one['episode'],one['clip'])])
    def spread_out(self,b):
        """Send exactly the timetable that the author has looked through."""
        if b.get('seen') is not True:raise ValueError('Сначала посмотри ролики и подтверди публикацию.')
        items=b.get('items');now=datetime.now().astimezone();accounts={a['id']:a for a in self.settings['accounts']};ready=[];used={(x['place'],x['episode'],x['clip']) for x in self.handed() if not x.get('skip')}
        if self.settings['synthetic'] is None:raise ValueError('Ответь на вопрос об ИИ на вкладке «Канал», площадки тоже его задают.')
        if not isinstance(items,list) or not 1<=len(items)<=200:raise ValueError('Нечего публиковать.')
        for x in items:
            a=accounts.get(x.get('account')) if isinstance(x,dict) else None
            if a is None:raise ValueError('Аккаунт не найден.')
            if self.holds(a):raise ValueError(f'@{a["name"]}: {self.holds(a)}')
            q=self.clip(x.get('episode'),x.get('clip'))
            if read_json(q.parent/'queue.json').get('privacy')!='local_only':raise ValueError('Демо не публикуется.')
            try:when=datetime.fromisoformat(as_str(x.get('when'),40).replace('Z','+00:00'))
            except ValueError:raise ValueError('Неверное время публикации.') from None
            if when.tzinfo is None or when>now+timedelta(days=30):raise ValueError('Неверное время публикации.')
            if when<now:raise ValueError('Время первого ролика уже прошло. Открой расписание заново.')
            if (a['place'],q.parent.name,q.name) in used:raise ValueError('Этот ролик там уже есть. Открой расписание заново.')
            used.add((a['place'],q.parent.name,q.name))
            if (a.get('ad') or a['place']=='tiktok') and self.for_place(q,'tiktok')[1]:raise ValueError('На одном из роликов уже есть твой баннер. Открой расписание заново.')
            ready.append((a,q,when))
        def run(report):
            sent={};done=0;bad=[]
            for n,(a,q,when) in enumerate(sorted(ready,key=lambda x:x[2]),1):
                name=f'Отправляю {n} из {len(ready)}';report(name)
                one=None
                try:
                    order=None
                    if a.get('ad'):order=self.draw_ad(q,a);file=q/episode.AD
                    else:file=q/self.for_place(q,a['place'])[0]
                    mark=(file,order and order['id'])
                    if mark not in sent:sent[mark]=self.poster.upload(file,lambda percent:report(f'{name} · {percent}%'))
                    meta=read_json(q/'YouTube.json');data=read_json(q.parent/'queue.json');row=next(x for x in data['results'] if x['folder']==q.name)
                    late=max(when,datetime.now().astimezone()+timedelta(minutes=5))
                    one={**self.item(q.parent,data,row,{}),'account':a['id'],'name':a['name'],'place':a['place'],'title':meta['title'],'day':str(late.astimezone().date()),'at':datetime.now().astimezone().isoformat(timespec='seconds'),
                         'when':late.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),'state':'sending','key':secrets.token_hex(16),**self.deal_of(a,order)}
                    self.note_handed(one)
                    ident=self.poster.post(a,sent[mark],('Реклама\n' if a.get('ad') else '')+growth.caption(meta),one['when'],one['key'],self.settings['synthetic'])
                    self.note_handed({**one,'state':'scheduled','post':ident});done+=1
                except poster.Unsure as e:bad.append(str(e));break   # The line stays: check_posts finds out what has happened.
                except (poster.PosterError,ValueError,OSError,KeyError) as e:
                    if one:self.forget_handed(one)
                    bad.append(f'@{a["name"]}: {public_error(e)}');self.journal.error('Публикация в '+growth.PLACES[a['place']],e)
                    if getattr(e,'fatal',False):break
                except BaseException:
                    if one:self.forget_handed(one)
                    raise
            if not done:raise ValueError(bad[0])
            return {'spread':done,'of':len(ready),**({'notice':f'Отправлено {done} из {len(ready)}. '+bad[0]} if bad else {})}
        return self.new_job('Отправляю в TikTok и Instagram…',run)
    def check_posts(self,most=30):
        """What has become of the clips whose time has come. A post without an answer is looked up by its key."""
        if not self.poster.key:return
        now=datetime.now().astimezone();moment=lambda x:datetime.fromisoformat(x.replace('Z','+00:00'));told=[]
        for x in [x for x in self.handed() if x.get('state')=='sending' and now-moment(x['at'])>timedelta(minutes=10) or x.get('state')=='scheduled' and moment(x['when'])<now][:most]:
            seen=self.poster.find(x['key']) if x['state']=='sending' else self.poster.status(x['post'])
            with self.lock:
                if not any(y.get('key')==x['key'] for y in self.handed()):continue   # Taken back meanwhile.
                if seen is None or seen['state']=='gone':self.forget_handed(x);continue
                new={**x,'state':seen['state'],'post':seen['post'],'url':seen['url'],'text':seen['text']}
                if new!=x:self.note_handed(new)
            if seen['state']=='published' and x.get('order'):told.append(f'Вышел ролик с рекламой «{x["order"]["name"]}». Сдай ссылку на площадке: {seen["url"] or "она в приложении"}')
            if seen['state']=='failed':told.append(f'{growth.PLACES[x["place"]]} @{x["name"]} не принял «{x["title"][:50]}»: {seen["text"] or "причину не назвал"}')
        for text in told:
            self.alerts.append(text)
            try:self.notify(text)
            except Exception:pass
        try:old=now-datetime.fromisoformat(self.views()['at'])>timedelta(hours=12)
        except (KeyError,ValueError,TypeError):old=True
        if old:self.look_at_views()
    def views(self):
        try:found=read_json(self.root/'.views.json');return found if isinstance(found,dict) else {}
        except (OSError,ValueError):return {}
    def look_at_views(self):
        """Views of the linked accounts for thirty days."""
        now=datetime.now().astimezone();found={};posts={};problem=''
        for a in self.settings['accounts']:
            if not a.get('link'):continue
            try:seen=self.poster.views(a['link'],str((now-timedelta(days=30)).date()))
            except poster.PosterError as e:problem=str(e);continue
            if seen is None:problem='Просмотры твой тариф Zernio не показывает.'
            else:found[a['id']],posts[a['id']]=seen
        episode.write_json(self.root/'.views.json',{'at':now.isoformat(timespec='seconds'),'accounts':found,'posts':posts,'problem':problem})
    # Paid orders. The author brings the text of an order and its logo, the rest is done here.
    def orders(self):
        try:return [x for x in read_json(self.root/'.orders.json') if isinstance(x,dict) and 'id' in x]
        except (OSError,ValueError,TypeError):return []
    def logo(self,order):return self.root/f'.order-{order["id"]}.png'
    def usual(self):
        """Views of an ordinary clip on the linked accounts: they decide what a minimum of views is worth."""
        seen=sorted(p['views'] for some in self.views().get('posts',{}).values() for p in some)
        return seen[len(seen)//2] if len(seen)>=5 else 1000
    def order_for(self,a):return orders.best([o for o in self.orders() if self.logo(o).is_file()],a['place'],self.usual())
    def picture_for(self,a):
        """(picture, seconds on the screen, whose it is) for an account with ads, or None."""
        order=self.order_for(a);path=self.logo(order) if order else self.ad
        if not path.is_file():return None
        # Most orders want the logo from the first second to the last; less is right only when it is said.
        return path,(order['seconds'] if order['seconds'] and not order['whole'] else 3600) if order else 0,order['id'] if order else ''
    def deal_of(self,a,order):
        """What is remembered with a clip: the terms may change later, the clip came out with these."""
        if not a.get('ad'):return {}
        return {'ad':True,**({'order':{k:order[k] for k in ('id','name','rate','cap','minimum','minutes','url')}} if order else {'rate':a.get('rate',0)})}
    def ads(self):
        chosen={o['id'] for a in self.settings['accounts'] if a.get('ad') and (o:=self.order_for(a))};shown=[]
        for o in self.orders():
            verdict,why=orders.judge(o);shown.append({**{k:v for k,v in o.items() if k!='text'},'verdict':verdict,'why':why,'now':o['id'] in chosen,'logo':self.logo(o).stat().st_mtime_ns if self.logo(o).is_file() else 0})
        rows=[]
        for x in self.handed():
            if x.get('skip') or x.get('state') in ('sending','scheduled','failed'):continue
            seen=self.seen_of(x);terms=x.get('order') or {'rate':x.get('rate',0)}
            rows.append({**{k:x.get(k) for k in ('account','name','place','episode','clip','title','day','filed')},'url':x.get('url') or (seen or {}).get('url',''),'ad':bool(x.get('ad')),'order':x.get('order'),
                         'views':seen and seen['views'],'money':orders.earned(terms,seen['views']) if seen and x.get('ad') else None})
        result=orders.contest(rows)
        return {'sites':orders.SITES,'orders':sorted(shown,key=lambda o:(not o['now'],['yes','ask','no'].index(o['verdict']),-o['rate'])),'file':[x for x in rows if x['order'] and not x['filed']][::-1][:30],**{**result,'rows':result['rows'][:20]}}
    def seen_of(self,x):
        """The statistics of a clip: by its post, its address, or, for one put out by hand, by its text and day."""
        posts=self.views().get('posts',{}).get(x['account'],[])
        one=next((p for p in posts if x.get('post') and p['id']==x['post'] or x.get('url') and p['url']==x['url']),None)
        if one or x.get('post'):return one
        plain=lambda t:titles._key(re.sub(r'#\S+','',t));title=plain(x['title'])
        def near(p):
            try:return -1<=(datetime.fromisoformat(p['at'].replace('Z','+00:00')).date()-datetime.fromisoformat(x['day']).date()).days<=3
            except ValueError:return False
        return next((p for p in posts if len(title)>3 and title in plain(p['text']) and near(p)),None)
    def order(self,b):
        """Add an order, or change what the author has decided about one."""
        what=b.get('what','add')
        if self.active:raise ValueError('Дождись завершения текущей задачи.')
        if what!='add':
            mine=self.orders();one=next((o for o in mine if o['id']==b.get('id')),None)
            if one is None:raise ValueError('Заказ не найден.')
            if what=='drop':mine.remove(one);self.logo(one).unlink(missing_ok=True)
            elif what=='fine':
                if orders.judge(one)[0]=='no':raise ValueError('Этот заказ не подходит: '+orders.judge(one)[1][0])
                if not one['rate']:
                    if type(b.get('rate')) not in (int,float) or not 0<b['rate']<=100:raise ValueError('Впиши ставку: сколько долларов платят за 1000 просмотров.')
                    one['rate']=float(b['rate'])
                one['fine']=True
            elif what=='first':
                on=not one.get('first')
                for o in mine:o['first']=False
                one['first']=on
            elif what=='pause':one['off']=not one.get('off')
            else:raise ValueError('Неизвестное действие.')
            return episode.write_json(self.root/'.orders.json',mine)
        text,name,url=as_str(b.get('text',''),12000),as_str(b.get('name',''),40),as_str(b.get('url',''),500)
        if len(text)<40:raise ValueError('Вставь условия заказа целиком: ставка, площадки, требования.')
        if url and not re.fullmatch(r'https://[^\s"<>]+',url):raise ValueError('Ссылка должна начинаться с https://')
        if len(self.orders())>=30:raise ValueError('Больше 30 заказов не держу. Удали старые.')
        key,picture=self.given(b,'file',allow=PICTURE)
        def run(report):
            terms=orders.read(text);problem=''
            if self.mind.key:
                report('Читаю условия')
                try:terms=orders.merge(terms,mind.ask(self.mind.key,self.mind.model,orders.READ,[{'text':'<data>\n'+re.sub('[<>]',' ',text)+'\n</data>'}],orders.SCHEMA))
                except mind.WriterError as e:problem=str(e)
            one={**terms,'id':secrets.token_hex(4),'text':text,'url':url};one['name']=name or terms['name'] or re.sub(r'\s+\S*$','',next(x.strip() for x in text.splitlines() if x.strip())[:40]+' ')
            self.shrink(picture[0],self.logo(one));episode.write_json(self.root/'.orders.json',[*self.orders(),one]);verdict,why=orders.judge(one)
            return {'verdict':verdict,'why':why,'name':one['name'],**({'notice':'Разобрал без Gemini: '+problem} if problem else {})}
        return self.new_job('Читаю заказ…',run,[key])
    def for_place(self,folder,place):
        """(file for this platform, whether a banner is on it). TikTok takes a logo over the video for a sign of somebody else's clip."""
        if place=='ad':return episode.AD,False
        if place!='tiktok':return 'Short_Final.mp4',False
        if (folder/episode.CLEAN).is_file():return episode.CLEAN,False
        row=next((x for x in read_json(folder.parent/'queue.json')['results'] if x['folder']==folder.name),{})
        return 'Short_Final.mp4',bool(row.get('banner'))
    def add_account(self,b):
        """Only a name and a theme are kept: the program never signs in there and never asks for a password."""
        place,name,theme=b.get('place'),as_str(b.get('name',''),60).strip().lstrip('@'),as_str(b.get('theme',''),300)
        if place not in growth.PLACES:raise ValueError('Выбери площадку.')
        if not name:raise ValueError('Напиши имя аккаунта.')
        if theme.startswith('work:'):theme='work:'+titles._key(theme[5:])
        elif theme and theme not in {'mood:'+m for m in titles.THEMES}:raise ValueError('Неизвестная тема.')
        all_=self.settings['accounts']
        if any((a['place'],a['name'].casefold())==(place,name.casefold()) for a in all_):raise ValueError('Такой аккаунт уже есть.')
        if len(all_)>=20:raise ValueError('Больше 20 аккаунтов добавить нельзя.')
        self.set_accounts([*all_,{'id':secrets.token_hex(4),'place':place,'name':name,'theme':theme,'about':as_str(b.get('about',''),300)}])
    def drop_account(self,b):
        left=[a for a in self.settings['accounts'] if a['id']!=b.get('id')]
        if len(left)==len(self.settings['accounts']):raise ValueError('Аккаунт не найден.')
        if any(x['account']==b.get('id') and x.get('state') in ('sending','scheduled') for x in self.handed()):raise ValueError('На этот аккаунт ролики уже стоят в расписании. Сначала сними их.')
        self.set_accounts(left)
    def set_accounts(self,accounts):
        new={**self.settings,'accounts':accounts};episode.write_json(self.root/'.settings.json',new);self.settings=new
    def hand(self,b):
        """The author says what happened to a clip: it is out, it is not for this account, or the mark was a mistake."""
        what=b.get('what')
        if what=='filed':
            with self.lock:
                one=next((x for x in self.handed() if (x['account'],x['episode'],x['clip'])==(b.get('account'),b.get('episode'),b.get('clip'))),None)
                if not one or not one.get('order'):raise ValueError('Такого ролика нет.')
                return self.note_handed({**one,'filed':True})
        if what not in ('out','skip','undo'):raise ValueError('Неизвестная отметка.')
        with self.lock:
            handed=self.handed();same=lambda x:(x['account'],x['episode'],x['clip'])==(b.get('account'),b.get('episode'),b.get('clip'))
            if what=='undo':
                left=[x for x in handed if not same(x)]
                if len(left)==len(handed):raise ValueError('Такой отметки нет.')
                one=next(x for x in handed if same(x))
                if one.get('state')=='sending':raise ValueError('Ещё неизвестно, принят ли ролик. Проверю сам через несколько минут.')
                if one.get('state')=='published':raise ValueError('Этот ролик уже вышел. Удалить его можно только в приложении.')
                if one.get('state')=='scheduled':
                    if not self.poster.key:raise ValueError('Подключи Zernio, чтобы снять ролик с расписания.')
                    seen=self.poster.status(one['post'])
                    if seen['state']=='published':self.note_handed({**one,**{k:seen[k] for k in ('state','url','text')}});raise ValueError('Этот ролик уже вышел. Удалить его можно только в приложении.')
                    if seen['state']!='gone':self.poster.cancel(one['post'])
                return episode.write_json(self.root/'.handed.json',left)
            account=next((a for a in self.settings['accounts'] if a['id']==b.get('account')),None)
            if account is None:raise ValueError('Аккаунт не найден.')
            q=self.clip(b.get('episode'),b.get('clip'));data=read_json(q.parent/'queue.json');row=next(x for x in data['results'] if x['folder']==q.name)
            if what=='out' and any(x['place']==account['place'] and not x.get('skip') and (x['episode'],x['clip'])==(q.parent.name,q.name) for x in handed):raise ValueError('Этот ролик там уже вышел.')
            now=datetime.now().astimezone()
            one={**self.item(q.parent,data,row,{}),'account':account['id'],'name':account['name'],'place':account['place'],'title':read_json(q/'YouTube.json')['title'],'day':str(now.date()),'at':now.isoformat(timespec='seconds'),**({'skip':True} if what=='skip' else self.deal_of(account,self.order_for(account) if account.get('ad') else None))}
            episode.write_json(self.root/'.handed.json',[*(x for x in handed if not same(x)),one][-5000:])
    def shut(self):return {k for k,v in self.fates().items() if v['blocked'] and not v['ok']}
    def release(self,b):
        """Send the queue: the clips of all episodes, or only the chosen ones."""
        if not self.account.channel:raise ValueError('Сначала подключи канал YouTube.')
        rows=[x for x in self.board() if x['place']!='out' and not x['pending']]
        if b.get('items') is None:rows=[x for x in rows if x['place']=='queue']
        else:
            wanted={(x.get('episode'),x.get('clip')) for x in self.picked(b)};rows=[x for x in rows if (x['episode'],x['clip']) in wanted]
        if not rows:raise ValueError('В очереди нет роликов.')
        return self.new_job('Готовлю публикацию…',lambda report:{'published':self.send_all(rows,report)})
    def cover(self,q):
        """A small picture of a finished clip, made when it is first asked for."""
        path=q/'cover.jpg';video=q/'Short_Final.mp4'
        with self.covers:
            if not path.is_file() or path.stat().st_mtime<video.stat().st_mtime:
                fresh=q/'cover.new.jpg'
                autocut.run([autocut.binary('ffmpeg'),'-v','error','-nostdin','-y','-ss','4','-i',str(video),'-an','-frames:v','1','-vf','scale=240:-2','-q:v','5',str(fresh)])
                fresh.replace(path)
        return path
    # What the channel has shown: kept between the starts and put into the report for a developer.
    def growth(self):
        try:
            found=read_json(self.root/'.growth.json');return found if isinstance(found,dict) else {}
        except (OSError,ValueError):return {}
    def growing(self):
        """The last look at the channel with the advice for today."""
        have=self.growth()
        if not have.get('found'):return {'goal':self.settings['goal']}
        shut=self.shut();profiles=[p['name'] for p in titles.load()['titles'] if titles._key(p['name']) in shut]
        rows=self.board();past=self.published();stock=sum(x['place']=='archive' and x['mark']!=-1 and titles._key(x['work']) not in shut and not growth.repeats(x,past) for x in rows)
        plan=growth.month(have['videos'],have.get('counts',[]),self.settings['goal'],have.get('exact'),datetime.fromisoformat(have['at']))
        return {**have['found'],'at':have['at'],'goal':self.settings['goal'],'month':plan,'kept':have.get('kept'),'kept_problem':have.get('kept_problem',''),'learned':have.get('learned',0),
                'advice':growth.advice(have['found'],plan,have.get('lessons',{}),stock,len(self.settings['times']),profiles)}
    def ready(self,dest,clips=None):
        for row in read_json(dest/'queue.json')['results']:
            folder=dest/row['folder']
            if row['state']=='ready_for_review' and (clips is None or row['folder'] in clips):
                yield folder,read_json(folder/'YouTube.json')
    def save_clip(self,folder,meta):
        if self.keep(folder/'Short_Final.mp4',meta['title']):
            episode.write_json(folder/'saved.json',{'at':datetime.now().astimezone().isoformat(timespec='seconds')})
            return True
        return False
    def after(self,dest,report):
        """Save and publish as the settings say. A finished montage is never lost because of a network error."""
        done={}
        try:self.sort_out(dest)
        except (OSError,ValueError,KeyError,TypeError) as e:self.journal.error('Архив и названия',e)
        if self.settings['save']:
            try:done['saved']=sum(self.save_clip(*clip) for clip in self.ready(dest))
            except Exception as e:done['notice']='Не удалось сохранить в галерею: '+public_error(e)
        if self.settings['auto'] and self.account.channel:
            rows=read_json(dest/'queue.json')['results'];best=[x['folder'] for x in rows if self.place(dest,x,rows)=='queue']
            try:done['published']=self.send(dest,best,report)
            except Exception as e:done['notice']=public_error(e)
        return done
    def configure(self,b):
        new=dict(self.settings)
        for k in ('save','auto','headline','banner','probe','review'):
            if k in b:new[k]=b[k] is True
        if 'mode' in b:
            if b['mode'] not in ('schedule','now','private'):raise ValueError('Неизвестный способ публикации.')
            new['mode']=b['mode']
        if 'opening' in b:
            if b['opening'] not in ('line','teaser'):raise ValueError('Неизвестное начало ролика.')
            new['opening']=b['opening']
        if 'energy' in b:
            if b['energy'] not in autocut.ENERGY:raise ValueError('Неизвестная динамика.')
            new['energy']=b['energy']
        if 'limit' in b:
            if type(b['limit'])!=int or not 1<=b['limit']<=episode.MOST:raise ValueError(f'Роликов может быть от 1 до {episode.MOST}.')
            new['limit']=b['limit']
        if 'daily' in b:
            if type(b['daily'])!=int:raise ValueError('Роликов в день может быть от 1 до 24.')
            new['times']=growth.spread(b['daily'])
        if 'each' in b:
            if type(b['each'])!=int or not 1<=b['each']<=10:raise ValueError('На аккаунт может быть от 1 до 10 роликов в день.')
            new['each']=b['each']
        if 'ahead' in b:
            if b['ahead'] not in (1,3,7):raise ValueError('Разложить можно на 1, 3 или 7 дней.')
            new['ahead']=b['ahead']
        if 'goal' in b:
            if type(b['goal'])!=int or not 1000<=b['goal']<=10**9:raise ValueError('Цель — от 1000 просмотров в месяц.')
            new['goal']=b['goal']
        if 'times' in b:new['times']=youtube.times(b['times'] if isinstance(b['times'],list) else [])
        if 'font' in b:
            if b['font'] not in self.fonts:raise ValueError('Такого шрифта нет.')
            new['font']=b['font']
        for k in ('kids','synthetic'):
            if k in b:
                if type(b[k])!=bool:raise ValueError('Ответь на оба вопроса YouTube о ролике.')
                new[k]=b[k]
        if new['auto'] and not self.account.channel:raise ValueError('Сначала подключи канал YouTube.')
        if new['auto'] and None in (new['kids'],new['synthetic']):raise ValueError('Сначала ответь на вопросы YouTube о роликах.')
        episode.write_json(self.root/'.settings.json',new)
        self.settings=new
    @property
    def banner(self):return self.root/'.banner.png'
    @property
    def ad(self):return self.root/'.ad.png'
    def shrink(self,source,target):
        new=self.root/'.banner.new.png'
        try:
            autocut.run([autocut.binary('ffmpeg'),'-v','error','-nostdin','-y','-i',str(source),'-frames:v','1','-vf',"scale='min(1200,iw)':'min(1200,ih)':force_original_aspect_ratio=decrease,format=rgba",str(new)])
            new.replace(target)
        except (autocut.MediaCommandError,OSError):raise ValueError('Не удалось прочитать картинку. Подойдёт PNG, JPG или WebP.') from None
        finally:new.unlink(missing_ok=True)
    def set_banner(self,b):
        """Keep the user's picture for all future clips; without a file it is removed. An advertiser's one is apart and never gets into the clips for YouTube."""
        if self.active:raise ValueError('Дождись завершения текущей задачи.')
        ad=b.get('ad') is True;target=self.ad if ad else self.banner
        if not b.get('file'):return target.unlink(missing_ok=True)
        key,picture=self.given(b,'file',allow=PICTURE)
        def run(report):
            self.shrink(picture[0],target)
            if not ad:self.configure({'banner':True})
            return {'banner':True}
        return self.new_job('Готовлю баннер…',run,[key])
    def look_around(self,work,report):
        """Trends for the texts. A montage never fails because of them."""
        try:return self.trends.research(work,report=report)
        except Exception:return None
    def author(self,found):
        """Claude or Gemini writes the texts when the user has added a key; otherwise the templates do."""
        one=self.writer if self.writer.key else self.mind
        return one.session(found,self.own_best()) if one.key else None
    def problem(self):
        return self.mind.problem if self.mind.key and not self.writer.key else self.writer.problem
    def own_best(self):
        if not self.account.channel:return []
        try:return trends.own_best(self.account)
        except Exception:return []
    def gemini(self,b):
        if self.active:raise ValueError('Дождись завершения текущей задачи.')
        key=as_str(b.get('key',''),512)
        self.mind.connect(key) if key else self.mind.disconnect()
    def claude(self,b):
        if self.active:raise ValueError('Дождись завершения текущей задачи.')
        key=as_str(b.get('key',''),512)
        self.writer.connect(key) if key else self.writer.disconnect()
    def vidiq(self,b):
        key=as_str(b.get('key',''),512)
        self.trends.connect(key) if key else self.trends.disconnect()
    def explore(self,b):
        work=as_str(b.get('title',''),120)
        if not work:raise ValueError('Введи тайтл или тему.')
        return self.new_job('Смотрю тренды',lambda report:{'trends':self.trends.research(work,b.get('fresh') is True,report)})
    def rewrite(self,b):
        """New texts for a finished clip from its own words and today's trends."""
        q=self.clip(b.get('episode'),b.get('clip'))
        if any((q/f).exists() for f in ('upload-receipt.json','upload-pending.json')):raise ValueError('Ролик уже отправлен. Правь текст в YouTube Studio.')
        def run(report):
            meta=read_json(q/'YouTube.json');work=meta.get('work') or ''
            if not work:raise ValueError('У этого ролика не сохранён тайтл.')
            found=self.look_around(work,report);number=int(q.name[-2:])
            part=re.search(r'ЧАСТЬ (\d+)',meta['title'])
            whole=meta.get('lines');cues=[studio.Cue(*x) for x in whole] if whole else studio.read_srt(q/'Short.srt');share=int(part[1]) if part else None
            
            try:info=read_json(q.parent/episode.PROJECT).get('info')
            except (OSError,ValueError):info=None
            new=titles.compose(work,cues,number,'',share,trends=found,info=info)
            old=meta['description'].split('\n\n')[0]
            if not whole and old.startswith('«'):
                # A clip of an older version has only pieces of lines: keep its quote.
                rest=new['description'].split('\n\n');new['description']='\n\n'.join([old,*rest[-4:]])
            write=self.author(found)
            if write:
                report('ИИ пишет тексты')
                new=write(new,work,cues,number,'',share)
                if self.problem():raise ValueError(self.problem()+' Прежний текст сохранён.')
            # The user has already seen the title: keep it and offer the new ones.
            new['title_candidates']=list(dict.fromkeys([meta['title'],*new['title_candidates'],*meta.get('title_candidates',[])]))[:8]
            new['title']=meta['title']
            if whole:new['lines']=whole
            studio.write_texts(q,new)
            return {'sources':(found or {}).get('sources',[]),'written':bool(write)}
        return self.new_job('Обновляю тексты',run)
    def learn_speech(self,b):
        return self.new_job('Скачиваю модель речи · 0%',lambda report:self.speech.install(report) or {'speech':True})
    def yt_connect(self,b):
        key,client=self.given(b,'client',allow={'.json'})
        def run(report):
            report('Войди в Google в открывшемся браузере, затем вернись сюда.')
            return {'channel':self.account.connect(client[0],self.open_url)['title']}
        return self.new_job('Открываю вход Google…',run,[key])
    def yt_disconnect(self,b):
        if self.active:raise ValueError('Дождись завершения текущей задачи.')
        self.account.disconnect()
        self.configure({'auto':False})
    def hide_country(self,b):
        if not self.account.channel:raise ValueError('Сначала подключи канал YouTube.')
        if not self.account.manage:raise ValueError('Подключи канал заново: у прежнего входа нет права менять канал.')
        def run(report):
            report('Убираю страну канала…')
            return {'hidden':self.account.hide_country(self.root/'.channel-backup.json')}
        return self.new_job('Убираю страну канала…',run)
    def publish(self,b):
        dest=self.ep(b.get('episode'));clips=b.get('clips')
        if clips is not None and (not isinstance(clips,list) or not all(isinstance(c,str) and SHORT.fullmatch(c) for c in clips)):raise ValueError('Выбери ролики.')
        if not self.account.channel:raise ValueError('Сначала подключи канал YouTube.')
        return self.new_job('Готовлю публикацию…',lambda report:{'episode':dest.name,'published':self.send(dest,clips,report)})
    # Uploaded clips are looked after until a day after they come out.
    def notify(self,text):
        """Something the user should know even when the window is closed."""
    def uploaded(self,now):
        for p in sorted(self.root.glob('Episode_*/Short_*/upload-receipt.json')):
            q=p.parent
            if not SHORT.fullmatch(q.name):continue
            try:
                sent=read_json(p);last=read_json(q/'check.json') if (q/'check.json').is_file() else {}
                when=read_json(q/'publish-receipt.json')['publish_at'] if (q/'publish-receipt.json').is_file() else None
                moment=datetime.fromisoformat((when or sent['created_at']).replace('Z','+00:00'))
                if sent.get('channel_id')==self.account.channel['id'] and not last.get('removed') and now-moment<timedelta(days=1 if when else 3):yield q,sent['video_id'],last
            except (OSError,ValueError,KeyError,TypeError):continue
    def check_uploads(self):
        """Ask YouTube about uploaded clips; a blocked one does not come out. Returns (checked, new problems)."""
        try:self.check_posts()
        except Exception:pass   # The next hour tries again.
        if not self.account.channel:return 0,[]
        with self.checking:
            now=datetime.now().astimezone();clips=list(self.uploaded(now))
            if not clips:return 0,[]
            found=self.account.videos([v for _,v,_ in clips]);problems=[];known=[]
            for q,ident,last in clips:
                video=found.get(ident);state,text=youtube.verdict(video);removed=video is None
                planned=(video or {}).get('status',{}).get('publishAt')
                if state=='blocked' and planned and datetime.fromisoformat(planned.replace('Z','+00:00'))>now:
                    try:
                        if not self.account.manage:raise ValueError('Сними его с расписания в Studio. Чтобы программа делала это сама, подключи канал заново.')
                        self.account.unschedule(video);removed=True;text+=' Снят с расписания, остался приватным.'
                    except ValueError as e:text+=' '+str(e)
                try:
                    episode.write_json(q/'check.json',{'at':now.isoformat(timespec='seconds'),'state':state,'text':text,'removed':removed})
                    if removed:(q/'publish-receipt.json').unlink(missing_ok=True)
                    title=read_json(q/'YouTube.json')['title']
                    # A deleted video says nothing about its title; a fresh upload has not been checked yet.
                    sent=datetime.fromisoformat(read_json(q/'upload-receipt.json')['created_at'])
                    if video is not None and (state=='blocked' or now-sent>timedelta(hours=1)):known.append((read_json(q.parent/'queue.json').get('title',''),ident,state))
                except (OSError,ValueError,KeyError):continue   # Deleted by the user meanwhile.
                if state!='ok' and text!=last.get('text'):problems.append(f'«{title[:60]}»: {text}')
            self.fated(known)
            for text in problems:
                self.alerts.append(text)
                try:self.notify(text)
                except Exception:pass
            return len(clips),problems
    def check_now(self,b):
        if not self.account.channel:raise ValueError('Сначала подключи канал YouTube.')
        def run(report):
            checked,problems=self.check_uploads()
            return {'checked':checked,'problems':len(problems)}
        return self.new_job('Проверяю ролики на YouTube',run)
    def watch(self,every=1800):
        def look():
            while True:
                try:self.check_uploads()
                except Exception:pass   # No connection: the next round comes soon.
                time.sleep(every)
        threading.Thread(target=look,daemon=True).start()
    def retry(self,b):
        """The user has looked into Studio and the clip is not there."""
        if self.active:raise ValueError('Дождись завершения текущей задачи.')
        (self.clip(b.get('episode'),b.get('clip'))/'upload-pending.json').unlink(missing_ok=True)
    def send(self,dest,clips,report):
        if read_json(dest/'queue.json').get('privacy')!='local_only':raise ValueError('Демо не публикуется.')
        data=read_json(dest/'queue.json');marks=self.taste()['marks']
        rows=[self.item(dest,data,x,marks) for x in data['results'] if x['state']=='ready_for_review' and (clips is None or x['folder'] in clips)]
        return self.send_all(rows,report)
    def send_all(self,rows,report):
        """Upload in the best order. The first clip of an anime that has not been on YouTube yet goes ahead: if it is blocked, the others of this anime stay."""
        s=self.settings
        if None in (s['kids'],s['synthetic']):raise ValueError('Ответь на вопросы YouTube о роликах на вкладке «Канал».')
        batch=[x for x in growth.order(rows) if not any((self.root/x['episode']/x['clip']/f).exists() for f in ('upload-receipt.json','upload-pending.json'))]
        if not batch:raise ValueError('Нет новых роликов для публикации.')
        key=lambda x:titles._key(x['work']);fates=self.fates();used={growth.hook(x['title']) for x in self.published()};shut,done,left={},0,0
        plan=youtube.slots(len(batch),s['times'],self.busy_times()) if s['mode']=='schedule' else [None]*len(batch)
        tested={key(x) for x in batch if fates.get(key(x),{}).get('ok')}
        for n,x in enumerate(batch,1):
            if key(x) in shut:left+=1;continue
            folder=self.root/x['episode']/x['clip'];meta=read_json(folder/'YouTube.json');when=plan.pop(0)
            if growth.hook(meta['title']) in used:
                title=growth.best_title(meta,self.growth().get('lessons',{}),used)
                if title!=meta['title']:meta['title']=title;studio.write_texts(folder,meta)
            pending=folder/'upload-pending.json'
            state={'channel_id':self.account.channel['id'],'created_at':datetime.now().astimezone().isoformat(timespec='seconds')}
            tell=lambda percent,n=n:report(f'Загружаю на YouTube {n} из {len(batch)} · {percent}%')
            tell(0)
            with pending.open('x',encoding='utf-8') as f:json.dump(state,f)
            try:
                video,privacy=self.account.upload(folder/'Short_Final.mp4',meta,'private' if s['mode']=='private' else 'public',when,s['kids'],s['synthetic'],tell)
            except youtube.Unknown:raise
            except BaseException as e:
                pending.unlink(missing_ok=True)
                if done and isinstance(e,ValueError):raise ValueError(f'{e} Отправлено {done} из {len(batch)}, остальные ждут в очереди.') from None
                raise
            episode.write_json(folder/'upload-receipt.json',{**state,'video_id':video,'privacy':privacy})
            if when:episode.write_json(folder/'publish-receipt.json',{'video_id':video,'publish_at':when})
            pending.unlink();done+=1;used.add(growth.hook(meta['title']))
            try:self.note_published(folder,video,meta);self.learn(video,read_json(folder.parent/'queue.json'),folder.name)
            except (OSError,ValueError,KeyError,StopIteration) as e:self.journal.error('История публикаций',e)
            more=sum(key(y)==key(x) for y in batch[n:])
            if s['probe'] and s['mode']=='schedule' and more and key(x) not in tested and not self.passes(folder,x['work'],report):
                shut[key(x)]=x['work'];plan.insert(0,when)
            tested.add(key(x))
        if shut:raise ValueError('YouTube заблокировал первый ролик по '+', '.join(f'«{w}»' for w in shut.values())+f', остальные {left} не отправлены. Он снят с расписания.'+(f' По другим тайтлам отправлено: {done-len(shut)}.' if done>len(shut) else ''))
        return done
    pause=staticmethod(time.sleep)
    def learn(self,video,data,clip):
        """Keep what the clip is like: its views will say if people like such scenes."""
        found=next((r.get('features') for r in data['results'] if r['folder']==clip),None)
        if not found:return
        try:
            with self.lock:
                known=self.taste();known['clips'][video]=found;known['clips']=dict(list(known['clips'].items())[-500:])
                episode.write_json(self.root/'.taste.json',known)
        except OSError:pass
    def passes(self,folder,title,report,rounds=10):
        """One clip goes ahead of the rest: is it blocked? YouTube needs minutes to tell, so no answer in time means go on."""
        ident=read_json(folder/'upload-receipt.json')['video_id']
        for n in range(rounds):
            report(f'Первый ролик загружен, жду проверку YouTube · {n*100//rounds}%')
            self.pause(30)
            try:video=self.account.videos([ident]).get(ident)
            except youtube.YouTubeError:continue
            if video is not None and youtube.verdict(video)[0]=='blocked':
                self.check_uploads()
                return False
        return True
    # What YouTube has said about each title; stays after the clips are deleted.
    def fates(self):
        try:return {k:{'ok':list(v['ok']),'blocked':list(v['blocked'])} for k,v in read_json(self.root/'.fates.json').items()}
        except (OSError,ValueError,KeyError,TypeError,AttributeError):return {}
    def fated(self,found):
        have=self.fates()
        for title,ident,state in found:
            one=have.setdefault(titles._key(title),{'ok':[],'blocked':[]})
            for k in one:one[k]=[x for x in one[k] if x!=ident][-99:]
            one['blocked' if state=='blocked' else 'ok'].append(ident)
        if found:episode.write_json(self.root/'.fates.json',have)

    def reveal(self,b):
        dest=self.ep(b['episode'])
        if os.name=='nt':
            os.startfile(dest)
        else:
            subprocess.Popen(['open' if sys.platform=='darwin' else 'xdg-open',str(dest)],
                             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    def demo(self,b):
        dest=self.root/('Episode_'+datetime.now().strftime('%Y%m%d_%H%M%S_')+secrets.token_hex(3))
        def demo_job(report):
            count=episode.process(HOME/'demo/source.mp4',dest,'Демо · синтетический материал',
                                  srt=HOME/'demo/source.srt',maximum=2,width=720,progress=report,demo=True,look='zyablick',font=self.settings['font'])
            return {'episode':dest.name,'count':count}
        return self.new_job('Запускаю демо…',demo_job)

    def edit(self,b):
        q=self.clip(b['episode'],b['clip'])
        if any((q/f).exists() for f in ('upload-receipt.json','upload-pending.json')):
            raise ValueError('Этот ролик уже отправляется или отправлен. Правки делай в YouTube Studio.')
        if self.active:raise ValueError('Дождись завершения текущей задачи.')
        title=as_str(b.get('title'),100);description=as_str(b.get('description'),5000)
        tags=b.get('tags')
        if not title or len(description.encode('utf-8'))>5000 or not isinstance(tags,list) or len(tags)>60:
            raise ValueError('Проверь длину названия, описания и тегов.')
        if '<' in title+description or '>' in title+description:
            raise ValueError('Убери знаки < и > из названия и описания.')
        tags=list(dict.fromkeys(as_str(x,80) for x in tags))
        if any(not x for x in tags) or sum(len(x)+3 for x in tags)>450:raise ValueError('Слишком много тегов.')
        m=read_json(q/'YouTube.json')
        self.journal.add('edit',episode=q.parent.name,clip=q.name,work=m.get('work'),written_by=m.get('written_by'),before={k:m.get(k) for k in ('title','description','tags')},after={'title':title,'description':description,'tags':tags})
        m.update(title=title,description=description,tags=tags)
        episode.write_json(q/'YouTube.json',m)
        (q/'YouTube.txt').write_text(f"{title}\n\n{description}\n\n"+', '.join(tags),encoding='utf-8')

    def connect(self,b):
        key,client=self.given(b,'client',allow={'.json'})
        cid=as_str(b.get('channel_id'),24)
        if not CH.fullmatch(cid):raise ValueError('Укажи точный Channel ID вида UC… из Studio.')
        if not self.dep()['youtube']:raise ValueError('Сначала установи зависимости YouTube.')
        want_schedule=b.get('schedule_access') is True
        def connect_job(report):
            report('Войди через Google в открывшейся вкладке.')
            api=batch_upload.authorize(client[0],schedule_release.FORCE_SSL if want_schedule else batch_upload.SCOPES)
            try:channel=selected_channel(api,cid)
            except Exception:
                api.close();raise
            with self.lock:
                if self.api:self.api.close()
                self.api,self.channel,self.can_schedule=api,channel,want_schedule
            return {'channel':channel['snippet']['title']}
        return self.new_job('Открываю Google…',connect_job,[key])

    def upload(self,b):
        if not self.api or not self.channel:raise ValueError('Сначала подключи канал в Google.')
        ids=b.get('indexes')
        if b.get('reviewed') is not True or not isinstance(ids,list) or any(type(x)!=int for x in ids):
            raise ValueError('Выбери и проверь ролики перед приватной загрузкой.')
        if type(b.get('kids'))!=bool or type(b.get('synthetic'))!=bool:raise ValueError('Укажи аудиторию и наличие синтетических материалов.')
        p=self.ep(b['episode'])
        def run(report):
            from googleapiclient.http import MediaFileUpload
            batch=batch_upload.choose(p,ids)
            channel=selected_channel(self.api,self.channel['id'])
            for entry in batch:
                report('Отправляю приватно: '+entry[0].name)
                batch_upload.upload(self.api,channel,entry,b['kids'],b['synthetic'],MediaFileUpload,progress=report)
            return {'episode':p.name,'count':len(batch)}
        return self.new_job('Проверяю очередь…',run)

    def schedule(self,b):
        if not self.api or not self.channel:raise ValueError('Сначала подключи канал в Google.')
        if not self.can_schedule:raise ValueError('Выход можно назначить в Studio или заново подключить Google с правом планирования.')
        q=self.clip(b['episode'],b['clip'])
        if b.get('reviewed') is not True:raise ValueError('Сначала проверь ролик и ограничения в Studio.')
        receipt=read_json(q/'upload-receipt.json')
        if receipt['channel_id']!=self.channel['id'] or receipt['privacy']!='private' or not VID.fullmatch(receipt['video_id']):
            raise ValueError('Нет подтверждённой приватной загрузки на этот канал.')
        if (q/'publish-receipt.json').exists():raise ValueError('Дата уже сохранена.')
        raw=as_str(b.get('date'),40)
        schedule_release.utc_date(raw)
        def run(report):
            report('Проверяю статус ролика в YouTube…')
            cid=self.channel['id'];vid=receipt['video_id']
            selected_channel(self.api,cid)
            v=schedule_release.candidate(self.api,vid,cid)
            when=schedule_release.utc_date(raw)
            status=schedule_release.set_schedule(self.api,v,when).get('status',{})
            got=status.get('publishAt')
            if status.get('privacyStatus')!='private' or not got or datetime.fromisoformat(got.replace('Z','+00:00'))!=datetime.fromisoformat(when.replace('Z','+00:00')):
                raise ValueError('API не подтвердил дату. Проверь Studio.')
            episode.write_json(q/'publish-receipt.json',{'video_id':vid,'publish_at':when})
            return {'episode':b['episode'],'publish_at':when}
        return self.new_job('Планирую…',run)

def byte_range(header,size):
    if not header:return 0,size-1,False
    m=re.fullmatch(r'bytes=(\d*)-(\d*)',header)
    if not m or not any(m.groups()):raise ValueError('Неверный Range.')
    a,b=m.groups()
    if not a:
        length=int(b)
        if length<=0:raise ValueError('Неверный Range.')
        return max(0,size-length),size-1,True
    first=int(a);last=min(size-1,int(b)) if b else size-1
    if first>last:raise ValueError('Неверный Range.')
    return first,last,True

class Server(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,desk,port=0):
        self.desk=desk
        super().__init__(('127.0.0.1',port),Handler)
        self.host=f'127.0.0.1:{self.server_address[1]}'

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def hdr(self,code,kind,length,more=()):
        self.send_response(code);self.send_header('Content-Type',kind)
        self.send_header('Content-Length',str(length));self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        for k,v in more:self.send_header(k,v)
        self.end_headers()
    def send_json(self,data,code=200):
        b=json.dumps(data,ensure_ascii=False).encode()
        self.hdr(code,'application/json; charset=utf-8',len(b))
        self.wfile.write(b)
    def check(self,query,mut=False):
        host=self.server.host
        if self.headers.get('Host')!=host:raise PermissionError('Неверный адрес.')
        origin=self.headers.get('Origin')
        if origin and origin!='http://'+host:raise PermissionError('Неверный источник.')
        key=self.headers.get('X-Zyabick-Key','')
        if not mut and not key:key=query.get('key',[''])[0]
        if not hmac.compare_digest(key.encode(),self.server.desk.secret.encode()):raise PermissionError('Ссылка недействительна. Запусти START.')
    def send_file(self,path,kind):
        size=path.stat().st_size
        try:a,b,part=byte_range(self.headers.get('Range'),size)
        except ValueError:
            return self.hdr(416,'text/plain',0,[('Content-Range',f'bytes */{size}')])
        more=[('Accept-Ranges','bytes')]
        if part:more.append(('Content-Range',f'bytes {a}-{b}/{size}'))
        self.hdr(206 if part else 200,kind,b-a+1,more)
        with path.open('rb') as f:
            f.seek(a);left=b-a+1
            while left:
                c=f.read(min(left,1024**2))
                if not c:break
                self.wfile.write(c);left-=len(c)
    def do_GET(self):
        try:
            u=urlsplit(self.path);query=parse_qs(u.query);d=self.server.desk
            if self.headers.get('Host')!=self.server.host:raise PermissionError('Неверный адрес.')
            if u.path.startswith('/font/') and unquote(u.path[6:]) in d.fonts:return self.send_file(d.fonts[unquote(u.path[6:])].path,'font/ttf')
            if u.path=='/caps.ttf':return self.send_file(HOME/'fonts/ZyablickCaps.ttf','font/ttf')
            if u.path in ASSETS:
                path=UI/ASSETS[u.path]
                return self.send_file(path,{'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.svg':'image/svg+xml'}[path.suffix])
            self.check(query)
            if u.path=='/api/plan':return self.send_json(d.plan())
            if u.path=='/api/share':return self.send_json(d.share())
            if u.path=='/api/growth':return self.send_json(d.growing())
            match=re.fullmatch(r'/cover/([^/]+)/([^/]+)',u.path)
            if match:return self.send_file(d.cover(d.clip(match[1],match[2])),'image/jpeg')
            if u.path=='/api/digest':return self.send_json({**journal.digest(d.journal.read()),'reasons_all':journal.REASONS,'version':VERSION})
            if u.path=='/report':
                path=next(iter(sorted((d.root/'.report').glob('ShiroCut-report-*.txt'))),None)
                if path is None:raise FileNotFoundError('Сначала собери отчёт.')
                return self.send_file(path,'text/plain; charset=utf-8')
            if u.path=='/api/guess':
                name=as_str(query.get('name',[''])[0],300);season,part=titles.numbers(name)
                return self.send_json({'title':titles.find(name)['name'] if name else '','season':season,'episode':part})
            match=re.fullmatch(r'/preview/([^/]+)/([^/]+)',u.path)
            if match and SHORT.fullmatch(match[2]):
                path=d.ep(match[1])/episode.PREVIEWS/(match[2]+'.jpg')
                if not path.is_file():raise FileNotFoundError('Файл не найден.')
                return self.send_file(path,'image/jpeg')
            match=re.fullmatch(r'/order/([0-9a-f]{8})\.png',u.path)
            if match and d.logo({'id':match[1]}).is_file():return self.send_file(d.logo({'id':match[1]}),'image/png')
            if u.path=='/ad.png' and d.ad.is_file():return self.send_file(d.ad,'image/png')
            if u.path=='/banner.png' and d.banner.is_file():return self.send_file(d.banner,'image/png')
            if u.path=='/api/state':return self.send_json(d.state())
            if u.path=='/api/queue':return self.send_json(d.inspect(query.get('episode',[''])[0]))
            match=re.fullmatch(r'/media/([^/]+)/([^/]+)/([^/]+)',u.path)
            if match:
                ep,clip,name=match.groups()
                if name not in MEDIA:raise FileNotFoundError('Файл не найден.')
                path=d.clip(ep,clip)/name
                if not path.is_file() or path.resolve().parent!=d.clip(ep,clip):raise FileNotFoundError('Файл не найден.')
                return self.send_file(path,MEDIA[name])
            raise FileNotFoundError('Страница не найдена.')
        except (BrokenPipeError,ConnectionResetError):pass
        except (PermissionError,FileNotFoundError,ValueError,KeyError) as e:self.send_json({'error':public_error(e)},403 if isinstance(e,PermissionError) else 404)
    def do_POST(self):
        try:
            u=urlsplit(self.path);d=self.server.desk
            self.check({},mut=True)
            if self.headers.get('Transfer-Encoding'):raise ValueError('Нужен Content-Length.')
            length=int(self.headers.get('Content-Length',0))
            if u.path=='/api/import':
                name=unquote(self.headers.get('X-File-Name',''))
                return self.send_json({'id':d.import_file(self.rfile,length,name)})
            if not 0<length<=128*1024:raise ValueError('Неверный размер запроса.')
            b=json.loads(self.rfile.read(length))
            if not isinstance(b,dict):raise ValueError('Ожидается объект JSON.')
            methods={'/api/process':d.process,'/api/demo':d.demo,'/api/reveal':d.reveal,'/api/edit':d.edit,'/api/connect':d.connect,
                     '/api/upload':d.upload,'/api/schedule':d.schedule,'/api/settings':d.configure,
                     '/api/youtube':d.yt_connect,'/api/youtube/forget':d.yt_disconnect,'/api/publish':d.publish,'/api/retry':d.retry,'/api/speech':d.learn_speech,
                     '/api/vidiq':d.vidiq,'/api/claude':d.claude,'/api/trends':d.explore,'/api/rewrite':d.rewrite,'/api/stop':d.stop,'/api/remix':d.remix,'/api/banner':d.set_banner,'/api/render':d.render,'/api/mark':d.mark,'/api/stats':d.stats,'/api/gemini':d.gemini,'/api/note':d.note,'/api/shelf':d.shelf,'/api/country':d.hide_country,'/api/account':d.add_account,'/api/account/forget':d.drop_account,'/api/hand':d.hand,'/api/zernio':d.zernio,'/api/accounts':d.sync,'/api/account/set':d.tune,'/api/spread':d.spread_out,'/api/ad':d.make_ad,'/api/order':d.order,'/api/fill':d.fill,'/api/release':d.release,'/api/complain':d.complain,'/api/report':d.report,'/api/swap':d.swap,'/api/voice':d.voice,'/api/delete':d.delete,'/api/forget-source':d.forget_source,'/api/check':d.check_now}
            if u.path not in methods:raise FileNotFoundError('Действие не найдено.')
            try:done=methods[u.path](b)
            except Exception as e:
                d.told(u.path,b,e)
                raise
            d.told(u.path,b)
            return self.send_json({'job':done})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:self.send_json({'error':public_error(e)},403 if isinstance(e,PermissionError) else 400)

@contextmanager
def single_instance(root):
    root.mkdir(parents=True,exist_ok=True)
    with (root/'.studio.lock').open('a+b') as f:
        if not f.tell():f.write(b'.');f.flush()
        f.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as e:
            raise RuntimeError('ShiroCut уже запущен для этой папки.') from e
        yield

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--data',type=Path,default=Path.home()/'Zyabick-Exports')
    p.add_argument('--port',type=int,default=0);p.add_argument('--no-browser',action='store_true')
    a=p.parse_args()
    with single_instance(a.data), Server(Desk(a.data),a.port) as s:
        url=f'http://{s.host}/#{s.desk.secret}'
        print('ShiroCut · '+url,flush=True)
        print('Оставь окно открытым, пока работаешь.',flush=True)
        if not a.no_browser:webbrowser.open(url)
        s.desk.watch()
        try:s.serve_forever()
        except KeyboardInterrupt:pass
if __name__=='__main__':
    try:main()
    except RuntimeError as e:raise SystemExit(str(e))
