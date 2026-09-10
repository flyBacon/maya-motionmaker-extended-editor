"""Pure layout regression, runnable with Python without Maya or Qt."""
import importlib.util
import pathlib
import sys
import unittest
path = pathlib.Path(__file__).resolve().parents[1] / 'motionmaker_extended' / 'timeline_layout.py'
spec = importlib.util.spec_from_file_location('timeline_layout', path)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
Clip, Plan = module.LayoutClip, module.TimelineLayoutPlan


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.p = Plan([Clip(k,k,'character','generator','action',s,s+11) for k,s in [('A',25),('B',100),('C',250)]],24)

    def test_group_drag_duration(self):
        self.p.move(['A','B'],400)
        self.assertEqual(self.p.clips['A'].start,425)
        self.assertEqual(self.p.clips['B'].end-self.p.clips['B'].start,11)
        self.assertEqual(len(self.p.moved),2)

    def test_compact(self):
        self.p.compact()
        self.assertEqual([c.start for c in self.p.clips.values()],[25,85,145])
        self.assertFalse(self.p.conflicts())

    def test_compact_selected_does_not_move_others(self):
        self.p.compact(['B','C'])
        self.assertEqual(self.p.clips['A'].start,25)
        self.assertEqual(self.p.clips['C'].start,160)

    def test_reserved_collision(self):
        self.p.move(['B'],-16)
        self.assertEqual(self.p.conflicts(),{'A','B'})
        self.p.move(['B'],1)
        self.assertFalse(self.p.conflicts())

    def test_snap(self):
        delta,guide = self.p.snap_delta(['B'],-13,3)
        self.assertEqual(delta,-15)
        self.assertEqual(guide,61)

    def test_integer(self):
        self.assertEqual(self.p.snap_delta(['C'],2.3,1),(2,None))

    def test_reset(self):
        self.p.move(['B'],80)
        self.p.reset()
        self.assertEqual(self.p.clips,self.p.original)

    def test_swap(self):
        self.p.move(['A'],75)
        self.p.move(['B'],-75)
        self.assertFalse(self.p.conflicts())

    def test_arbitrary_reorder(self):
        self.p.move(['C'],-225)
        self.p.move(['A'],225)
        self.p.compact()
        self.assertEqual([c.name for c in sorted(self.p.clips.values(),key=lambda c:c.start)],['C','B','A'])
        self.p.compact(order='name',gap=3)
        self.assertEqual([c.start for c in self.p.clips.values()],[25,88,151])

    def test_character_isolation(self):
        c=Clip('D','D','other','g','a',25,36)
        self.p.clips['D']=c
        self.p.original['D']=c
        self.assertFalse(self.p.conflicts())
        self.p.compact()
        self.assertEqual(self.p.clips['D'],c)

    def test_nonfinite(self):
        with self.assertRaises(ValueError): self.p.move(['A'],float('nan'))


if __name__ == '__main__':
    unittest.main()
