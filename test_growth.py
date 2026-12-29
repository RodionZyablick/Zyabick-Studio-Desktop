"""The queue, the archive, repeats and what the numbers of the channel say."""
import json,shutil,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch
import app,growth,test_youtube,trends,youtube

NOW=datetime(2026,12,29,12,tzinfo=timezone.utc)
def video(n,title,views,days):return {'id':f'v{n:010d}','title':title,'views':views,'likes':0,'at':(NOW-timedelta(days=days)).isoformat()}

class Numbers(unittest.TestCase):
    def test_times_of_a_day(self):
        self.assertEqual(growth.spread(3),['12:00','16:00','20:00']);self.assertEqual(growth.spread(1),['18:00'])
        for n in range(1,25):
            x=growth.spread(n);self.assertEqual(youtube.times(x),x);self.assertEqual(len(x),n)
        ten=growth.spread(10);self.assertEqual((ten[0],ten[-1]),('09:00','23:00'))
        for n in (0,25):self.assertRaises(ValueError,growth.spread,n)
    def test_order_mixes_anime_and_keeps_parts(self):
        def x(work,clip,rank,**more):return {'work':work,'episode':'E'+work,'clip':clip,'rank':rank,'of':4,**more}
        got=[a['work']+a['clip'] for a in growth.order([x('A','1',1),x('A','2',2),x('A','3',3),x('B','1',3),x('B','2',4,mark=1)])]
        self.assertEqual(got,['B2','A1','B1','A2','A3'])
        self.assertEqual([a['clip'] for a in growth.order([x('A','2',1,part=True),x('A','1',2,part=True)])],['1','2'])
    def test_repeats(self):
        a={'source_id':'s','spans':[[60,72],[80,90]]}
        self.assertTrue(growth.repeats(a,[{'source_id':'s','spans':[[62,74]],'title':'x'}]));self.assertIsNone(growth.repeats(a,[{'source_id':'s','spans':[[100,130]]},{'source_id':'t','spans':a['spans']}]))
        # The same episode from another file.
        b={'work':'Дандадан','season':None,'number':5};self.assertTrue(growth.repeats({**a,**b},[{**b,'season':1,'source_id':'t','spans':a['spans']}]))
        self.assertIsNone(growth.repeats({**a,**b},[{**b,'number':6,'source_id':'t','spans':a['spans']}]))
    def test_lessons_are_about_titles_not_about_anime(self):
        # A popular anime whose titles have questions, and an unknown one without: the anime is the reason.
        some=[video(n,f'ЧТО ЭТО {n}? #дандадан',100000+n,5) for n in range(8)]+[video(20+n,f'ОН УШЁЛ {n} #наруто',1000+n,5) for n in range(8)]
        self.assertAlmostEqual(growth.lessons(some,NOW)['question'],1,delta=.05)
        some=[video(n,f'ЧТО ЭТО {n}? #дандадан',9000+n,5) for n in range(8)]+[video(20+n,f'ОН УШЁЛ {n} #дандадан',3000+n,5) for n in range(8)]
        known=growth.lessons(some,NOW);self.assertGreater(known['question'],1.3);self.assertLess(known['question'],3)
        meta={'title':'ОН УШЁЛ ⚡','title_candidates':['ОН УШЁЛ ⚡','КТО ЗДЕСЬ? ⚡']}
        self.assertEqual(growth.best_title(meta,known),'КТО ЗДЕСЬ? ⚡');self.assertEqual(growth.best_title(meta,{}),'ОН УШЁЛ ⚡')
        self.assertEqual(growth.best_title(meta,{},{growth.hook('Он ушёл #аниме')}),'КТО ЗДЕСЬ? ⚡')
        self.assertEqual(growth.best_title({**meta,'title':'Моё'},known),'Моё')
        self.assertEqual(growth.lessons([],NOW),{})
    def test_a_crowd(self):
        alone=[video(n,'а',9000,5+n) for n in range(8)]
        self.assertIsNone(growth.burst(alone,NOW));self.assertEqual(growth.burst(alone+[video(50+n,'а',10,4) for n in range(8)],NOW),[10,9000])
    def test_every_account_gets_its_own(self):
        row=lambda n,work='Дандадан',mood='fight',**k:{'episode':'E','clip':f'Short_{n:02d}','work':work,'source_id':work,'spans':[[n*60,n*60+30]],'rank':n,'of':9,'mark':0,'part':False,'mood':mood,**k}
        rows=[row(1),row(2),row(3,mood='love'),row(4),row(5,'Блич'),row(6,spans=[[62,90]]),row(7,mark=-1)];names=lambda d:{k:[x['clip'][-1] for x in v] for k,v in d.items()}
        a,b,love,inst=({'id':i,'place':p,'theme':t} for i,p,t in (('a','tiktok',''),('b','tiktok',''),('l','tiktok','mood:love'),('i','instagram','')))
        got=names(growth.deal(rows,[a,b,love,inst],[],2,'d'));self.assertEqual(got['l'],['3'])
        tik=got['a']+got['b']+got['l'];self.assertEqual(sorted(tik),['1','2','3','4','5']);self.assertEqual(len(got['i']),2)
        out={**row(1),'account':'a','place':'tiktok','day':'d'};got=names(growth.deal(rows,[a,b],[out],2,'d'))
        self.assertEqual(len(got['a']),1);self.assertFalse({'1','6','7'}&{*got['a'],*got['b']})
        # «Not here» is about one account only, and does not use up the day.
        got=names(growth.deal(rows,[a,b],[{**out,'skip':True}],9,'d'));self.assertNotIn('1',got['a']);self.assertIn('1',got['b'])
        self.assertEqual(names(growth.deal(rows,[{**a,'theme':'work:блич'}],[],5,'d'))['a'],['5'])
    def test_caption(self):
        self.assertEqual(growth.caption({'title':'ОН УШЁЛ? 😳 #дандадан #аниме','description':'«Он ушёл»\n\n#АНИМЕ #shorts #мистика'}),'ОН УШЁЛ? 😳\n\n#дандадан #аниме #мистика')
    def test_goal(self):
        some=[video(n,'а',10000,4+n%20) for n in range(60)]
        m=growth.month(some,[],1_500_000,now=NOW);self.assertEqual((m['views'],m['daily'],m['need_daily'],m['need_each']),(600000,2.0,5,25000))
        self.assertIn('по 5 в день',growth.advice({},m,{})[0]['text'])
        few=growth.month([video(n,'а',100,4) for n in range(60)],[],1_500_000,now=NOW);self.assertIn('Поднимай просмотры',growth.advice({},few,{})[0]['text'])
        counts=[{'at':(NOW-timedelta(days=30)).isoformat(),'views':5000000},{'at':NOW.isoformat(),'views':5900000}]
        self.assertEqual(growth.month(some,counts,now=NOW)['views'],900000);self.assertEqual(growth.month(some,counts,exact=7,now=NOW)['views'],7)
        self.assertEqual(growth.month([],[],now=NOW)['need_daily'],0)

