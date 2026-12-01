import unittest

import numpy as np

import compose as cp
import effects as fx
from test_compose import SolidProvider, SIZE, mean_rgb


def noise(w=96, h=54, seed=1):
    return np.random.RandomState(seed).randint(0, 256, (h, w, 3)).astype(np.uint8)


class TestEffects(unittest.TestCase):
    def test_alle_effekte_gueltig(self):
        for w, h in ((96, 54), (101, 57)):
            img = noise(w, h)
            for k in fx.EFFECTS:
                for c in fx.COLORS:
                    for a in (0.01, 0.5, 1.0):
                        o = fx.apply_effect(img, k, a, 1.3, c)
                        self.assertEqual((o.shape, o.dtype), (img.shape, np.uint8), (k, c, a))

    def test_ohne_wirkung_unveraendert(self):
        img = noise()
        for k in fx.EFFECTS:
            self.assertIs(fx.apply_effect(img, k, 0.0, 0.0), img, k)
        self.assertIs(fx.apply_fx(img, [fx.make_fx("flash", 1.0, "bass")], 2.0, 0.0), img)   # Puls 0 (keine Hits)

    def test_deterministisch_und_eingabe_unveraendert(self):
        img = noise()
        keep = img.copy()
        for k in fx.EFFECTS:
            a = fx.apply_effect(img, k, 0.7, 2.2)
            b = fx.apply_effect(img, k, 0.7, 2.2)
            self.assertTrue(np.array_equal(a, b), k)
        self.assertTrue(np.array_equal(img, keep))

    def test_wirkung_sichtbar(self):
        img = noise()
        for k in fx.EFFECTS:
            if k == "mirror":
                continue
            o = fx.apply_effect(img, k, 1.0, 1.0)
            self.assertFalse(np.array_equal(o, img), k)
        flat = np.full((20, 20, 3), 100, np.uint8)
        self.assertEqual(mean_rgb(fx.apply_effect(flat, "strobe", 1.0, 0)), (10, 10, 10))
        self.assertEqual(mean_rgb(fx.apply_effect(flat, "invert", 1.0, 0)), (155, 155, 155))
        w = fx.apply_effect(flat, "flash", 1.0, 0, "weiss")
        self.assertGreater(mean_rgb(w)[0], 200)
        self.assertEqual(fx.apply_effect(flat, "zoom", 1.0, 0).shape, flat.shape)

    def test_pulse(self):
        self.assertEqual(fx.pulse("always", 3.3), 1.0)
        self.assertAlmostEqual(fx.pulse("beat", 2.0), 1.0)
        self.assertLess(fx.pulse("beat", 2.5), fx.pulse("beat", 2.1))
        self.assertAlmostEqual(fx.pulse("bar", 8.0, 4.0), 1.0)
        self.assertLess(fx.pulse("bar", 9.0, 4.0), 1.0)
        self.assertEqual(fx.pulse("bass", 3.0, 4.0, None), 0.0)
        self.assertEqual(fx.pulse("bass", 0.5, 4.0, [1.0]), 0.0)          # vor dem ersten Hit
        on = [1.0, 3.0]
        self.assertAlmostEqual(fx.pulse("bass", 3.0, 4.0, on), 1.0)
        self.assertLess(fx.pulse("bass", 3.5, 4.0, on), 0.3)
        self.assertGreater(fx.pulse("bass", 1.0, 4.0, on), fx.pulse("bass", 2.9, 4.0, on))
        self.assertEqual(fx.pulse("unbekannt", 1.0), 0.0)

    def test_clean_fx(self):
        r = fx.clean_fx([{"type": "zoom", "amount": 5, "trigger": "x", "color": "pink"}, {"type": "nix"}, 3,
                         {"type": "glitch", "amount": "a"}] + [{"type": "flash"}] * 10)
        self.assertEqual(len(r), fx.MAX_FX)
        self.assertEqual(r[0], {"type": "zoom", "amount": 1.0, "trigger": "beat", "color": "cyan"})
        self.assertEqual(r[1]["amount"], 0.6)
        self.assertEqual(fx.clean_fx("kaputt"), [])
        for name in fx.PACKS:
            self.assertEqual(fx.clean_fx(fx.pack_fx(name)), fx.pack_fx(name))


