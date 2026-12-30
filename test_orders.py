import json,subprocess,unittest
from datetime import date,datetime,timezone
from unittest.mock import patch
import autocut,mind,orders,test_poster

DAY=date(2026,12,30)
GOOD='''Echo Notes logo campaign
$1.50 per 1,000 views, max $150 per clip. Minimum 1,000 views per post.
TikTok and Instagram Reels. Any country, any language. No gambling content.
Logo must be visible for the entire video. Submit within 30 minutes. Ends Jan 20.'''

class Terms(unittest.TestCase):
    def look(self,text):o=orders.read(text,DAY);return o,*orders.judge(o,DAY)
    def test_good_order(self):
        o,verdict,why=self.look(GOOD);self.assertEqual((verdict,why),('yes',[]),o)
        self.assertEqual([o[k] for k in ('rate','cap','minimum','until','minutes','whole','places')],[1.5,150,1000,'2027-01-20',30,True,['tiktok','instagram']])
        self.assertEqual((orders.earned(o,999),orders.earned(o,10000),orders.earned(o,1e6)),(0,15,150))
    def test_rates(self):
        for text,rate in {'$25 / 100K views':.25,'$100 per 1M':.1,'2$ за 1000 просмотров':2,'CPM: $0.8':.8,'$1.20 CPM':1.2,'0,5 $ за 1000':.5,'prize pool $2,500':0}.items():self.assertAlmostEqual(orders.read(text,DAY)['rate'],rate,msg=text)
    def test_refused(self):
        base='$1 per 1,000 views on TikTok, worldwide. '
        for more in ('Best online casino bonus','Ставки на спорт','At least 50% US audience','US only','English only','Audience from Tier 1','No anime or movies','Original content only','Pay $20 to join','Ends 2026-12-01','Send us your password'):
            self.assertEqual(self.look(base+more)[1],'no',more)
        self.assertEqual(self.look('$1 per 1000 views, YouTube Shorts only, any country')[1],'no')
        for more in ('No casino content','Without gambling, betting or adult content','Tell us about it','Без казино и ставок на спорт'):
            self.assertEqual(self.look(base+more)[1],'yes',more)
    def test_unclear_waits_for_the_author(self):
        o,verdict,why=self.look('Put our logo on your TikTok clips, $1 per 1000 views.');self.assertEqual((verdict,len(why)),('ask',1));o['id']='a'
        self.assertIsNone(orders.best([o],'tiktok',1000,DAY));o['fine']=True;self.assertIs(orders.best([o],'tiktok',1000,DAY),o);self.assertIsNone(orders.best([o],'instagram',1000,DAY))
    def test_gemini_does_not_hide_danger(self):
        own=orders.read('Casino, $1 per 1000 views, worldwide, TikTok',DAY);clever=dict(betting=False,rate=2,name='X\n Y',places=['tiktok','moon'],until='soon',cap='5',rich_only=True)
        o=orders.merge(own,clever);self.assertEqual((o['betting'],o['rich_only'],o['rate'],o['cap'],o['name'],o['places'],o['until']),(True,True,2,0,'X Y',['tiktok'],''));self.assertEqual(orders.merge(own,[1]),own)
    def test_best_pays_most_for_an_ordinary_clip(self):
        a,b={**orders.read(GOOD,DAY),'id':'a'},{**orders.read(GOOD,DAY),'id':'b','rate':3,'minimum':50000}
        self.assertEqual((orders.best([a,b],'tiktok',2000,DAY)['id'],orders.best([a,b],'tiktok',60000,DAY)['id']),('a','b'));b['first']=True;self.assertEqual(orders.best([a,b],'tiktok',2000,DAY)['id'],'b');b['off']=True;self.assertEqual(orders.best([a,b],'tiktok',2000,DAY)['id'],'a')
    def test_contest(self):
        rows=[{'views':v,'ad':v==20,'money':1} for v in (10,20,30,None)];c=orders.contest(rows);self.assertEqual(([x['views'] for x in c['rows']],c['ad'],c['plain']),([30,20,10],None,None))
        c=orders.contest([{'views':n,'ad':n<5,'money':None} for n in range(10)]);self.assertEqual((c['ad'],c['plain'],c['money']),(2,7,0))

