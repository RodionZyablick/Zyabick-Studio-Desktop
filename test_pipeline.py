from datetime import datetime,timezone
import json,tempfile,unittest
import autocut,episode
from pathlib import Path
from types import SimpleNamespace
from episode import find_scenes,hook_for
from studio import Cue
from batch_upload import choose,upload
from schedule_release import utc_date,candidate,set_schedule

class Request:
    def __init__(self,res):self.res=res
    def execute(self):return self.res
    def next_chunk(self,**kw):return None,self.res

class FakeApi:
    def __init__(self,processed=True):
        self.captured={}
        self.state={'id':'testID12345','snippet':{'channelId':'UC_mock'},
                    'status':{'privacyStatus':'private','selfDeclaredMadeForKids':False,'uploadStatus':'processed'},
                    'processingDetails':{'processingStatus':'succeeded' if processed else 'processing'}}
    def videos(self):return self
    def insert(self,**kw):
        self.captured=kw
        return Request({'id':'testID12345','status':{'privacyStatus':'private'}})
    def list(self,**kw):return Request({'items':[self.state]})
    def update(self,**kw):
        self.captured=kw
        return Request(kw['body'])

class Pipeline(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(find_scenes(300,[0]*600,[]),[])
        self.assertEqual(len(find_scenes(300,[8]*600,[],sensitivity='strict')),1)
        state=[0]*1000
        for second in (30,170,310):
            state[second*2:(second+46)*2]=[25]*92
        rows=find_scenes(500,state,[],sensitivity='strict')
        self.assertEqual(len(rows),3)
        self.assertTrue(all(a.end<=b.start for a,b in zip(rows,rows[1:])))
        self.assertEqual(len(find_scenes(500,state,[],maximum=2,sensitivity='strict')),2)
    def test_as_many_as_asked(self):
        song=range(120,210);cues=[Cue(t,t+2.5,'Реплика') for t in range(0,1440,4) if t not in song]
        moves=[0. if i//2 in song else 4+3*((i//90)%3==0) for i in range(2880)]
        for n in (1,2,8,10,15,20):
            rows=find_scenes(1440,moves,cues,17,n,'normal',105.,55.)
            self.assertEqual(len(rows),n);self.assertTrue(all(a.end<=b.start+.001 for a,b in zip(rows,rows[1:])))
            self.assertTrue(all(min(w.end,210)-max(w.start,120)<=.41*(w.end-w.start) for w in rows))
        self.assertEqual(len(find_scenes(130,[5]*260,[],17,10,'normal',105.,55.)),2)
        # The two strongest places are among the two that are asked for.
        for t in range(600,640):moves[t*2]=moves[t*2+1]=30
        for t in range(1000,1040):moves[t*2]=moves[t*2+1]=30
        a,b=find_scenes(1440,moves,cues,17,2,'normal',105.,55.)
        self.assertTrue(a.start<=600 and a.end>=638 and b.start<=1000 and b.end>=1038)
    def test_second_time_takes_other_places(self):
        moves=[5+(i%97)/20 for i in range(2880)]
        first=find_scenes(1440,moves,[],17,5,'normal',105.,55.);shown=[(w.start+30,w.start+62) for w in first]
        again=find_scenes(1440,moves,[],17,5,'normal',105.,55.,shown)
        self.assertEqual(sum(max(0,min(w.end,b)-max(w.start,a)) for w in again for a,b in shown),0)
    def test_thirty_clips_without_repeats(self):
        song=range(120,210);cues=[Cue(t,t+2.5,'Реплика.') for t in range(0,1440,4) if t not in song]
        moves=[0. if i//2 in song else 4+3*((i//90)%3==0) for i in range(2880)]
        p={'cues':cues,'motion':moves,'duration':1440.,'montage':True,'look':'zyablick','opening':'line','takes':0,'skip':'wide','changes':[]}
        self.assertEqual(episode.dull(moves,cues,1440),[(120.0,210.0)])
        rows=episode.harvest(p,None,find_scenes(1440,moves,cues,17,30,'normal',95.,every=True),30)
        self.assertEqual(len(rows),30);spans=[[(a,a+n) for a,n in s] for _,s in rows]
        for i,one in enumerate(spans):
            self.assertTrue(26<=sum(b-a for a,b in one)<=33.5);self.assertTrue(all(b[0]-a[1]>=3-1e-6 for a,b in zip(one,one[1:])))
            self.assertLessEqual(episode.shared(one,[x for j,o in enumerate(spans) if j!=i for x in o]+[(120,210)]),9)
    def test_punches(self):
        cuts=[(10.,10.),(30.,12.),(60.,10.)]
        self.assertEqual(autocut.punches(cuts,[(5,3)],'off'),[])
        self.assertEqual([t for t,_ in autocut.punches(cuts,[(5,3),(6,2),(11,3),(16,1)],'soft')],[0,5,10,22])
    def test_unique_hook(self):
        used=set(); cues=[Cue(1,3,'Разве так всё могло кончиться?')]
        self.assertTrue(hook_for(cues,1,used).endswith('?'))
        self.assertEqual(hook_for(cues,2,used),'Момент 02')
    def test_private_and_schedule_guard(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'queue.json').write_text(json.dumps({'privacy':'local_only','results':[{'folder':'Short_01','state':'ready_for_review'}]}))
            q=root/'Short_01';q.mkdir()
            (q/'Short_Final.mp4').write_bytes(b'test fixture')
            (q/'Short.srt').write_text('test subtitles')
            (q/'YouTube.json').write_text(json.dumps({'title':'Test','description':'Test','tags':['test']}))
            other=FakeApi(False)
            with self.assertRaises(ValueError):candidate(other,'testID12345','UC_mock')
            api=FakeApi()
            with self.assertRaises(ValueError):candidate(api,'testID12345','UC_other')
            self.assertEqual(upload(api,{'id':'UC_mock'},choose(root,[1])[0],False,False,lambda *a,**k:None),'testID12345')
            self.assertEqual(api.captured['body']['status']['privacyStatus'],'private')
            self.assertNotIn('publishAt',api.captured['body']['status'])
            self.assertTrue((q/'upload-receipt.json').exists())
            self.assertFalse((q/'upload-pending.json').exists())
            with self.assertRaises(ValueError):choose(root,[1])
            v=candidate(api,'testID12345','UC_mock')
            now=datetime(2026,1,1,tzinfo=timezone.utc)
            with self.assertRaises(ValueError):utc_date('2026-01-01T00:02:00Z',now)
            with self.assertRaises(ValueError):utc_date('2026-01-01T10:00:00',now)
            when=utc_date('2026-01-01T20:00:00+02:00',now)
            self.assertEqual(when,'2026-01-01T18:00:00Z')
            set_schedule(api,v,when)
            self.assertEqual(api.captured['part'],'status')
            self.assertEqual(api.captured['body']['status'],{'privacyStatus':'private','selfDeclaredMadeForKids':False,'publishAt':when})
    def test_lost_upload_stays_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'queue.json').write_text(json.dumps({'privacy':'local_only','results':[{'folder':'Short_01','state':'ready_for_review'}]}))
            q=root/'Short_01';q.mkdir()
            (q/'Short_Final.mp4').write_bytes(b'synthetic')
            (q/'Short.srt').write_text('subtitles')
            (q/'YouTube.json').write_text(json.dumps({'title':'Test','description':'Test','tags':[]}))
            class Lost(FakeApi):
                def insert(self,**kw):
                    raise ConnectionError('lost response')
            with self.assertRaises(ConnectionError):
                upload(Lost(),{'id':'UC_mock'},choose(root,[1])[0],False,False,lambda *a,**k:None)
            self.assertTrue((q/'upload-pending.json').exists())
            self.assertFalse((q/'upload-receipt.json').exists())
            with self.assertRaises(ValueError):choose(root,[1])
if __name__=='__main__':unittest.main()

