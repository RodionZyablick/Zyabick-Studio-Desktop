import json,tempfile,threading,time,unittest
from datetime import datetime,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
from urllib.request import urlopen
import app,youtube

class Google(BaseHTTPRequestHandler):
    """Just enough of Google for sign-in and resumable upload."""
    def log_message(self,*a):pass
    def reply(self,code,body=b'',**headers):
        self.send_response(code)
        for k,v in headers.items():self.send_header(k,v)
        self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    def do_GET(self):
        if self.path.startswith('/videos'):
            ids=parse_qs(urlsplit(self.path).query)['id'][0].split(',')
            return self.reply(200,json.dumps({'items':[{'id':i,**self.server.shown[i]} for i in ids if i in self.server.shown]}).encode())
        if 'brandingSettings' in self.path:return self.reply(200,json.dumps({'items':[{'brandingSettings':{'channel':self.server.branding}}]}).encode())
        self.reply(200,json.dumps({'items':[{'id':'UC'+'a'*22,'snippet':{'title':'Zyablick'}}]}).encode())
    def do_PUT_channel(self,raw):
        s=self.server;new=json.loads(raw)['brandingSettings']['channel'];s.sent=new
        s.branding={'title':s.branding['title'],'defaultLanguage':'en',**new,**({'country':'RU'} if s.stubborn else {})}
        if s.forgetful:s.branding.pop('description',None)
        self.reply(200,b'{}')
    def do_POST(self):
        s=self.server;raw=self.rfile.read(int(self.headers['Content-Length']))
        if self.path=='/token':
            q={k:v[0] for k,v in parse_qs(raw.decode()).items()};s.tokens.append(q)
            if s.expired:return self.reply(400,b'{"error":"invalid_grant"}')
            return self.reply(200,json.dumps({'access_token':'AT','expires_in':3600,'refresh_token':'RT','scope':youtube.SCOPES}).encode())
        if self.path=='/revoke':return self.reply(200)
        if s.refuse:return self.reply(403,json.dumps({'error':{'errors':[{'reason':s.refuse}]}}).encode())
        s.metas.append(json.loads(raw));s.data=b'';self.reply(200,Location=f'http://127.0.0.1:{s.server_address[1]}/session')
    def do_PUT(self):
        s=self.server;raw=self.rfile.read(int(self.headers['Content-Length']))
        if self.path.startswith('/channels'):return self.do_PUT_channel(raw)
        if self.path.startswith('/videos'):
            s.updates.append(json.loads(raw));return self.reply(200,json.dumps(s.updates[-1]).encode())
        span,size=self.headers['Content-Range'][6:].split('/')
        if s.breaks and raw:
            s.breaks-=1
            if s.keep_half:s.data+=raw[:262144]
            return self.reply(503)
        if s.dead:return self.reply(503)
        if raw:
            assert int(span.split('-')[0])==len(s.data),'offset'
            s.data+=raw
        if len(s.data)==int(size):
            st=s.metas[-1]['status'];s.videos.append(s.data)
            return self.reply(200,json.dumps({'id':f'video{len(s.videos):06d}','status':{'privacyStatus':st['privacyStatus']}}).encode())
        self.reply(308,**({'Range':f'bytes=0-{len(s.data)-1}'} if s.data else {}))

