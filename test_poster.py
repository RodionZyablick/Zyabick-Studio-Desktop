import json,shutil,subprocess,threading,time,unittest
from datetime import datetime,timedelta,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
import autocut,episode,growth,poster,test_youtube

KEY='sk_'+'z'*40
LEVELS=['PUBLIC_TO_EVERYONE','SELF_ONLY']

class Zernio(BaseHTTPRequestHandler):
    """Just enough of the service, by the types of its own library."""
    def log_message(self,*a):pass
    def out(self,value,code=200,**head):
        b=json.dumps(value,ensure_ascii=False).encode();self.send_response(code)
        for k,v in head.items():self.send_header(k.replace('_','-'),v)
        self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
    def do_GET(self):
        s=self.server;u=urlsplit(self.path);q={k:v[0] for k,v in parse_qs(u.query).items()}
        if self.headers['Authorization']!='Bearer '+KEY:return self.out({'error':'Invalid API key'},401)
        if u.path=='/accounts':return self.out({'accounts':s.accounts})
        if u.path.endswith('/creator-info'):return self.out({'privacyLevels':[{'value':x} for x in LEVELS],'postingLimits':{'interactionSettings':{'allow_comment':{'enabled':True},'allow_duet':{'enabled':False},'allow_stitch':{'enabled':True}}}})
        if u.path=='/analytics':return self.out({'hasAnalyticsAccess':s.stats,'posts':[{'latePostId':'p1','analytics':{'views':1500}},{'_id':'x','analytics':{'views':500}}] if q['page']=='1' else [],'pagination':{'pages':1}})
        if u.path=='/posts':return self.out({'posts':[p for p in s.posts.values() if p['externalId']==q['externalId']]})
        p=s.posts.get(u.path.split('/')[-1]);self.out({'post':p}) if p else self.out({'error':'post_not_found'},404)
    def do_POST(self):
        s=self.server;b=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path=='/media/presign':
            base=f'http://127.0.0.1:{s.server_address[1]}';return self.out({'uploadUrl':base+f'/put/{len(s.files)}','publicUrl':f'https://media.example/{len(s.files)}.mp4'})
        s.bodies.append(b);key=self.headers['Idempotency-Key'];old=next((p for p in s.posts.values() if p['externalId']==key),None)
        if old:return self.out({'post':old})
        if s.snake and 'privacyLevel' in b.get('tiktokSettings',{}):return self.out({'error':'tiktokSettings.privacy_level is required'},400)
        if s.refuse:return self.out({'error':s.refuse[1]},s.refuse[0])
        n=f'p{len(s.posts)+1}';s.posts[n]={'_id':n,'externalId':key,'status':'scheduled','platforms':[{'platform':b['platforms'][0]['platform'],'status':'pending'}]}
        if s.lose:s.lose-=1;return self.out({'error':'x'},502)
        self.out({'post':s.posts[n]},201)
    def do_PUT(self):
        self.server.files.append(self.rfile.read(int(self.headers['Content-Length'])));self.out({})
    def do_DELETE(self):
        gone=self.server.posts.pop(self.path.split('/')[-1],None);self.out({}) if gone else self.out({'error':'no'},404)