class Shelves(unittest.TestCase):
    setUp,browser,connect,episode,job=(getattr(test_youtube.YouTube,k) for k in ('setUp','browser','connect','episode','job'))
    def test_from_archive_to_youtube_without_repeats(self):
        self.connect();self.desk.configure({'kids':False,'synthetic':False,'daily':3,'probe':False});d=self.episode(8)
        q=json.loads((d/'queue.json').read_text());q.update(title='Дандадан',source_id='src')
        for n,x in enumerate(q['results'],1):x.update(rank=n,source_spans=[[n*60,n*60+30]])
        q['results'][7]['source_spans']=[[62,92]]
        (d/'queue.json').write_text(json.dumps(q))
        for n,x in enumerate(q['results'],1):
            m=d/x['folder']/'YouTube.json';v=json.loads(m.read_text());v.update(title=f'НАЗВАНИЕ {n}!',title_candidates=[f'НАЗВАНИЕ {n}!']);m.write_text(json.dumps(v))
        self.desk.sort_out(d);p=self.desk.plan();names=lambda k:[x['clip'] for x in p[k]]
        self.assertEqual((names('queue'),len(p['archive']),p['out']),(['Short_01','Short_02','Short_03'],5,[]));self.assertTrue(p['queue'][0]['top']);self.assertFalse(p['queue'][2]['top'])
        self.desk.shelf({'items':[{'episode':d.name,'clip':'Short_02'}],'place':'archive'});self.desk.shelf({'items':[{'episode':d.name,'clip':'Short_05'}],'place':'queue'})
        self.assertEqual(self.job(self.desk.release({}))['result']['published'],3);self.assertEqual([v[0] for v in self.g.videos],[1,3,5])
        p=self.desk.plan();self.assertEqual((names('queue'),len(p['out'])),([],3));self.assertEqual(sum(x['taken'] for x in p['week']),3)
        self.assertEqual([x['clip'] for x in p['archive'] if x['repeat']],['Short_08'])
        got=self.desk.fill({'days':7});self.assertEqual(got['moved'],4);p=self.desk.plan();self.assertEqual((sorted(names('queue')),names('archive')),(['Short_02','Short_04','Short_06','Short_07'],['Short_08']))
        with self.assertRaisesRegex(ValueError,'уже отправлен'):self.desk.shelf({'items':[{'episode':d.name,'clip':'Short_01'}],'place':'archive'})
        for bad in ({'items':[],'place':'queue'},{'items':[{'episode':'../x','clip':'Short_01'}],'place':'queue'},{'items':[{'episode':d.name,'clip':'Short_02'}],'place':'x'}):self.assertRaises(ValueError,self.desk.shelf,bad)
        # The history outlives the files: the same moment is known after the episode is deleted.
        shutil.rmtree(d);self.assertEqual(len(self.desk.published()),3);self.assertTrue(growth.repeats({'source_id':'src','spans':[[60,90]]},self.desk.published()))
    def test_other_platforms(self):
        d=self.episode(4);q=json.loads((d/'queue.json').read_text());q.update(title='Дандадан',source_id='src')
        for n,x in enumerate(q['results'],1):x.update(rank=n,source_spans=[[n*60,n*60+30]])
        (d/'queue.json').write_text(json.dumps(q))
        for bad in ({'place':'vk','name':'x'},{'place':'tiktok','name':' @ '},{'place':'tiktok','name':'x','theme':'mood:?'}):self.assertRaises(ValueError,self.desk.add_account,bad)
        self.desk.add_account({'place':'tiktok','name':'@one'});self.desk.add_account({'place':'tiktok','name':'two','theme':'work:Дандадан'});self.desk.configure({'each':1})
        self.assertRaisesRegex(ValueError,'уже есть',self.desk.add_account,{'place':'tiktok','name':'ONE'});self.assertRaises(ValueError,self.desk.configure,{'each':0})
        again=__import__('app').Desk(self.desk.root);self.assertEqual([a['name'] for a in again.settings['accounts']],['one','two'])
        s=self.desk.share();one,two=s['accounts'];self.assertEqual((one['clips'][0]['clip'],two['clips'][0]['clip']),('Short_02','Short_01'));self.assertIn('T1',two['clips'][0]['text'])
        put=lambda a,c,w:self.desk.hand({'account':a['id'],'episode':d.name,'clip':c,'what':w})
        put(two,'Short_01','out');s=self.desk.share();self.assertEqual((s['accounts'][1]['clips'],s['accounts'][1]['today'],len(s['recent'])),([],1,1))
        self.assertRaisesRegex(ValueError,'уже вышел',put,one,'Short_01','out');put(one,'Short_02','skip');self.assertEqual(self.desk.share()['accounts'][0]['clips'][0]['clip'],'Short_03')
        put(two,'Short_01','undo');self.assertEqual(self.desk.share()['accounts'][1]['today'],0);self.assertRaises(ValueError,put,two,'Short_01','undo')
        put(two,'Short_01','out');self.desk.drop_account({'id':two['id']});self.assertNotEqual(self.desk.share()['accounts'][0]['clips'][0]['clip'],'Short_01');self.assertRaises(ValueError,self.desk.drop_account,{'id':'x'})
        # A clip blocked on YouTube for its rights does not go anywhere else.
        (d/'Short_03/upload-receipt.json').write_text(json.dumps({'video_id':'v'*11,'created_at':'2026-12-28T10:00:00+00:00','privacy':'public'}));(d/'Short_03/check.json').write_text(json.dumps({'state':'blocked','text':'x'}))
        self.assertEqual(self.desk.share()['accounts'][0]['clips'][0]['clip'],'Short_04')
    def test_file_name_leaves_the_waiting_texts(self):
        d=self.episode(3);junk='Киберпанк Бегущие по краю 2 сезо ниме сериал онлайн на русском'
        for n,x in enumerate(sorted(d.glob('Short_*')),1):
            title='НЕ ТЕБЕ ЕГО УБИВАТЬ! ☠️ #аниме';meta={'title':title if n<3 else 'Моё','title_candidates':[title],'description':f'«Не тебе его убивать!»\n\nСцена из «{junk}». Да.','tags':[junk],'work':junk,'lines':[[0,2,'Не тебе его убивать!']]}
            (x/'YouTube.json').write_text(json.dumps(meta))
        (d/'Short_02/upload-receipt.json').write_text('{}');self.desk.mend();a,b,c=(json.loads((d/f'Short_0{n}/YouTube.json').read_text()) for n in (1,2,3))
        self.assertIn('Сцена из «Киберпанк: Бегущие по краю»',a['description']);self.assertRegex(a['title'],'^НЕ ТЕБЕ ЕГО УБИВАТЬ!.*#киберпанк');self.assertNotIn('онлайн',json.dumps(a['tags'],ensure_ascii=False))
        self.assertIn(junk,b['description']);self.assertEqual(c['title'],'Моё')
    def test_one_blocked_anime_does_not_stop_another(self):
        self.connect();self.desk.configure({'kids':False,'synthetic':False});a,b=self.episode(2),None
        q=json.loads((a/'queue.json').read_text());q['title']='Первый';(a/'queue.json').write_text(json.dumps(q))
        b=a.with_name('Episode_20270101_000000_abcdef');shutil.copytree(a,b);q['title']='Второй';(b/'queue.json').write_text(json.dumps(q))
        with patch.object(self.desk,'passes',side_effect=lambda folder,work,report:work!='Первый'):
            job=self.job(self.desk.release({}))
        self.assertEqual(job['state'],'failed');self.assertIn('«Первый», остальные 1 не отправлены',job['message']);self.assertIn('отправлено: 2',job['message']);self.assertEqual(len(self.g.videos),3)
    def test_channel_is_studied_without_analytics(self):
        self.connect();now=datetime.now(timezone.utc)
        some=[{'id':f'v{n:010d}','title':'ЧТО? #дандадан' if n%2 else 'ДА #дандадан','views':9000 if n%2 else 3000,'likes':1,'at':(now-timedelta(days=4+n)).isoformat()} for n in range(20)]
        with patch('trends.channel',return_value=some),patch('trends.counter',return_value=100),patch('trends.analytics',side_effect=trends.TrendsError('Удержания пока не видно.')):
            s=self.job(self.desk.stats({}))['result']['stats']
        self.assertEqual((s['month']['clips'],s['kept'],s['usual']),(20,None,9000));self.assertTrue(s['advice']);self.assertGreater(self.desk.growth()['lessons']['question'],1)
        import journal;found=journal.parse(journal.report(self.desk.journal,self.desk.root,self.desk.about()));self.assertEqual(len(found['growth']['videos']),20)
    def test_analytics_answer(self):
        self.connect();answers=[{'rows':[[1234567]]},{'rows':[[f'v{n}',1000,50+n,n] for n in range(12)]}]
        with patch('youtube._json',side_effect=answers):total,kept=trends.analytics(self.desk.account)
        self.assertEqual((total,kept['usual'],kept['best'][0]['kept']),(1234567,55,61))
        with patch('youtube._json',side_effect=youtube.YouTubeError('YouTube ответил ошибкой 403 (x).')),self.assertRaisesRegex(ValueError,'Analytics API'):trends.analytics(self.desk.account)

if __name__=='__main__':unittest.main()
