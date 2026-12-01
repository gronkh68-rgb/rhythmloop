import unittest

import autocut as ac
import effects as fx


class TestAutoCut(unittest.TestCase):
    def test_raster(self):
        self.assertEqual(ac.cut_points(0, 16, "bar", 1), [0, 4, 8, 12, 16])
        self.assertEqual(ac.cut_points(0, 16, "bar", 2), [0, 8, 16])
        self.assertEqual(ac.cut_points(0, 6, "beat", 2), [0, 2, 4, 6])
        self.assertEqual(ac.cut_points(2, 7, "beat", 2), [2, 4, 6, 7])
        self.assertEqual(ac.cut_points(0, 10, "bar", 1), [0, 4, 8, 10])
        self.assertEqual(ac.cut_points(0, 8.2, "bar", 1), [0, 4, 8.2])          # Rest < MIN_LEN wird verschmolzen
        self.assertEqual(ac.cut_points(5, 5, "bar"), [5])
        self.assertEqual(ac.cut_points(0, 12, "bar", 1, bar_beats=3), [0, 3, 6, 9, 12])

    def test_bass(self):
        on = [1.0, 2.5, 3.0, 5.0, 9.0, 20.0]
        self.assertEqual(ac.cut_points(0, 10, "bass", 1, onsets=on), [0, 1.0, 2.5, 3.0, 5.0, 9.0, 10])
        self.assertEqual(ac.cut_points(0, 10, "bass", 2, onsets=on), [0, 2.5, 5.0, 10])
        self.assertEqual(ac.cut_points(0, 10, "bass", 1, onsets=None), [0, 10])
        pts = ac.cut_points(0, 10, "bass", 1, onsets=[0.1, 0.2, 9.9, 5.0])      # zu kurze Schnitte verschmolzen
        for a, b in zip(pts, pts[1:]):
            self.assertGreaterEqual(b - a, ac.MIN_LEN - 1e-9)

    def test_reihenfolge(self):
        self.assertEqual(ac.order_clips([3, 5], 5, "seq"), [3, 5, 3, 5, 3])
        self.assertEqual(ac.order_clips([], 4), [])
        for seed in range(20):
            o = ac.order_clips([0, 1, 2], 40, "random", seed)
            self.assertEqual(len(o), 40)
            self.assertTrue(all(a != b for a, b in zip(o, o[1:])), (seed, o))
            self.assertEqual(set(o), {0, 1, 2})
        self.assertEqual(ac.order_clips([7], 3, "random"), [7, 7, 7])
        self.assertEqual(ac.order_clips([0, 1, 2], 9, "random", 4), ac.order_clips([0, 1, 2], 9, "random", 4))

    def test_plan(self):
        segs = ac.plan([0, 1], 4, 20, "bar", 1, trans="fade", trans_beats=1, pack="Cyberpunk", track=1)
        self.assertEqual([(s.start, s.length, s.clip) for s in segs], [(4, 4, 0), (8, 4, 1), (12, 4, 0), (16, 4, 1)])
        self.assertTrue(all(s.track == 1 for s in segs))
        self.assertEqual(segs[0].trans, "none")
        self.assertEqual(segs[1].trans, "fade")
        self.assertEqual(segs[0].fx, fx.pack_fx("Cyberpunk"))
        self.assertIsNot(segs[0].fx, segs[1].fx)                              # jedes Segment eigene Liste
        for a, b in zip(segs, segs[1:]):
            self.assertAlmostEqual(a.end, b.start)                            # lueckenlos
        self.assertEqual(ac.plan([], 0, 8), [])


if __name__ == "__main__":
    unittest.main()
