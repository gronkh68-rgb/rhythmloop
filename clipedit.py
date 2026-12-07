#!/usr/bin/env python3
"""Clip-Editor: eigenes Fenster zum Frame-fuer-Frame-Durchgehen, Zuschneiden (Loop-Anfang/-Ende) und Finden des besten Ankerframes.

Zeigt alle Frames des Clips (bis ANALYSIS_MAX_FRAMES), die Aenderung pro Frame als Balkenreihe, die erkannten Treffer, Loop-Anfang/-Ende
und den Anker. Die Naht (letztes -> erstes Frame) wird bewertet. Das Fenster aendert den Clip erst bei "Uebernehmen".
"""
import tkinter as tk

import numpy as np

import compose as cp
import rhythmloop as rl

EDIT_W = 640                # Breite, in der die Frames im Editor gelesen werden
EDIT_BYTES = 120e6          # Speichergrenze aller Editor-Frames
MODES = ("Normal", "Zwiebelhaut", "Differenz", "Vor | Jetzt | Nach")
SPEEDS = {"¼×": 0.25, "½×": 0.5, "1×": 1.0}


def seam_text(score):
    """(Text, Ampel) fuer den Seam-Score."""
    if score < 0.4:
        return "Doppelbild an der Naht (Clip steht dort kurz still)", "warn"
    if score < 1.6:
        return "nahtlos (%.1f×)" % score, "ok"
    if score < 3.0:
        return "leichter Sprung (%.1f×)" % score, "warn"
    return "deutlicher Sprung (%.1f×)" % score, "bad"