class YouTube(unittest.TestCase):
    def setUp(self):
        self.g=g=ThreadingHTTPServer(('127.0.0.1',0),Google)
        g.tokens,g.metas,g.videos,g.data,g.breaks,g.keep_half,g.dead,g.expired,g.refuse=[],[],[],b'',0,False,False,False,''
        g.shown,g.updates={},[];g.stubborn=g.forgetful=False;g.sent=None;g.branding={'title':'Z','description':'О канале','keywords':'аниме','country':'RU','unsubscribedTrailer':'v1'}
        threading.Thread(target=g.serve_forever,daemon=True).start()
        self.addCleanup(g.server_close);self.addCleanup(g.shutdown)
        base=f'http://127.0.0.1:{g.server_address[1]}'
        for k,v in dict(TOKEN=base+'/token',REVOKE=base+'/revoke',API=base,UPLOAD=base+'/upload').items():
            p=patch.object(youtube,k,v);p.start();self.addCleanup(p.stop)
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        self.client=self.root/'client.json';self.client.write_text(json.dumps({'installed':{'client_id':'CI','client_secret':'CS'}}))
        self.desk=app.Desk(self.root/'data');self.waited=[];self.desk.pause=self.waited.append
    def test_country_goes_and_the_rest_stays(self):
        self.assertRaisesRegex(ValueError,'подключи канал',self.desk.hide_country,{});self.connect();old=dict(self.g.branding);run=lambda:self.job(self.desk.hide_country({}))
        self.assertTrue(run()['result']['hidden']);self.assertEqual(self.g.branding,{'title':'Z','description':'О канале','keywords':'аниме','unsubscribedTrailer':'v1','defaultLanguage':'ru'})
        self.assertNotIn('title',self.g.sent);self.assertEqual(json.loads((self.desk.root/'.channel-backup.json').read_text()),old)
        self.g.sent=None;self.assertFalse(run()['result']['hidden']);self.assertIsNone(self.g.sent)
        self.g.branding={**old,'defaultLanguage':'uk'};self.g.stubborn=True;self.assertIn('не убрал страну',run()['message']);self.assertEqual(self.g.sent['defaultLanguage'],'uk')
        self.g.forgetful=True;self.assertIn('описание',run()['message'])
        self.desk.account.data['manage']=False;self.assertRaisesRegex(ValueError,'заново',self.desk.hide_country,{})
    def browser(self,url,**change):
        q={k:v[0] for k,v in parse_qs(urlsplit(url).query).items()};self.asked=q
        answer={'state':q['state'],'code':'CODE',**change}
        threading.Thread(target=lambda:urlopen(q['redirect_uri']+'/?'+'&'.join(f'{k}={v}' for k,v in answer.items()),timeout=5).read(),daemon=True).start()
    def connect(self):self.desk.account.connect(self.client,self.browser)
    def episode(self,count=3,privacy='local_only'):
        d=self.desk.root/'Episode_20261224_120000_abc123';rows=[]
        for i in range(1,count+1):
            f=d/f'Short_{i:02d}';f.mkdir(parents=True)
            (f/'Short_Final.mp4').write_bytes(bytes([i])*700000)
            (f/'YouTube.json').write_text(json.dumps({'title':f'T{i}','description':'D','tags':['a']}))
            rows.append({'folder':f.name,'state':'ready_for_review'})
        (d/'queue.json').write_text(json.dumps({'privacy':privacy,'results':rows}));return d
    def job(self,j):
        for _ in range(400):
            s=self.desk.state()['jobs'][j]
            if s['state']!='running':return s
            time.sleep(.02)
        self.fail('timeout')

    def test_sign_in_is_kept_and_forgotten(self):
        self.connect()
        self.assertEqual(self.asked['code_challenge_method'],'S256')
        self.assertTrue(self.asked['redirect_uri'].startswith('http://127.0.0.1:'))
        self.assertTrue(self.g.tokens[0]['code_verifier'])
        again=youtube.Account(self.desk.root/'.youtube.json')
        self.assertEqual((again.channel['title'],again.token()),('Zyablick','AT'))
        self.assertNotIn('RT',json.dumps(self.desk.state()));self.assertNotIn('CS',json.dumps(self.desk.state()))
        again.disconnect();self.assertFalse((self.desk.root/'.youtube.json').exists())
    def test_foreign_answer_is_ignored(self):
        def attacker(url):self.browser(url,state='wrong')
        with self.assertRaisesRegex(ValueError,'Время входа'):self.desk.account.connect(self.client,attacker,timeout=1)
        self.assertIsNone(self.desk.account.channel)
    def test_wrong_client_file(self):
        self.client.write_text('{"web":{}}')
        with self.assertRaisesRegex(ValueError,'Desktop app'):self.desk.account.connect(self.client,self.browser)
    def test_schedule_uses_free_slots_and_sends_once(self):
        self.connect();d=self.episode()
        self.desk.configure({'mode':'schedule','times':['20:00','9:30'],'kids':False,'synthetic':False})
        result=self.job(self.desk.publish({'episode':d.name,'clips':['Short_01']}))
        self.assertEqual(result['state'],'done',result)
        self.assertEqual(self.job(self.desk.publish({'episode':d.name}))['result']['published'],2)
        plan=[m['status']['publishAt'] for m in self.g.metas]
        self.assertEqual(len(set(plan)),3);self.assertEqual(plan,sorted(plan))
        self.assertTrue(all(m['status']['privacyStatus']=='private' for m in self.g.metas))
        self.assertEqual([v[0] for v in self.g.videos],[1,2,3])
        self.assertIn('Нет новых',self.job(self.desk.publish({'episode':d.name}))['message'])
        self.assertEqual(self.desk.inspect(d.name)['results'][0]['schedule']['publish_at'],plan[0])
    def test_first_clip_is_checked_before_the_rest(self):
        self.connect();self.desk.configure({'kids':False,'synthetic':False});d=self.episode(4)
        queue=json.loads((d/'queue.json').read_text());queue['title']='Тайтл'
        for r,n in zip(queue['results'],(3,4,1,2)):r['rank']=n
        (d/'queue.json').write_text(json.dumps(queue))
        shut={'uploadStatus':'processed','privacyStatus':'private','publishAt':'2099-01-01T10:00:00Z'}
        self.g.shown={'video000001':{'status':shut,'contentDetails':{'regionRestriction':{'allowed':[]}}}}
        with self.assertRaisesRegex(ValueError,'остальные 3 не отправлены'):self.desk.send(d,None,lambda m:None)
        self.assertEqual(self.waited,[30]);self.assertEqual([v[0] for v in self.g.videos],[3]);self.assertEqual(len(self.g.updates),1)
        self.assertEqual(self.desk.fates(),{app.titles._key('Тайтл'):{'ok':[],'blocked':['video000001']}})
        # A good title is not kept waiting, and the strongest clips go first.
        (self.desk.root/'.fates.json').write_text(json.dumps({app.titles._key('Тайтл'):{'ok':['x'],'blocked':[]}}));self.waited.clear()
        self.assertEqual(self.desk.send(d,None,lambda m:None),3);self.assertEqual(self.waited,[]);self.assertEqual([v[0] for v in self.g.videos],[3,4,1,2])
    def test_auto_publishes_after_montage_and_survives_errors(self):
        self.connect();d=self.episode(1)
        self.desk.configure({'auto':True,'mode':'now','kids':False,'synthetic':False})
        self.g.refuse='quotaExceeded'
        self.assertIn('лимит',self.desk.after(d,lambda m:None)['notice'])
        self.assertFalse((d/'Short_01/upload-pending.json').exists())
        self.g.refuse=''
        self.assertEqual(self.desk.after(d,lambda m:None)['published'],1)
        self.assertEqual(self.g.metas[-1]['status']['privacyStatus'],'public')
    def test_nothing_is_sent_without_choice_or_for_demo(self):
        self.connect();d=self.episode(1,'demo_only')
        with self.assertRaises(ValueError):self.desk.configure({'auto':True})
        self.desk.configure({'kids':False,'synthetic':False})
        self.assertEqual(self.job(self.desk.publish({'episode':d.name}))['state'],'failed')
        self.assertEqual(self.desk.after(d,lambda m:None),{'saved':0});self.assertFalse(self.g.metas)
    def test_resumes_after_break(self):
        self.connect();video=self.root/'v.mp4';video.write_bytes(bytes(range(256))*4096)
        self.g.breaks,self.g.keep_half=1,True
        with patch.object(youtube,'CHUNK',524288):
            self.assertEqual(self.desk.account.upload(video,{'title':'T','description':'','tags':[]},'private',pause=lambda s:None)[1],'private')
        self.assertEqual(self.g.videos,[video.read_bytes()])
    def test_unknown_outcome_blocks_repeat(self):
        self.connect();d=self.episode(1);self.desk.configure({'mode':'now','kids':False,'synthetic':False});self.g.dead=True
        with patch.object(youtube.time,'sleep',lambda s:None),patch.object(youtube.Account.upload,'__defaults__',youtube.Account.upload.__defaults__[:-1]+(lambda s:None,)):
            with self.assertRaises(youtube.Unknown):self.desk.send(d,None,lambda m:None)
        self.assertTrue((d/'Short_01/upload-pending.json').exists())
        with self.assertRaisesRegex(ValueError,'Нет новых'):self.desk.send(d,None,lambda m:None)
    def test_blocked_clip_leaves_the_schedule(self):
        self.connect();d=self.episode(4);self.desk.configure({'kids':False,'synthetic':False});self.desk.send(d,None,lambda m:None)
        told=[];self.desk.notify=told.append
        def video(n,**more):return {'status':{'uploadStatus':'processed','privacyStatus':'private','publishAt':self.g.metas[n-1]['status']['publishAt'],'license':'youtube','selfDeclaredMadeForKids':False,**more.pop('status',{})},'contentDetails':more}
        self.g.shown={'video000001':video(1),'video000002':video(2,regionRestriction={'blocked':['JP','US']}),'video000003':video(3,regionRestriction={'allowed':[]})}
        self.g.shown['video000004']=video(4,status={'uploadStatus':'rejected','rejectionReason':'copyright'})
        self.desk.account.data['manage']=False
        self.assertEqual(self.desk.check_uploads()[0],4);self.assertFalse(self.g.updates);self.assertIn('подключи канал заново',told[-1])
        self.desk.account.data['manage']=True;told.clear()
        self.assertEqual(len(self.desk.check_uploads()[1]),2)
        self.assertEqual([u['id'] for u in self.g.updates],['video000003','video000004'])
        self.assertEqual(self.g.updates[0]['status'],{'license':'youtube','selfDeclaredMadeForKids':False,'privacyStatus':'private'})
        rows=self.desk.inspect(d.name)['results']
        self.assertEqual([r['check']['state'] for r in rows],['ok','limited','blocked','blocked']);self.assertEqual(['schedule' in r for r in rows],[True,True,False,False])
        self.assertIn('Снят с расписания',rows[3]['check']['text']);self.assertIn('авторских прав',rows[3]['check']['text'])
        # What is known is not repeated, and a clip already taken off is left alone.
        self.assertEqual(self.desk.check_uploads(),(2,[]));self.assertEqual(len(self.g.updates),2)
        self.assertEqual(self.job(self.desk.check_now({}))['result'],{'checked':2,'problems':0})
    def test_expired_sign_in(self):
        self.connect();self.g.expired=True;self.desk.account.until=0
        with self.assertRaisesRegex(ValueError,'заново'):self.desk.account.token()
    def test_slots_and_times(self):
        now=datetime(2026,12,24,15,45,tzinfo=timezone.utc)
        self.assertEqual(youtube.slots(3,['12:00','16:00','20:00'],['2026-12-24T20:00:00Z'],now),
            ['2026-12-25T12:00:00Z','2026-12-25T16:00:00Z','2026-12-25T20:00:00Z'])
        self.assertEqual(youtube.times(['9:05','20:00','9:05']),['09:05','20:00'])
        for bad in ([],['25:00'],['12']):
            with self.assertRaises(ValueError):youtube.times(bad)

if __name__=='__main__':unittest.main()
