import unittest

import numpy as np

import rhythmloop as rl


def synth(n=60, period=12, flash=False):
    """Weiche, periodische 'Bilder' (Phase laeuft im Kreis, nach `period` Frames wieder am Anfang). flash: harter Treffer am Zyklusanfang."""
    k = np.arange(32)
    g = np.zeros((n, 32), np.float32)
    for i in range(n):
        g[i] = 60 + 50 * np.sin(2 * np.pi * (i % period) / period * (1 + k % 3) + k)
        if flash and i % period == 0:
            g[i] += 80
    return g


class TestRegion(unittest.TestCase):
    def test_frame_steps(self):
        g = np.array([[0, 0], [10, 10], [10, 10], [0, 0]], np.float32)
        self.assertEqual(list(rl.frame_steps(g)), [0, 10, 0, 10])
        self.assertEqual(len(rl.frame_steps(g[:1])), 1)

    def test_seam_score_periodic_loop_is_seamless(self):
        g = np.cumsum(np.ones((20, 16), np.float32), 0)                    # gleichmaessiger Verlauf
        self.assertGreater(rl.seam_score(g, 0, 20), 10)                    # Ende != Anfang: grosser Sprung
        loop = np.concatenate([g[:10], g[10:0:-1]])                         # hin und zurueck: nahtlos
        self.assertLess(rl.seam_score(loop, 0, len(loop)), 1.6)
        self.assertEqual(rl.seam_score(np.ones((5, 4), np.float32), 0, 5), 0.0)       # Stillstand
        self.assertEqual(rl.seam_score(g, 3, 1), 0.0)

    def test_confidence(self):
        self.assertEqual(rl.loop_confidence(1.0), 1.0)
        self.assertEqual(rl.loop_confidence(4.0), 0.0)
        self.assertAlmostEqual(rl.loop_confidence(2.5), 0.5)
        self.assertEqual(rl.loop_confidence(0.0), 0.0)                       # Doppelbild an der Naht ist genauso schlecht wie ein Sprung
        self.assertEqual(rl.seam_badness(0.5), 2.0)

    def test_analyze_region_matches_analyze_for_same_region(self):
        g = synth(flash=True)
        loop = rl.find_loop(g)
        a = rl.analyze_region(g, loop["start"], loop["length"], 25.0)
        hits, motion = rl.find_hits(g[loop["start"]:loop["start"] + loop["length"]])
        self.assertEqual([h["frame"] for h in a["hits"]], [h["frame"] for h in hits])
        self.assertEqual(a["motion"], [round(float(x), 3) for x in motion])
        self.assertEqual(a["loop"]["mode"], "manual")
        self.assertEqual(a["loop"]["length"], loop["length"])
        self.assertAlmostEqual(a["loop"]["seconds"], loop["length"] / 25.0, places=3)

    def test_analyze_region_clamps(self):
        g = synth(30)
        a = rl.analyze_region(g, 25, 100, 25.0)
        self.assertEqual((a["loop"]["start"], a["loop"]["length"]), (25, 5))
        a = rl.analyze_region(g, -4, 0, 25.0)
        self.assertEqual((a["loop"]["start"], a["loop"]["length"]), (0, 1))
        self.assertTrue(a["hits"])

    def test_optimize_loop_finds_the_period(self):
        g = synth(60, 12)
        s, L, sc = rl.optimize_loop(g, 3, 25, radius=6)                      # Wunsch: 25 Frames ab 3 -> knapp neben 2 Perioden
        self.assertEqual(L % 12, 0, (s, L, sc))                              # nicht 25: dort waere das letzte Frame gleich dem ersten (Doppelbild)
        self.assertGreater(sc, 0.4)
        self.assertLessEqual(abs(s - 3), 6)
        s2, L2, sc2 = rl.optimize_loop(g, 0, 24, radius=0)                   # radius 0: bleibt
        self.assertEqual((s2, L2), (0, 24))
        self.assertGreater(sc2, 0.4)

    def test_anchor_candidates(self):
        g = synth(60, 12, flash=True)
        c = rl.anchor_candidates(g, 12, 24)
        self.assertTrue(c and all(12 <= x["frame"] < 36 for x in c))
        self.assertIn(c[0]["frame"] % 12, (0, 1))                            # der harte Schnitt am Zyklusanfang (Einsprung bzw. Ausstieg)
        self.assertEqual(c[0]["kind"], "Treffer")
        self.assertLessEqual(len(rl.anchor_candidates(g, 0, 60, limit=2)), 2)


if __name__ == "__main__":
    unittest.main()
