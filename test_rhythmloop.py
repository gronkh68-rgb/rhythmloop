import os
import subprocess
import sys
import tempfile
import unittest
import wave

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

    # ---- ClipPlan: gemeinsame Logik von Vorschau und Export
    def test_clipplan_basics(self):
        hits = [{"frame": 0, "strength": 1.0}]
        p = rl.ClipPlan(20, hits, 2)
        self.assertEqual(p.frame_at(0), 0)                       # Treffer auf Beat 0
        self.assertEqual(p.frame_at(1), 10)                      # Loopmitte nach 1 von 2 Beats
        self.assertEqual(p.frame_at(2), p.frame_at(0))           # periodisch
        self.assertEqual(p.hit_beats(), [0])
        two = rl.ClipPlan(24, [{"frame": 0, "strength": 1}, {"frame": 12, "strength": 1}], 2)
        self.assertTrue(two.snapped)
        self.assertEqual((two.frame_at(0), two.frame_at(1)), (0, 12))  # beide Treffer auf eigenen Beats
        self.assertEqual(two.hit_beats(), [0, 1])

    def test_clipplan_reverse_shift_anchor_pingpong(self):
        hits = [{"frame": 0, "strength": 1.0}]
        fwd = rl.ClipPlan(20, hits, 1)
        rev = rl.ClipPlan(20, hits, 1, reverse=True)
        self.assertEqual(rev.frame_at(0), fwd.frame_at(0))
        self.assertEqual(rev.frame_at(0.25), fwd.frame_at(0.75))  # rueckwaerts = gespiegelte Phase
        sh = rl.ClipPlan(20, hits, 1, shift=0.25)
        self.assertEqual(sh.frame_at(0.25), fwd.frame_at(0.0))    # Clip um 1/4 Beat nach hinten verschoben
        anc = rl.ClipPlan(20, hits, 1, anchor=5)
        self.assertEqual(anc.frame_at(0), 5)                      # manueller Anker liegt auf Beat 0
        pp = rl.ClipPlan(20, hits, 2, pingpong=True)
        seq = [pp.frame_at(b / 4) for b in range(8)]              # ein Zyklus = 2 Beats
        self.assertEqual(seq[0], 0)
        self.assertTrue(max(seq) >= 15)                           # laeuft bis nahe zum Ende des Loops ...
        self.assertTrue(seq[-1] < seq[len(seq) // 2])             # ... und danach wieder zurueck

    def test_render_uses_plan_reverse_and_shift(self):
        save_gif(slide_frames(), self.p("g.gif"))
        a = rl.render(self.p("g.gif"), self.p("g_fwd.mp4"), 120, beats_per_loop=2, total_beats=4, fps=30, snap=False)
        b = rl.render(self.p("g.gif"), self.p("g_rev.mp4"), 120, beats_per_loop=2, total_beats=4, fps=30, snap=False, reverse=True)
        fa = rl.read_frames(a["out"], 30, 32, 32, gray=True).reshape(a["frames"], -1).astype(float)
        fb = rl.read_frames(b["out"], 30, 32, 32, gray=True).reshape(b["frames"], -1).astype(float)
        self.assertGreater(np.abs(fa[10] - fb[10]).mean(), 3.0)   # rueckwaerts sieht in der Mitte anders aus
        self.assertLess(np.abs(fa[0] - fb[0]).mean(), 3.0)        # Anfang (Anker) ist gleich

    def test_subprocess_safe_for_windowed_exe(self):
        """Fenster-EXE: jeder Unterprozess braucht stdin=DEVNULL (sonst 'handle is invalid'), kein Konsolenfenster."""
        import unittest.mock as um
        seen = []

        def fake(cmd, **kw):
            seen.append(kw)
            return um.Mock(stdout=b"", stderr=b"Duration: 00:00:01.00, Stream #0:0: Video: gif, 64x64, 25 fps")
        with um.patch.object(rl.subprocess, "run", fake):
            rl._run(["ffmpeg", "-version"])
            rl._ffmpeg_info("x.gif")
        for kw in seen:
            self.assertIs(kw.get("stdin"), subprocess.DEVNULL)
            if os.name == "nt":
                self.assertEqual(kw.get("creationflags"), 0x08000000)
        self.assertEqual(len(seen), 2)


def synth_song(path, bpm=128.0, secs=20, kicks=None, hats=True, sr=22050):
    """Kicks = 60-Hz-Sinus (Bass), Hi-Hats = hochpassgefiltertes Rauschen auf den Zwischenschlaegen.
    kicks: Liste von Kick-Zeiten in s (Standard: jeder Beat ab 0.2 s)."""
    spb = 60.0 / bpm
    n = int(secs * sr)
    x = np.zeros(n, np.float32)
    rng = np.random.RandomState(3)
    if kicks is None:
        kicks = list(np.arange(0.2, secs - 0.5, spb))
    kt = np.arange(int(0.18 * sr)) / sr
    kick = (np.sin(2 * np.pi * 60 * kt) * np.exp(-kt * 22)).astype(np.float32)
    for tk_ in kicks:
        i = int(tk_ * sr)
        x[i:i + len(kick)] += kick[: n - i]
    if hats:
        for tk_ in np.arange(0.2 + spb / 2, secs - 0.5, spb):  # Off-Beats, laut
            i = int(tk_ * sr)
            h = np.diff(rng.randn(900)).astype(np.float32) * np.exp(-np.arange(899) / 120.0).astype(np.float32) * 0.6
            x[i:i + 899] += h[: n - i]
    with wave.open(path, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return list(kicks)


class TestBass(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()

    def p(self, n):
        return os.path.join(self.d, n)

    def test_bass_onsets_find_kicks_not_hats(self):
        kicks = synth_song(self.p("k.wav"))
        flux, times = rl.bass_flux(self.p("k.wav"))
        on = rl.pick_onsets(flux, times, 1.0)
        self.assertAlmostEqual(len(on), len(kicks), delta=2)            # keine Hi-Hats dazwischen
        for k in kicks[2:-2]:
            self.assertLess(min(abs(o - k) for o in on), 0.03, k)       # jeder Kick auf +-30 ms gefunden

    def test_bass_sensitivity_changes_count(self):
        synth_song(self.p("k2.wav"))
        flux, times = rl.bass_flux(self.p("k2.wav"))
        self.assertLessEqual(len(rl.pick_onsets(flux, times, 0.5)), len(rl.pick_onsets(flux, times, 2.0)))

    def test_bpm_from_bass_band(self):
        synth_song(self.p("k3.wav"), bpm=124.0)
        e = rl.estimate_bpm(self.p("k3.wav"), band="bass")
        self.assertAlmostEqual(e["bpm"], 124.0, delta=1.0)
        self.assertEqual(e["band"], "bass")

    def test_auto_band_puts_grid_on_kicks_despite_loud_hats(self):
        """Hi-Hats auf den Zwischenschlaegen lauter als die Kicks: 'all' rastet um einen halben Beat daneben ein,
        'auto' erkennt das und nimmt das Bass-Raster."""
        for bpm in (100.0, 128.0, 140.0):
            synth_song(self.p("h.wav"), bpm=bpm, hats=True)
            spb = 60.0 / bpm

            def err(e):
                return abs(((e["downbeat_offset"] - 0.2 + spb / 2) % spb) - spb / 2)
            self.assertGreater(err(rl.estimate_bpm(self.p("h.wav"), band="all")), spb / 4)   # Problemfall bestaetigt
            auto = rl.estimate_bpm(self.p("h.wav"))                                          # Standard = auto
            self.assertEqual(auto["band"], "bass")
            self.assertLess(err(auto), 0.02, bpm)
            self.assertAlmostEqual(auto["bpm"], bpm, delta=0.6)
            self.assertGreater(auto["grid_hit_rate"], auto["grid_hit_rate_other"])

    def test_auto_band_clean_track_stays_accurate(self):
        synth_song(self.p("c.wav"), bpm=128.0, hats=False)
        e = rl.estimate_bpm(self.p("c.wav"))
        self.assertAlmostEqual(e["bpm"], 128.0, delta=0.6)
        self.assertLess(abs(((e["downbeat_offset"] - 0.2 + 0.234) % 0.46875) - 0.234), 0.03)

    def test_bassclock_mapping(self):
        c = rl.BassClock([1.0, 1.5, 2.5, 3.0])
        self.assertAlmostEqual(c.u(1.0), 0.0)
        self.assertAlmostEqual(c.u(1.25), 0.5)
        self.assertAlmostEqual(c.u(2.0), 1.5)
        self.assertAlmostEqual(c.u(3.0), 3.0)
        self.assertAlmostEqual(c.u(0.75), -0.5)                       # davor: mit erstem Abstand extrapoliert
        self.assertAlmostEqual(c.u(3.25), 3.5)                        # danach: mit letztem Abstand
        for x in (0.3, 1.2, 2.9, 4.0):
            self.assertAlmostEqual(c.t(c.u(x)), x, places=6)          # t ist die Umkehrung von u
        with self.assertRaises(ValueError):
            rl.BassClock([1.0])

    def test_render_hits_land_on_irregular_bass_hits(self):
        save_gif(slide_frames(), self.p("s.gif"))
        onsets = [0.5, 1.1, 1.5, 2.3, 2.8, 3.4]                       # absichtlich unregelmaessig
        r = rl.render(self.p("s.gif"), self.p("s.mp4"), 120, beats_per_loop=1, total_beats=8, fps=30,
                      snap=False, clock=rl.BassClock(onsets))
        fr = rl.read_frames(self.p("s.mp4"), 30, 64, 64)               # RGB
        xs = []
        for f in fr:
            m = (f[..., 0] > 200) & (f[..., 1] > 150) & (f[..., 2] < 100)   # gelber Ball
            xs.append(np.nonzero(m)[1].mean() if m.any() else np.nan)
        for o in onsets[:-1]:
            self.assertLess(xs[int(round(o * 30))], 14, o)             # beim Bass-Hit: Ball am Anfang (links)
        for a, b in zip(onsets[:-1], onsets[1:]):
            self.assertGreater(xs[int(round(b * 30)) - 1], 40, (a, b))  # kurz vor dem naechsten Hit: ganz rechts
            mid = xs[int(round((a + b) / 2 * 30))]
            self.assertTrue(20 < mid < 45, (a, b, mid))                # dazwischen: gleichmaessig unterwegs

    # ---- Beats pro Loop: Rangliste
    @staticmethod
    def _ana(seconds, n_hits, even=True):
        hits = [{"frame": i, "strength": 1.0} for i in range(n_hits)]
        return {"loop": {"seconds": seconds}, "hits": hits, "suggested_beats_per_loop": n_hits if even and n_hits > 1 else 1}

    def test_suggest_six_hits_stays_six_not_eight(self):
        """Regression: 6 gleichmaessige Treffer -> 6 Beats (frueher rundete Auto auf 8 und brach die Treffer-Ausrichtung)."""
        ana = self._ana(3.0, 6)                                        # 6.4 Beats natuerlich bei 128 BPM
        top = rl.suggest_bpl(ana, 128, 4)[0]
        self.assertEqual(top["bpl"], 6)
        self.assertTrue(top["hits_ok"])
        self.assertEqual(top["bars_cycle"], 3)                         # 6 Beats kehren nach 3 Takten auf die 1 zurueck
        self.assertFalse(top["bar_ok"])

    def test_suggest_modes(self):
        ana = self._ana(2.0, 6)                                        # 4.27 Beats natuerlich
        self.assertEqual(rl.suggest_bpl(ana, 128, 4, "balanced")[0]["bpl"], 6)   # Treffer zaehlen mit
        self.assertEqual(rl.suggest_bpl(ana, 128, 4, "hits")[0]["bpl"], 6)
        self.assertEqual(rl.suggest_bpl(ana, 128, 4, "tempo")[0]["bpl"], 4)      # kleinste Dehnung
        b = rl.suggest_bpl(ana, 128, 4, "bar")[0]
        self.assertTrue(b["bar_ok"], b)                                          # passt in den Takt
        for m in rl.SUGGEST_MODES:
            self.assertTrue(rl.suggest_bpl(ana, 128, 4, m))
        with self.assertRaises(ValueError):
            rl.suggest_bpl(ana, 128, 4, "unsinn")

    def test_suggest_single_hit_follows_natural_tempo(self):
        """Ein Treffer pro Loop: frueher immer 1 Beat (Clip 4x zu schnell) - jetzt nach natuerlicher Dauer."""
        ana = self._ana(2.0, 1)
        self.assertEqual(rl.suggest_bpl(ana, 128, 4)[0]["bpl"], 4)
        self.assertEqual(rl.suggest_bpl(ana, 64, 4)[0]["bpl"], 2)      # halbes Tempo: halb so viele Beats


class TestAudio(unittest.TestCase):
    """Audio-Logik mit Attrappe fuer winsound (laeuft auf jedem System)."""

    class FakeWS:
        SND_PURGE, SND_FILENAME, SND_ASYNC, SND_MEMORY = 0x40, 0x20000, 1, 4

        def __init__(self, fail=False):
            self.calls, self.fail = [], fail

        def PlaySound(self, sound, flags):
            if self.fail and sound is not None:
                raise RuntimeError("Failed to play sound")
            if sound is not None and flags & self.SND_MEMORY and flags & self.SND_ASYNC:
                raise RuntimeError("winsound: Speicher + async nicht moeglich")  # echtes Verhalten
            self.calls.append((sound, flags))

    def _audio(self, ws):
        import gui
        a = gui.Audio(ws)
        a.pcm = (np.arange(gui.RATE * 4 * 3, dtype=np.int64) % 251).astype(np.uint8).tobytes()  # 3 s Stereo
        return a, gui

    def test_play_from_position_uses_valid_wav_file(self):
        ws = self.FakeWS()
        a, gui = self._audio(ws)
        self.assertTrue(a.play(1.0))
        path, flags = ws.calls[-1]
        self.assertTrue(isinstance(path, str) and flags & ws.SND_FILENAME and flags & ws.SND_ASYNC)
        self.assertFalse(flags & ws.SND_MEMORY)                    # nie Speicher + async
        import wave as wv
        with wv.open(path, "rb") as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (2, 2, gui.RATE))
            self.assertEqual(w.getnframes(), gui.RATE * 2)         # ab 1,0 s bleiben 2,0 s
            first = w.readframes(1)
        self.assertEqual(first, a.pcm[gui.RATE * 4:gui.RATE * 4 + 4])  # beginnt genau bei 1,0 s

    def test_alternating_files_and_end_of_song(self):
        ws = self.FakeWS()
        a, _ = self._audio(ws)
        a.play(0.0)
        p1 = ws.calls[-1][0]
        a.play(0.5)
        self.assertNotEqual(p1, ws.calls[-1][0])                  # abwechselnd, laufende Datei bleibt unberuehrt
        self.assertFalse(a.play(99.0))                            # hinter dem Ende: nichts abspielen

    def test_no_audio_device_does_not_crash(self):
        a, _ = self._audio(self.FakeWS(fail=True))
        self.assertFalse(a.play(0.0))
        self.assertTrue(a.failed)
        a.stop()                                                   # darf nicht werfen
        self.assertFalse(a.play(0.0))                              # merkt sich den Fehler

    def test_no_winsound_is_silent_noop(self):
        import gui
        a = gui.Audio(None)
        self.assertFalse(a.available)
        self.assertFalse(a.play(0.0))
        a.stop()


class TestGui(unittest.TestCase):
    def test_helpers(self):
        import gui
        self.assertEqual(gui.fmt_time(75.5), "01:15.50")
        self.assertEqual(gui.mix("#000000", "#ffffff", 0.5), "#7f7f7f")
        fr = np.full((4, 4, 3), 200, np.uint8)
        self.assertEqual(gui.tint(fr, "vis").tolist(), fr.tolist())
        self.assertEqual(gui.tint(fr, "thermal").shape, (4, 4, 3))
        self.assertEqual(int(gui.tint(fr, "audio")[0, 0, 0]), 0)    # Audio-Modus: kein Rotanteil
        self.assertEqual(len(gui.wav_header(100)), 44)

    @unittest.skipUnless(os.environ.get("DISPLAY") or sys.platform in ("win32", "darwin"), "kein Display")
    def test_window_selftest(self):
        """Startet das echte Fenster: laden, abspielen, live bearbeiten, Seitenverhaeltnis, Export."""
        import gui
        out = os.path.join(tempfile.mkdtemp(), "st.txt")
        code = gui.run(out)
        with open(out, encoding="utf-8") as fh:
            text = fh.read()
        self.assertEqual(code, 0, text)
        self.assertTrue(text.startswith("SELFTEST OK"), text)


if __name__ == "__main__":
    unittest.main()
