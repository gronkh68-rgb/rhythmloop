import os
import subprocess
import tempfile
import types
import unittest
import wave

import numpy as np

import compose as cp
import rhythmloop as rl


class SolidProvider:
    """Clip i = einfarbiges Bild; so sind Mischungen und Schnitte exakt nachrechenbar."""
    COLORS = {0: (255, 0, 0), 1: (0, 0, 255), 2: (0, 255, 0)}

    def __init__(self, size):
        self.size = size
        self.calls = []

    def frame(self, seg, t, t0):
        self.calls.append((seg.clip, round(t, 3), round(t0, 3)))
        W, H = self.size
        return np.full((H, W, 3), self.COLORS[seg.clip], np.uint8)


def mean_rgb(img):
    return tuple(int(round(v)) for v in img.reshape(-1, 3).mean(0))


SIZE = (64, 36)


class TestHelpers(unittest.TestCase):
    def test_canvas_size(self):
        self.assertEqual(cp.canvas_size("16:9", 1080), (1920, 1080))
        self.assertEqual(cp.canvas_size("9:16", 1080), (1080, 1920))
        self.assertEqual(cp.canvas_size("1:1", 720), (720, 720))
        self.assertEqual(cp.canvas_size("4:5", 1080), (1080, 1350))
        for a in cp.CANVAS_ASPECTS:
            for b in cp.RESOLUTIONS.values():
                w, h = cp.canvas_size(a, b)
                self.assertEqual((w % 2, h % 2), (0, 0))

    def test_fit_frame_cover_and_contain(self):
        wide = np.zeros((10, 40, 3), np.uint8)
        wide[:, :10] = (255, 0, 0)     # links rot
        wide[:, 15:25] = (0, 255, 0)   # Mitte gruen
        wide[:, 30:] = (0, 0, 255)     # rechts blau
        sq = cp.fit_frame(wide, 20, 20, "cover")                  # quadratischer Ausschnitt aus der Mitte
        self.assertEqual(sq.shape, (20, 20, 3))
        self.assertEqual(tuple(sq[10, 10]), (0, 255, 0))
        self.assertNotIn((255, 0, 0), {tuple(p) for p in sq.reshape(-1, 3)})   # Rand weggeschnitten
        box = cp.fit_frame(wide, 40, 40, "contain")               # ganzes Bild, schwarze Balken oben/unten
        self.assertEqual(tuple(box[0, 20]), (0, 0, 0))
        self.assertEqual(tuple(box[20, 2]), (255, 0, 0))
        self.assertEqual(tuple(box[39, 20]), (0, 0, 0))
        same = np.ones((4, 6, 3), np.uint8)
        self.assertIs(cp.fit_frame(same, 6, 4), same)             # passt schon: unveraendert

    def test_blend_endpoints_and_midpoints(self):
        a = np.full((20, 40, 3), (200, 0, 0), np.uint8)
        b = np.full((20, 40, 3), (0, 0, 200), np.uint8)
        for kind in cp.TRANSITIONS:
            self.assertEqual(mean_rgb(cp.blend(kind, a, b, 0.0)), (200, 0, 0), kind)
            self.assertEqual(mean_rgb(cp.blend(kind, a, b, 1.0)), (0, 0, 200), kind)
        self.assertEqual(mean_rgb(cp.blend("fade", a, b, 0.5)), (100, 0, 100))
        self.assertEqual(mean_rgb(cp.blend("black", a, b, 0.5)), (0, 0, 0))
        self.assertEqual(mean_rgb(cp.blend("white", a, b, 0.5)), (255, 255, 255))
        half = cp.blend("wipe", a, b, 0.5)
        self.assertEqual((tuple(half[0, 5]), tuple(half[0, 35])), ((0, 0, 200), (200, 0, 0)))
        sl = cp.blend("slide", a, b, 0.25)                         # a schiebt nach links, b kommt rechts rein
        self.assertEqual((tuple(sl[0, 0]), tuple(sl[0, 39])), ((200, 0, 0), (0, 0, 200)))
        z = cp.blend("zoom", a, b, 0.5)
        self.assertEqual(z.shape, a.shape)

    def test_seg_from_dict_validates(self):
        s = cp.Seg.from_dict({"kind": "unsinn", "start": -5, "length": 0, "trans": "x", "size": 999, "color": "rot",
                              "text": 5, "unbekannt": 1, "fit": "contain", "restart": 0, "clip": "a"})
        self.assertEqual((s.kind, s.start, s.trans, s.color, s.fit), ("clip", 0.0, "none", "#ffffff", "contain"))
        self.assertEqual((s.length, s.size, s.restart, s.clip), (0.125, 50.0, False, -1))
        t = cp.Seg(kind="text", start=2, length=4, text="Hallo", color="#ff0000", box=True, pos="top")
        self.assertEqual(cp.Seg.from_dict(t.to_dict()), t)         # Rundlauf
        self.assertEqual(cp.Seg.from_dict("kaputt"), cp.Seg())

    def test_clip_position(self):
        spb = 0.5
        self.assertAlmostEqual(cp.clip_position(3.0, 2.0, spb, True), 2.0)      # 1 s nach Segmentstart = 2 Beats
        self.assertAlmostEqual(cp.clip_position(3.0, 2.0, spb, False), 6.0)     # globales Raster
        ck = rl.BassClock([1.0, 1.5, 2.5, 3.0])
        self.assertAlmostEqual(cp.clip_position(2.5, 1.5, spb, True, ck), 1.0)  # Segment startet auf Hit 1, jetzt Hit 2


