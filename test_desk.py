import array, http.client,io,json,os,shutil,subprocess,tempfile,threading,time,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote
from types import SimpleNamespace
from desktop import NativeDialog
from app import Desk,Server,byte_range
import autocut, episode, studio, styles

EP='Episode_20261126_080000_abc123'
CLIP='Short_01'
CID='UC'+'a'*22

class DeskTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.d=Desk(self.root);self.server=Server(self.d)
        self.port=self.server.server_address[1]
        self.t=threading.Thread(target=self.server.serve_forever,daemon=True);self.t.start()
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.temp.cleanup()
    def req(self,path='/',body=None,key=True,headers=None):
        opts=dict(headers or {})
        if key:opts['X-Zyabick-Key']=self.d.secret
        if isinstance(body,dict):body=json.dumps(body).encode()
        c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=12)
        c.request('POST' if body is not None else 'GET',path,body,opts)
        r=c.getresponse()
        out=r.status,dict(r.getheaders()),r.read()
        c.close()
        return out
    def seed(self):
        p=self.root/EP;part=p/CLIP;part.mkdir(parents=True)
        (p/'queue.json').write_text(json.dumps({'privacy':'local_only','source':'Test','results':[{'folder':CLIP,'state':'ready_for_review'}]}))
        (part/'Short_Final.mp4').write_bytes(b'0123456789')
        (part/'Short.srt').write_text('test subtitles')
        (part/'YouTube.json').write_text(json.dumps({'title':'Test','description':'D','tags':['A']}))
        return part
    def import_(self,filename,content):
        code,_,b=self.req('/api/import',content,headers={'X-File-Name':quote(filename)})
        self.assertEqual(code,200,b)
        return json.loads(b)['id']
    def wait(self,j):
        for _ in range(240):
            code,_,b=self.req('/api/state')
            job=json.loads(b)['jobs'][j]
            if job['state']!='running':return job
            time.sleep(.25)
        self.fail('Job did not finish')
    def test_assets_and_token(self):
        status,h,b=self.req('/',key=False)
        self.assertEqual(status,200)
        self.assertIn('ShiroCut',b.decode())
        self.assertIn("frame-ancestors 'none'",h['Content-Security-Policy'])
        for p in ('/app.js','/style.css'):
            self.assertEqual(self.req(p,key=False)[0],200)
        self.assertEqual(self.req('/api/state',key=False)[0],403)
        self.assertEqual(self.req('/api/state',headers={'Host':'example.org'})[0],403)
        self.assertEqual(self.req('/api/edit',{},headers={'Origin':'https://example.org'})[0],403)
        self.assertEqual(self.req('/api/edit?key='+self.d.secret,{},key=False)[0],403)
    def test_ranges_and_paths(self):
        self.seed()
        target=f'/media/{EP}/{CLIP}/Short_Final.mp4?key={self.d.secret}'
        code,h,b=self.req(target,key=False,headers={'Range':'bytes=2-5'})
        self.assertEqual((code,h['Content-Range'],b),(206,'bytes 2-5/10',b'2345'))
        self.assertEqual(self.req(target,headers={'Range':'bytes=20-'})[0],416)
        self.assertEqual(self.req(f'/media/{EP}/{CLIP}/upload-receipt.json')[0],404)
        self.assertEqual(self.req('/api/queue?episode='+quote('../etc'))[0],404)
        self.assertEqual(byte_range('bytes=-3',10),(7,9,True))
    def test_validation_and_edit(self):
        p=self.seed()
        self.assertEqual(self.req('/api/process',{})[0],400)
        self.assertEqual(self.req('/api/import',b'x',headers={'X-File-Name':'script.py'})[0],400)
        i=self.import_('../safe.srt',b'hello')
        self.assertEqual(self.d.inputs[i][0].parent,self.d.inbox)
        data={'episode':EP,'clip':CLIP,'title':'Новый заголовок','description':'Точное описание','tags':['Z','Z','S']}
        self.assertEqual(self.req('/api/edit',data)[0],200)
        self.assertEqual(json.loads((p/'YouTube.json').read_text())['tags'],['Z','S'])
        data['title']='<bad>'
        self.assertEqual(self.req('/api/edit',data)[0],400)
        (p/'upload-pending.json').write_text('{}')
        data['title']='Valid'
        self.assertEqual(self.req('/api/edit',data)[0],400)
        self.assertEqual(self.req('/api/upload',{'reviewed':True})[0],400)
    def test_rewrite_uses_whole_lines(self):
        import titles
        from studio import Cue
        p=self.seed();(p/'Short.srt').write_text('1\n00:00:00,000 --> 00:00:01,000\nЧто Что ты\n',encoding='utf-8')
        lines=[[0,2,'Что ты делаешь?']];old=titles.compose('Дандадан',[Cue(*lines[0])])
        def again(extra):
            (p/'YouTube.json').write_text(json.dumps({**old,**extra},ensure_ascii=False),encoding='utf-8')
            with patch.object(self.d.trends,'research',return_value=None):
                code,_,body=self.req('/api/rewrite',{'episode':EP,'clip':CLIP});self.assertEqual(code,200,body)
                self.assertEqual(self.wait(json.loads(body)['job'])['state'],'done')
            return json.loads((p/'YouTube.json').read_text(encoding='utf-8'))
        for extra in ({'lines':lines},{}):
            new=again(extra);self.assertTrue(new['description'].startswith('«Что ты делаешь?»'),new['description']);self.assertEqual((new['title'],new.get('lines')),(old['title'],extra.get('lines')))
        def broken(meta,*a):self.d.writer.problem='Нет связи с Claude.';return meta
        before=(p/'YouTube.json').read_text(encoding='utf-8')
        with patch.object(self.d,'author',return_value=broken),patch.object(self.d.trends,'research',return_value=None):
            job=self.wait(json.loads(self.req('/api/rewrite',{'episode':EP,'clip':CLIP})[2])['job'])
        self.assertEqual(job['state'],'failed');self.assertIn('Прежний текст сохранён',job['message']);self.assertEqual((p/'YouTube.json').read_text(encoding='utf-8'),before)
    def test_job_cleanup_and_queue(self):
        src=self.import_('test.mp4',b'video')
        sub=self.import_('test.srt',b'srt')
        def fake(src,dest,work,*args,look,event,part,**kw):
            self.assertEqual((look,event,part),('classic','',None))
            dest.mkdir()
            (dest/'queue.json').write_text(json.dumps({'privacy':'local_only','source':'internal','results':[]}))
            return 0
        with patch('episode.process',fake),patch.object(self.d,'dep',return_value={'ffmpeg':True,'ffprobe':True,'asr':False}):
            code,_,body=self.req('/api/process',{'video':src,'srt':sub,'title':'Demo','rights':True})
            self.assertEqual(code,200,body)
            job=self.wait(json.loads(body)['job'])
        self.assertEqual(job['state'],'done')
        self.assertFalse(list(self.d.inbox.iterdir()))
        queue=self.req('/api/queue?episode='+job['result']['episode'])
        self.assertEqual(json.loads(queue[2])['source'],'test.mp4')
    def test_style_settings_reach_the_editor(self):
        seen={}
        def fake(src,dest,*args,**kwargs):
            seen.update(kwargs,seconds=args[5])
            dest.mkdir()
            episode.write_json(dest/'queue.json',{'results':[]})
            return 0
        good={'title':'Demo','rights':True,'look':'zyablick','event':'Юта против Рю','part':'3','seconds':'','takes':'3'}
        with patch('episode.process',fake),patch.object(self.d,'dep',return_value={'ffmpeg':True,'ffprobe':True,'asr':False}):
            for wrong in ({'look':'other'},{'part':'0'},{'part':'x'},{'seconds':'29'},{'takes':'5'},{'takes':'x'},{'skip':'x'},{'event':'<b>'}):
                files={'video':self.import_('a.mp4',b'video'),'srt':self.import_('a.srt',b'srt')}
                self.assertEqual(self.req('/api/process',{**good,**files,**wrong})[0],400,wrong)
            code,_,body=self.req('/api/process',{**good,**files})
            self.assertEqual(code,200,body)
            self.assertEqual(self.wait(json.loads(body)['job'])['state'],'done')
        self.assertEqual([seen[k] for k in ('look','event','part','seconds','edit_style','takes')],['zyablick','Юта против Рю',3,32,'montage',3])

    def test_native_source_can_retry_after_subtitle_error(self):
        source=self.root/'untouched.mp4'
        source.write_bytes(b'native original')
        src='native-id'
        self.d.inputs[src]=(source,source.name)
        self.d.native_inputs.add(src)
        with patch('episode.process',side_effect=ValueError('Неверный SRT')),patch.object(self.d,'dep',return_value={'ffmpeg':True,'ffprobe':True,'asr':False}):
            for data in (b'\xff\xfe',b'00:00:00,000 --> 00:00:01,000\nText'):
                srt=self.import_('test.srt',data)
                code,_,body=self.req('/api/process',{'video':src,'srt':srt,'title':'Demo','rights':True})
                self.assertEqual(code,200,body)
                self.assertEqual(self.wait(json.loads(body)['job'])['state'],'failed')
                self.assertIn(src,self.d.inputs)
                self.assertFalse(list(self.d.inbox.iterdir()))
        self.assertEqual(source.read_bytes(),b'native original')

    def test_sidecar_rejected_for_copied_video(self):
        src=self.import_('copied.mp4',b'video')
        code,_,body=self.req('/api/process',{'video':src,'sidecar':True,'title':'Demo','rights':True})
        self.assertEqual(code,400)
        self.assertIn('недоступен',json.loads(body)['error'])

    def test_manual_srt_takes_priority_and_keeps_neighbor(self):
        video=self.root/'original.mp4'
        neighbor=video.with_suffix('.srt')
        video.write_bytes(b'video')
        neighbor.write_bytes(b'neighbor')
        self.d.inputs['native']=(video,video.name)
        self.d.native_inputs.add('native')
        srt=self.import_('chosen.srt',b'manually selected')
        def fake(src,dest,work,entities,subtitle,*args,**kwargs):
            self.assertEqual(subtitle.read_bytes(),b'manually selected')
            dest.mkdir()
            episode.write_json(dest/'queue.json',{'results':[]})
            return 0
        with patch('episode.process',fake),patch.object(self.d,'dep',return_value={'ffmpeg':True,'ffprobe':True,'asr':False}):
            code,_,body=self.req('/api/process',{'video':'native','srt':srt,'sidecar':True,'title':'Demo','rights':True})
            self.assertEqual(code,200)
            job=self.wait(json.loads(body)['job'])
            self.assertEqual(job['state'],'done',job)
        self.assertEqual(json.loads((self.root/job['result']['episode']/'queue.json').read_text())['subtitle_source'],'selected')
        self.assertEqual(neighbor.read_bytes(),b'neighbor')

    def test_interrupted_job(self):
        q=self.seed().parent/'queue.json';d=json.loads(q.read_text())
        d['results'][0]['state']='rendering';q.write_text(json.dumps(d))
        Desk(self.root)
        self.assertEqual(json.loads(q.read_text())['results'][0]['state'],'failed')
    def test_killed_montage_can_go_on(self):
        p=self.seed().parent;(p/'project.json').write_text('{}');self.d.sources.mkdir(exist_ok=True);(self.d.sources/(EP+'.mp4')).write_bytes(b'x')
        q=json.loads((p/'queue.json').read_text());plan=[[1,10],[20,10]]
        q['results']=[{'folder':CLIP,'state':'rendering','plan':plan},{'folder':'Short_02','state':'planned','plan':plan},{'folder':'Short_03','state':'rendering','plan':plan,'tries':2}]
        (p/'queue.json').write_text(json.dumps(q));self.d.recover()
        self.assertEqual(self.d.unfinished,EP);self.assertEqual([r['state'] for r in json.loads((p/'queue.json').read_text())['results']],['planned','planned','failed'])
        self.d.unfinished='';q['choosing']=True;(p/'queue.json').write_text(json.dumps(q));self.d.recover();self.assertEqual(self.d.unfinished,'')
    def test_marks_are_kept(self):
        p=self.seed();q=json.loads((p.parent/'queue.json').read_text());f={'motion':1,'speech':1,'power':1,'mood':'fight'};q['results'][0]['features']=f
        (p.parent/'queue.json').write_text(json.dumps(q));mark=lambda v:self.req('/api/mark',{'episode':EP,'clip':CLIP,'mark':v})[0]
        self.assertEqual((mark(1),mark(5)),(200,400));self.assertEqual(self.d.examples()[0]['features'],f)
        self.assertEqual(json.loads(self.req('/api/queue?episode='+EP)[2])['results'][0]['mark'],1)
        self.assertEqual(mark(0),200);self.assertEqual(self.d.examples(),[])
    def test_places_to_leave_out(self):
        import app
        self.assertEqual(app.spans('1:20-2:50, 22:00 – 1:00:05'),[(80,170),(1320,3605)]);self.assertEqual(app.spans(''),[])
        for bad in ('5','2:50-1:20','a-b'):
            with self.assertRaises(ValueError):app.spans(bad)
    def test_schedule_requires_review_and_preserves_date(self):
        p=self.seed()
        (p/'upload-receipt.json').write_text(json.dumps({'privacy':'private','video_id':'abcDEF12345','channel_id':CID}))
        self.d.api=object();self.d.channel={'id':CID,'snippet':{'title':'Zyablick'}}
        date=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(timespec='seconds')
        base={'episode':EP,'clip':CLIP,'date':date}
        self.assertEqual(self.req('/api/schedule',{**base,'reviewed':True})[0],400)
        self.d.can_schedule=True
        self.assertEqual(self.req('/api/schedule',base)[0],400)
        with patch('app.selected_channel',return_value=self.d.channel),patch('schedule_release.candidate',return_value={}),patch('schedule_release.set_schedule',side_effect=lambda a,b,dt:{'status':{'privacyStatus':'private','publishAt':dt}}):
            code,_,b=self.req('/api/schedule',{**base,'reviewed':True})
            self.assertEqual(code,200,b)
            self.assertEqual(self.wait(json.loads(b)['job'])['state'],'done')
        self.assertTrue((p/'publish-receipt.json').is_file())
        self.assertEqual(self.req('/api/schedule',{**base,'reviewed':True})[0],400)

