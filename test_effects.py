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
        self.assertEqual(r[0], {"type": "zoom", "amount": 1.0, "trigger": "beat", "color": "cyan", "offset": 0.0, "decay": 1.0})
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
        self.assertEqual(cp.TRACKS, 8)
        self.assertEqual((b.track, b.opacity, b.blend, b.scale, b.px, b.tx, b.fx), (cp.TRACKS - 1, 1.0, "normal", 0.1, 0.0, -1.0, []))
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


class StubProvider(SolidProvider):
    """Wie SolidProvider, liefert zusaetzlich Plan und Bass-Uhr der Clips (fuer Treffer-/Anker-Ausloeser)."""
    def __init__(self, size, plans, clocks=None):
        super().__init__(size)
        self.plans, self.clocks = plans, clocks or {}

    def source(self, seg):
        return (self.plans[seg.clip], self.clocks.get(seg.clip))


HITS4 = [{"frame": 0, "strength": 1.0}, {"frame": 10, "strength": .8}, {"frame": 20, "strength": .8}, {"frame": 30, "strength": .8}]


class TestClipSync(unittest.TestCase):
    def test_hit_phases(self):
        import rhythmloop as rl
        pl = rl.ClipPlan(40, HITS4, 4)                                   # 4 Treffer auf 4 Beats gezogen
        self.assertEqual(pl.hit_phases(), [0.0, .25, .5, .75])
        self.assertEqual(rl.ClipPlan(40, HITS4, 2, snap=False).hit_phases(), [0.0, .25, .5, .75])      # gleichmaessig verteilt
        self.assertEqual(rl.ClipPlan(40, HITS4, 4, anchor=10).hit_phases(), [0.0, .25, .5, .75])       # anderer Anker: dieselben Abstaende
        uneven = [{"frame": 0, "strength": 1.0}, {"frame": 10, "strength": .5}]
        self.assertEqual(rl.ClipPlan(40, uneven, 4, snap=False).hit_phases(), [0.0, .25])
        self.assertEqual(rl.ClipPlan(40, uneven, 4, snap=False, reverse=True).hit_phases(), [0.0, .75])   # rueckwaerts gespiegelt
        self.assertEqual(rl.ClipPlan(40, [], 2).hit_phases(), [0.0])

    def test_event_beats_grid(self):
        import rhythmloop as rl
        pl = rl.ClipPlan(40, HITS4, 4)
        seg = cp.Seg(start=4, length=8, clip=0, restart=True)
        ev = cp.clip_event_beats(seg, pl, None, 0.5, "hit", 0, 20)
        self.assertEqual(ev, [4, 5, 6, 7, 8, 9, 10, 11])                  # nur im Segment
        self.assertEqual(cp.clip_event_beats(seg, pl, None, 0.5, "anchor", 0, 20), [4, 8])
        pl2 = rl.ClipPlan(40, HITS4, 4, shift=0.5)
        self.assertEqual(cp.clip_event_beats(seg, pl2, None, 0.5, "anchor", 0, 20), [4.5, 8.5])
        glob = cp.Seg(start=5, length=8, clip=0, restart=False)           # Loop haengt am globalen Raster
        self.assertEqual(cp.clip_event_beats(glob, pl, None, 0.5, "anchor", 0, 20), [8, 12])

    def test_event_beats_bass_clock(self):
        import rhythmloop as rl
        pl = rl.ClipPlan(40, HITS4[:1], 1)
        on = [0.2, 0.9, 1.3, 2.1, 2.9, 3.6]
        ck = rl.BassClock(on)
        seg = cp.Seg(start=0, length=8, clip=0, restart=False)
        ev = cp.clip_event_beats(seg, pl, ck, 0.5, "anchor", 0, 8)
        self.assertEqual([round(e * 0.5, 6) for e in ev[:6]], on)         # Anker-Frame liegt genau auf den Bass-Hits

    def test_pulse_offset_decay_events(self):
        ev = {"hit": [1.0, 3.0], "anchor": [2.0]}
        self.assertAlmostEqual(fx.pulse("hit", 3.0, 4, None, ev), 1.0)
        self.assertEqual(fx.pulse("hit", .5, 4, None, ev), 0.0)
        self.assertAlmostEqual(fx.pulse("anchor", 2.5, 4, None, ev), fx.pulse("anchor", 3.0, 4, None, ev, offset=.5))      # Versatz
        self.assertGreater(fx.pulse("hit", 1.6, 4, None, ev, decay=2.0), fx.pulse("hit", 1.6, 4, None, ev, decay=1.0))     # laenger
        self.assertLess(fx.pulse("hit", 1.6, 4, None, ev, decay=.5), fx.pulse("hit", 1.6, 4, None, ev, decay=1.0))
        self.assertGreater(fx.pulse("beat", 2.5, decay=2.0), fx.pulse("beat", 2.5))
        self.assertEqual(fx.pulse("hit", 2.0), 0.0)                      # ohne Ereignisse nichts
        self.assertAlmostEqual(fx.pulse("beat", 2.5, offset=.5), fx.pulse("beat", 2.0))

    def test_composer_hit_and_anchor_trigger(self):
        import rhythmloop as rl
        pl = rl.ClipPlan(40, HITS4, 4)
        for trig, dark_beats, bright_beats in (("hit", (4.0, 5.0, 6.0), (4.8, 5.8)), ("anchor", (4.0, 8.0), (5.0, 6.0, 4.8))):
            prov = StubProvider(SIZE, {0: pl})
            c = cp.Composer([cp.Seg(start=4, length=8, clip=0, fx=[fx.make_fx("strobe", 1.0, trig)])], 120.0, SIZE, prov)
            for b in dark_beats:
                self.assertLess(mean_rgb(c.render(b * c.spb))[0], 40, (trig, b))
            for b in bright_beats:
                self.assertGreater(mean_rgb(c.render(b * c.spb))[0], 200, (trig, b))
        # Versatz: Puls erst einen halben Beat nach dem Treffer
        c = cp.Composer([cp.Seg(start=4, length=8, clip=0, fx=[fx.make_fx("strobe", 1.0, "hit", "cyan", offset=.5)])], 120.0, SIZE, StubProvider(SIZE, {0: pl}))
        self.assertGreater(mean_rgb(c.render(4.0 * c.spb))[0], 200)
        self.assertLess(mean_rgb(c.render(4.5 * c.spb))[0], 40)

    def test_without_source_clip_triggers_do_nothing(self):
        c = cp.Composer([cp.Seg(start=0, length=4, clip=0, fx=[fx.make_fx("strobe", 1.0, "hit")])], 120.0, SIZE, SolidProvider(SIZE))
        self.assertEqual(mean_rgb(c.render(0.0)), (255, 0, 0))