class ClipEditor:
    def __init__(self, app, clip, C, ScrollFrame, on_apply):
        self.app, self.clip, self.C, self.on_apply = app, clip, C, on_apply
        self.loaded, self.frames, self.g, self.steps, self.n = False, None, None, None, 0
        self.cur, self.playing, self.lock = 0, False, False
        a = clip.ana
        self.fps = a["fps"]
        loop = a["loop"]
        self.a_in, self.a_out = int(loop["start"]), int(loop["start"] + loop["length"])        # a_out = erstes Frame NACH dem Loop
        self.anchor = None if clip.anchor is None else int(loop["start"]) + int(clip.anchor)  # absolut; None = automatisch (staerkster Treffer)
        self.hits, self.cands = list(a["hits"]), []
        self.view0, self.view1 = 0.0, float(max(1, loop["start"] + loop["length"]))
        self.photo = self.photo_seam = None
        self.v_mode = tk.StringVar(value=MODES[0])
        self.v_speed = tk.StringVar(value="1×")
        self.v_loop_only = tk.BooleanVar(value=True)
        self.v_in, self.v_out, self.v_anchor = tk.IntVar(value=self.a_in), tk.IntVar(value=self.a_out - 1), tk.IntVar(value=0)

        w = self.win = tk.Toplevel(app.root)
        w.title("Clip bearbeiten - %s" % clip.name)
        w.configure(bg=C["bg"])
        sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()
        w.geometry("%dx%d" % (min(1240, sw - 40), min(840, sh - 80)))
        w.minsize(min(960, sw - 40), min(600, sh - 80))
        w.transient(app.root)
        w.columnconfigure(0, weight=1)
        w.rowconfigure(0, weight=1)
        body = tk.Frame(w, bg=C["bg"])
        body.grid(row=0, column=0, sticky="nsew", padx=10, pady=(10, 4))
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=C["bg"])
        left.grid(row=0, column=0, sticky="nsew")
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)
        self.cv = tk.Canvas(left, bg=C["panel"], highlightthickness=1, highlightbackground=C["line2"])
        self.cv.grid(row=0, column=0, sticky="nsew")
        self.cv.bind("<Configure>", lambda e: self._draw_view())
        tr = tk.Frame(left, bg=C["bg"])
        tr.grid(row=1, column=0, sticky="ew", pady=(6, 2))
        self.btn_play = app._btn(tr, "Play", self.toggle_play, primary=True, w=70, bg=C["bg"])
        self.btn_play.pack(side="left")
        for text, cmd, wd in (("|<", lambda: self.goto(0), 44), ("-10", lambda: self.step(-10), 48), ("< -1", lambda: self.step(-1), 62),
                              ("+1 >", lambda: self.step(1), 62), ("+10", lambda: self.step(10), 52), (">|", lambda: self.goto(self.n - 1), 44),
                              ("< Treffer", lambda: self.jump_hit(-1), 92), ("Treffer >", lambda: self.jump_hit(1), 92)):
            app._btn(tr, text, cmd, w=wd, bg=C["bg"]).pack(side="left", padx=(5, 0))
        self.lbl_info = tk.Label(left, text="Lade Frames ...", anchor="w", fg=C["cyan"], bg=C["bg"], font=app.f_mono)
        self.lbl_info.grid(row=2, column=0, sticky="ew")
        self.slider = tk.Scale(left, from_=0, to=1, orient="horizontal", showvalue=False, bg=C["bg"], troughcolor=C["line2"], highlightthickness=0, width=14, sliderrelief="flat",
                               bd=0, activebackground=C["cyan"], command=lambda v: self._slider(int(float(v))))
        self.slider.grid(row=3, column=0, sticky="ew")
        self.strip = tk.Canvas(left, height=150, bg=C["field"], highlightthickness=1, highlightbackground=C["line2"], cursor="crosshair")
        self.strip.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        self.strip.bind("<Configure>", lambda e: self._draw_strip())
        self.strip.bind("<ButtonPress-1>", self._strip_click)
        self.strip.bind("<B1-Motion>", self._strip_click)
        self.strip.bind("<MouseWheel>", lambda e: self.zoom(1.4 if e.delta > 0 else 1 / 1.4, self._x_to_frame(e.x)))
        self.strip.bind("<Button-4>", lambda e: self.zoom(1.4, self._x_to_frame(e.x)))
        self.strip.bind("<Button-5>", lambda e: self.zoom(1 / 1.4, self._x_to_frame(e.x)))
        zr = tk.Frame(left, bg=C["bg"])
        zr.grid(row=5, column=0, sticky="ew", pady=(2, 0))
        for text, cmd, wd in (("Zoom +", lambda: self.zoom(1.6), 70), ("Zoom −", lambda: self.zoom(1 / 1.6), 70), ("Alles", self.zoom_all, 56),
                              ("Loop", self.zoom_loop, 56)):
            app._btn(zr, text, cmd, w=wd, bg=C["bg"]).pack(side="left", padx=(0, 5))
        tk.Label(zr, text="Balken = Änderung zum Vor-Frame · gelb = Treffer · Klick/Ziehen = Frame · Rad = Zoom",
                 anchor="w", fg=C["dim"], bg=C["bg"], font=app.f_small).pack(side="left", padx=8)

        # ---- rechts: Bedienung
        sf = ScrollFrame(body, 320, C["bg"])
        sf.grid(row=0, column=1, sticky="ns", padx=(10, 0))
        r = sf.inner
        p, f = app._panel(r, "ZUSCHNEIDEN (LOOP)", edge=C["cyan"])
        p.pack(fill="x", pady=(0, 8))
        g = tk.Frame(f, bg=C["raised"])
        g.pack(fill="x")
        app._label(g, "Anfang (Frame)").grid(row=0, column=0, sticky="w", pady=3)
        app._spin(g, self.v_in, 0, 100000, 1, width=6, cmd=lambda: self.set_in(self._int(self.v_in))).grid(row=0, column=1, padx=6)
        app._btn(g, "= jetzt (I)", self.set_in_here, w=90, bg=C["raised"]).grid(row=0, column=2)
        app._label(g, "Ende (letztes Frame)").grid(row=1, column=0, sticky="w", pady=3)
        app._spin(g, self.v_out, 0, 100000, 1, width=6, cmd=lambda: self.set_out(self._int(self.v_out))).grid(row=1, column=1, padx=6)
        app._btn(g, "= jetzt (O)", self.set_out_here, w=90, bg=C["raised"]).grid(row=1, column=2)
        self.lbl_len = app._label(f, "", dim=False, wraplength=290)
        self.lbl_len.pack(fill="x", pady=(4, 0))
        rb = tk.Frame(f, bg=C["raised"])
        rb.pack(fill="x", pady=(6, 0))
        app._btn(rb, "Loop automatisch", self.reset_auto, w=150, bg=C["raised"]).pack(side="left")
        app._btn(rb, "Naht optimieren", self.optimize, w=140, bg=C["raised"]).pack(side="left", padx=(6, 0))
        self.seam_cv = tk.Canvas(f, height=96, bg=C["field"], highlightthickness=1, highlightbackground=C["line2"])
        self.seam_cv.pack(fill="x", pady=(8, 0))
        self.lbl_seam = tk.Label(f, text="", anchor="w", justify="left", wraplength=290, fg=C["text"], bg=C["raised"], font=app.f_small)
        self.lbl_seam.pack(fill="x", pady=(2, 0))
        app._label(f, "Naht = Übergang vom letzten zum ersten Frame (links letztes, rechts erstes). Nahtlos = der Sprung ist so klein wie ein "
                      "normaler Schritt. „Naht optimieren“ sucht ±12 Frames um Anfang und Ende.", wraplength=290).pack(fill="x", pady=(4, 0))

        p, f = app._panel(r, "ANKERFRAME", edge=C["accent"])
        p.pack(fill="x", pady=(0, 8))
        g = tk.Frame(f, bg=C["raised"])
        g.pack(fill="x")
        app._label(g, "Anker (Frame)").grid(row=0, column=0, sticky="w", pady=3)
        app._spin(g, self.v_anchor, 0, 100000, 1, width=6, cmd=lambda: self.set_anchor(self._int(self.v_anchor))).grid(row=0, column=1, padx=6)
        app._btn(g, "= jetzt (A)", self.set_anchor_here, w=90, bg=C["raised"]).grid(row=0, column=2)
        rb = tk.Frame(f, bg=C["raised"])
        rb.pack(fill="x", pady=(4, 0))
        app._btn(rb, "Automatisch (stärkster Treffer)", lambda: self.set_anchor(None), w=230, bg=C["raised"]).pack(side="left")
        self.lbl_anchor = app._label(f, "", dim=False, wraplength=290)
        self.lbl_anchor.pack(fill="x", pady=(4, 0))
        app._label(f, "Vorschläge (Klick = hinspringen, Doppelklick = als Anker setzen)").pack(fill="x", pady=(6, 2))
        self.lst = tk.Listbox(f, bg=C["field"], fg=C["text"], selectbackground=C["cyan"], selectforeground=C["on_accent"], font=app.f_small, relief="flat",
                              highlightthickness=1, highlightbackground=C["line2"], activestyle="none", height=6, exportselection=False)
        self.lst.pack(fill="x")
        self.lst.bind("<<ListboxSelect>>", lambda e: self._cand_select())
        self.lst.bind("<Double-Button-1>", lambda e: self._cand_anchor())
        app._label(f, "Der Anker ist das Frame, das auf Beat 1 des Loops fällt. Meist ist das der Moment der größten Änderung (Treffer).",
                   wraplength=290).pack(fill="x", pady=(4, 0))

        p, f = app._panel(r, "ANSICHT", edge=C["cyan"])
        p.pack(fill="x", pady=(0, 8))
        g = tk.Frame(f, bg=C["raised"])
        g.pack(fill="x")
        app._label(g, "Darstellung").grid(row=0, column=0, sticky="w", pady=3)
        app._combo(g, self.v_mode, list(MODES), width=18, on_select=self._draw_view).grid(row=0, column=1, padx=6)
        app._label(g, "Tempo").grid(row=1, column=0, sticky="w", pady=3)
        app._combo(g, self.v_speed, list(SPEEDS), width=6).grid(row=1, column=1, padx=6, sticky="w")
        app._check(f, "Beim Abspielen nur den Loop wiederholen", self.v_loop_only, lambda: None).pack(fill="x", pady=(4, 0))
        app._label(f, "Zwiebelhaut: Vor-Frame rötlich, Nach-Frame bläulich über dem aktuellen. Differenz: wo sich gegenüber dem Vor-Frame "
                      "etwas bewegt (heller = mehr).", wraplength=290).pack(fill="x", pady=(4, 0))

        bar = tk.Frame(w, bg=C["bg"])
        bar.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))
        tk.Label(bar, text="Pfeil links/rechts = Frame · +Umschalt = 10 Frames · Pfeil hoch/runter = Treffer · Leertaste Play · I Anfang · O Ende · A Anker · Strg+Eingabe = übernehmen",
                 fg=C["dim"], bg=C["bg"], font=app.f_small).pack(side="left")
        app._btn(bar, "Übernehmen", self.apply, primary=True, w=130, bg=C["bg"]).pack(side="right")
        app._btn(bar, "Abbrechen", self.close, w=110, bg=C["bg"]).pack(side="right", padx=8)
        for seq, fn in (("<Left>", lambda: self.step(-1)), ("<Right>", lambda: self.step(1)), ("<Shift-Left>", lambda: self.step(-10)),
                        ("<Shift-Right>", lambda: self.step(10)), ("<Up>", lambda: self.jump_hit(-1)), ("<Down>", lambda: self.jump_hit(1)),
                        ("<Home>", lambda: self.goto(0)), ("<End>", lambda: self.goto(self.n - 1)), ("<space>", self.toggle_play),
                        ("<i>", self.set_in_here), ("<o>", self.set_out_here), ("<a>", self.set_anchor_here), ("<Escape>", self.close)):
            w.bind(seq, self._key(fn))
        w.bind("<Control-Return>", lambda e: (self.apply(), "break")[1])
        w.protocol("WM_DELETE_WINDOW", self.close)
        app._run_async(self._load_work, self._load_done)

    # ------------------------------------------------------------------ Laden
    def _key(self, fn):
        def h(e):
            if isinstance(e.widget, (tk.Entry, tk.Spinbox)):
                return None
            fn()
            return "break"
        return h

    def _load_work(self):
        c, a = self.clip, self.clip.ana
        gray = rl.read_frames(c.path, self.fps, rl.ANALYSIS_SIZE, rl.ANALYSIS_SIZE, gray=True, max_frames=rl.ANALYSIS_MAX_FRAMES)
        n = len(gray)
        w, h, vf = rl._target(a["width"], a["height"], EDIT_W, "orig", "cover")
        if n * w * h * 3 > EDIT_BYTES:
            pw = max(96, int(EDIT_W * (EDIT_BYTES / (n * w * h * 3)) ** 0.5))
            w, h, vf = rl._target(a["width"], a["height"], pw, "orig", "cover")
        frames = rl.read_frames(c.path, self.fps, w, h, max_frames=n, vf_scale=vf)
        m = min(n, len(frames))
        return gray[:m].reshape(m, -1).astype(np.float32), frames[:m]

    def _load_done(self, res):
        kind, val = res
        if not self.win.winfo_exists():
            return
        if kind == "err" or not len(val[0]):
            self.lbl_info.configure(text="Frames konnten nicht gelesen werden: %s" % (val if kind == "err" else "leer"), fg=self.C["red"])
            return
        self.g, self.frames = val
        self.n = len(self.g)
        self.steps = rl.frame_steps(self.g)
        self.a_in = min(self.a_in, self.n - 1)
        self.a_out = max(self.a_in + 1, min(self.a_out, self.n))
        self.view0, self.view1 = 0.0, float(self.n)
        self.slider.configure(to=max(1, self.n - 1))
        self.loaded = True
        self.cur = self.a_in
        self._loop_changed()
        self.goto(self.cur)

    # ------------------------------------------------------------------ Zustand
    @staticmethod
    def _int(var):
        try:
            return int(float(var.get()))
        except (tk.TclError, ValueError):
            return None

    def eff_anchor(self):
        """Absolutes Anker-Frame, wie der Clip es benutzt (Handeinstellung oder staerkster Treffer im Loop)."""
        if self.anchor is not None:
            return min(self.a_out - 1, max(self.a_in, self.anchor))
        if self.hits:
            return self.a_in + max(self.hits, key=lambda h: h["strength"])["frame"]
        return self.a_in

    def _loop_changed(self):
        """Nach Aenderung von Anfang/Ende: Treffer, Vorschlaege, Naht neu berechnen und alles zeichnen."""
        if not self.loaded:
            return
        L = self.a_out - self.a_in
        self.hits = rl.analyze_region(self.g, self.a_in, L, self.fps)["hits"]
        self.cands = rl.anchor_candidates(self.g, self.a_in, L)
        self.lock = True
        self.v_in.set(self.a_in)
        self.v_out.set(self.a_out - 1)
        self.v_anchor.set(self.eff_anchor())
        self.lock = False
        self.lst.delete(0, "end")
        for cd in self.cands:
            self.lst.insert("end", "Frame %d · %.2f s · %s %d %%" % (cd["frame"], cd["frame"] / self.fps, cd["kind"], round(cd["strength"] * 100)))
        beats = self.app.bpm / 60.0 * L / self.fps
        self.lbl_len.configure(text="Loop: %d Frames = %.2f s  (%.1f Beats bei %g BPM)" % (L, L / self.fps, beats, self.app.bpm))
        a = self.eff_anchor()
        self.lbl_anchor.configure(text="Anker: Frame %d (im Loop: %d)%s" % (a, a - self.a_in, "  [automatisch]" if self.anchor is None else ""))
        self._draw_seam()
        self._draw_strip()
        self._draw_view()

    def seam(self):
        return rl.seam_score(self.g, self.a_in, self.a_out - self.a_in)

    # ------------------------------------------------------------------ Bedienung
    def goto(self, i):
        if not self.loaded:
            return
        self.cur = max(0, min(self.n - 1, int(i)))
        self.slider.set(self.cur)
        v0, v1 = self.view0, self.view1
        if not v0 <= self.cur < v1:                         # Ansicht folgt dem aktuellen Frame
            span = v1 - v0
            self.view0 = max(0.0, min(self.cur - span / 2, self.n - span))
            self.view1 = self.view0 + span
            self._draw_strip()
        self._draw_view()
        self._move_cursor()

    def _slider(self, v):
        if self.loaded and v != self.cur:
            self.goto(v)

    def step(self, d):
        self.goto(self.cur + d)

    def jump_hit(self, d):
        frames = sorted({self.a_in + h["frame"] for h in self.hits})
        if not frames:
            return
        nxt = [f for f in frames if f > self.cur] if d > 0 else [f for f in frames if f < self.cur]
        self.goto((nxt[0] if d > 0 else nxt[-1]) if nxt else (frames[0] if d > 0 else frames[-1]))

    def set_in(self, v):
        if self.lock or v is None or not self.loaded:
            return
        self.a_in = max(0, min(int(v), self.a_out - 2 if self.a_out - 2 >= 0 else 0))
        if self.a_out <= self.a_in:
            self.a_out = min(self.n, self.a_in + 2)
        self._loop_changed()

    def set_out(self, v):
        if self.lock or v is None or not self.loaded:
            return
        self.a_out = max(self.a_in + 2 if self.a_in + 2 <= self.n else self.n, min(int(v) + 1, self.n))
        self._loop_changed()

    def set_in_here(self):
        self.set_in(self.cur)

    def set_out_here(self):
        self.set_out(self.cur)

    def set_anchor(self, v):
        if self.lock or not self.loaded:
            return
        self.anchor = None if v is None else max(self.a_in, min(int(v), self.a_out - 1))
        self._loop_changed()

    def set_anchor_here(self):
        self.set_anchor(self.cur)

    def reset_auto(self):
        a = self.clip.auto_ana["loop"] if getattr(self.clip, "auto_ana", None) else self.clip.ana["loop"]
        self.a_in, self.a_out = int(a["start"]), int(min(self.n, a["start"] + a["length"]))
        self.anchor = None
        self._loop_changed()
        self.goto(self.a_in)

    def optimize(self):
        if not self.loaded:
            return
        s, L, sc = rl.optimize_loop(self.g, self.a_in, self.a_out - self.a_in)
        self.a_in, self.a_out = s, s + L
        self._loop_changed()

    def _cand_select(self):
        sel = self.lst.curselection()
        if sel and sel[0] < len(self.cands):
            self.goto(self.cands[sel[0]]["frame"])

    def _cand_anchor(self):
        sel = self.lst.curselection()
        if sel and sel[0] < len(self.cands):
            self.set_anchor(self.cands[sel[0]]["frame"])

    # ------------------------------------------------------------------ Abspielen
    def play(self):
        if not self.loaded or self.playing:
            return
        self.playing = True
        self.btn_play.set_text("Pause")
        self._tick()

    def pause(self):
        self.playing = False
        self.btn_play.set_text("Play")

    def toggle_play(self):
        self.pause() if self.playing else self.play()

    def _tick(self):
        if not self.playing or not self.win.winfo_exists():
            return
        nxt = self.cur + 1
        lo, hi = (self.a_in, self.a_out) if self.v_loop_only.get() else (0, self.n)
        if nxt >= hi or nxt < lo:
            nxt = lo
        self.goto(nxt)
        self.win.after(max(10, int(1000.0 / (self.fps * SPEEDS.get(self.v_speed.get(), 1.0)))), self._tick)

    # ------------------------------------------------------------------ Zeichnen: Bild
    def _tint(self, img, mul):
        return img.astype(np.float32) * np.asarray(mul, np.float32)

    def compose_image(self):
        """Das Bild im gewaehlten Modus (uint8 (h, w, 3)); bei 'Vor | Jetzt | Nach' die drei Frames nebeneinander."""
        i, mode = self.cur, self.v_mode.get()
        f = self.frames[i]
        prev = self.frames[i - 1] if i > 0 else f
        nxt = self.frames[i + 1] if i + 1 < self.n else f
        if mode == "Zwiebelhaut":
            out = 0.55 * f.astype(np.float32) + 0.3 * self._tint(prev, (1.0, 0.35, 0.35)) + 0.3 * self._tint(nxt, (0.35, 0.85, 1.0))
            return np.clip(out, 0, 255).astype(np.uint8)
        if mode == "Differenz":
            d = np.abs(f.astype(np.int16) - prev.astype(np.int16)).mean(2)
            d = np.clip(d * 5.0, 0, 255).astype(np.uint8)
            return np.stack([d, np.clip(d.astype(np.int16) * 3 // 2, 0, 255).astype(np.uint8), np.minimum(255, 60 + d // 2).astype(np.uint8)], 2)
        if mode.startswith("Vor"):
            return np.concatenate([prev, f, nxt], axis=1)
        return f

    def _draw_view(self, *_):
        c = self.cv
        c.delete("all")
        W, H = max(c.winfo_width(), 60), max(c.winfo_height(), 60)
        if not self.loaded:
            c.create_text(W // 2, H // 2, text="Lade Frames ...", fill=self.C["dim"], font=self.app.f_ui)
            return
        img = self.compose_image()
        h, w = img.shape[:2]
        sc = min((W - 8) / w, (H - 8) / h)
        dw, dh = max(2, int(w * sc)) // 2 * 2, max(2, int(h * sc)) // 2 * 2
        big = cp.resize_nn(img, dw, dh)
        self.photo = tk.PhotoImage(data=b"P6 %d %d 255\n" % (dw, dh) + np.ascontiguousarray(big).tobytes(), format="PPM")
        x0, y0 = W // 2, H // 2
        c.create_image(x0, y0, image=self.photo)
        left, top = x0 - dw // 2, y0 - dh // 2
        if self.v_mode.get().startswith("Vor"):
            for k, t in enumerate(("Vor (%d)" % max(0, self.cur - 1), "JETZT (%d)" % self.cur, "Nach (%d)" % min(self.n - 1, self.cur + 1))):
                c.create_text(left + dw * (2 * k + 1) // 6, top + 12, text=t, fill=self.C["accent"] if k == 1 else self.C["cyan"], font=self.app.f_small)
        badges = []
        if self.a_in <= self.cur < self.a_out:
            badges.append(("LOOP", self.C["cyan"]))
        if self.cur == self.a_in:
            badges.append(("ANFANG", self.C["green"]))
        if self.cur == self.a_out - 1:
            badges.append(("ENDE", self.C["green"]))
        if self.cur == self.eff_anchor():
            badges.append(("ANKER", self.C["accent"]))
        if any(self.a_in + h_["frame"] == self.cur for h_ in self.hits):
            badges.append(("TREFFER", self.C["accent"]))
        x = left + 8
        for text, col in badges:
            t = c.create_text(x, top + dh - 14, text=text, anchor="w", fill=col, font=self.app.f_ui)
            x = c.bbox(t)[2] + 12
        step = float(self.steps[self.cur])
        mx = float(max(self.steps[1:])) if self.n > 1 else 1.0
        hit = next((h_ for h_ in self.hits if self.a_in + h_["frame"] == self.cur), None)
        self.lbl_info.configure(text="Frame %d / %d  ·  %.3f s  ·  Änderung %.1f (%d %% vom Maximum)%s" % (
            self.cur, self.n - 1, self.cur / self.fps, step, round(100 * step / max(mx, 1e-6)),
            "  ·  Treffer %d %%" % round(hit["strength"] * 100) if hit else ""))

    def _draw_seam(self):
        c = self.seam_cv
        c.delete("all")
        if not self.loaded:
            return
        W = max(c.winfo_width(), 200)
        a, b = self.frames[self.a_out - 1], self.frames[self.a_in]
        both = np.concatenate([a, b], axis=1)
        h, w = both.shape[:2]
        sc = min((W - 8) / w, 88.0 / h)
        dw, dh = max(2, int(w * sc)) // 2 * 2, max(2, int(h * sc)) // 2 * 2
        self.photo_seam = tk.PhotoImage(data=b"P6 %d %d 255\n" % (dw, dh) + np.ascontiguousarray(cp.resize_nn(both, dw, dh)).tobytes(), format="PPM")
        c.create_image(W // 2, 48, image=self.photo_seam)
        text, col = seam_text(self.seam())
        self.lbl_seam.configure(text="Naht: " + text, fg={"ok": self.C["green"], "warn": self.C["accent"], "bad": self.C["red"]}[col])
        self.lbl_seam.update_idletasks()

    # ------------------------------------------------------------------ Zeichnen: Balken
    def _x_to_frame(self, x):
        W = max(self.strip.winfo_width(), 50)
        return self.view0 + x / W * (self.view1 - self.view0)

    def _strip_click(self, e):
        if self.loaded:
            self.goto(int(self._x_to_frame(e.x)))

    def zoom(self, factor, center=None):
        if not self.loaded:
            return
        span = self.view1 - self.view0
        c = self.cur if center is None else center
        new = max(8.0, min(float(self.n), span / factor))
        v0 = max(0.0, min(c - (c - self.view0) / span * new, self.n - new))
        self.view0, self.view1 = v0, v0 + new
        self._draw_strip()

    def zoom_all(self):
        if self.loaded:
            self.view0, self.view1 = 0.0, float(self.n)
            self._draw_strip()

    def zoom_loop(self):
        if self.loaded:
            pad = max(2, (self.a_out - self.a_in) // 10)
            self.view0, self.view1 = float(max(0, self.a_in - pad)), float(min(self.n, self.a_out + pad))
            self._draw_strip()

    def _draw_strip(self):
        c, C = self.strip, self.C
        c.delete("all")
        W, H = max(c.winfo_width(), 100), max(c.winfo_height(), 60)
        if not self.loaded:
            return
        v0, v1 = self.view0, self.view1
        X = lambda i: (i - v0) / (v1 - v0) * W                                # noqa: E731
        top, base = 22, H - 24
        c.create_rectangle(X(self.a_in), top - 6, X(self.a_out), base, fill=self.app_mix(C["cyan"], C["field"], 0.88), width=0)
        mx = float(max(self.steps[1:])) if self.n > 1 and float(max(self.steps[1:])) > 0 else 1.0
        bw = W / (v1 - v0)
        for i in range(max(0, int(v0)), min(self.n, int(v1) + 1)):
            hgt = float(self.steps[i]) / mx * (base - top)
            inside = self.a_in <= i < self.a_out
            c.create_rectangle(X(i) + 0.5, base - hgt, X(i) + max(bw - 1.0, 1.0), base, width=0, fill=C["cyan"] if inside else self.app_mix(C["dim"], C["field"], 0.6))
        for h in self.hits:                                                   # Treffer
            f = self.a_in + h["frame"]
            x = X(f) + bw / 2
            c.create_polygon(x - 5, 4, x + 5, 4, x, 14, fill=C["accent"], outline="")
        a = self.eff_anchor()
        xa = X(a) + bw / 2
        c.create_line(xa, top - 6, xa, base, fill=C["accent"], width=2, dash=() if self.anchor is not None else (4, 3))
        c.create_text(xa + 4, top + 4, text="ANKER", anchor="w", fill=C["accent"], font=self.app.f_small)
        for f, name in ((self.a_in, "ANFANG"), (self.a_out, "ENDE")):
            x = X(f)
            c.create_line(x, top - 6, x, base, fill=C["green"], width=2)
            c.create_text(x + (4 if name == "ANFANG" else -4), base - 8, text=name, anchor="w" if name == "ANFANG" else "e", fill=C["green"], font=self.app.f_small)
        tick = next((t for t in (1, 2, 5, 10, 20, 25, 50, 100, 200, 500) if (v1 - v0) / t <= 14), 1000)
        for i in range((int(v0) // tick) * tick, int(v1) + 1, tick):
            if i >= 0:
                c.create_text(X(i) + bw / 2, H - 8, text=str(i), fill=C["dim"], font=self.app.f_small)
        self._move_cursor()

    def app_mix(self, c1, c2, t):
        from gui import mix
        return mix(c1, c2, t)

    def _move_cursor(self):
        c = self.strip
        c.delete("cur")
        if not self.loaded:
            return
        W, H = max(c.winfo_width(), 100), max(c.winfo_height(), 60)
        x = (self.cur - self.view0) / (self.view1 - self.view0) * W + W / (self.view1 - self.view0) / 2
        c.create_line(x, 0, x, H, fill=self.C["text"], width=2, tags="cur")

    # ------------------------------------------------------------------ Ende
    def apply(self):
        if not self.loaded:
            return
        self.pause()
        L = self.a_out - self.a_in
        anchor = self.anchor
        self.on_apply(self.clip, self.a_in, L, anchor, self.frames, self.g)
        self.close()

    def close(self):
        self.playing = False
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if getattr(self.app, "clip_editor", None) is self:
            self.app.clip_editor = None
