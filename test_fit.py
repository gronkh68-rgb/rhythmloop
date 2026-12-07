import os
import subprocess
import tempfile
import types
import unittest

import numpy as np

import compose as cp
import rhythmloop as rl


def portrait(h=60, w=30):
    """Hochkant-Testbild mit Farbverlauf und Rahmen (damit Spiegelung und Weichzeichnen erkennbar sind)."""
    img = np.zeros((h, w, 3), np.uint8)
    img[..., 0] = np.linspace(40, 255, w, dtype=np.uint8)[None, :]
    img[..., 1] = np.linspace(255, 40, h, dtype=np.uint8)[:, None]
    img[..., 2] = 120
    img[:, :2] = (255, 255, 0)
    img[:, -2:] = (0, 255, 255)
    return img


class TestFit(unittest.TestCase):
    W, H = 160, 90

    def fit(self, img, mode, **kw):
        return cp.fit_frame(img, self.W, self.H, mode, **kw)

    def test_alle_modi_gueltig(self):
        for img in (portrait(), portrait(30, 60), portrait(90, 160), portrait(13, 7), portrait(91, 161)):
            for mode in cp.FITS:
                o = self.fit(img, mode)
                self.assertEqual((o.shape, o.dtype), ((self.H, self.W, 3), np.uint8), (mode, img.shape))

    def test_fit_size(self):
        self.assertEqual(cp.fit_size(30, 60, 160, 90), (45, 90))
        self.assertEqual(cp.fit_size(160, 90, 160, 90), (160, 90))
        self.assertEqual(cp.fit_size(640, 480, 160, 90), (120, 90))
        w, h = cp.fit_size(7, 3, 160, 90)
        self.assertTrue(w <= 160 and h <= 90)

    def test_mitte_ist_das_scharfe_bild_in_allen_modi(self):
        img = portrait()
        box = self.fit(img, "contain")
        for mode in cp.FIT_BG:
            o = self.fit(img, mode)
            x0, x1 = (self.W - 45) // 2, (self.W - 45) // 2 + 45
            self.assertTrue(np.array_equal(o[:, x0:x1], box[:, x0:x1]), mode)          # Vordergrund exakt wie bei "Einpassen"

    def test_contain_balken_schwarz_sonst_gefuellt(self):
        img = portrait()
        self.assertEqual(int(self.fit(img, "contain")[:, :10].max()), 0)
        for mode in ("blur", "mirror", "tile"):
            o = self.fit(img, mode, bg_dim=0.0)
            self.assertGreater(int(o[:, :10].max()), 60, mode)
            self.assertGreater(int(o[:, -10:].max()), 60, mode)

    def test_dim_und_farbe(self):
        img = portrait()
        bright = self.fit(img, "blur", bg_dim=0.0)[:, :10].astype(float).mean()
        dark = self.fit(img, "blur", bg_dim=0.8)[:, :10].astype(float).mean()
        self.assertLess(dark, bright * 0.35)
        self.assertEqual(int(self.fit(img, "blur", bg_dim=1.0)[:, :10].max()), 0)
        o = self.fit(img, "color", bg_color="#ff2a55")
        self.assertEqual(tuple(int(v) for v in o[5, 5]), (255, 42, 85))
        self.assertEqual(tuple(int(v) for v in o[45, -3]), (255, 42, 85))
        self.assertEqual(int(self.fit(img, "color", bg_color="#00ff00", bg_dim=0.9)[5, 5, 1]), 255)     # Farbe wird nicht abgedunkelt

    def test_unscharf_ist_weicher_als_original(self):
        img = portrait()
        sharp = self.fit(img, "mirror", bg_blur=0.0, bg_dim=0.0)[:, :40].astype(float)
        soft = self.fit(img, "mirror", bg_blur=1.0, bg_dim=0.0)[:, :40].astype(float)
        grad = lambda a: np.abs(np.diff(a, axis=1)).mean()                    # noqa: E731
        self.assertLess(grad(soft), grad(sharp) * 0.8)

    def test_spiegelung_ist_an_der_naht_stetig(self):
        img = portrait()
        o = self.fit(img, "mirror", bg_blur=0.0, bg_dim=0.0)
        x0 = (self.W - 45) // 2
        self.assertTrue(np.array_equal(o[:, x0 - 1], o[:, x0]), "erste Spiegelspalte = Randspalte des Bildes")
        self.assertTrue(np.array_equal(o[:, x0 - 3], o[:, x0 + 2]))
        t = self.fit(img, "tile", bg_blur=0.0, bg_dim=0.0)
        self.assertTrue(np.array_equal(t[:, x0 - 1], t[:, x0 + 44]), "Kacheln: links schliesst mit der Aussenspalte des Bildes an")
        self.assertFalse(np.array_equal(t[:, :x0], o[:, :x0]))

    def test_quer_in_hochkant_oben_unten(self):
        img = portrait(30, 60)
        o = cp.fit_frame(img, 90, 160, "blur", 0.4, 0.0)
        self.assertGreater(int(o[:10].max()), 60)
        self.assertGreater(int(o[-10:].max()), 60)
        m = cp.fit_frame(img, 90, 160, "mirror", 0.0, 0.0)
        y0 = (160 - 45) // 2
        self.assertTrue(np.array_equal(m[y0 - 1], m[y0]))                       # senkrecht gespiegelt

    def test_gleiche_form_unveraendert(self):
        img = portrait(90, 160)
        for mode in cp.FITS:
            self.assertIs(cp.fit_frame(img, 160, 90, mode), img)
        o = cp.fit_frame(portrait(45, 80), 160, 90, "blur")                     # gleiche Form, anderes Mass: kein Hintergrund noetig
        self.assertEqual(o.shape, (90, 160, 3))

    def test_seg_felder(self):
        s = cp.Seg(fit="mirror", bg_blur=0.3, bg_dim=0.6, bg_color="#112233")
        self.assertEqual(cp.Seg.from_dict(s.to_dict()), s)
        b = cp.Seg.from_dict({"fit": "x", "bg_blur": 9, "bg_dim": -3, "bg_color": "rot"})
        self.assertEqual((b.fit, b.bg_blur, b.bg_dim, b.bg_color), ("cover", 1.0, 0.0, "#000000"))
        self.assertEqual(cp.Seg.from_dict({"fit": "blur"}).fit, "blur")
        self.assertEqual((cp.Seg().bg_blur, cp.Seg().bg_dim), (0.5, 0.35))


class TestFitExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        p = os.path.join(cls.d, "hoch.gif")
        subprocess.run([rl._ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=90x160:rate=10:duration=1", p], check=True)
        ana = rl.analyze(p)
        cls.clips = [types.SimpleNamespace(path=p, ana=ana, plan=rl.ClipPlan(ana["loop"]["length"], ana["hits"], 1))]

    def render(self, **kw):
        out = os.path.join(self.d, "o_%s.mp4" % kw.get("fit", "x"))
        cp.export_project([cp.Seg(start=0, length=2, clip=0, **kw)], self.clips, 120.0, (320, 180), 10, out)
        info = rl.probe(out)
        self.assertEqual((info["width"], info["height"]), (320, 180))
        return rl.read_frames(out, 10, 320, 180)

    def test_export_modi(self):
        box = self.render(fit="contain")
        self.assertLess(int(box[3][:, :60].max()), 40)                                  # schwarze Balken links
        for mode in ("blur", "mirror", "tile"):
            fr = self.render(fit=mode, bg_dim=0.0)
            self.assertGreater(int(fr[3][:, :60].max()), 90, mode)                      # Seitenflaeche gefuellt
            self.assertGreater(int(fr[3][:, -60:].max()), 90, mode)
            x0 = (320 - 101) // 2
            self.assertLess(abs(float(fr[3][:, x0 + 10:x0 + 90].astype(float).mean()) - float(box[3][:, x0 + 10:x0 + 90].astype(float).mean())), 6, mode)   # Mitte wie bei contain
        col = self.render(fit="color", bg_color="#ff0000")
        self.assertGreater(int(col[3][90, 10, 0]), 200)
        self.assertLess(int(col[3][90, 10, 1]), 60)

    def test_export_raeumt_auf(self):
        before = {n for n in os.listdir(tempfile.gettempdir()) if n.startswith("rl_export_")}
        self.render(fit="blur")
        after = {n for n in os.listdir(tempfile.gettempdir()) if n.startswith("rl_export_")}
        self.assertEqual(after - before, set())


if __name__ == "__main__":
    unittest.main()
