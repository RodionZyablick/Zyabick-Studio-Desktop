"""The diary, the report and its reader."""
import json,re,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import app,episode,journal,test_desk

HOME=Path(__file__).resolve().parent
SECRETS=['sk-ant-api03-abcdef123456','AIzaSyA1234567890abcdef','ya29.a0AfB_byC-xyz','GOCSPX-abc_def','1//0abcdefghijkl']

class Diary(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.dir=Path(t.name);self.j=journal.Journal(self.dir)
    def test_secrets_never_get_in(self):
        self.j.add('action',asked={'key':'plain-value','client':'x','title':' '.join(SECRETS),'deep':[{'token':'zzz'}]})
        try:raise ValueError('Bearer abc.def '+SECRETS[0])
        except ValueError as e:self.j.error('Монтаж',e)
        text=self.j.path.read_text()
        for x in [*SECRETS,'plain-value','zzz','abc.def']:self.assertNotIn(x,text)
        self.assertEqual([r['k'] for r in self.j.read()],['action','error']);self.assertIn('ValueError',self.j.read()[1]['trace'])
    def test_grows_no_further_and_survives_a_torn_line(self):
        with patch.object(journal,'LIMIT',2000):
            for n in range(100):self.j.add('action',n=n)
        self.assertLess(self.j.path.stat().st_size+self.j.old.stat().st_size,4400);self.assertEqual(self.j.read()[-1]['n'],99)
        with self.j.path.open('a') as f:f.write('{"t":"2026')
        self.assertEqual(self.j.read()[-1]['n'],99)
        with patch.object(Path,'open',side_effect=OSError):self.j.add('x')
    def test_stages(self):
        s=journal.Stages()
        for x in ('Сцена 1 из 8 · Вырезаю фрагмент с 127.00 с','Сцена 2 из 8 · Вырезаю фрагмент с 9.5 с','Распознаю речь · 7%'):s.see(x);s.since-=2
        self.assertEqual({k:round(v) for k,v in s.done().items()},{'Сцена · Вырезаю фрагмент':4,'Распознаю речь':2})

class Report(unittest.TestCase):
    setUp=test_desk.DeskTests.setUp;tearDown=test_desk.DeskTests.tearDown;req=test_desk.DeskTests.req;seed=test_desk.DeskTests.seed;wait=test_desk.DeskTests.wait
    def test_from_a_complaint_to_a_summary(self):
        EP,CLIP=test_desk.EP,test_desk.CLIP
        p=self.seed();ep=p.parent;q=json.loads((ep/'queue.json').read_text());q['results'][0].update(source_spans=[[62,72],[80,90]],features={'motion':1,'speech':1,'power':1,'mood':'fight'});q['songs']=[[1300,1390]]
        (ep/'queue.json').write_text(json.dumps(q));(ep/'project.json').write_text(json.dumps({'cues':[[0,1,'Привет',[[0,1,'Привет']]]],'levels':[-20]}));(self.root/'.gemini.json').write_text(json.dumps({'key':SECRETS[1],'model':'m'}))
        go=lambda path,b:self.req(path,b)[0]
        self.assertEqual(go('/api/complain',{'episode':EP,'clip':CLIP,'reasons':[],'text':''}),400);self.assertEqual(go('/api/complain',{'episode':EP,'clip':CLIP,'reasons':['x'],'text':''}),400)
        self.assertEqual(go('/api/complain',{'episode':EP,'clip':CLIP,'reasons':['opening','boring'],'text':'влез опенинг'}),200)
        self.assertEqual(go('/api/edit',{'episode':EP,'clip':CLIP,'title':'Моё название','description':'д','tags':[]}),200)
        self.assertEqual(go('/api/note',{'text':'TypeError: x is null'}),200)
        x=json.loads(self.req('/api/queue?episode='+EP)[2])['results'][0];self.assertEqual((x['mark'],x['complaint']['text']),(-1,'влез опенинг'))
        d=json.loads(self.req('/api/digest')[2]);self.assertEqual((d['complaints'],d['version']),(1,app.VERSION));self.assertIn(['опенинг или эндинг',1],d['reasons']);self.assertGreaterEqual(d['errors'],3)
        self.assertEqual(go('/api/report',{'note':'склейка видна'}),200);text=self.req('/report')[2].decode()
        self.assertNotIn(SECRETS[1],text);found=journal.parse(text);self.assertEqual(found['note'],'склейка видна');self.assertEqual(found[EP+'/project']['cues'],[[0,1,'Привет']]);self.assertEqual(found[EP+'/texts'][CLIP]['title'],'Моё название')
        f=self.root/'r.txt';f.write_text(text,encoding='utf-8')
        out=subprocess.run([sys.executable,str(HOME/'tools/report.py'),str(f),'--out',str(self.root/'out')],capture_output=True,text=True);self.assertEqual(out.returncode,0,out.stderr)
        for w in ('склейка видна','влез опенинг','1:02–1:12','стало: Моё название','TypeError: x is null'):self.assertIn(w,out.stdout)
        self.assertTrue((self.root/'out'/EP/'project.json').is_file())
    def test_jobs_are_written_down(self):
        def work(report):report('Сцена 1 из 2 · 5%');raise RuntimeError('Кодек не найден')
        self.wait(self.d.new_job('Монтаж',work));self.wait(self.d.new_job('Тренды',lambda report:{}))
        a,b=[r for r in self.d.journal.read() if r['k'] in ('error','job')];self.assertEqual((a['where'],a['text']),('Монтаж','Кодек не найден'));self.assertIn('RuntimeError',a['trace']);self.assertEqual(b['job'],'Тренды')
    def test_one_version_everywhere(self):
        a,b,c=map(int,app.VERSION.split('.'));gradle=(HOME/'android/app/build.gradle.kts').read_text(encoding='utf-8')
        self.assertIn(f'versionName = "{app.VERSION}"',gradle);self.assertIn(f'versionCode = {a*1000000+b*10000+c}',gradle);self.assertIn('ShiroCut '+app.VERSION,(HOME/'README.md').read_text(encoding='utf-8').split('\n')[0])

if __name__=='__main__':unittest.main()