class MediaEndToEnd(unittest.TestCase):
    setUp=DeskTests.setUp
    tearDown=DeskTests.tearDown
    req=DeskTests.req
    import_=DeskTests.import_
    wait=DeskTests.wait
    @unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
    def test_moments_are_chosen_before_cutting(self):
        f=Path(os.environ['ZYABICK_TEST_FIXTURE']);take=lambda:{'video':self.import_('a.mp4',(f/'source.mp4').read_bytes()),'srt':self.import_('a.srt',(f/'source.srt').read_bytes())}
        r=self.wait(json.loads(self.req('/api/process',{**take(),'title':'Demo','rights':True,'look':'zyablick','limit':1,'review':True})[2])['job'])
        self.assertEqual(r['state'],'done',r);ep=r['result']['episode'];self.assertGreaterEqual(r['result']['planned'],1)
        self.assertNotIn('notice',r['result'])
        q=json.loads(self.req('/api/queue?episode='+ep)[2]);self.assertTrue(q['choosing']);one=q['results'][0]
        self.assertEqual((one['state'],bool(one['lines'])),('planned',True));self.assertEqual(self.req(f"/preview/{ep}/{one['folder']}?key={self.d.secret}")[2][:2],b'\xff\xd8')
        self.assertEqual(self.req('/api/render',{'episode':ep,'clips':['Short_77']})[0],400)
        r=self.wait(json.loads(self.req('/api/render',{'episode':ep,'clips':[one['folder']]})[2])['job']);self.assertEqual((r['state'],r['result']['count']),('done',1),r)
        q=json.loads(self.req('/api/queue?episode='+ep)[2]);self.assertEqual([x['state'] for x in q['results']],['ready_for_review']);self.assertNotIn('choosing',q);self.assertFalse((self.root/ep/'previews').exists())
    @unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
    def test_montage_remains_available(self):
        source=Path(os.environ['ZYABICK_TEST_FIXTURE'])
        out=self.root/'montage'
        count=episode.process(source/'source.mp4',out,'Демо',srt=source/'source.srt',
                              maximum=1,width=720,takes=3,look='classic',progress=lambda _:None)
        self.assertEqual(count,1)
        queue=json.loads((out/'queue.json').read_text())
        self.assertEqual(queue['edit_style'],'montage')
        spans=queue['results'][0]['source_spans']
        self.assertEqual(len(spans),3)
        self.assertTrue(all(b[0]-a[1]>=3-1e-3 for a,b in zip(spans,spans[1:])))
        self.assertTrue(all(6.99<=b-a<=14.01 for a,b in spans))
        total=sum(b-a for a,b in spans)
        self.assertAlmostEqual(episode.media_check(out/CLIP,total,720),total,delta=.15)
        cuts=[t for span in spans for t in span]
        self.assertFalse([t for t in cuts for c in studio.read_srt(source/'source.srt') if c.start+.05<t<c.end-.05])

    def montage(self,**extra):
        demo=Path(os.environ['ZYABICK_TEST_FIXTURE'])
        body={'video':self.import_('a.mp4',(demo/'source.mp4').read_bytes()),'srt':self.import_('a.srt',(demo/'source.srt').read_bytes()),'title':'Дандадан','rights':True,'look':'zyablick','limit':2,**extra}
        with patch.object(self.d.trends,'research',return_value=None):
            code,_,b=self.req('/api/process',body);self.assertEqual(code,200,b)
            return json.loads(b)['job']
    @unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
    def test_banner_shows_once_and_only_for_a_while(self):
        ff=autocut.binary('ffmpeg');picture=self.root/'b.jpg'
        autocut.run([ff,'-v','error','-f','lavfi','-i','color=c=red:s=1600x400','-frames:v','1',str(picture)])
        self.assertEqual(self.wait(json.loads(self.req('/api/banner',{'file':self.import_('b.jpg',picture.read_bytes())})[2])['job'])['state'],'done');self.assertTrue(self.d.state()['banner']);self.assertEqual(self.req('/banner.png')[2][:4],b'\x89PNG');self.assertEqual(self.req('/banner.png',key=False)[0],403)
        source=Path(__file__).resolve().parent/'demo/source.mp4';out=self.root/'banner'
        episode.process(source,out,'Демо',srt=source.with_suffix('.srt'),maximum=1,width=360,look='zyablick',energy='soft',banner=self.d.banner,clean=True,progress=lambda _:None)
        row=json.loads((out/'queue.json').read_text(encoding='utf-8'))['results'][0];self.assertEqual(row['state'],'ready_for_review',row)
        def red(t,name='Short_Final.mp4'):
            raw=autocut.run([ff,'-v','error','-ss',str(t),'-i',str(out/'Short_01'/name),'-frames:v','1','-vf','scale=120:120','-pix_fmt','rgb24','-f','rawvideo','-'])
            return sum(raw[i]>200 and raw[i+1]<50 and raw[i+2]<50 for i in range(0,len(raw),3))
        at=row['banner']['at'];self.assertGreaterEqual(at,4)
        self.assertGreater(red(at+2.5),red(at-1)+300);self.assertLess(abs(red(at+6)-red(at-1)),300)
        # For TikTok there is the same clip without the banner, and a voice comes to both.
        clip=out/'Short_01';self.assertLess(abs(red(at+2.5,episode.CLEAN)-red(at-1)),300);self.assertAlmostEqual(episode.media_check(clip,row['seconds'],360,episode.CLEAN,360*styles.get('zyablick').height//styles.get('zyablick').width),row['seconds'],delta=.05)
        sound=lambda n:autocut.run([ff,'-v','error','-i',str(clip/n),'-map','0:a','-f','md5','-']);before=sound(episode.CLEAN);self.assertEqual(before,sound('Short_Final.mp4'))
        autocut.run([ff,'-v','error','-f','lavfi','-i','sine=300:d=4',str(self.root/'say.wav')]);episode.add_voice(clip,self.root/'say.wav')
        self.assertNotEqual(sound(episode.CLEAN),before);self.assertEqual(sound(episode.CLEAN),sound('Short_Final.mp4'));self.assertLess(abs(red(at+2.5,episode.CLEAN)-red(at-1)),300)
        episode.drop_voice(clip);self.assertEqual(sound(episode.CLEAN),sound('Short_Final.mp4'));self.assertEqual(self.d.for_place(clip,'tiktok'),(episode.CLEAN,False));self.assertEqual(self.d.for_place(clip,'instagram')[0],'Short_Final.mp4')
        (clip/episode.CLEAN).unlink();self.assertEqual(self.d.for_place(clip,'tiktok'),('Short_Final.mp4',True))
        self.d.set_banner({});self.assertFalse(self.d.state()['banner'])
    @unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
    def test_again_with_other_moments(self):
        taken=[]
        for body in ({'limit':1},{'limit':1},{'limit':1,'fresh':False}):
            name=self.wait(self.montage(**body))['result']['episode']
            taken.append(json.loads(self.req('/api/queue?episode='+name)[2])['results'][0]['source_spans'])
            self.assertEqual(self.req('/api/delete',{'episode':name})[0],200)
        both=lambda x,y:sum(max(0,min(b,d)-max(a,c)) for a,b in x for c,d in y)
        self.assertLess(both(taken[0],taken[1]),3,taken);self.assertEqual(taken[0],taken[2])
    @unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
    def test_another_version_swap_and_delete(self):
        with patch.object(self.d.trends,'research',return_value=None):
            name=self.wait(self.montage(limit=1))['result']['episode']
            queue=lambda:json.loads(self.req('/api/queue?episode='+name)[2])
            first=queue();self.assertTrue(first['remix']);self.assertGreater(first['source_bytes'],0);self.assertFalse(list(self.d.inbox.iterdir()))
            old=first['results'][0]['source_spans'];clip={'episode':name,'clip':CLIP}
            job=self.wait(json.loads(self.req('/api/remix',clip)[2])['job']);self.assertEqual(job['state'],'done',job)
        new=queue()['results'][0]
        self.assertNotEqual(new['source_spans'],old);self.assertTrue(new['previous'])
        total=sum(b-a for a,b in new['source_spans']);self.assertAlmostEqual(episode.media_check(self.root/name/CLIP,total,1080,height=1080),total,delta=.05)
        self.assertEqual(self.req('/api/swap',clip)[0],200);self.assertEqual(queue()['results'][0]['source_spans'],old)
        self.assertEqual(sorted(p.name for p in (self.root/name).iterdir() if p.is_dir()),[CLIP,CLIP+'.old'])
        when='2030-01-01T10:00:00Z';(self.root/name/CLIP/'publish-receipt.json').write_text(json.dumps({'publish_at':when}))
        self.assertEqual(self.req('/api/delete',clip)[0],200)
        self.assertFalse((self.root/name).exists());self.assertFalse(list(self.d.sources.iterdir()));self.assertEqual(self.d.taken(),[when])
    @unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
    def test_no_freeze_after_a_seek(self):
        # In a .ts file with rare key frames the picture used to stand still while the sound went on.
        ff=autocut.binary('ffmpeg');source=self.root/'a.ts';folder=self.root/'cut';folder.mkdir()
        autocut.run([ff,'-v','error','-f','lavfi','-i',"color=black:s=320x180:r=24:d=40,drawbox=c=white:t=fill:enable='gte(t,20)'",'-f','lavfi','-i',"aevalsrc='if(gte(t,20),.5*sin(2764*t),0)':d=40",
            '-c:v','libx264','-preset','ultrafast','-g','200','-sc_threshold','0','-c:a','aac',str(source)])
        (folder/'Short.ass').write_text('[Script Info]\nScriptType: v4.00+\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize\nStyle: Default,Arial,40\n[Events]\nFormat: Layer, Start, End, Style, Text\n')
        autocut.render(source,folder,[(18.5,7),(30,7)],0,1,180,180,60,True,'o.mp4')
        gray=autocut.run([ff,'-v','error','-i',str(folder/'o.mp4'),'-vf','scale=1:1:flags=area,format=gray','-f','rawvideo','-'])
        pcm=array.array('h',autocut.run([ff,'-v','error','-i',str(folder/'o.mp4'),'-ac','1','-ar','8000','-f','s16le','-']))
        self.assertEqual(len(gray),14*60)
        self.assertAlmostEqual(next(i for i,v in enumerate(gray) if v>127)/60,1.5,delta=.05)
        self.assertAlmostEqual(next(i for i,v in enumerate(pcm) if abs(v)>3000)/8000,1.5,delta=.05)
    @unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
    def test_russian_voices_and_subtitles_inside_the_file(self):
        ff,fp=autocut.binary('ffmpeg'),autocut.binary('ffprobe');signs=self.root/'signs.srt';full=self.root/'full.ass'
        signs.write_text('1\n00:00:01,000 --> 00:00:02,000\nВЫВЕСКА\n',encoding='utf-8')
        event=lambda a,b,style,text:f'Dialogue: 0,0:00:{a:05.2f},0:00:{b:05.2f},{style},,0,0,0,,{text}\n'
        full.write_text('[Script Info]\nScriptType: v4.00+\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize\nStyle: Default,Arial,40\nStyle: Signs,Arial,40\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
            +event(3,4,'Default',r'{\i1}Стой, кто{\i0}\Nидёт?')+event(3,9,'Signs','Аптека')+event(5,6,'Default',r'{\pos(10,20)}Дверь')+event(1,2,'Default','Привет.'),encoding='utf-8')
        def make(name,*languages):
            out=self.root/name;args=[]
            for i,l in enumerate(languages):args+=['-map','1:a',f'-metadata:s:a:{i}','language='+l]
            autocut.run([ff,'-v','error','-y','-f','lavfi','-i','color=s=64x64:d=10','-f','lavfi','-i','sine=d=10','-i',str(signs),'-i',str(full),'-map','0:v',*args,'-map','2','-map','3',
                '-metadata:s:s:0','language=rus','-metadata:s:s:0','title=Надписи','-metadata:s:s:1','language=rus','-c:v','libx264','-c:a','aac','-c:s','copy',str(out)]);return out
        both=make('both.mkv','jpn','rus');self.assertEqual(autocut.probe(both,fp)[2],2);self.assertIsNone(autocut.own_subtitles(both,fp,2))
        japanese=make('jp.mkv','jpn');audio=autocut.probe(japanese,fp)[2];inside=autocut.own_subtitles(japanese,fp,audio);self.assertEqual(inside,3)
        cues=studio.read_ass(autocut.run([ff,'-v','error','-i',str(japanese),'-map',f'0:{inside}','-f','ass','-']))
        self.assertEqual([(round(c.start,1),round(c.end,1),c.words) for c in cues],[(1,2,'Привет.'),(3,4,'Стой, кто идёт?')])
        old=self.root/'old.srt';old.write_bytes('1\r\n00:00:01,000 --> 00:00:02,000\r\nПривет, это я.\r\n\r\n2\r\n00:00:03,000 --> 00:00:04,000\r\nЗдравствуй.\r\n'.encode('cp1251'))
        self.assertEqual([c.words for c in studio.read_srt(old)],['Привет, это я.','Здравствуй.'])
    @unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
    def test_voice_over_and_back(self):
        with patch.object(self.d.trends,'research',return_value=None):name=self.wait(self.montage(limit=1))['result']['episode']
        q=self.root/name/CLIP;final=q/'Short_Final.mp4';clip={'episode':name,'clip':CLIP};before=final.read_bytes();ff=autocut.binary('ffmpeg')
        def sound(source,*codec):
            p=self.root/('take'+codec[-1]);autocut.run([ff,'-v','error','-y','-f','lavfi','-i',source,*codec[:-1],str(p)]);return self.import_(p.name,p.read_bytes())
        def voice(ident):return self.wait(json.loads(self.req('/api/voice',{**clip,'voice':ident})[2])['job'])
        def level(hz,at,path=final):
            pcm=array.array('h',autocut.run([ff,'-v','error','-ss',str(at),'-t','2','-i',str(path),'-af',f'bandpass=f={hz}:width_type=h:w=60','-ac','1','-ar','16000','-f','s16le','-']))
            return (sum(x*x for x in pcm)/len(pcm))**.5
        self.assertIn('не слышно',voice(sound('anullsrc=r=48000','-t','3','-c:a','libopus','.webm'))['message']);self.assertEqual(final.read_bytes(),before)
        self.assertEqual(voice(sound('sine=f=2500:d=5','-c:a','libopus','.webm'))['state'],'done')
        self.assertTrue(self.d.inspect(name)['results'][0]['voiced'])
        self.assertGreater(level(2500,2),20*max(1,level(2500,12)));self.assertAlmostEqual(level(2500,12),level(2500,12,q/episode.UNVOICED),delta=60)
        picture=lambda p:autocut.run([ff,'-v','error','-i',str(p),'-map','0:v','-c','copy','-f','md5','-'])
        self.assertEqual(picture(final),picture(q/episode.UNVOICED))
        # A new take replaces the old one instead of lying on top of it.
        self.assertEqual(voice(sound('sine=f=4000:d=5','-c:a','aac','.m4a'))['state'],'done');self.assertLess(level(2500,2),level(4000,2)/20)
        self.assertEqual(voice('')['state'],'done');self.assertEqual(final.read_bytes(),before)
        self.assertEqual(voice('')['state'],'failed');self.assertFalse(list(self.d.inbox.iterdir()))
    @unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
    def test_stop_leaves_nothing_half_made(self):
        self.assertEqual(self.req('/api/stop',{})[0],400)
        job=self.montage()
        for _ in range(400):
            if '%' in self.d.state()['jobs'][job]['message']:break
            time.sleep(.02)
        began=time.time();self.assertEqual(self.req('/api/stop',{})[0],200)
        done=self.wait(job);self.assertLess(time.time()-began,3)
        self.assertEqual((done['state'],done.get('stopped')),('failed',True),done);self.assertIn('остановлен',done['message'])
        self.assertFalse(list(self.root.glob('Episode_*')));self.assertFalse(self.d.can_stop)
        autocut.allow()
    @unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
    def test_gemini_names_the_anime_or_says_why_not(self):
        import mind
        f=Path(os.environ['ZYABICK_TEST_FIXTURE']);self.d.mind.key='x';asked=[]
        good={'anime':{'name':'Дандадан','original':'Dandadan','season':2,'episode':5,'confidence':99},'characters':[],'songs':[{'start':0,'end':60}],'moments':[{'start':130,'end':165,'score':9,'why':'смешной спор'}]}
        def ask(key,model,system,parts,schema,level='low'):
            asked.append(len(parts))
            if good and len(asked)==1:return good
            raise mind.WriterError('Лимит.')
        for name in ('Дандадан','clip'):
            with patch.object(mind,'ask',ask),patch.object(self.d.trends,'research',return_value=None):
                body={'video':self.import_('clip.mp4',(f/'source.mp4').read_bytes()),'srt':self.import_('a.srt',(f/'source.srt').read_bytes()),'title':'clip','title_auto':True,'rights':True,'look':'zyablick','limit':1,'review':True}
                r=self.wait(json.loads(self.req('/api/process',body)[2])['job']);self.assertEqual(r['state'],'done',r)
            q=json.loads(self.req('/api/queue?episode='+r['result']['episode'])[2]);self.assertEqual(q['title'],name)
            if name=='clip':self.assertIn('без Gemini. Лимит.',r['result']['notice']);break
            self.assertGreaterEqual(asked[0],3);self.assertEqual(q['songs'],[[0,60]]);self.assertIn('смешной спор',[x.get('why') for x in q['results']])
            self.assertTrue(all(a>=59 for x in q['results'] for a,_ in x['source_spans']),q['results'])
    @unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
    def test_actual_media_through_http(self):
        source=Path(os.environ['ZYABICK_TEST_FIXTURE'])
        srt_contents=(source/'source.srt').read_bytes()
        corrupt=self.import_('битый.mp4',b'not a video')
        srt=self.import_('sample.srt',srt_contents)
        code,_,b=self.req('/api/process',{'video':corrupt,'srt':srt,'title':'Тест','rights':True})
        self.assertEqual(code,200,b)
        job=self.wait(json.loads(b)['job'])
        self.assertEqual(job['state'],'failed')
        self.assertIn('Не удалось прочитать видео',job['message'])
        self.assertFalse(list(self.d.inbox.iterdir()))
        self.assertFalse(list(self.root.glob('Episode_*')))
        source_copy=self.root/'Серия 01.mp4'
        shutil.copyfile(source/'source.mp4',source_copy)
        adjacent=source_copy.with_suffix('.srt')
        adjacent.write_bytes(srt_contents)
        bridge=NativeDialog(self.d,SimpleNamespace(FileDialog=SimpleNamespace(OPEN=1)))
        bridge._window=SimpleNamespace(create_file_dialog=lambda **_: (str(source_copy),))
        picked=bridge.pick_video(self.d.secret)
        self.assertEqual(picked['sidecar'],adjacent.name)
        code,_,b=self.req('/api/process',{'video':picked['id'],'sidecar':True,'title':'Тест','rights':True,'limit':1,'seconds':40,'edit_style':'continuous'})
        self.assertEqual(code,200,b)
        job=self.wait(json.loads(b)['job'])
        self.assertEqual(job['state'],'done',job)
        self.assertEqual(job['result']['count'],1)
        queue=self.root/job['result']['episode']
        manifest=json.loads((queue/'queue.json').read_text())
        self.assertEqual(manifest['edit_style'],'continuous')
        self.assertEqual(manifest['subtitle_source'],'adjacent')
        self.assertEqual(adjacent.read_bytes(),srt_contents)
        self.assertEqual(source_copy.read_bytes(),(source/'source.mp4').read_bytes())
        spans=manifest['results'][0]['source_spans']
        self.assertEqual(len(spans),1)
        self.assertAlmostEqual(spans[0][1]-spans[0][0],40,places=3)
        p=queue/CLIP
        self.assertTrue((p/'Short_Final.mp4').stat().st_size>10000)
        self.assertTrue((p/'Short.srt').stat().st_size>50)
        self.assertTrue(json.loads((p/'YouTube.json').read_text())['title'])
        self.assertFalse((p/'Short_Pending.mp4').exists())
        self.assertAlmostEqual(episode.media_check(p,40,1080),40,delta=.15)
        url=f"/media/{job['result']['episode']}/{CLIP}"
        code,h,body=self.req(url+'/Short_Final.mp4',headers={'Range':'bytes=0-511'})
        self.assertEqual(code,206)
        with (p/'Short_Final.mp4').open('rb') as video:
            self.assertEqual(body,video.read(512))
        self.assertEqual(self.req(url+'/Short.srt')[2],(p/'Short.srt').read_bytes())
        cues=studio.read_srt(p/'Short.srt')
        self.assertTrue(all(0<=c.start<c.end<=40.15 for c in cues))
        ff=autocut.binary('ffmpeg')
        def yellow(name):
            pixels=autocut.run([ff,'-v','error','-nostdin','-ss',str(cues[0].start+.15),
                   '-i',str(p/name),'-vf','crop=1080:450:0:1470','-frames:v','1',
                   '-pix_fmt','rgb24','-c:v','rawvideo','-threads','1','-f','rawvideo','-'])
            self.assertEqual(len(pixels),1080*450*3)
            return sum(r>200 and g>155 and b<130 for r,g,b in zip(pixels[::3],pixels[1::3],pixels[2::3]))
        self.assertGreater(yellow('Short_Final.mp4'),yellow('Short_Draft.mp4')+100)
        subprocess.run([ff,'-nostdin','-v','error','-xerror','-i',str(p/'Short_Final.mp4'),'-f','null','-'],check=True)
        self.assertFalse(list(self.d.inbox.iterdir()))

if __name__=='__main__':unittest.main()