class TestComposer(unittest.TestCase):
    def make(self, segs, bpm=120.0, fade=0.0):
        self.prov = SolidProvider(SIZE)
        return cp.Composer(segs, bpm, SIZE, self.prov, fade)

    def beat(self, comp, beats):
        return comp.render(beats * comp.spb)

    def test_cut_and_gap(self):
        c = self.make([cp.Seg(start=0, length=4, clip=0), cp.Seg(start=4, length=4, clip=1)])
        self.assertEqual(mean_rgb(self.beat(c, 1)), (255, 0, 0))
        self.assertEqual(mean_rgb(self.beat(c, 4)), (0, 0, 255))                # Hartschnitt genau auf Beat 4
        self.assertEqual(mean_rgb(self.beat(c, 3.99)), (255, 0, 0))
        self.assertEqual(mean_rgb(self.beat(c, 8.5)), (0, 0, 0))                # hinter dem Ende: schwarz
        self.assertAlmostEqual(c.end_beats(), 8.0)
        self.assertAlmostEqual(c.duration(), 4.0)                               # 8 Beats @ 120 BPM

    def test_lücke_zwischen_segmenten_ist_schwarz(self):
        c = self.make([cp.Seg(start=0, length=2, clip=0), cp.Seg(start=4, length=2, clip=1)])
        self.assertEqual(mean_rgb(self.beat(c, 3)), (0, 0, 0))

    def test_transition_centered_on_cut(self):
        c = self.make([cp.Seg(start=0, length=4, clip=0),
                       cp.Seg(start=4, length=4, clip=1, trans="fade", trans_beats=2)])
        self.assertEqual(mean_rgb(self.beat(c, 2.9)), (255, 0, 0))              # vor dem Fenster [3, 5)
        self.assertEqual(mean_rgb(self.beat(c, 3.0)), (255, 0, 0))              # Fensterbeginn: noch rein A
        self.assertEqual(mean_rgb(self.beat(c, 4.0)), (128, 0, 128))            # Mitte des Schnitts: 50/50
        self.assertEqual(mean_rgb(self.beat(c, 5.0)), (0, 0, 255))              # Fensterende: rein B
        # A laeuft ueber sein Ende hinaus weiter, B schon davor: beide Segmente werden befragt
        self.prov.calls.clear()
        self.beat(c, 4.5)
        self.assertEqual({k[0] for k in self.prov.calls}, {0, 1})

    def test_transition_only_between_adjacent_segments(self):
        c = self.make([cp.Seg(start=0, length=2, clip=0),
                       cp.Seg(start=3, length=3, clip=1, trans="fade", trans_beats=2)])     # Luecke dazwischen
        self.assertEqual(mean_rgb(self.beat(c, 3.0)), (0, 0, 255))              # kein Uebergang, harter Einsatz

    def test_transition_limited_to_short_segments(self):
        c = self.make([cp.Seg(start=0, length=1, clip=0),
                       cp.Seg(start=1, length=4, clip=1, trans="fade", trans_beats=8)])
        w0, w1, _, _ = c.trans[0]
        self.assertAlmostEqual(w1 - w0, 1.0)                                    # Fenster <= Laenge des kuerzeren Segments

    def test_all_transition_kinds_render(self):
        for kind in cp.TRANSITIONS:
            c = self.make([cp.Seg(start=0, length=4, clip=0), cp.Seg(start=4, length=4, clip=1, trans=kind, trans_beats=2)])
            for b in (3.2, 4.0, 4.7):
                img = self.beat(c, b)
                self.assertEqual(img.shape, (SIZE[1], SIZE[0], 3), kind)
                self.assertEqual(img.dtype, np.uint8)

    def test_segment_fades(self):
        c = self.make([cp.Seg(start=0, length=4, clip=0, fade_in=2, fade_out=2)])
        self.assertEqual(mean_rgb(self.beat(c, 0)), (0, 0, 0))
        self.assertEqual(mean_rgb(self.beat(c, 1)), (128, 0, 0))
        self.assertEqual(mean_rgb(self.beat(c, 2)), (255, 0, 0))
        self.assertEqual(mean_rgb(self.beat(c, 3)), (128, 0, 0))
        self.assertLess(mean_rgb(self.beat(c, 3.9))[0], 30)

    def test_global_fade(self):
        c = self.make([cp.Seg(start=0, length=8, clip=0)], fade=1.0)           # 1 s = 2 Beats
        self.assertEqual(mean_rgb(c.render(0.0)), (0, 0, 0))
        self.assertEqual(mean_rgb(c.render(0.5)), (128, 0, 0))
        self.assertEqual(mean_rgb(c.render(2.0)), (255, 0, 0))
        self.assertEqual(mean_rgb(c.render(3.5)), (128, 0, 0))                 # Ausblenden vor dem Ende (4 s)

    def test_provider_gets_segment_start_for_loop_restart(self):
        c = self.make([cp.Seg(start=2, length=4, clip=0)])
        self.prov.calls.clear()
        c.render(2.0)                                                           # Beat 4 = Sekunde 2
        self.assertEqual(self.prov.calls[-1], (0, 2.0, 1.0))                    # t0 = Segmentstart (Beat 2 = 1 s)

    def test_text_overlay_timing_and_animation(self):
        c = self.make([cp.Seg(start=0, length=8, clip=0),
                       cp.Seg(kind="text", start=2, length=4, text="HALLO", size=20, color="#ffffff",
                              anim_in="fade", anim_out="fade", anim_beats=1)])
        bright = lambda img: int(((img[..., 1] > 200) & (img[..., 2] > 200)).sum())   # weisser Text auf rotem Grund
        self.assertEqual(bright(self.beat(c, 1.0)), 0)                          # vor dem Segment: kein Text
        self.assertEqual(bright(self.beat(c, 2.0)), 0)                          # Anfang der Einblendung: noch unsichtbar
        mid = bright(self.beat(c, 2.5))
        full = bright(self.beat(c, 3.5))
        self.assertGreater(full, 0, "Text nicht sichtbar")
        self.assertGreaterEqual(full, mid)                                      # halb eingeblendet: schwaecher
        self.assertLess(bright(self.beat(c, 5.8)), full)                        # Ausblenden
        self.assertEqual(bright(self.beat(c, 6.0)), 0)                          # nach dem Segment

    def test_text_position_and_typewriter(self):
        mk = lambda pos, anim: self.make([cp.Seg(start=0, length=8, clip=2),
                                          cp.Seg(kind="text", start=0, length=8, text="ABCDEFGH", size=20, color="#ff0000",
                                                 pos=pos, anim_in=anim, anim_out="none", anim_beats=4)])
        red = lambda img: np.argwhere((img[..., 0] > 200) & (img[..., 1] < 80))
        top, bot = red(self.beat(mk("top", "none"), 1)), red(self.beat(mk("bottom", "none"), 1))
        self.assertTrue(len(top) and len(bot))
        self.assertLess(top[:, 0].mean(), bot[:, 0].mean())
        tw = mk("middle", "type")
        early, late = len(red(self.beat(tw, 1.0))), len(red(self.beat(tw, 3.9)))
        self.assertGreater(late, early)                                         # Schreibmaschine: mehr Zeichen sichtbar
        self.assertGreater(early, 0)

    def test_text_layer_all_styles_sizes_and_multiline(self):
        """Regression: mehrzeiliger Text gab gebrochene Masse -> Absturz. Alle Schriften, Groessen, Box an/aus."""
        for style in cp.TEXT_FONT:
            for box in (False, True):
                for px in (8, 21, 47, 130):
                    for text in ("Hallo", "Zeile 1\nZeile 2", "Ä Ö Ü ß\n\nLeerzeile davor", "x" * 60):
                        layer = cp.render_text_layer(text, px, "#ff8800", box, style)
                        self.assertEqual(layer.ndim, 3)
                        self.assertEqual(layer.shape[2], 4)
                        self.assertGreater(layer[..., 3].max(), 0, (style, box, px, text))   # irgendwo sichtbar
                        self.assertIsInstance(layer.shape[0], int)

    def test_text_without_content_is_ignored(self):
        c = self.make([cp.Seg(start=0, length=4, clip=0), cp.Seg(kind="text", start=0, length=4, text="   ")])
        self.assertEqual(c.tsegs, [])
        self.assertEqual(mean_rgb(self.beat(c, 1)), (255, 0, 0))

    def test_empty_project(self):
        c = self.make([])
        self.assertEqual(c.duration(), 0.0)
        self.assertEqual(mean_rgb(c.render(0)), (0, 0, 0))


