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

    def test_export_mit_spuren_und_effekten(self):
        """Overlay-Spur (Bild-in-Bild), Beat-Effekt auf Bass-Hit und Textposition kommen im exportierten Video an."""
        import effects as fx
        segs = [cp.Seg(start=0, length=4, clip=0),
                cp.Seg(start=0, length=4, clip=1, track=1, scale=0.25, px=0.85, py=0.2),
                cp.Seg(start=4, length=2, clip=0, fx=[fx.make_fx("strobe", 1.0, "bass")]),
                cp.Seg(kind="text", start=0, length=6, text="OBEN", size=20, anim_in="none", anim_out="none", tx=0.2, ty=0.8)]
        out = os.path.join(self.d, "m.mp4")
        cp.export_project(segs, self.clips, 120.0, (320, 180), 10, out, onsets=[4.0], bar_beats=4.0)
        fr = self.frames(out)
        self.assertEqual(len(fr), 30)                                           # 6 Beats @ 120 BPM, 10 fps
        self.assertGreater(fr[5, 36, 272, 2], 200)                              # PiP (blau) oben rechts
        self.assertLess(fr[5, 36, 272, 0], 60)
        self.assertGreater(fr[5, 140, 10, 0], 200)                              # sonst rotes Hintergrundbild
        self.assertLess(fr[20 + 0, 90, 160].max(), 140)                         # 2.0 s: Bass-Hit-Strobe dunkelt das Bild ab
        self.assertGreater(fr[28, 90, 160, 0], fr[20, 90, 160, 0] + 60)         # ... und klingt wieder ab
        white = lambda a: int(((a[..., 0] > 200) & (a[..., 1] > 200) & (a[..., 2] > 200)).sum())
        self.assertGreater(white(fr[2][110:170, 20:110]), 30)                   # Text links unten (tx=0.2, ty=0.8)
        self.assertEqual(white(fr[2][110:170, 200:300]), 0)

    def test_export_mit_quellenverzeichnis(self):
        """Das Quellenverzeichnis haengt als eigene Seiten hinter dem letzten Segment (Dauer + Seiten, Inhalt sichtbar)."""
        segs = [cp.Seg(start=0, length=2, clip=0)]
        entries = [{"clip": 0, "title": "Rotes Ding", "artist": "Ada", "source": ""},
                   {"clip": 1, "title": "Blaues Ding", "artist": "Bob", "source": ""}]
        out = os.path.join(self.d, "q.mp4")
        spec = {"entries": entries, "settings": {"per_page": 1, "page_seconds": 2.0, "thumbs": True}}
        cp.export_project(segs, self.clips, 120.0, (320, 180), 10, out, credits=spec)
        fr = self.frames(out)
        self.assertEqual(len(fr), 10 + 2 * 20)                                  # 1 s Video + 2 Seiten a 2 s
        self.assertGreater(fr[5, 90, 160, 0], 200)                              # Video: rot
        page1, page2 = fr[10 + 10], fr[10 + 30]                                 # Mitte der Seiten (voll eingeblendet)
        for page, rgb in ((page1, 0), (page2, 2)):
            self.assertGreater(int((page[..., rgb] > 200).sum()), 300)          # Vorschaubild in Clip-Farbe
            self.assertGreater(int(((page > 200).all(axis=2)).sum()), 30)       # weisser Titeltext
        out2 = os.path.join(self.d, "q2.mp4")
        cp.export_project(segs, self.clips, 120.0, (320, 180), 10, out2, credits={"entries": [], "settings": {}})
        self.assertEqual(len(self.frames(out2)), 10)                            # ohne Eintraege: nichts angehaengt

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


def rms(a):
    return float(np.sqrt(np.mean(np.square(a)))) if len(a) else 0.0


