"""Gemini, the taste of the author, songs and hidden joins. No network, no real keys."""
import json,random,tempfile,threading,unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
import autocut,mind,taste,titles
from episode import Window
from studio import Cue

KEY='AIza-test-0123456789abcdef'
CUES=[Cue(10,12,'Окарун, беги отсюда!'),Cue(13,15,'Кто ты такой?')]
SEEN={'anime':{'name':'Дандадан','original':'Dandadan','season':2,'episode':0,'confidence':95},'characters':['Окарун','<b>Момо</b>'],
      'songs':[{'start':60,'end':150},{'start':0,'end':900}],
      'moments':[{'start':200,'end':240,'score':99,'why':'спор'},{'start':'x','end':5,'score':1,'why':''},{'start':300,'end':290,'score':5,'why':''},{'start':500,'end':540,'score':4,'why':'<i>бой</i>'}]}
def text(n):return {'number':n,'titles':[f'Он точно знает секрет {n}?'],'scene':'Окаруну велят бежать.','question':'А ты бы остался?','tags':['Окарун'],'hashtags':['дандадан']}

class Fake(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def out(self,value,code=200):
        b=json.dumps(value,ensure_ascii=False).encode();self.send_response(code);self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
    def good(self):
        if self.headers['x-goog-api-key']==KEY:return True
        self.out({'error':{'code':400,'status':'INVALID_ARGUMENT','message':'API key not valid. Please pass a valid API key.'}},400)
    def do_GET(self):
        if self.good():self.out({'models':[{'name':'models/'+m,'supportedGenerationMethods':['generateContent']} for m in self.server.models]})
    def do_POST(self):
        s=self.server;q=json.loads(self.rfile.read(int(self.headers['Content-Length'])));s.seen.append((self.path,q))
        if not self.good():return
        step=s.script.pop(0)
        if isinstance(step,tuple):return self.out(*step)
        self.out({'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'думаю','thought':True},{'text':json.dumps(step,ensure_ascii=False)}]}}]})

class Gemini(unittest.TestCase):
    def setUp(self):
        s=self.s=ThreadingHTTPServer(('127.0.0.1',0),Fake);s.seen=[];s.script=[];s.models=['gemini-3.6-flash','gemini-helium','other']
        threading.Thread(target=s.serve_forever,daemon=True).start();self.addCleanup(s.server_close);self.addCleanup(s.shutdown)
        for k,v in (('API',f'http://127.0.0.1:{s.server_address[1]}'),('PAUSE',.01)):
            p=patch.object(mind,k,v);p.start();self.addCleanup(p.stop)
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.dir=t.name
        self.m=mind.Mind(self.dir);self.m.connect(KEY)
    def watch(self):
        with patch.object(mind,'sheets',return_value=[(b'\xff\xd8x\xff\xd9',[4,12])]):
            return self.m.watch('x',0,1400,CUES,'Dandadan S2.mkv','Dandadan',['смешно'],[],['МНОГО?!'])
    def test_key(self):
        again=mind.Mind(self.dir);self.assertEqual((again.key,again.model),(KEY,'gemini-helium'));self.assertEqual((Path(self.dir)/'.gemini.json').stat().st_mode&0o777,0o600)
        with self.assertRaisesRegex(ValueError,'не похоже'):self.m.connect('x')
        with self.assertRaisesRegex(ValueError,'не принял'):self.m.connect(KEY+'x')
        self.s.models=['other']
        with self.assertRaisesRegex(ValueError,'подходящей модели'):self.m.connect(KEY)
        self.assertEqual(self.m.key,KEY);self.m.disconnect();self.assertEqual(mind.Mind(self.dir).key,'')
    def test_episode_is_checked(self):
        self.s.script=[SEEN];found=self.watch();path,q=self.s.seen[0]
        self.assertEqual(path,'/models/gemini-helium:generateContent');sent=json.dumps(q,ensure_ascii=False)
        for x in ('Кто ты такой?','Dandadan S2.mkv','inlineData','смешно','МНОГО?!'):self.assertIn(x,sent)
        self.assertEqual((found['name'],found['season'],found['episode'],found['sure']),('Дандадан',2,None,True))
        self.assertEqual(found['songs'],[(60.,150.)]);self.assertEqual([(m['score'],m['why']) for m in found['moments']],[(10.,'спор'),(4.,'iбой/i')])
        self.assertNotIn('<',json.dumps(found))
    def test_trouble_never_stops_a_montage(self):
        for answer,words in ((({'error':{'message':'quota','status':'RESOURCE_EXHAUSTED','details':[{'retryDelay':'3600s'}]}},429),'лимит'),
                             (({'candidates':[{'finishReason':'MAX_TOKENS'}]},200),'не дописал'),(({'promptFeedback':{'blockReason':'SAFETY'}},200),'отказался'),([],'непонятный')):
            self.s.script=[answer];self.assertIsNone(self.watch());self.assertIn(words,self.m.problem)
        self.s.script=[({'error':{'message':'busy'}},503),SEEN];self.assertTrue(self.watch());self.assertEqual(self.m.problem,'')
    def test_texts_of_many_clips_take_few_requests(self):
        write=self.m.session();write.prepare({n:CUES for n in range(1,11)})
        self.s.script=[{'clips':[text(n) for n in range(1,9)]},{'clips':[text(9),text(10)]}]
        made=[write(titles.compose('Дандадан',CUES,n),'Дандадан',CUES,n) for n in range(1,11)]
        self.assertEqual(len(self.s.seen),2);self.assertEqual(len({m['title'] for m in made}),10)
        self.assertTrue(all(m['written_by']=='gemini-helium' and 'Окаруну велят' in m['description'] for m in made))
        self.s.script=[({'error':{'message':'quota','details':[{'retryDelay':'3600s'}]}},429)];write=self.m.session();plain=titles.compose('Дандадан',CUES)
        for n in (1,2):self.assertEqual(write(dict(plain),'Дандадан',CUES,n)['title'],plain['title'])
        self.assertEqual(len(self.s.seen),3)

def noise(n,middle=-28,spread=5):
    v,out=middle,[]
    for _ in range(n):v+=.35*(middle-v)+random.gauss(0,spread);out.append(v)
    return out

class Songs(unittest.TestCase):
    def test_the_same_song_in_two_episodes(self):
        random.seed(4);song=noise(180,-20,3)
        def one(at):
            x=noise(2800);x[at*2:at*2+180]=[y+random.gauss(0,.6) for y in song];return x
        found=autocut.same_sound(one(60),one(200));self.assertEqual(len(found),1)
        self.assertAlmostEqual(found[0][0],60,delta=8);self.assertAlmostEqual(found[0][1],150,delta=8)
        self.assertEqual(autocut.same_sound(noise(2800),noise(2800)),[])
    def test_loud_ninety_seconds_near_an_end(self):
        random.seed(4);x=noise(2800);x[120:300]=noise(180,-16,1.5)
        (a,b),=autocut.music(x,(),1400);self.assertAlmostEqual(a,60,delta=4);self.assertAlmostEqual(b,150,delta=5)
        self.assertEqual(autocut.music(noise(2800),(),1400),[]);self.assertEqual(autocut.music(x[:1200],(),600),[])
    def test_names_of_chapters(self):
        for x in ('Opening','OP','ED1','Опенинг','Ending 2','Титры'):self.assertTrue(autocut.SONG.search(x),x)
        for x in ('Part A','Open the door','Education','Часть 1'):self.assertFalse(autocut.SONG.search(x),x)

class Joins(unittest.TestCase):
    def joints(self,segments,lines,cuts=()):
        with patch.object(autocut,'lead',return_value=5.),patch.object(autocut,'shots',lambda f,s,v,a,n:[x for x in cuts if a<=x<=a+n]):return autocut.joints('x',0,segments,lines,600)
    def test_sound_flows_only_where_nobody_speaks(self):
        wide,=self.joints([(10,10),(28,10)],[(12,18),(30,36)]);self.assertEqual(wide,(.45,.2))
        close,=self.joints([(10,10),(28,10)],[(12,19.9),(20.2,24),(30,36)]);self.assertEqual(close,(.2,.2))
    def test_a_cut_of_the_episode_needs_no_dissolve(self):
        self.assertEqual(self.joints([(10,10),(28,10)],[],(20,28)),[(.45,0)])
        self.assertEqual(self.joints([(40,2),(10,10)],[]),[(.05,0)])

    def test_picture_and_sound_stay_together(self):
        with tempfile.TemporaryDirectory() as t:
            t=Path(t);ff=autocut.binary('ffmpeg');src=t/'a.mp4';(t/'Short.ass').write_text('[Script Info]\n[V4+ Styles]\n[Events]\n')
            autocut.run([ff,'-v','error','-f','lavfi','-i',"color=c=gray:s=160x160:r=24:d=30,drawbox=color=white:t=fill:enable='lt(mod(t,1),0.1)'",'-f','lavfi','-i',"aevalsrc='0.5*sin(2*PI*1000*t)*lt(mod(t,1),0.1)':s=48000:d=30",'-c:v','libx264','-g','48','-c:a','aac',str(src)])
            autocut.render(src,t,[(2.5,4.),(10.3,4.),(20.7,4.)],0,1,160,160,60,False,'o.mp4',joins=[(.18,.2),(.15,0)])
            read=lambda *x:autocut.run([ff,'-v','error','-i',str(t/'o.mp4'),*x,'-'])
            y=read('-vf','scale=8:8,format=gray','-f','rawvideo')[20::64];self.assertEqual(len(y),720)
            s=memoryview(read('-ac','1','-ar','8000','-f','s16le')).cast('h');loud=[i/8000 for i,x in enumerate(s) if abs(x)>3000];beeps=[b for a,b in zip([-1,*loud],loud) if b-a>.1]
            flashes=[i/60 for i in range(1,len(y)) if y[i]>200>=y[i-1]];self.assertEqual((len(flashes),len(beeps)),(12,12))
            for a,b in zip(flashes,beeps):self.assertAlmostEqual(a,b,delta=.05)

class Taste(unittest.TestCase):
    def test_marks_move_the_choice_a_little(self):
        f=lambda motion,mood:{'motion':motion,'speech':.5,'power':.5,'mood':mood}
        few=taste.judge([{'mark':1,'features':f(.9,'fight')}])
        many=taste.judge([{'mark':1,'features':f(.9,'fight')}]*8+[{'mark':-1,'features':f(.1,'sad')}]*8)
        self.assertLess(0,few(f(.9,'fight')));self.assertLess(few(f(.9,'fight')),many(f(.9,'fight')));self.assertLess(many(f(.1,'sad')),0);self.assertLess(many(f(1,'fight')),8)
        self.assertEqual(taste.judge([])(f(1,'fight')),0)
        x=taste.features(Window(0,30,1,6,.4),[Cue(1,3,'Я убью тебя?!')]);self.assertEqual((x['motion'],x['mood']),(.5,'fight'))

class Names(unittest.TestCase):
    def test_season_and_episode(self):
        for name,both in (('[SubsPlease] Dandadan S2 - 05 (1080p) [ABCD1234].mkv',(2,5)),('Наруто - 05.mkv',(None,5)),('Дандадан 2 сезон 5 серия.mp4',(2,5)),('Dandadan.S02E05.1080p.WEB-DL.mkv',(2,5)),
                          ('Монолог фармацевта [03 из 24].mp4',(None,3)),('Моб Психо 100.mkv',(None,None)),('Фрирен s01e12.mp4',(1,12)),('video_2026-12-25_10-11-12.mp4',(None,None))):
            self.assertEqual(titles.numbers(name),both,name)
    def test_they_reach_the_texts(self):
        m=titles.compose('Дандадан',CUES,info={'season':2,'episode':5,'original':'Dandadan'})
        self.assertIn('Аниме: Дандадан (Dandadan), 2 сезон, 5 серия',m['description']);self.assertIn('Дандадан 5 серия',m['tags'])
        self.assertNotIn('Аниме:',titles.compose('Дандадан',CUES)['description'])

if __name__=='__main__':unittest.main()