# ------------------------------------------------------------------------------------- Export bis zur Datei
class TestRawFrames(unittest.TestCase):
    def test_read_close_and_delete(self):
        """Regression (Windows): Zwischendateien muessen nach dem Export loeschbar sein (kein offenes Mapping)."""
        d = tempfile.mkdtemp()
        p = os.path.join(d, "f.raw")
        frames = np.random.RandomState(0).randint(0, 255, (5, 4, 6, 3), dtype=np.uint8)
        frames.tofile(p)
        rf = rl.RawFrames(p, 5, 4, 6, start=1, count=3)
        self.assertEqual(len(rf), 3)
        self.assertTrue(np.array_equal(rf[0], frames[1]))
        self.assertTrue(np.array_equal(rf[2], frames[3]))
        with self.assertRaises(IndexError):
            rf[3]
        rf.close()
        os.remove(p)                                            # unter Windows nur moeglich, wenn die Datei geschlossen ist
        self.assertFalse(os.path.exists(p))


class TestExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        cls.clips = []
        for name, color in (("rot", "red"), ("blau", "blue")):
            p = os.path.join(cls.d, name + ".gif")
            subprocess.run([rl._ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=%s:s=64x64:r=25:d=1" % color, p],
                           check=True)
            ana = rl.analyze(p)
            L = ana["loop"]["length"]
            cls.clips.append(types.SimpleNamespace(path=p, ana=ana, plan=rl.ClipPlan(L, ana["hits"], 1)))
        cls.song = os.path.join(cls.d, "song.wav")
        with wave.open(cls.song, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
            w.writeframes((np.sin(np.arange(22050 * 6) * 0.05) * 8000).astype(np.int16).tobytes())

    def frames(self, path, fps=10):
        info = rl.probe(path)
        return rl.read_frames(path, fps, info["width"], info["height"])

    def test_project_to_one_video(self):
        segs = [cp.Seg(start=0, length=4, clip=0, fit="cover"),
                cp.Seg(start=4, length=4, clip=1, fit="cover", trans="fade", trans_beats=2),
                cp.Seg(kind="text", start=1, length=6, text="TEST", size=14, color="#ffffff", anim_in="none", anim_out="none")]
        out = os.path.join(self.d, "p.mp4")
        size = cp.canvas_size("16:9", 480)
        self.assertEqual(size, (852, 480))
        res = cp.export_project(segs, self.clips, 120.0, size, 10, out, audio=self.song, audio_offset=0.5)
        info = rl.probe(out)
        self.assertEqual((info["width"], info["height"]), (852, 480))            # gewaehlte Aufloesung, nicht Quellgroesse
        self.assertAlmostEqual(info["duration"], 4.0, delta=0.15)               # 8 Beats @ 120 BPM
        self.assertEqual(res["frames"], 40)
        self.assertIn("Audio:", rl._ffmpeg_info(out))                           # Lied wurde untergemischt
        fr = self.frames(out)
        px = lambda i: tuple(int(v) for v in fr[i, 240, 100])                   # Mitte-links, ausserhalb des Textes
        r0, rmid, rend = px(2), px(20), px(38)                                  # 0.2 s, 2.0 s (Schnitt), 3.8 s
        self.assertGreater(r0[0], 200)
        self.assertLess(r0[2], 60)                                              # erst rot
        self.assertGreater(rmid[0], 80)
        self.assertGreater(rmid[2], 80)                                         # am Schnitt: Mischung aus rot und blau
        self.assertGreater(rend[2], 200)
        self.assertLess(rend[0], 60)                                            # am Ende blau
        # Text "TEST" (weiss) in der unteren Haelfte sichtbar ab Beat 1 (0.5 s)
        low = fr[:, 330:450, 300:560]
        white = lambda a: int(((a[..., 0] > 200) & (a[..., 1] > 200) & (a[..., 2] > 200)).sum())
        self.assertEqual(white(low[2]), 0)                                      # 0.2 s: noch kein Text
        self.assertGreater(white(low[15]), 50)                                  # 1.5 s: Text da

    def test_export_leaves_no_temp_files_behind(self):
        """Regression (Windows): Zwischendateien duerfen nach dem Export nicht liegenbleiben."""
        before = {n for n in os.listdir(tempfile.gettempdir()) if n.startswith("rl_export_")}
        cp.export_project([cp.Seg(start=0, length=2, clip=0)], self.clips, 120.0, (160, 90), 10, os.path.join(self.d, "t.mp4"))
        after = {n for n in os.listdir(tempfile.gettempdir()) if n.startswith("rl_export_")}
        self.assertEqual(after - before, set(), "Export-Zwischendateien wurden nicht aufgeraeumt")

    def test_contain_gives_black_bars(self):
        out = os.path.join(self.d, "c.mp4")
        cp.export_project([cp.Seg(start=0, length=2, clip=0, fit="contain")], self.clips, 120.0, (480, 270), 10, out)
        fr = self.frames(out)
        self.assertLess(fr[3, 135, 5].max(), 40)                                # links schwarzer Balken (Quelle quadratisch)
        self.assertGreater(fr[3, 135, 240, 0], 200)                             # Mitte: rotes Quadrat

    def test_empty_project_is_reported(self):
        with self.assertRaises(SystemExit):
            cp.export_project([], self.clips, 120.0, (480, 270), 10, os.path.join(self.d, "leer.mp4"))

    def test_until_song_extends_duration(self):
        out = os.path.join(self.d, "u.mp4")
        cp.export_project([cp.Seg(start=0, length=2, clip=0)], self.clips, 120.0, (320, 180), 10, out,
                          audio=self.song, audio_offset=0.0, until_song=True)
        self.assertGreater(rl.probe(out)["duration"], 5.0)                      # Lied ist 6 s lang, Segment nur 1 s

    def test_gif_export(self):
        out = os.path.join(self.d, "g.gif")
        cp.export_project([cp.Seg(start=0, length=2, clip=0)], self.clips, 120.0, (160, 90), 10, out)
        self.assertGreater(os.path.getsize(out), 100)


if __name__ == "__main__":
    unittest.main()