class TestMultiTrack(unittest.TestCase):
    def make(self, segs, bpm=120.0, **kw):
        self.prov = SolidProvider(SIZE)
        return cp.Composer(segs, bpm, SIZE, self.prov, 0.0, **kw)

    def at(self, c, beats):
        return c.render(beats * c.spb)

    def test_seg_felder_rundlauf_und_pruefung(self):
        s = cp.Seg(clip=1, track=2, opacity=0.4, blend="add", scale=0.3, px=0.8, py=0.2, tx=0.3, ty=0.7,
                   fx=[fx.make_fx("zoom", 0.5, "bass", "gelb")])
        self.assertEqual(cp.Seg.from_dict(s.to_dict()), s)
        b = cp.Seg.from_dict({"track": 9, "opacity": 3, "blend": "x", "scale": 0, "px": -4, "tx": -7, "fx": "k"})
        self.assertEqual((b.track, b.opacity, b.blend, b.scale, b.px, b.tx, b.fx), (3, 1.0, "normal", 0.1, 0.0, -1.0, []))
        self.assertEqual(cp.Seg.from_dict({"tx": 0.4}).tx, 0.4)
        a, c = cp.Seg(), cp.Seg()
        a.fx.append(fx.make_fx("zoom"))
        self.assertEqual(c.fx, [])                                       # keine geteilte Standardliste

    def test_overlay_deckkraft_und_pip(self):
        base = cp.Seg(start=0, length=8, clip=0)
        c = self.make([base, cp.Seg(start=0, length=8, clip=1, track=1, opacity=0.5)])
        self.assertEqual(mean_rgb(self.at(c, 2)), (128, 0, 128))
        c = self.make([base, cp.Seg(start=0, length=8, clip=1, track=1, opacity=1.0, scale=0.5, px=0.5, py=0.5)])
        f = self.at(c, 2)
        self.assertEqual(tuple(f[18, 32]), (0, 0, 255))                  # Mitte: PiP
        self.assertEqual(tuple(f[1, 1]), (255, 0, 0))                    # Rand: Hintergrund
        c = self.make([base, cp.Seg(start=0, length=8, clip=1, track=1, scale=0.25, px=0.9, py=0.9)])
        f = self.at(c, 2)
        self.assertEqual(tuple(f[30, 58]), (0, 0, 255))                  # PiP unten rechts
        self.assertEqual(tuple(f[18, 32]), (255, 0, 0))

    def test_overlay_nur_im_zeitfenster_und_reihenfolge(self):
        c = self.make([cp.Seg(start=0, length=8, clip=0), cp.Seg(start=2, length=2, clip=1, track=1),
                       cp.Seg(start=2, length=2, clip=2, track=2)])
        self.assertEqual(mean_rgb(self.at(c, 1)), (255, 0, 0))
        self.assertEqual(mean_rgb(self.at(c, 3)), (0, 255, 0))           # hoehere Spur liegt oben
        self.assertEqual(mean_rgb(self.at(c, 5)), (255, 0, 0))
        self.assertAlmostEqual(c.end_beats(), 8.0)

    def test_blendmodi(self):
        base = cp.Seg(start=0, length=4, clip=0)       # rot
        add = self.make([base, cp.Seg(start=0, length=4, clip=1, track=1, blend="add")])
        self.assertEqual(mean_rgb(self.at(add, 1)), (255, 0, 255))
        mul = self.make([base, cp.Seg(start=0, length=4, clip=1, track=1, blend="multiply")])
        self.assertEqual(mean_rgb(self.at(mul, 1)), (0, 0, 0))
        scr = self.make([base, cp.Seg(start=0, length=4, clip=2, track=1, blend="screen")])
        self.assertEqual(mean_rgb(self.at(scr, 1)), (255, 255, 0))

    def test_overlay_einblenden_und_uebergang(self):
        c = self.make([cp.Seg(start=0, length=8, clip=0), cp.Seg(start=0, length=4, clip=1, track=1, fade_in=2)])
        self.assertEqual(mean_rgb(self.at(c, 0)), (255, 0, 0))
        self.assertEqual(mean_rgb(self.at(c, 1)), (128, 0, 128))
        self.assertEqual(mean_rgb(self.at(c, 2)), (0, 0, 255))
        c = self.make([cp.Seg(start=0, length=8, clip=0), cp.Seg(start=0, length=4, clip=1, track=1),
                       cp.Seg(start=4, length=4, clip=2, track=1, trans="wipe", trans_beats=2)])
        f = self.at(c, 4)
        self.assertEqual(tuple(int(v) for v in f[18, 32]), (0, 128, 128))   # exakt 50 % Blau + 50 % Gruen

    def test_effekte_im_composer(self):
        seg = cp.Seg(start=0, length=8, clip=0, fx=[fx.make_fx("strobe", 1.0, "beat")])
        c = self.make([seg])
        self.assertLess(mean_rgb(self.at(c, 1.0))[0], 40)                # Puls-Spitze auf Beat -> dunkel
        self.assertGreater(mean_rgb(self.at(c, 1.95))[0], 240)           # kurz vor dem naechsten Beat -> kaum Wirkung
        seg = cp.Seg(start=0, length=8, clip=0, fx=[fx.make_fx("strobe", 1.0, "bass")])
        c = self.make([seg], onsets=[2.0])
        self.assertEqual(mean_rgb(self.at(c, 1.0))[0], 255)              # vor dem Hit: nichts
        self.assertLess(mean_rgb(self.at(c, 2.0))[0], 40)                # auf dem Hit
        seg = cp.Seg(start=0, length=8, clip=0, fx=[fx.make_fx("strobe", 1.0, "bar")])
        c = self.make([seg], bar_beats=3.0)
        self.assertLess(mean_rgb(self.at(c, 3.0))[0], 40)
        self.assertGreater(mean_rgb(self.at(c, 4.9))[0], 200)

    def test_text_position_und_rects(self):
        t = cp.Seg(kind="text", start=0, length=8, text="HALLO", size=15, anim_in="none", anim_out="none")
        c = self.make([cp.Seg(start=0, length=8, clip=2), t])
        (s, (x, y, w, h)), = c.text_rects(1.0)
        self.assertIs(s, t)
        self.assertGreater(y, SIZE[1] // 2)                              # Voreinstellung "bottom"
        t2 = cp.Seg(kind="text", start=0, length=8, text="HALLO", size=15, anim_in="none", anim_out="none", tx=0.25, ty=0.25)
        c2 = self.make([cp.Seg(start=0, length=8, clip=2), t2])
        (s, (x, y, w, h)), = c2.text_rects(1.0)
        self.assertAlmostEqual(x + w / 2, 0.25 * SIZE[0], delta=1)
        self.assertAlmostEqual(y + h / 2, 0.25 * SIZE[1], delta=1)
        f = c2.render(1.0 * c2.spb)
        self.assertFalse((f[:, SIZE[0] // 2:] != (0, 255, 0)).any())     # rechte Haelfte: kein Text
        self.assertTrue((f[:, :SIZE[0] // 2] != (0, 255, 0)).any())
        self.assertEqual(c2.text_rects(100.0), [])


if __name__ == "__main__":
    unittest.main()
