import types
import unittest

import numpy as np

import credits as crd
import compose as cp


def clip(name, artist="", title="", source="", credit=True):
    return types.SimpleNamespace(name=name, artist=artist, title=title, source=source, credit=credit)


def seg(ci, start):
    return cp.Seg(kind="clip", start=start, length=4, clip=ci)


def thumb(ci, t=0.0):
    img = np.zeros((90, 160, 3), np.uint8)
    img[...] = ((ci * 40) % 256, 200, 80 + min(100, int(t * 40)))
    return img


class TestCredits(unittest.TestCase):
    def entries(self, n):
        return [{"clip": i, "title": "T%d" % i, "artist": "A%d" % i, "source": ""} for i in range(n)]

    def test_collect_reihenfolge_und_filter(self):
        clips = [clip("a.gif", "X"), clip("b.gif", ""), clip("c.gif", "Z", "Titel C"), clip("d.gif", "W", credit=False), clip("e.gif", "V")]
        segs = [seg(2, 0), seg(0, 4), seg(2, 8), seg(1, 12), seg(3, 16)]
        e = crd.collect_entries(clips, segs)
        self.assertEqual([x["clip"] for x in e], [2, 0])
        self.assertEqual(e[0]["title"], "Titel C")
        self.assertEqual(e[1]["title"], "a")
        e = crd.collect_entries(clips, segs, unknown=True)
        self.assertEqual([x["clip"] for x in e], [2, 0, 1])      # d: credit=False, e: unbenutzt
        self.assertEqual(crd.collect_entries(clips, []), [])

    def test_reihenfolge_von_hand(self):
        clips = [clip("a.gif", "X"), clip("b.gif", "Y"), clip("c.gif", "Z")]
        segs = [seg(0, 0), seg(1, 4), seg(2, 8)]
        e = crd.collect_entries(clips, segs)
        self.assertEqual([x["key"] for x in e], ["a.gif", "b.gif", "c.gif"])
        e = crd.collect_entries(clips, segs, order=["c.gif", "a.gif"])
        self.assertEqual([x["clip"] for x in e], [2, 0, 1])                  # genannte zuerst, Rest in Auftrittsreihenfolge
        e = crd.collect_entries(clips, segs, order=["fehlt.gif", "b.gif"])
        self.assertEqual([x["clip"] for x in e], [1, 0, 2])
        self.assertEqual(crd.clean_settings({"order": ["x", 5]})["order"], ["x", "5"])
        self.assertEqual(crd.clean_settings({"order": "x"})["order"], [])

    def test_bildausschnitt(self):
        src = np.zeros((90, 160, 3), np.uint8)
        src[:, :80] = (255, 0, 0)
        src[:, 80:] = (0, 0, 255)
        mid = crd.crop_view(src, 64, 36, None)
        self.assertEqual(mid.shape, (36, 64, 3))
        left = crd.crop_view(src, 64, 36, (0.0, 0.5, 2.0))          # nach links geschoben und vergroessert: nur Rot
        right = crd.crop_view(src, 64, 36, (1.0, 0.5, 2.0))
        self.assertTrue((left[..., 0] > 200).all() and (right[..., 2] > 200).all())
        self.assertGreater(int((mid[..., 0] > 200).sum()), 100)
        self.assertGreater(int((mid[..., 2] > 200).sum()), 100)
        self.assertEqual(crd.clamp_view(("x", 1, 1)), (0.5, 0.5, 1.0))
        self.assertEqual(crd.clamp_view((2, -1, 9)), (1.0, 0.0, 4.0))
        fw, fh = crd.view_fracs(160, 90, 64, 36, 2.0)
        self.assertAlmostEqual(fw, 0.5)
        self.assertAlmostEqual(fh, 0.5)
        fw, fh = crd.view_fracs(90, 160, 64, 36, 1.0)               # Hochkant-Quelle im Querformat-Kasten: Breite voll
        self.assertEqual(fw, 1.0)
        self.assertLess(fh, 1.0)

    def test_zellen(self):
        c = crd.Credits(self.entries(6), (320, 180), {"per_page": 6}, thumb)
        cells = c.cells(6)
        self.assertEqual(len(cells), 6)
        self.assertEqual(len({(round(x), round(y)) for x, y, _, _ in cells}), 6)
        for x, y, w, h in cells:
            self.assertTrue(0 <= x and x + w <= 320 and 0 <= y and y + h <= 180)
        part = c.cells(2)                                                    # Teilseite: gleiches Raster, Zeile mittig
        self.assertEqual(len(part), 2)
        self.assertEqual(part[0][2:], cells[0][2:])

    def test_paginate_grid(self):
        self.assertEqual([len(p) for p in crd.paginate(self.entries(13), 6)], [6, 6, 1])
        self.assertEqual(crd.paginate([], 6), [])
        self.assertEqual(crd.grid_for(6, 1920, 1080), (3, 2))
        self.assertEqual(crd.grid_for(6, 1080, 1920), (2, 3))
        self.assertEqual(crd.grid_for(1, 100, 100), (1, 1))

    def test_clean_settings(self):
        s = crd.clean_settings({"per_page": 99, "page_seconds": 0, "title": "  A   B ", "on": 1, "thumbs": 0})
        self.assertEqual((s["per_page"], s["page_seconds"], s["title"], s["on"], s["thumbs"]), (12, 1.0, "A B", True, False))
        self.assertEqual(crd.clean_settings(None), crd.DEFAULTS)
        self.assertEqual(crd.clean_settings({"per_page": True})["per_page"], 6)

    def test_seiten_bilder(self):
        for size in ((320, 180), (180, 320)):
            for thumbs in (True, False):
                c = crd.Credits(self.entries(8), size, {"thumbs": thumbs, "links": True}, thumb)
                self.assertEqual(c.n_pages, 2)
                for k in range(2):
                    f = c.page_frame(k)
                    self.assertEqual((f.shape, f.dtype), ((size[1], size[0], 3), np.uint8))
                    self.assertGreater(int(f.max()), 150)
        c = crd.Credits(self.entries(2), (320, 180), {"thumbs": True, "page_seconds": 6.0}, thumb)
        f1, f2 = c.frame(1.5), c.frame(3.5)
        green = lambda f: int((f[..., 1] == 200).sum())                         # noqa: E731
        self.assertGreater(green(f1), 200)                                      # Vorschaubilder sichtbar
        self.assertFalse(np.array_equal(f1, f2), "Vorschaubilder bewegen sich")
        self.assertLess(abs(green(f1) - green(f2)), 20)
        c2 = crd.Credits(self.entries(2), (320, 180), {"thumbs": False, "page_seconds": 6.0}, thumb)
        self.assertLess(green(c2.frame(1.5)), 20)                           # nur zufaellige Text-Pixel

    def test_lange_texte_und_kaputtes_thumb(self):
        e = [{"clip": 0, "title": "Sehr " * 40, "artist": "Kuenstler " * 30, "source": "https://example.com/" + "x" * 200}]
        c = crd.Credits(e, (320, 180), {"links": True}, lambda ci, t=0: 1 / 0)
        f = c.page_frame(0)
        self.assertEqual(f.shape, (180, 320, 3))

    def test_fade_und_dauer(self):
        c = crd.Credits(self.entries(7), (160, 90), {"page_seconds": 4.0, "thumbs": False})
        self.assertEqual((c.n_pages, c.duration), (2, 8.0))
        self.assertIsNone(c.frame(-0.1))
        self.assertIsNone(c.frame(8.0))
        self.assertEqual(int(c.frame(0.0).max()), 0)               # Beginn: schwarz
        self.assertGreater(int(c.frame(2.0).max()), 100)           # Mitte: voll
        self.assertLess(int(c.frame(3.9).max()), int(c.frame(2.0).max()))
        self.assertGreater(int(c.frame(5.0).max()), 0)             # zweite Seite
        e = crd.Credits([], (160, 90))
        self.assertEqual((e.n_pages, e.duration), (0, 0.0))
        self.assertIsNone(e.frame(0.0))


if __name__ == "__main__":
    unittest.main()
