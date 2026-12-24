import hashlib,io,os,tarfile,tempfile,threading,unittest,wave
from array import array
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path
from unittest.mock import patch
import asr,studio

def sound(path,parts):
    """[(seconds, loudness)] as a 16 kHz mono file."""
    with wave.open(str(path),'wb') as w:
        w.setparams((1,2,asr.RATE,0,'NONE',''))
        for seconds,loud in parts:w.writeframes(array('h',[loud if i//40%2 else -loud for i in range(int(seconds*asr.RATE))]).tobytes())

class Logic(unittest.TestCase):
    def test_cuts_in_pauses_and_skips_silence(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'a.wav';sound(p,[(14,8000),(1,0),(16,8000),(1,0),(5,8000),(60,0),(3,8000)])
            with wave.open(str(p),'rb') as w:pieces=[(a/asr.RATE,b/asr.RATE) for a,b in asr.cuts(w)]
        self.assertTrue(all(b-a<=asr.LONG for a,b in pieces))
        self.assertTrue(14<=pieces[0][1]<=15,pieces);self.assertTrue(31<=pieces[1][1]<=32,pieces)
        self.assertTrue(all(b<=60 or a>=60 for a,b in pieces),pieces)
        self.assertEqual(pieces[-1][1],100)
    def test_tokens_become_words(self):
        answer={'tokens':[' Что',' т','ы',' де','ла','ешь','?',' Я',' ','лу','ко'],'timestamps':[.1,.5,.6,.9,1.0,1.2,1.3,3,3.5,3.6,3.8]}
        words=asr.join(answer,10,20)
        self.assertEqual([w for *_,w in words],['Что','ты','делаешь?','Я','луко'])
        self.assertAlmostEqual(words[2][0],10.9);self.assertAlmostEqual(words[2][1],11.48)
        self.assertTrue(all(a<b for a,b,_ in words));self.assertTrue(all(x[1]<=y[0]+.081 for x,y in zip(words,words[1:])))
        self.assertEqual(asr.join({'tokens':[],'timestamps':[]},0,1),[])
        lines=asr.phrases(words)
        self.assertEqual([c.words for c in lines],['Что ты делаешь?','Я луко'])
        self.assertEqual(studio.phrases(lines)[0][2][2],'делаешь')
    def test_long_speech_is_split(self):
        words=[(i*.3,i*.3+.25,f'слово{i}'+(',' if i==8 else '')) for i in range(40)]
        lines=asr.phrases(words);self.assertEqual(sum(len(c.marks) for c in lines),40)
        self.assertLessEqual(max(len(c.marks) for c in lines),12);self.assertTrue(lines[0].words.endswith(','))

class Install(unittest.TestCase):
    def setUp(self):
        raw=io.BytesIO()
        with tarfile.open(fileobj=raw,mode='w:bz2') as t:
            for name in (*asr.FILES,'../../evil.txt'):
                i=tarfile.TarInfo('model/'+name);i.size=3;t.addfile(i,io.BytesIO(b'abc'))
        body=self.body=raw.getvalue()
        class H(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_GET(self):self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        s=HTTPServer(('127.0.0.1',0),H);threading.Thread(target=s.serve_forever,daemon=True).start();self.addCleanup(s.server_close);self.addCleanup(s.shutdown)
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.dir=Path(t.name)/'speech';self.url=f'http://127.0.0.1:{s.server_address[1]}/'
        engine=Path(t.name)/'engine';engine.write_bytes(b'x');p=patch.dict(os.environ,ZYABICK_ASR=str(engine));p.start();self.addCleanup(p.stop)
    def test_checked_download(self):
        s=asr.Speech(self.dir);seen=[]
        with patch.object(asr,'MODEL',(self.url,hashlib.sha256(self.body).hexdigest(),1)):s.install(seen.append)
        self.assertTrue(s.ready());self.assertEqual({p.name for p in self.dir.iterdir()},{*asr.FILES,'model.ok'});self.assertIn('100%',' '.join(seen))
        self.assertFalse(list(self.dir.parent.parent.glob('evil*')))
    def test_wrong_file_is_refused(self):
        s=asr.Speech(self.dir)
        with patch.object(asr,'MODEL',(self.url,'0'*64,1)),self.assertRaisesRegex(ValueError,'повреждён'):s.install(lambda m:None)
        self.assertFalse(s.ready());self.assertEqual(list(self.dir.iterdir()),[])

@unittest.skipUnless(os.getenv('ZYABICK_SPEECH'),'Set ZYABICK_SPEECH to a folder with the engine, the model and example.mp4')
class Real(unittest.TestCase):
    def test_real_speech(self):
        folder=Path(os.environ['ZYABICK_SPEECH']);(folder/'model.ok').write_text('test');said=[]
        words=asr.Speech(folder).words(folder/'example.mp4',said.append)
        text=' '.join(w for *_,w in words).lower()
        # example.mp4: the 11.29 s sample five times, starting every 25 seconds.
        starts=[a for a,_,w in words if w.lower().startswith('ничьих')]
        self.assertEqual(len(starts),5,text[:400])
        for n,t in enumerate(starts):self.assertAlmostEqual(t,25*n+.12,delta=.15)
        self.assertEqual(text.count('у лукоморья дуб зел'),5)
        self.assertFalse(list(folder.glob('tmp*')))

if __name__=='__main__':unittest.main()
