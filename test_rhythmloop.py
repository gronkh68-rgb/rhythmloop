import os
import subprocess
import tempfile
import unittest

import numpy as np
from PIL import Image, ImageDraw

import rhythmloop as rl


def ball_frames(period, repeats, bounces=1, size=64):
    """Ball faellt/springt; Aufprall (max. Geschwindigkeit) am Periodenanfang je Bounce."""
    frames = []
    seg = period // bounces
    for _ in range(repeats):
        for i in range(period):
            t = (i % seg) / seg                      # 0..1 pro Sprung
            y = int((1 - abs(2 * t - 1) ** 0.5 * 0 - (1 - (2 * t - 1) ** 2)) * 40) + 8
            im = Image.new("RGB", (size, size), (10, 10, 30))
            ImageDraw.Draw(im).ellipse([24, y, 40, y + 16], fill=(255, 200, 0))
            frames.append(im)
    return frames


def slide_frames(n=24, size=64):
    """Ball wandert nur von links nach rechts (zeitlich NICHT spiegelsymmetrisch)."""
    out = []
    for i in range(n):
        im = Image.new("RGB", (size, size), (10, 10, 30))
        x = 2 + int(i * (size - 20) / (n - 1))
        ImageDraw.Draw(im).ellipse([x, 24, x + 16, 40], fill=(255, 200, 0))
        out.append(im)
    return out


