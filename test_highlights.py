import unittest
from autocut import continuous_plan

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
