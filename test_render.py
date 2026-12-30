"""A phone kills FFmpeg in the middle of a clip: the montage has to end with whole files or with an honest reason."""
import re,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import autocut,episode

ASS='[Script Info]\nPlayResX: 540\nPlayResY: 540\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize\nStyle: D,Arial,40\n[Events]\nFormat: Start, End, Style, Text\nDialogue: 0:00:01.00,0:00:05.00,D,test\n'

class Killed(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.w=Path(t.name);ff=autocut.binary('ffmpeg')
        subprocess.run([ff,'-v','error','-f','lavfi','-i','testsrc=s=640x360:d=20:r=24','-f','lavfi','-i','sine=d=20','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-c:a','aac','-shortest',str(self.w/'s.mp4')],check=True)
        subprocess.run([ff,'-v','error','-f','lavfi','-i','color=red:s=200x60','-frames:v','1',str(self.w/'b.png')],check=True);(self.w/'Short.ass').write_text(ASS)
    def go(self,error,times,clean,joins=()):
        real,seen=autocut._run,[]
        def run(cmd,path=None,env=None,tell=None):
            seen.append(cmd)
            if len(seen)<=times:
                (self.w/'out.mp4').write_bytes(b'half');raise error
            return real(cmd,path,env,tell)
        with patch.object(autocut,'_run',run):autocut.render(self.w/'s.mp4',self.w,[(2,5),(10,5)],0,1,540,540,30,True,'out.mp4',banner=(str(self.w/'b.png'),200,60,3,20,20),clean=clean,joins=joins)
        return seen
    def length(self,name):return float(autocut.run([autocut.binary('ffprobe'),'-v','error','-show_entries','format=duration','-of','csv=p=0',str(self.w/name)]))
    def test_lighter_second_time(self):
        for clean in ('clean.mp4',None):
            for error in (autocut.Killed('память'),autocut.MediaCommandError('Cannot allocate memory')):
                seen=self.go(error,1,clean);self.assertAlmostEqual(self.length('out.mp4'),10,delta=.15);self.assertEqual(seen[1][seen[1].index('-threads')+1],'1')
        self.assertAlmostEqual(self.length('clean.mp4'),10,delta=.15)
    def test_dissolve_has_a_steady_rate(self):
        # FFmpeg 7 in the phone loses the rate after trim and setpts; 6.1 forgives it, so the graph itself is looked at.
        for melts in ((.2,.2),(.2,0),(0,.2)):
            with patch.object(autocut,'_run') as run:autocut.render(self.w/'s.mp4',self.w,[(2,4),(8,4),(14,4)],0,1,540,540,60,True,'out.mp4',joins=[(.3,m) for m in melts])
            cmd=run.call_args[0][0];chains=cmd[cmd.index('-filter_complex')+1].split(';');fades=[c for c in chains if 'xfade' in c]
            self.assertEqual(len(fades),sum(m>0 for m in melts))
            for c in fades:
                for label in re.findall(r'\[(\w+)\]',c)[:2]:self.assertRegex(next(x for x in chains if x.endswith(f'[{label}]')),r',fps=60\[\w+\]$')
    def test_plain_join_when_the_dissolve_fails(self):
        seen=self.go(autocut.MediaCommandError('xfade'),1,None,[(.3,.2)])
        self.assertTrue(any('xfade' in x for x in seen[0]));self.assertFalse(any('xfade' in x for x in seen[1]));self.assertAlmostEqual(self.length('out.mp4'),10,delta=.15)
    def test_no_space_is_not_tried_again(self):
        with self.assertRaisesRegex(autocut.MediaCommandError,'No space'):self.go(autocut.MediaCommandError('No space left on device'),1,None)
        with self.assertRaisesRegex(autocut.Killed,'память'):self.go(autocut.Killed('память'),2,None)
    def test_other_programs_start_over_too(self):
        n=[]
        def run(cmd,*a):
            n.append(cmd)
            if len(n)==1:raise autocut.Killed('x')
            return b'ok'
        with patch.object(autocut,'_run',run):self.assertEqual(autocut.run(['ffmpeg','-nostdin','-i','a','b']),b'ok')
        self.assertEqual(n[1][:2],['ffmpeg','-y'])
    def test_reason_is_told(self):
        def broken():raise autocut.MediaCommandError('Invalid data found\nNothing was written')
        got=episode.make_clip({'look':'zyablick','cues':[],'work':'x','event':'','width':540,'crop':True},self.w/'s.mp4',self.w/'c',1,broken,set(),None,None,print)
        self.assertEqual(got['state'],'failed');self.assertIn('Причина: Invalid data found',got['reason']);self.assertIn('Nothing was',got['error'])

if __name__=='__main__':unittest.main()