class TestTrackFx(unittest.TestCase):
    def make(self, segs, track_fx, **kw):
        self.prov = SolidProvider(SIZE)
        return cp.Composer(segs, 120.0, SIZE, self.prov, 0.0, track_fx=track_fx, **kw)

    def test_base_track_effect_hits_all_segments(self):
        c = self.make([cp.Seg(start=0, length=4, clip=0), cp.Seg(start=4, length=4, clip=1)], {0: [fx.make_fx("strobe", 1.0, "always")]})
        for b in (1.0, 5.0):
            self.assertLess(max(mean_rgb(c.render(b * c.spb))), 40)
        c = self.make([cp.Seg(start=0, length=4, clip=0)], {1: [fx.make_fx("strobe", 1.0, "always")]})          # leere Spur: nichts
        self.assertEqual(mean_rgb(c.render(0)), (255, 0, 0))

    def test_overlay_track_effect_only_in_its_area(self):
        segs = [cp.Seg(start=0, length=8, clip=0), cp.Seg(start=0, length=8, clip=1, track=1, scale=.5, px=.75, py=.5),
                cp.Seg(start=0, length=8, clip=2, track=2, scale=.25, px=.2, py=.2)]
        c = self.make(segs, {1: [fx.make_fx("strobe", 1.0, "always")]})
        f = c.render(1.0 * c.spb)
        self.assertLess(max(f[18, 48]), 40)                              # Spur 2 (PiP rechts) abgedunkelt
        self.assertEqual(tuple(int(v) for v in f[18, 8]), (255, 0, 0))   # Hintergrund unberuehrt
        self.assertEqual(tuple(int(v) for f_ in [f[6, 12]] for v in f_), (0, 255, 0))       # Spur 3 liegt darueber, ohne Effekt

    def test_overlay_geometric_effect_moves_opacity(self):
        segs = [cp.Seg(start=0, length=8, clip=0), cp.Seg(start=0, length=8, clip=1, track=1, scale=.4, px=.5, py=.5)]
        plain = self.make(segs, {}).render(1.0 * 0.5)
        zoomed = self.make(segs, {1: [fx.make_fx("zoom", 1.0, "always")]}).render(1.0 * 0.5)
        self.assertGreater(int((zoomed[..., 2] > 200).sum()), int((plain[..., 2] > 200).sum()))      # blaues PiP wird groesser

    def test_master_effect_includes_text(self):
        segs = [cp.Seg(start=0, length=8, clip=0), cp.Seg(kind="text", start=0, length=8, text="XX", size=40, anim_in="none", anim_out="none")]
        base = self.make(segs, {}).render(1.0)
        inv = self.make(segs, {"master": [fx.make_fx("invert", 1.0, "always")]}).render(1.0)
        self.assertEqual(tuple(int(v) for v in inv[1, 1]), (0, 255, 255))                # roter Hintergrund invertiert
        self.assertTrue(np.array_equal(inv, 255 - base) or abs(inv.astype(int) - (255 - base.astype(int))).max() <= 1)   # auch der Text

    def test_track_fx_uses_active_clip_events(self):
        import rhythmloop as rl
        pl = rl.ClipPlan(40, HITS4, 4)
        prov = StubProvider(SIZE, {0: pl})
        c = cp.Composer([cp.Seg(start=4, length=8, clip=0)], 120.0, SIZE, prov, track_fx={0: [fx.make_fx("strobe", 1.0, "hit")]})
        self.assertLess(mean_rgb(c.render(5.0 * c.spb))[0], 40)
        self.assertGreater(mean_rgb(c.render(5.8 * c.spb))[0], 200)

    def test_eight_tracks(self):
        segs = [cp.Seg(start=0, length=4, clip=i % 3, track=i, scale=.5 if i else 1, px=.1 + i * .1, py=.5) for i in range(cp.TRACKS)]
        c = self.make(segs, {7: [fx.make_fx("flash", .2, "always")]})
        self.assertEqual(c.render(1.0).shape, (SIZE[1], SIZE[0], 3))
        self.assertEqual(len(c.tracks), 8)

    def test_clean_track_fx_in_export(self):
        import tempfile, os, rhythmloop as rl, types, subprocess
        d = tempfile.mkdtemp()
        p = os.path.join(d, "r.gif")
        subprocess.run([rl._ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=64x64:r=25:d=1", p], check=True)
        ana = rl.analyze(p)
        clips = [types.SimpleNamespace(path=p, ana=ana, plan=rl.ClipPlan(ana["loop"]["length"], ana["hits"], 1))]
        out = os.path.join(d, "o.mp4")
        cp.export_project([cp.Seg(start=0, length=4, clip=0)], clips, 120.0, (160, 90), 10, out, track_fx={0: [fx.make_fx("strobe", 1.0, "always")]})
        info = rl.probe(out)
        fr = rl.read_frames(out, 10, info["width"], info["height"])
        self.assertLess(int(fr[3].max()), 60)


if __name__ == "__main__":
    unittest.main()