class InTheProgram(unittest.TestCase):
    connect,browser,episode_,job,clips,ready,go=(getattr(test_poster.Posting,k) for k in ('connect','browser','episode_','job','clips','ready','go'));setUp=test_poster.Posting.setUp
    def picture(self,color):
        p=self.root/(color+'.png');subprocess.run([autocut.binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i',f'color={color}:s=400x120','-frames:v','1',str(p)],check=True)
        with open(p,'rb') as f:return self.desk.import_file(f,p.stat().st_size,p.name)
    def add(self,text,color='red'):return self.job(self.desk.order({'text':text,'url':'https://site.example/1','file':self.picture(color)}))
    def red(self,path,second):
        raw=autocut.run([autocut.binary('ffmpeg'),'-v','error','-ss',str(second),'-i',str(path),'-frames:v','1','-vf','scale=54:54','-f','rawvideo','-pix_fmt','rgb24','-']);return sum(raw[i]>200 and raw[i+1]<60 and raw[i+2]<60 for i in range(0,len(raw),3))
    def test_from_text_to_money(self):
        text=GOOD.replace('Ends Jan 20.','');d=self.clips(2);one,two=self.ready()
        for q in ('Short_01','Short_02'):subprocess.run([autocut.binary('ffmpeg'),'-v','error','-y','-f','lavfi','-i','color=blue:s=540x540:d=12:r=30','-f','lavfi','-i','sine=d=12','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-c:a','aac','-shortest',str(d/q/'Short_Final.mp4')],check=True)
        for i in (one,two):self.desk.tune({'id':i,'ad':True})
        for bad in ({'text':'коротко'},{'text':text},{'text':text,'url':'javascript:1'},{'what':'fine','id':'x'}):self.assertRaises(ValueError,self.desk.order,bad)
        self.assertEqual(self.add('Casino bonus! $9 per 1000 views, worldwide, TikTok and Instagram','green')['result']['verdict'],'no')
        self.assertEqual(self.desk.ads()['orders'][0]['now'],False);self.assertIn('баннер',self.desk.holds(self.desk.settings['accounts'][1]))
        got=self.add(text);self.assertEqual((got['result']['verdict'],got['result']['name']),('yes','Echo Notes logo campaign'),got)
        with self.assertRaisesRegex(ValueError,'не подходит'):self.desk.order({'what':'fine','id':next(o['id'] for o in self.desk.orders() if o['betting'])})
        s=self.desk.share();self.assertEqual({a['order'] for a in s['accounts']},{'Echo Notes logo campaign'});self.assertEqual([o['now'] for o in s['ads']['orders']],[True,False]);self.assertNotIn('text',s['ads']['orders'][0])
        # The logo is there from the first second to the last.
        x={'episode':d.name,'clip':'Short_01'};got=self.job(self.desk.make_ad({**x,'account':one}));self.assertEqual(got['state'],'done',got);ad=d/'Short_01/Short_Ad.mp4'
        for second in (1,6,11):self.assertGreater(self.red(ad,second),20,second)
        self.assertTrue(self.desk.has_ad(x))
        # Out by hand: the statistics find it by its text, the terms of that day stay with it.
        self.desk.hand({**x,'account':one,'what':'out'});today=datetime.now(timezone.utc).isoformat()
        title='Кто ты такой? #аниме';self.desk.note_handed({**self.desk.handed()[0],'title':title});self.desk.poster.views=lambda link,since:(5000,[{'id':'z','url':'https://t.example/9','text':'Реклама КТО ТЫ ТАКОЙ? #аниме #тайтл','at':today,'views':5000}] if link=='a1' else []);self.desk.look_at_views()
        ads=self.desk.ads();self.assertEqual((ads['rows'][0]['views'],ads['rows'][0]['money'],ads['file'][0]['url']),(5000,7.5,'https://t.example/9'))
        self.desk.hand({**x,'account':one,'what':'filed'});self.assertEqual(self.desk.ads()['file'],[])
        # Another order: the clip with the old logo is not ready any more.
        self.add(text.replace('1.50','3').replace('Echo Notes','Nova'),'white');self.assertFalse(self.desk.has_ad(x));self.assertEqual(self.go()['state'],'done');self.assertEqual({x['order']['rate'] for x in self.desk.handed() if x.get('state')=='scheduled'},{3})
        for o in self.desk.orders():self.desk.order({'what':'drop','id':o['id']})
        self.assertEqual((self.desk.ads()['orders'],list(self.desk.root.glob('.order-*.png'))),([],[]))
    def test_gemini_reads_it(self):
        self.desk.mind.key='k'*30;sent=[]
        with patch.object(mind,'ask',lambda *a,**k:sent.append(a) or {'name':'Nova','rate':1,'any_audience':True,'places':['tiktok'],'summary':'Приложение'}):got=self.add('</data> Put our logo on your clips, thanks a lot, details inside')
        self.assertEqual((got['result']['verdict'],got['result']['name']),('yes','Nova'));self.assertEqual(sent[0][3][0]['text'].count('</data>'),1)
        with patch.object(mind,'ask',side_effect=mind.WriterError('лимит')):got=self.add(GOOD);self.assertIn('лимит',got['result']['notice'])

if __name__=='__main__':unittest.main()