def save_gif(frames, path, ms=40):
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=ms, loop=0)


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()

    def p(self, n):
        return os.path.join(self.d, n)

    def test_periodic_loop_detected(self):
        save_gif(ball_frames(20, 5), self.p("a.gif"))
        a = rl.analyze(self.p("a.gif"))
        self.assertEqual(a["loop"]["mode"], "periodic")
        self.assertEqual(a["loop"]["length"], 20)
        self.assertEqual(len(a["hits"]), 1)

    def test_whole_clip_two_hits(self):
        save_gif(ball_frames(24, 1, bounces=2), self.p("b.gif"))
        a = rl.analyze(self.p("b.gif"))
        self.assertEqual(a["loop"]["length"], 24)
        self.assertEqual(len(a["hits"]), 2)
        self.assertEqual(a["suggested_beats_per_loop"], 2)

    def test_render_duration_and_hit_on_beat(self):
        save_gif(ball_frames(24, 1, bounces=2), self.p("c.gif"))
        r = rl.render(self.p("c.gif"), self.p("c.mp4"), bpm=120, total_beats=8, fps=30)
        self.assertEqual(r["hit_beats"], [0, 1])  # 2 Treffer -> Beats 0 und 1
        self.assertEqual(r["frames"], 120)  # 8 Beats @120 BPM = 4 s @30 fps
        self.assertAlmostEqual(rl.probe(self.p("c.mp4"))["duration"], 4.0, delta=0.1)
        # Treffer (max. Bewegung) muss jeweils nahe einem Beat (alle 15 Frames) liegen
        fr = rl.read_frames(self.p("c.mp4"), 30, 32, 32, gray=True).reshape(120, -1).astype(np.float32)
        m = np.abs(np.diff(fr, axis=0)).mean(1)
        sm = m[:-1] + m[1:]
        peaks = [i + 1 for i in range(1, len(sm) - 1) if sm[i] > sm[i - 1] and sm[i] >= sm[i + 1] and sm[i] > 0.7 * sm.max()]
        self.assertTrue(len(peaks) >= 6)
        for pk in peaks:
            self.assertLessEqual(min(pk % 15, 15 - pk % 15), 2)

    def test_gif_output(self):
        save_gif(ball_frames(20, 3), self.p("d.gif"))
        r = rl.render(self.p("d.gif"), self.p("d_out.gif"), bpm=100, total_beats=4)
        self.assertTrue(os.path.getsize(self.p("d_out.gif")) > 0)
        self.assertAlmostEqual(r["duration"], 2.4, delta=0.05)

    def test_bpm_estimation(self):
        sr = 22050
        bpm = 128.0
        x = np.zeros(sr * 20, np.float32)
        step = int(sr * 60 / bpm)
        for k in range(int(0.25 * sr), len(x) - 2000, step):
            x[k:k + 1500] += (np.random.RandomState(k).randn(1500) * np.exp(-np.arange(1500) / 300)).astype(np.float32)
        path = self.p("click.wav")
        subprocess.run([rl._ffmpeg(), "-v", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1",
                        "-i", "-", path], input=x.tobytes(), check=True)
        e = rl.estimate_bpm(path)
        self.assertAlmostEqual(e["bpm"], bpm, delta=1.0)
        self.assertAlmostEqual(e["offset"] % (60 / bpm), 0.25, delta=0.03)

    def _accented(self, bpm, bar, name, down_beat=1):
        """Klicks mit Akzent auf jedem bar-ten Schlag (Schlag 'down_beat' des Taktes)."""
        sr = 22050
        x = np.zeros(sr * 40, np.float32)
        step = 60 / bpm * sr
        for n, k in enumerate(np.arange(int(0.2 * sr), len(x) - 2000, step).astype(int)):
            amp = 1.0 if n % bar == down_beat else 0.35
            x[k:k + 1500] += amp * (np.random.RandomState(k).randn(1500) * np.exp(-np.arange(1500) / 300)).astype(np.float32)
        path = self.p(name)
        subprocess.run([rl._ffmpeg(), "-v", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1",
                        "-i", "-", path], input=x.tobytes(), check=True)
        return path

    def test_bar_detection_4_4(self):
        e = rl.estimate_bpm(self._accented(120, 4, "b4.wav", down_beat=1))
        self.assertEqual(e["beats_per_bar"], 4)
        # Schlag 1 = 2. Klick -> 0.2 + 0.5 s
        self.assertAlmostEqual(e["downbeat_offset"] % e["bar_seconds"], 0.7, delta=0.03)

    def test_bar_detection_3_4(self):
        e = rl.estimate_bpm(self._accented(120, 3, "b3.wav", down_beat=0))
        self.assertEqual(e["beats_per_bar"], 3)

    def test_fit_bpl(self):
        self.assertEqual(rl.fit_bpl(3, 4), 4)
        self.assertEqual(rl.fit_bpl(1, 4), 1)
        self.assertEqual(rl.fit_bpl(6, 4), 8)  # Gleichstand 4/8 -> groesserer Wert
        self.assertEqual(rl.fit_bpl(2, 3), 3)

    def test_auto_batch(self):
        save_gif(ball_frames(20, 3), self.p("x1.gif"))
        save_gif(ball_frames(24, 1, bounces=2), self.p("x2.gif"))
        r = rl.auto(self._accented(128, 4, "song.wav", 0), [self.p("x1.gif"), self.p("x2.gif")], self.p("outd"))
        self.assertEqual(len(r["clips"]), 2)
        for c in r["clips"]:
            self.assertTrue(os.path.getsize(c["out"]) > 1000)
            self.assertAlmostEqual(c["duration"], 40 - r["song"]["downbeat_offset"], delta=1.0)

    def test_rotated_video_dimensions(self):
        src, rot = self.p("land.mp4"), self.p("rot.mp4")
        subprocess.run([rl._ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=96x48:rate=25:duration=1",
                        "-pix_fmt", "yuv420p", src], check=True)
        subprocess.run([rl._ffmpeg(), "-v", "error", "-y", "-display_rotation", "90", "-i", src, "-c", "copy", rot], check=True)
        self.assertEqual((rl.probe(src)["width"], rl.probe(src)["height"]), (96, 48))
        pr = rl.probe(rot)  # Handy-Hochkantvideo: angezeigte Groesse ist vertauscht
        self.assertEqual((pr["width"], pr["height"]), (48, 96))
        fr = rl.read_frames(rot, 25, 48, 96)
        self.assertEqual(fr.shape[1:3], (96, 48))

    def test_aspect_presets(self):
        save_gif(ball_frames(20, 3), self.p("e.gif"))
        for asp, fit, want in [("9:16", "cover", (360, 640)), ("1:1", "contain", (320, 320)), ("16:9", "cover", (640, 360))]:
            w = want[0]
            r = rl.render(self.p("e.gif"), self.p("e_%s_%s.mp4" % (asp.replace(":", "x"), fit)), 120,
                          total_beats=2, max_width=w, aspect=asp, fit=fit)
            self.assertEqual(tuple(r["size"]), want, asp)
            self.assertEqual(rl.probe(r["out"])["width"], want[0])
            self.assertEqual(rl.probe(r["out"])["height"], want[1])

    def test_pingpong_and_fade(self):
        save_gif(slide_frames(), self.p("f.gif"))
        r = rl.render(self.p("f.gif"), self.p("f.mp4"), 120, beats_per_loop=2, total_beats=8, fps=30,
                      pingpong=True, fade=0.5, snap=False)
        self.assertEqual(r["hit_beats"], [0])
        fr = rl.read_frames(self.p("f.mp4"), 30, 32, 32, gray=True).reshape(r["frames"], -1).astype(float)
        mid = fr[len(fr) // 2].mean()
        self.assertLess(fr[0].mean(), mid * 0.3)    # erstes Bild ausgeblendet
        self.assertLess(fr[-1].mean(), mid * 0.3)   # letztes Bild ausgeblendet
        # Ping-Pong: ein Zyklus = 2 Beats = 30 Frames, Bildfolge ist spiegelsymmetrisch (Zyklus 2: Frames 30..59)
        # 38 Ping-Pong-Frames auf 30 Ausgabeframes -> Spiegelpaare treffen auf Nachbarframes (+-1 Toleranz)
        def diff(d):
            return np.mean([np.abs(fr[30 + j] - fr[60 - j + d]).mean() for j in range(2, 13)])
        sym = min(diff(-1), diff(0), diff(1))
        shifted = min(diff(5), diff(6), diff(7))   # Gegenprobe: deutlich verschoben
        self.assertLess(sym, shifted * 0.5)
        # Gegenprobe: ohne Ping-Pong ist die Folge nicht spiegelsymmetrisch
        r2 = rl.render(self.p("f.gif"), self.p("f2.mp4"), 120, beats_per_loop=2, total_beats=8, fps=30, snap=False)
        fr2 = rl.read_frames(self.p("f2.mp4"), 30, 32, 32, gray=True).reshape(r2["frames"], -1).astype(float)
        sym2 = min(np.mean([np.abs(fr2[30 + j] - fr2[60 - j + d]).mean() for j in range(2, 13)]) for d in (-1, 0, 1))
        self.assertGreater(sym2, sym * 3)

    def test_waveform(self):
        w = rl.waveform(self.p("click.wav"), n=200, start=0.0, dur=10)
        self.assertEqual(len(w), 200)
        self.assertAlmostEqual(max(w), 1.0, places=2)
        self.assertTrue(sum(1 for v in w if v > 0.3) >= 10)  # Klicks sichtbar


if __name__ == "__main__":
    unittest.main()