class Posting(unittest.TestCase):
    connect,browser,episode_,job=(getattr(test_youtube.YouTube,k) for k in ('connect','browser','episode','job'))
    def setUp(self):
        test_youtube.YouTube.setUp(self)
        self.z=z=ThreadingHTTPServer(('127.0.0.1',0),Zernio);z.posts,z.files,z.bodies={},[],[];z.snake,z.refuse,z.lose,z.stats=False,None,0,True
        z.accounts=[{'_id':'a1','platform':'tiktok','username':'one','isActive':True},{'_id':'a2','platform':'instagram','username':'reels','isActive':True},{'_id':'a3','platform':'youtube','username':'tube','isActive':True}]
        threading.Thread(target=z.serve_forever,daemon=True).start();self.addCleanup(z.server_close);self.addCleanup(z.shutdown)
        for k,v in dict(API=f'http://127.0.0.1:{z.server_address[1]}',PAUSE=.01).items():
            p=patch.object(poster,k,v);p.start();self.addCleanup(p.stop)
    def clips(self,count=4):
        d=self.episode_(count);q=json.loads((d/'queue.json').read_text());q.update(title='Дандадан',source_id='src')
        for n,x in enumerate(q['results'],1):x.update(rank=n,source_spans=[[n*60,n*60+30]])
        (d/'queue.json').write_text(json.dumps(q));return d
    def ready(self,**more):
        self.desk.configure({'synthetic':False,'each':1,'ahead':3});self.desk.zernio({'key':KEY})
        one,two=self.desk.settings['accounts'];self.desk.tune({'id':one['id'],'privacy':'PUBLIC_TO_EVERYONE','comment':True,'duet':True});return one['id'],two['id']
    def go(self,**more):
        items=[{k:x[k] for k in ('account','episode','clip','when')} for x in self.desk.share()['timetable']]
        return self.job(self.desk.spread_out({'seen':True,'items':items,**more}))
    def handed(self,state):return [x for x in self.desk.handed() if x.get('state')==state]

    def test_accounts_join_by_themselves(self):
        self.desk.add_account({'place':'tiktok','name':'ONE','theme':'mood:fight'})
        with self.assertRaisesRegex(ValueError,'не принял ключ'):self.desk.zernio({'key':'x'*30})
        self.assertFalse(self.desk.state()['zernio']);self.desk.zernio({'key':KEY});one,two=self.desk.settings['accounts']
        self.assertEqual((one['theme'],one['link'],one['levels'],one['may'],two['name'],two['place']),('mood:fight','a1',LEVELS,['comment','stitch'],'reels','instagram'))
        self.assertEqual((self.desk.holds(one),self.desk.holds(two)),('Выбери, кто увидит ролики.',''))
        for bad in ({'privacy':'X'},{'rate':-1},{'ad':1},{'rate':'3'}):self.assertRaises(ValueError,self.desk.tune,{'id':one['id'],**bad})
        self.desk.tune({'id':one['id'],'privacy':'SELF_ONLY','duet':True,'comment':True});self.assertEqual(self.desk.settings['accounts'][0]['tik'],{'privacy':'SELF_ONLY','comment':True,'duet':False,'stitch':False})
        # What the author chose stays, a lost sign-in is seen, a key never shows.
        self.z.accounts[0]['needsReconnection']=True;self.z.accounts.pop(1);self.job(self.desk.sync({}));one,two=self.desk.settings['accounts']
        self.assertEqual((one['tik']['privacy'],'link' in two),('SELF_ONLY',False));self.assertIn('слетел',self.desk.holds(one));self.assertNotIn(KEY,json.dumps(self.desk.state()))
        self.assertEqual((self.desk.root/'.zernio.json').stat().st_mode&0o777,0o600);self.desk.zernio({});self.assertFalse((self.desk.root/'.zernio.json').exists())
    def test_timetable_goes_out_once(self):
        d=self.clips(4);(d/'Short_01/Short_Clean.mp4').write_bytes(b'clean');one,two=self.ready();table=self.desk.share()['timetable']
        tik=[x for x in table if x['account']==one];self.assertTrue(2<=len(tik)<=3);self.assertEqual((tik[0]['clip'],tik[0]['file'],len({x['clip'] for x in tik})),('Short_01','Short_Clean.mp4',len(tik)));self.assertEqual(len({x['when'] for x in table}),len(table))
        with self.assertRaisesRegex(ValueError,'посмотри'):self.desk.spread_out({'items':table})
        got=self.go();self.assertEqual((got['result']['spread'],len(self.handed('scheduled'))),(len(table),len(table)))
        first=next(b for b in self.z.bodies if b['platforms'][0]=={'platform':'tiktok','accountId':'a1'});t=first['tiktokSettings']
        self.assertEqual((t['privacyLevel'],t['allowComment'],t['allowDuet'],t['commercialContentType'],t['expressConsentGiven']),('PUBLIC_TO_EVERYONE',True,False,'none',True));self.assertIn('T1',first['content'])
        self.assertIn(b'clean',self.z.files);insta=next(b for b in self.z.bodies if b['platforms'][0]['platform']=='instagram');self.assertNotIn('tiktokSettings',insta);self.assertNotIn('platformSpecificData',insta['platforms'][0])
        s=self.desk.share();self.assertEqual(len(s['waiting']),len(table));self.assertFalse({(x['account'],x['clip']) for x in s['timetable']}&{(x['account'],x['clip']) for x in table})
        with self.assertRaisesRegex(ValueError,'уже есть'):self.desk.spread_out({'seen':True,'items':table})
        with self.assertRaisesRegex(ValueError,'расписании'):self.desk.drop_account({'id':one})
        # Taken off the timetable here means taken off there.
        x=self.handed('scheduled')[0];self.desk.hand({**{k:x[k] for k in ('account','episode','clip')},'what':'undo'});self.assertNotIn(x['post'],self.z.posts)
    def test_what_became_of_them(self):
        self.clips(4);self.ready();self.go();told=[];self.desk.notify=told.append;a,b,c,*_=self.handed('scheduled');past=(datetime.now(timezone.utc)-timedelta(minutes=5)).strftime('%Y-%m-%dT%H:%M:%SZ')
        for x in (a,b,c):self.desk.note_handed({**x,'when':past})
        self.z.posts[a['post']]['platforms'][0].update(status='published',platformPostUrl='https://t.example/1');self.z.posts[b['post']]['platforms'][0].update(status='failed',errorMessage='spam');del self.z.posts[c['post']]
        self.desk.check_uploads();self.assertEqual((self.handed('published')[0]['url'],self.handed('failed')[0]['text'],len(told)),('https://t.example/1','spam',1));self.assertFalse(any(x['key']==c['key'] for x in self.desk.handed()))
        ref=lambda x:{**{k:x[k] for k in ('account','episode','clip')},'what':'undo'}
        with self.assertRaisesRegex(ValueError,'уже вышел'):self.desk.hand(ref(a))
        self.desk.hand(ref(b));self.assertFalse(self.handed('failed'));self.desk.check_uploads();self.assertEqual(len(told),1)
        self.assertEqual(set(self.desk.views()['accounts'].values()),{2000});self.z.stats=False;self.desk.look_at_views();self.assertIn('тариф',self.desk.share()['views_problem'])
    def test_troubles(self):
        self.clips(3);self.ready();self.z.snake=True;self.assertNotIn('notice',self.go()['result']);self.assertIn('privacy_level',next(b for b in self.z.bodies if 'privacy_level' in b.get('tiktokSettings',{}))['tiktokSettings'])
        for x in self.desk.handed():self.desk.hand({**{k:x[k] for k in ('account','episode','clip')},'what':'undo'})
        # A lost answer: the same key finds the same post, nothing comes out twice.
        self.z.snake=False;self.z.lose=1;before=len(self.z.posts);got=self.go();self.assertEqual(len(self.z.posts)-before,got['result']['spread'])
        for x in self.desk.handed():self.desk.hand({**{k:x[k] for k in ('account','episode','clip')},'what':'undo'})
        self.z.refuse=(500,'x');got=self.go();self.assertEqual((got['state'],len(self.handed('sending'))),('failed',1));self.z.refuse=None
        self.desk.note_handed({**self.handed('sending')[0],'at':(datetime.now().astimezone()-timedelta(minutes=11)).isoformat()});self.desk.check_uploads();self.assertEqual(self.desk.handed(),[])
        self.z.refuse=(402,'2 accounts');got=self.go();self.assertIn('оплату',got['message']);self.assertEqual(self.desk.handed(),[])
    def test_ads_stay_apart(self):
        d=self.clips(2);subprocess.run([autocut.binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc=s=540x540:d=12:r=30','-f','lavfi','-i','sine=d=12','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-c:a','aac','-shortest',str(d/'Short_01/Short_Final.mp4')],check=True)
        shutil.copyfile(d/'Short_01/Short_Final.mp4',d/'Short_02/Short_Final.mp4');one,two=self.ready()
        for i in (one,two):self.desk.tune({'id':i,'ad':True,'rate':.3})
        cards={a['id']:a for a in self.desk.share()['accounts']};self.assertIn('программам',cards[one]['holds']);self.assertIn('баннер',cards[two]['holds'])
        picture=self.root/'ad.png';subprocess.run([autocut.binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i','color=red:s=400x120','-frames:v','1',str(picture)],check=True)
        with open(picture,'rb') as f:key=self.desk.import_file(f,picture.stat().st_size,'ad.png')
        self.job(self.desk.set_banner({'ad':True,'file':key}));self.assertTrue(self.desk.ad.is_file());self.assertFalse(self.desk.banner.is_file())
        s=self.desk.share();card=next(a for a in s['accounts'] if a['id']==one);self.assertFalse(card['clips'][0]['ad']);self.assertTrue(all(x['account']==two for x in s['timetable']));before=(d/'Short_01/Short_Final.mp4').read_bytes()
        got=self.job(self.desk.make_ad({'episode':d.name,'clip':'Short_01'}));self.assertEqual(got['state'],'done',got);self.assertTrue(self.desk.has_ad({'episode':d.name,'clip':'Short_01'}));self.assertEqual((d/'Short_01/Short_Final.mp4').read_bytes(),before)
        place=autocut.run([autocut.binary('ffmpeg'),'-v','error','-ss','6','-i',str(d/'Short_01/Short_Ad.mp4'),'-frames:v','1','-vf','scale=54:54','-f','rawvideo','-pix_fmt','rgb24','-']);red=lambda raw:sum(raw[i]>200 and raw[i+1]<60 and raw[i+2]<60 for i in range(0,len(raw),3))
        plain=autocut.run([autocut.binary('ffmpeg'),'-v','error','-ss','6','-i',str(d/'Short_01/Short_Final.mp4'),'-frames:v','1','-vf','scale=54:54','-f','rawvideo','-pix_fmt','rgb24','-']);self.assertGreater(red(place),red(plain)+50)
        self.assertEqual(self.go()['state'],'done');b=self.z.bodies[0];self.assertTrue(b['content'].startswith('Реклама\n'));self.assertEqual(b['platforms'][0]['platformSpecificData'],{'isPaidPartnership':True});self.assertFalse(any('tiktokSettings' in x for x in self.z.bodies))
        self.desk.look_at_views();self.assertEqual({a['money'] for a in self.desk.share()['accounts']},{.6})

class Learning(unittest.TestCase):
    connect,browser,job=(getattr(test_youtube.YouTube,k) for k in ('connect','browser','job'));setUp=test_youtube.YouTube.setUp
    def test_channel_teaches_gemini(self):
        now=datetime(2026,12,30,tzinfo=timezone.utc);v=lambda i,n,days=5:{'id':i,'title':f'{i} #аниме','views':n,'at':(now-timedelta(days=days)).isoformat()}
        good,bad=growth.reactions([v('A',9000),v('B',100),v('C',1000),v('D',9999,1)],1000,[{'video_id':'A','text':'Кто ты такой?'}],now)
        self.assertEqual((len(good),len(bad)),(1,1));self.assertIn('Кто ты такой?',good[0]);self.assertIn('«B»',bad[0]);self.assertEqual(growth.reactions([],0,[]),([],[]))
    def test_channel_is_read_once_a_day(self):
        seen=[];self.desk.study=lambda report:seen.append(1);say=lambda x:None;self.desk.keep_up(say);self.assertEqual(seen,[]);self.connect();self.desk.keep_up(say);self.assertEqual(len(seen),1)
        (self.desk.root/'.growth.json').write_text(json.dumps({'at':datetime.now().astimezone().isoformat()}));self.desk.keep_up(say);self.assertEqual(len(seen),1)
        (self.desk.root/'.growth.json').unlink();self.desk.study=lambda report:1/0;self.desk.keep_up(say)

if __name__=='__main__':unittest.main()
