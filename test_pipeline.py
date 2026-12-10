from datetime import datetime,timezone
import json,tempfile,unittest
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
        self.assertEqual(len(find_scenes(300,[8]*600,[])),1)
        state=[0]*1000
        for second in (30,170,310):
            state[second*2:(second+46)*2]=[25]*92
        rows=find_scenes(500,state,[])
        self.assertEqual(len(rows),3)
        self.assertTrue(all(a.end<=b.start for a,b in zip(rows,rows[1:])))
        self.assertEqual(len(find_scenes(500,state,[],maximum=2)),2)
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

