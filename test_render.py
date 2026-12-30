"""A phone kills FFmpeg in the middle of a clip: the montage has to end with whole files or with an honest reason."""
import subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import autocut,episode

ASS='[Script Info]\nPlayResX: 540\nPlayResY: 540\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize\nStyle: D,Arial,40\n[Events]\nFormat: Start, End, Style, Text\nDialogue: 0:00:01.00,0:00:05.00,D,test\n'

class Killed(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.w=Path(t.name);ff=autocut.binary('ffmpeg')
        subprocess.run([ff,'-v','error','-f','lavfi','-i','testsrc=s=640x360:d=20:r=24','-f','lavfi','-i','sine=d=20','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-c:a','aac','-shortest',str(self.w/'s.mp4')],check=True)
        subprocess.run([ff,'-v','error','-f','lavfi','-i','color=red:s=200x60','-frames:v','1',str(self.w/'b.png')],check=True);(self.w/'Short.ass').write_text(ASS)
    def go(self,error,times,clean):
        real,seen=autocut._run,[]
        def run(cmd,path=None,env=None,tell=None):
            seen.append(cmd)
            if len(seen)<=times:
                (self.w/'out.mp4').write_bytes(b'half');raise error
            return real(cmd,path,env,tell)
        with patch.object(autocut,'_run',run):autocut.render(self.w/'s.mp4',self.w,[(2,5),(10,5)],0,1,540,540,30,True,'out.mp4',banner=(str(self.w/'b.png'),200,60,3,20,20),clean=clean)
        return seen
    def length(self,name):return float(autocut.run([autocut.binary('ffprobe'),'-v','error','-show_entries','format=duration','-of','csv=p=0',str(self.w/name)]))
    def test_lighter_second_time(self):
        for clean in ('clean.mp4',None):
            for error in (autocut.Killed('память'),autocut.MediaCommandError('Cannot allocate memory')):
                seen=self.go(error,1,clean);self.assertAlmostEqual(self.length('out.mp4'),10,delta=.15);self.assertEqual(seen[1][seen[1].index('-threads')+1],'1')
        self.assertAlmostEqual(self.length('clean.mp4'),10,delta=.15)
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
        def broken():raise autocut.MediaCommandError('one\nInvalid data found')
        got=episode.make_clip({'look':'zyablick','cues':[],'work':'x','event':'','width':540,'crop':True},self.w/'s.mp4',self.w/'c',1,broken,set(),None,None,print)
        self.assertEqual(got['state'],'failed');self.assertIn('Причина: Invalid data found',got['reason']);self.assertIn('one',got['error'])

if __name__=='__main__':unittest.main()
