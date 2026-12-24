import json,re,tempfile,threading,unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit
import autocut,episode,studio,titles,trends,youtube
from studio import Cue

VIDEOS=[{'videoId':f'v{i:010d}','title':t,'channelTitle':f'C{i}','viewCount':9000*(9-i),'vph':900-i*100,'publishedAt':'2026-12-20T00:00:00Z'} for i,t in enumerate(
    ['КТО ЭТО?! 😳 #дандадан','ЧТО ЭТО?! 👺','ОН ВЕРНУЛСЯ! 😳','ПОЧЕМУ?! 😳','Дандадан часть 2'])]
class Fake(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def out(self,value,kind='application/json',code=200,**h):
        b=value if isinstance(value,bytes) else json.dumps(value,ensure_ascii=False).encode()
        self.send_response(code);self.send_header('Content-Type',kind)
        for k,v in h.items():self.send_header(k.replace('_','-'),v)
        self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
    def do_GET(self):
        p=urlsplit(self.path).path
        if p=='/suggest':return self.out(['q',['дандадан 3 сезон','дандадан все серии','дандадан трейлер','окарун']],'text/javascript; charset=UTF-8')
        if p=='/api/search':return self.out({'items':[{'id':{'videoId':'yt000000001'}}]})
        self.out({'items':[{'id':'yt000000001','snippet':{'title':'Момо против духа','channelTitle':'Y','publishedAt':'2026-12-23T00:00:00Z','tags':['Дандадан Момо','сукуна','годжо']},'statistics':{'viewCount':'500000'},'contentDetails':{'duration':'PT33S'}}]})
    def do_POST(self):
        s=self.server;q=json.loads(self.rfile.read(int(self.headers['Content-Length'])));s.seen.append(q)
        if self.headers['Authorization']!='Bearer good-key-123456':return self.out({'detail':'no'},code=401)
        if q['method']=='initialize':return self.out({'jsonrpc':'2.0','id':q['id'],'result':{}},Mcp_Session_Id='S1')
        assert self.headers['Mcp-Session-Id']=='S1'
        if 'id' not in q:return self.out(b'',code=202)
        if q['method']=='tools/list':r={'tools':[{'name':'vidiq_keyword_research'}]}
        elif s.poor:r={'isError':True,'content':[{'type':'text','text':'Not enough credits'}]}
        else:
            data={'vidiq_keyword_research':{'keyword':{'keyword':'дандадан','overall':70,'volume':80},'relatedKeywords':[{'keyword':'турбо бабка дандадан','overall':60,'volume':40},{'keyword':'gojo vs sukuna','overall':99,'volume':99},{'keyword':'дандадан смотреть онлайн','overall':90}]},
                  'vidiq_trending_videos':{'videos':VIDEOS},'vidiq_get_videos_by_ids':{'videos':[{'id':v['videoId'],'tags':['дандадан эйра','аниме моменты','MrBeast']} for v in VIDEOS]}}[q['params']['name']]
            r={'content':[{'type':'text','text':json.dumps(data,ensure_ascii=False)}]}
        # vidIQ may answer as an event stream.
        self.out(('event: message\ndata: '+json.dumps({'jsonrpc':'2.0','id':q['id'],'result':r},ensure_ascii=False)+'\n\n').encode(),'text/event-stream')

class TrendsTests(unittest.TestCase):
    def setUp(self):
        s=self.s=ThreadingHTTPServer(('127.0.0.1',0),Fake);s.seen=[];s.poor=False
        threading.Thread(target=s.serve_forever,daemon=True).start();self.addCleanup(s.server_close);self.addCleanup(s.shutdown)
        base=f'http://127.0.0.1:{s.server_address[1]}'
        for o,k,v in ((trends,'VIDIQ',base+'/mcp'),(trends,'SUGGEST',base+'/suggest'),(youtube,'API',base+'/api')):
            p=patch.object(o,k,v);p.start();self.addCleanup(p.stop)
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.dir=t.name
        self.account=SimpleNamespace(channel=None,token=lambda:'AT')
    def test_key_is_checked_and_kept_apart(self):
        t=trends.Trends(self.dir,self.account)
        with self.assertRaisesRegex(ValueError,'не принял'):t.connect('wrong-key-123456')
        self.assertEqual(t.key,'')
        t.connect(' good-key-123456 ');self.assertEqual(trends.Trends(self.dir,self.account).key,'good-key-123456')
        t.disconnect();self.assertEqual(trends.Trends(self.dir,self.account).key,'')
    def test_all_sources_make_honest_tags_once_a_day(self):
        self.account.channel={'id':'UC'};t=trends.Trends(self.dir,self.account);t.connect('good-key-123456')
        r=t.research('Dandadan S02E05');self.assertEqual((r['topic'],r['sources'],r['problems']),('Дандадан',['vidIQ','YouTube','подсказки поиска'],[]))
        for good in ('дандадан','турбо бабка дандадан','дандадан эйра','аниме моменты','Дандадан Момо','дандадан 3 сезон'):self.assertIn(good,r['tags'])
        for bad in ('gojo','сукуна','годжо','MrBeast','онлайн','серии','трейлер'):self.assertNotIn(bad,' '.join(r['tags']))
        self.assertEqual(r['videos'][0]['title'],'Момо против духа');self.assertTrue(any('с вопросом' in x for x in r['insights']))
        n=len(self.s.seen);self.assertEqual(t.research('дандадан'),r);self.assertEqual(len(self.s.seen),n)
        self.assertEqual(trends.Trends(self.dir,self.account).research('дандадан')['tags'],r['tags']);self.assertEqual(len(self.s.seen),n)
    def test_no_credits_is_not_the_end(self):
        t=trends.Trends(self.dir,self.account);t.connect('good-key-123456');self.s.poor=True
        r=t.research('Дандадан');self.assertIn('Кредиты',r['problems'][0]);self.assertIn('дандадан 3 сезон',r['tags'])
    def test_nothing_works_offline(self):
        with patch.object(trends,'SUGGEST','http://127.0.0.1:9/'):r=trends.Trends(self.dir,self.account).research('Дандадан')
        self.assertEqual((r['tags'],r['sources']),([],[]));self.assertEqual(len(r['problems']),1)

class Texts(unittest.TestCase):
    def test_description_is_about_the_scene(self):
        fight=[Cue(0,2,'Я убью тебя, враг!')];sad=[Cue(0,2,'Прости, он умер из-за меня...')]
        a,b=(titles.compose('Дандадан',c,1)['description'] for c in (fight,sad))
        self.assertTrue(a.startswith('«Я убью тебя, враг!»'));self.assertNotEqual(a.split('\n\n')[1],b.split('\n\n')[1])
        self.assertEqual((titles.mood(fight),titles.mood(sad),titles.mood([Cue(0,1,'Ладно.')])),('fight','sad','plain'))
        self.assertNotEqual(a,titles.compose('Дандадан',fight,2)['description'])
        self.assertLessEqual(a.count('#'),15);self.assertIn('#shorts',a)
    def test_heard_names_and_searches_lead_the_tags(self):
        tags=titles.compose('Дандадан',[Cue(0,2,'Окарун, беги!')],trends={'tags':['дандадан 3 сезон','окарун дандадан']})['tags']
        self.assertEqual(tags[0],'окарун');self.assertLess(tags.index('дандадан 3 сезон'),tags.index('аниме'))
    def test_every_title_still_passes_its_own_check(self):
        for p in titles.load()['titles']:self.assertEqual(titles.warnings(titles.compose(p['name'],[Cue(0,2,'Кто это сделал?')])),[],p['name'])

class Opening(unittest.TestCase):
    def test_starts_with_the_strongest_line(self):
        lines=[(3,0),(12,4),(20,0)]
        [(start,_)]=autocut.continuous_plan(60,32,0,60,[9]*30+[5]*90,[(3,6),(12,14),(20,24)],lead=lines)
        self.assertTrue(0<=12-start<=.7,start)
    def test_teaser_shows_a_later_moment_first(self):
        cues=[Cue(1,3,'Ладно.'),Cue(20,21.5,'Кто ты такой?!'),Cue(31,31.9,'Нет!')]
        a,b=episode.teaser([(0,32.)],cues);self.assertAlmostEqual(a[0],19.88,delta=.04);self.assertEqual(b[0],0);self.assertAlmostEqual(a[1]+b[1],32)
        self.assertTrue(1.2<=a[1]<=2.6);self.assertEqual(episode.teaser([(0,32.)],cues[:1]),[(0,32.)])
        self.assertEqual([c.words for c in studio.remap(studio.spoken(cues),[(a[0],a[0]+a[1]),(0,b[1])])],['Кто ты такой?!','Ладно.','Кто ты такой?!'])
    def test_headline_fits(self):
        f=studio.pick_font();line=studio.headline('ЧТО ТЫ СОБИРАЕШЬСЯ СДЕЛАТЬ?!',f,55.5,1080)
        self.assertIn('0:00:02.80',line);self.assertEqual(line.count(r'\N'),2)
        self.assertRegex(studio.headline('ТЕЛЕКИНЕЗОМВЫСТРЕЛИМ!',f,55.5,1080),r'\\fscx\d\d')
        self.assertEqual(studio.headline('ОДИН '*30,f,55.5,1080),'')

if __name__=='__main__':unittest.main()