class TestAudioMix(unittest.TestCase):
    """Lautstaerke des Liedes und Ton der Videos: eine gemeinsame Mischung fuer Vorschau und Export."""

    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        mk = lambda name, args: subprocess.run([rl._ffmpeg(), "-v", "error", "-y"] + args + [os.path.join(cls.d, name)], check=True)  # noqa: E731
        vid = ["-f", "lavfi", "-i", "testsrc=size=64x64:rate=25:duration=1"]
        mk("ton.mp4", vid + ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1", "-shortest",
                              "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"])
        mk("stumm.mp4", vid + ["-c:v", "libx264", "-pix_fmt", "yuv420p"])
        mk("farbe.gif", ["-f", "lavfi", "-i", "color=c=red:s=64x64:r=25:d=1"])
        cls.clips = []
        for name in ("ton.mp4", "stumm.mp4", "farbe.gif"):
            p = os.path.join(cls.d, name)
            ana = rl.analyze(p)
            cls.clips.append(types.SimpleNamespace(path=p, ana=ana, plan=rl.ClipPlan(ana["loop"]["length"], ana["hits"], 1)))
        cls.song = os.path.join(cls.d, "song.wav")
        with wave.open(cls.song, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
            w.writeframes((np.sin(np.arange(22050 * 8) * 0.03) * 12000).astype(np.int16).tobytes())

    SPB = 0.5     # 120 BPM

    def seg(self, start, length, **kw):
        return cp.Seg(kind="clip", clip=kw.pop("clip", 0), start=start, length=length, **kw)

    def at(self, mix, t0, t1):
        return mix[int(t0 * cp.RATE):int(t1 * cp.RATE)]

    def test_audio_detection(self):
        self.assertTrue(self.clips[0].ana["has_audio"])             # Video mit Ton
        self.assertFalse(self.clips[1].ana["has_audio"])            # Video ohne Ton
        self.assertFalse(self.clips[2].ana["has_audio"])            # GIF

    def test_mono_song_keeps_its_level(self):
        """Mono-Quellen: kein stiller -3-dB-Verlust bei der Umwandlung auf Stereo (sonst Pegelsprung bei 99 % vs 100 %)."""
        pcm = cp.decode_pcm(self.song, 0.5, 2.0)
        ref = rl._decode_mono(self.song, 22050)[int(0.5 * 22050):int(2.5 * 22050)]
        self.assertAlmostEqual(rms(pcm[:, 0]), rms(ref), delta=0.01)
        self.assertTrue(np.allclose(pcm[:, 0], pcm[:, 1]))

    def test_song_volume(self):
        song = np.full((cp.RATE * 2, 2), 0.5, np.float32)
        for vol, want in ((1.0, 0.5), (0.5, 0.25), (0.0, 0.0), (1.5, 0.75)):
            m = cp.build_mix(2.0, song, vol, self.SPB, [], self.clips)
            self.assertAlmostEqual(float(m[1000, 0]), want, places=4, msg=vol)
        self.assertEqual(cp.build_mix(1.0, None, 1.0, self.SPB, [], self.clips).max(), 0.0)   # ohne Lied: Stille

    def test_clip_audio_placement_volume_and_default_off(self):
        segs = [self.seg(2, 2, audio=True)]                          # Beat 2..4 = 1.0..2.0 s
        m = cp.build_mix(3.0, None, 1.0, self.SPB, segs, self.clips)
        self.assertEqual(rms(self.at(m, 0.0, 0.95)), 0.0)            # davor still
        inside = rms(self.at(m, 1.05, 1.95))
        self.assertGreater(inside, 0.05)                             # Sinus hoerbar (lavfi-sine ~ -18 dBFS)
        self.assertEqual(rms(self.at(m, 2.05, 3.0)), 0.0)            # danach still
        half = cp.build_mix(3.0, None, 1.0, self.SPB, [self.seg(2, 2, audio=True, volume=0.5)], self.clips)
        self.assertAlmostEqual(rms(self.at(half, 1.05, 1.95)) / inside, 0.5, delta=0.03)
        off = cp.build_mix(3.0, None, 1.0, self.SPB, [self.seg(2, 2, audio=False)], self.clips)
        self.assertEqual(float(np.abs(off).max()), 0.0)              # Standard: Video-Ton aus
        mute = cp.build_mix(3.0, None, 1.0, self.SPB, [self.seg(2, 2, audio=True, volume=0.0)], self.clips)
        self.assertEqual(float(np.abs(mute).max()), 0.0)

    def test_clip_audio_repeats_to_fill_longer_segment(self):
        m = cp.build_mix(5.0, None, 1.0, self.SPB, [self.seg(0, 8, audio=True)], self.clips)   # 4 s, Quelle nur 1 s
        for a, b in ((0.1, 0.9), (1.1, 1.9), (3.1, 3.9)):
            self.assertGreater(rms(self.at(m, a, b)), 0.05, (a, b))
        self.assertEqual(rms(self.at(m, 4.05, 5.0)), 0.0)

    def test_segment_fades_shape_the_audio(self):
        m = cp.build_mix(5.0, None, 1.0, self.SPB, [self.seg(0, 8, audio=True, fade_in=2, fade_out=2)], self.clips)   # 1 s Rampen
        self.assertLess(rms(self.at(m, 0.0, 0.2)), 0.4 * rms(self.at(m, 1.5, 2.5)))               # Einblenden
        self.assertLess(rms(self.at(m, 3.8, 4.0)), 0.4 * rms(self.at(m, 1.5, 2.5)))               # Ausblenden
        self.assertLess(abs(float(m[0, 0])), 0.01)                                                # kein Knacken am Anfang

    def test_sources_without_audio_are_skipped(self):
        segs = [self.seg(0, 4, clip=1, audio=True), self.seg(4, 4, clip=2, audio=True), self.seg(8, 2, clip=9, audio=True)]
        m = cp.build_mix(6.0, None, 1.0, self.SPB, segs, self.clips)          # stumm.mp4, GIF, ungueltiger Index
        self.assertEqual(float(np.abs(m).max()), 0.0)

    def test_no_clipping_when_sum_gets_too_loud(self):
        song = np.full((cp.RATE * 3, 2), 0.95, np.float32)
        m = cp.build_mix(3.0, song, 1.0, self.SPB, [self.seg(0, 6, audio=True, volume=2.0)], self.clips)
        self.assertLessEqual(float(np.abs(m).max()), 1.0 + 1e-6)              # leiser statt Verzerrung
        self.assertGreater(float(np.abs(m).max()), 0.9)

    def test_limiter_acts_locally_not_everywhere(self):
        """Video-Ton darf das Lied nicht ueberall leiser machen, nur dort, wo es zu laut wuerde."""
        song = np.full((cp.RATE * 5, 2), 0.95, np.float32)
        m = cp.build_mix(5.0, song, 1.0, self.SPB, [self.seg(6, 2, audio=True, volume=2.0)], self.clips)   # Segment ab 3.0 s
        self.assertTrue(np.array_equal(m[:int(2.9 * cp.RATE)], song[:int(2.9 * cp.RATE)]), "Lied vor dem Video-Ton veraendert")
        self.assertLessEqual(float(np.abs(m).max()), 1.0 + 1e-6)
        self.assertLess(rms(self.at(m, 3.2, 3.8)), rms(self.at(song, 3.2, 3.8)) * 1.3)      # im Segment begrenzt
        quiet = cp.build_mix(5.0, song * 0.2, 1.0, self.SPB, [self.seg(6, 2, audio=True)], self.clips)
        self.assertTrue(np.array_equal(quiet[:int(2.9 * cp.RATE)], (song * 0.2)[:int(2.9 * cp.RATE)]))

    def test_limit_function_guarantees_ceiling(self):
        rng = np.random.RandomState(1)
        loud = (rng.randn(cp.RATE, 2) * 1.5).astype(np.float32)
        self.assertLessEqual(float(np.abs(cp.limit(loud)).max()), 1.0 + 1e-6)
        ok = np.full((1000, 2), 0.7, np.float32)
        self.assertIs(cp.limit(ok), ok)                                      # nichts zu tun: unveraendert (gleiches Objekt)
        self.assertEqual(len(cp.limit(np.zeros((0, 2), np.float32))), 0)

    def test_seg_volume_is_validated(self):
        self.assertEqual(cp.Seg.from_dict({"volume": 99}).volume, 2.0)
        self.assertEqual(cp.Seg.from_dict({"volume": -3}).volume, 0.0)
        self.assertEqual(cp.Seg.from_dict({"volume": "laut"}).volume, 1.0)
        self.assertIs(cp.Seg.from_dict({"audio": 1}).audio, True)
        self.assertFalse(cp.Seg().audio)                                      # Standard: aus

    # ---- bis zur fertigen Datei
    def export(self, name, segs, audio=True, vol=1.0, out="mp4", until_song=False):
        path = os.path.join(self.d, name + "." + out)
        cp.export_project(segs, self.clips, 120.0, (160, 90), 10, path, audio=self.song if audio else None,
                          audio_offset=0.5, song_volume=vol, until_song=until_song)
        return path

    def audio_rms(self, path):
        return rms(rl._decode_mono(path, 22050)) if "Audio:" in rl._ffmpeg_info(path) else None

    def test_export_song_volume(self):
        full = self.audio_rms(self.export("v100", [self.seg(0, 8, clip=2)], vol=1.0))
        half = self.audio_rms(self.export("v050", [self.seg(0, 8, clip=2)], vol=0.5))
        self.assertGreater(full, 0.05)
        self.assertAlmostEqual(half / full, 0.5, delta=0.06)                  # halbe Lautstaerke, gemessen in der Datei
        quiet = self.export("v000", [self.seg(0, 8, clip=2)], vol=0.0)
        self.assertIsNone(self.audio_rms(quiet), "bei Lautstaerke 0 und ohne Video-Ton darf keine Tonspur entstehen")

    def test_export_mixes_video_audio_with_song(self):
        song_only = self.export("s1", [self.seg(0, 8, clip=0)], vol=1.0)                       # Video-Ton aus
        mixed = self.export("s2", [self.seg(0, 8, clip=0, audio=True, volume=2.0)], vol=1.0)    # Video-Ton an (doppelt laut)
        self.assertGreater(self.audio_rms(mixed), self.audio_rms(song_only) * 1.1)            # lauter, da zusaetzlicher Ton
        only_video = self.export("s3", [self.seg(0, 8, clip=0, audio=True)], audio=False)      # ohne Lied
        self.assertGreater(self.audio_rms(only_video), 0.03, "Video-Ton ohne Lied fehlt")
        no_audio = self.export("s4", [self.seg(0, 8, clip=0)], audio=False)                    # nichts: kein Ton
        self.assertIsNone(self.audio_rms(no_audio))
        gif = self.export("s5", [self.seg(0, 4, clip=0, audio=True)], out="gif")
        self.assertGreater(os.path.getsize(gif), 100)                                         # GIF: kein Ton, kein Fehler

    def test_export_song_volume_applies_with_video_audio_too(self):
        loud = self.audio_rms(self.export("m1", [self.seg(0, 8, clip=0, audio=True)], vol=1.0))
        soft = self.audio_rms(self.export("m2", [self.seg(0, 8, clip=0, audio=True)], vol=0.2))
        self.assertLess(soft, loud * 0.8)


if __name__ == "__main__":
    unittest.main()


class TestSmooth(unittest.TestCase):
    def test_glatte_skalierung(self):
        img = np.zeros((8, 8, 3), np.uint8)
        img[:, 4:] = 255
        up = cp.fit_frame(img, 32, 32, "cover")
        self.assertEqual(up.shape, (32, 32, 3))
        self.assertTrue(((up[:, :, 0] > 0) & (up[:, :, 0] < 255)).any(), "Kante wird weich statt blockig")
        chk = np.indices((64, 64)).sum(0) % 2 * 255                 # feines Schachbrett verkleinert -> Grau statt Aliasing
        small = cp.fit_frame(np.repeat(chk[:, :, None], 3, 2).astype(np.uint8), 16, 16, "cover")
        self.assertLess(abs(float(small.mean()) - 127.5), 40)
        self.assertLess(int(small.max()) - int(small.min()), 120)
