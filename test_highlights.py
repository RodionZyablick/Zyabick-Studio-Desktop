import unittest
import autocut,episode,titles
from studio import Cue
from autocut import continuous_plan,montage_plan

class ContinuousHighlights(unittest.TestCase):
    def test_keeps_take_whole_and_boundary_outside_dialogue(self):
        speech=[(0,4),(8,15),(35,46)]
        [(start,length)]=continuous_plan(60,40,0,60,[7]*120,speech)
        self.assertEqual(length,40)
        self.assertGreaterEqual(start,0)
        self.assertLessEqual(start+length,60)
        for a,b in speech:
            self.assertFalse(a+.05<start<b-.05)
            self.assertFalse(a+.05<start+length<b-.05)

    def test_prefers_action_inside_provided_scene_not_other_scenes(self):
        motion=[24]*160+[0]*80+[20]*80
        [(start,length)]=continuous_plan(160,40,100,160,motion,[])
        self.assertAlmostEqual(start,120,delta=.5)
        self.assertEqual(length,40)

    def test_respects_a_scene_with_no_slack(self):
        self.assertEqual(continuous_plan(99,40,59,99,[5]*198,[(60,75)]),[(59.,40.)])

    def test_never_outputs_out_of_bounds_when_source_is_short(self):
        with self.assertRaises(ValueError):
            continuous_plan(39.8,40,0,39.8,[],[])

class Montage(unittest.TestCase):
    # Three-second lines with half-second pauses, as in a lively dialogue.
    lines=[(t,t+3,'Это целая фраза.') for t in [x*3.5+1 for x in range(20)]]
    def check(self,spans,lines=()):
        self.assertTrue(all(7-1e-6<=n<=14+1e-6 for _,n in spans),spans)
        self.assertTrue(all(3-1e-6<=b[0]-a[0]-a[1]<=20 for a,b in zip(spans,spans[1:])),spans)
        for t in [t for a,n in spans for t in (a,a+n)]:
            self.assertFalse(any(a+.05<t<b-.05 for a,b,_ in lines),(t,spans))
    def test_two_to_four_takes_between_phrases(self):
        self.check(montage_plan(80,0,75,[5]*160,self.lines),self.lines)
        for n in (2,3,4):
            spans=montage_plan(80,0,75,[5]*160,self.lines,takes=n)
            self.check(spans,self.lines);self.assertEqual(len(spans),n)
            self.assertAlmostEqual(sum(x for _,x in spans),32 if n>2 else 26,delta=2.1)
    def test_short_scene_gets_fewer_takes(self):
        self.assertEqual(len(montage_plan(30,0,30,[5]*60,[],takes=4)),3)
        self.assertEqual(len(montage_plan(23,0,23,[5]*46,[])),2)
        with self.assertRaises(ValueError):montage_plan(16,0,16,[5]*32,[])
    def test_wide_skips(self):
        spans=montage_plan(110,0,105,[5]*220,self.lines+[(t,t+3,'Ещё фраза.') for t in range(72,104,4)],takes=3,skip='wide')
        self.assertEqual(len(spans),3)
        self.assertTrue(all(8-1e-6<=b[0]-a[0]-a[1]<=35 for a,b in zip(spans,spans[1:])),spans)
        self.assertEqual(len(montage_plan(24,0,24,[5]*48,[],skip='wide')),2)
    def test_skips_the_dull_part(self):
        spans=montage_plan(60,0,60,[15]*26+[0]*24+[15]*70,[],takes=2)
        self.assertFalse(any(a<24 and a+n>14 for a,n in spans),spans)
    def test_joins_at_shot_changes(self):
        changes=[2.2,15.4,19.3,32.6]
        spans=montage_plan(36,0,36,[5]*72,[],changes,takes=2)
        self.assertTrue(all(min(abs(t-c) for c in changes)<.05 for a,n in spans for t in (a,a+n)),spans)
    def test_does_not_split_a_sentence_between_lines(self):
        lines=[(1,7,'Я давно хотел'),(7.1,13,'сказать тебе.'),(13.1,19,'Но ты не'),(19.1,26,'слушал меня.'),(30,41,'Теперь уже поздно.')]
        spans=montage_plan(45,0,45,[5]*90,lines,takes=2);self.check(spans,lines)
        self.assertFalse(any(7<=t<=7.1 for a,n in spans for t in (a,a+n)),spans)
    def test_teaser_keeps_takes_whole(self):
        spans=[(0.,13.),(20.,13.)]
        self.assertEqual(episode.teaser(spans,[Cue(24,26,'Кто ты такой?!')])[1:],spans)
    def test_ends_on_a_strong_line(self):
        lines=[(t,t+2.8,'Просто обычные слова.') for t in range(0,60,3)]
        lines[13]=(39,41.8,'Кто ты такой?!')
        spans=montage_plan(60,0,60,[5]*120,lines,takes=2,strength=titles.strength);self.check(spans,lines)
        self.assertTrue(41.8<=sum(spans[-1])<=42.1 or any(-.05<=39-a<=.7 for a,_ in spans),spans)
    def test_loud_moment_is_chosen(self):
        level=[-30]*160
        for i in range(80,132):level[i]=-15
        hot=autocut.interest([5]*160,level,[],80);self.assertGreater(hot[100],hot[20]+5)
        spans=montage_plan(80,0,80,hot,[],takes=2)
        self.assertGreater(sum(max(0,min(a+n,66)-max(a,40)) for a,n in spans),18,spans)
    def test_song_is_not_a_scene(self):
        lines=[(t,t+3) for t in range(0,60,4)]+[(t,t+3) for t in range(150,900,4)]
        hot=autocut.interest([20]*1800,[],lines,900)
        self.assertEqual(set(hot[130:290]),{0});self.assertEqual(hot[40],20);self.assertEqual(hot[1000],20)
        self.assertEqual(autocut.interest([20]*400,[],lines[:15],200)[200],20)
