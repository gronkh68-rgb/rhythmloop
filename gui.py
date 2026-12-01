#!/usr/bin/env python3
"""RhythmLoop - Desktop-Editor (Tkinter, keine Browser-Oberflaeche).

Jede Aenderung wirkt sofort in der Vorschau (kein "Rendern"). Exportiert wird erst, wenn man es will.
Vorschau und Export nutzen dieselbe Logik (rhythmloop.ClipPlan).
"""
import math
import os
import queue
import struct
import sys
import threading
import time
import tkinter as tk
import wave
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

import numpy as np

import rhythmloop as rl

# ----------------------------------------------------------------- Designsystem "DEUKRO Cyber"
C = dict(bg="#05060b", panel="#0b0d14", raised="#10131c", field="#0b0e16", line="#2a2d12", line2="#3a3d18",
         accent="#fcee09", on_accent="#000000", cyan="#00f0ff", green="#2dffb3", red="#ff2a55",
         text="#e8f9ff", dim="#7a8a96")
TAB = " "
RATE = 44100
PREVIEW_W = 480            # Breite, in der die Vorschau-Frames einmal gelesen werden
VIDEO_EXT = "*.gif *.mp4 *.mov *.webm *.mkv *.avi"
AUDIO_EXT = "*.mp3 *.wav *.m4a *.ogg *.flac"


def mix(c1, c2, t):
    """Farbmischung: t=0 -> c1, t=1 -> c2."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def tint(frame, mode):
    """Scan-Modi der Vorschau (veraendern nur die Anzeige, nicht den Export)."""
    if mode == "vis":
        return frame
    g = frame.astype(np.float32).mean(2) / 255.0
    if mode == "thermal":
        out = np.stack([np.clip(g * 3, 0, 1), np.clip(g * 3 - 1, 0, 1), np.clip(g * 3 - 2, 0, 1) * 0.5], 2)
    else:  # audio
        out = np.stack([g * 0.0, g * 0.9, g], 2)
    return (out * 255).astype(np.uint8)


def wav_header(n):
    """44-Byte-WAV-Header fuer n Bytes 16-Bit-Stereo-PCM."""
    return (b"RIFF" + struct.pack("<I", 36 + n) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, RATE, RATE * 4, 4, 16)
            + b"data" + struct.pack("<I", n))


def fmt_time(t):
    return "%02d:%05.2f" % (int(t // 60), t % 60)


# ------------------------------------------------------------------------------ Audio
class Audio:
    """Wiedergabe des Liedes ab beliebiger Stelle. Windows: winsound aus einer temporaeren WAV-Datei.

    Hinweis: winsound kann WAV-Daten aus dem Speicher NICHT asynchron abspielen (SND_MEMORY + SND_ASYNC
    wirft RuntimeError) - deshalb der Umweg ueber eine Datei. Zwei Dateien im Wechsel, damit die laufende
    Wiedergabe nicht ueberschrieben wird.
    """

    def __init__(self, ws="auto"):
        self.pcm = None
        self.failed = None          # Fehlertext, falls es kein Audiogeraet gibt
        self._n = 0
        if ws == "auto":
            try:
                import winsound as ws
            except ImportError:
                ws = None
        self.ws = ws

    @property
    def available(self):
        return self.ws is not None

    def load(self, path):
        if not self.available:
            return
        self.pcm = rl._run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "2", "-ar", str(RATE),
                            "-t", "600", "-f", "s16le", "-"]).stdout

    def _tmp(self):
        import tempfile
        self._n ^= 1
        return os.path.join(tempfile.gettempdir(), "rhythmloop_play_%d.wav" % self._n)

    def play(self, t):
        """True, wenn die Wiedergabe gestartet wurde."""
        if not (self.available and self.pcm) or self.failed:
            return False
        i = int(max(0.0, t) * RATE) * 4
        n = len(self.pcm) - i
        if n < 4:
            return False
        try:
            self.ws.PlaySound(None, self.ws.SND_PURGE)
            path = self._tmp()
            with open(path, "wb") as fh:
                fh.write(wav_header(n))
                fh.write(memoryview(self.pcm)[i:])
            self.ws.PlaySound(path, self.ws.SND_FILENAME | self.ws.SND_ASYNC)
            return True
        except (RuntimeError, OSError) as e:  # z. B. kein Audiogeraet
            self.failed = str(e) or "Wiedergabe nicht möglich"
            return False

    def stop(self):
        if self.available and not self.failed:
            try:
                self.ws.PlaySound(None, self.ws.SND_PURGE)
            except RuntimeError:
                pass


# ------------------------------------------------------------------------------ Widgets
class CutButton(tk.Canvas):
    """Knopf mit abgeschnittenen Ecken (links oben, rechts unten) wie im Designsystem."""

    def __init__(self, master, text, command, font, w=None, h=30, primary=False, bg=None):
        w = w or (font.measure(text) + 28)
        super().__init__(master, width=w, height=h, bg=bg or C["raised"], highlightthickness=0, bd=0, cursor="hand2")
        self.text, self.cmd, self.f, self.w, self.h = text, command, font, w, h
        self.primary, self.enabled, self.active, self.hover = primary, True, False, False
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False))
        self.bind("<ButtonRelease-1>", self._click)
        self._draw()

    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        self._draw()

    def _click(self, e):
        if self.enabled and 0 <= e.x <= self.w and 0 <= e.y <= self.h:
            self.cmd()

    def set_text(self, t):
        self._set(text=t)

    def set_enabled(self, on):
        self._set(enabled=on)

    def set_active(self, on):
        self._set(active=on)

    def _draw(self):
        self.delete("all")
        k, w, h = 7, self.w, self.h
        if not self.enabled:
            fill, edge, fg = C["field"], C["line"], mix(C["dim"], C["bg"], 0.4)
        elif self.active:
            fill, edge, fg = C["cyan"], C["cyan"], C["on_accent"]
        elif self.hover:
            fill, edge, fg = (C["text"], C["text"], C["on_accent"]) if self.primary else (C["accent"], C["accent"], C["on_accent"])
        elif self.primary:
            fill, edge, fg = C["accent"], C["accent"], C["on_accent"]
        else:
            fill, edge, fg = C["field"], C["line2"], C["text"]
        self.create_polygon(k, 0, w, 0, w, h - k, w - k, h, 0, h, 0, k, fill=fill, outline=edge)
        self.create_text(w / 2, h / 2, text=self.text.upper(), fill=fg, font=self.f)


# ------------------------------------------------------------------------------ Daten
class Clip:
    """Ein GIF/Video samt Einstellungen. Alles ausser Analyse/Frames laesst sich live aendern."""

    def __init__(self, path):
        self.path, self.name = path, os.path.basename(path)
        self.ana = None
        self.frames = None      # (L, h, w, 3) Vorschau-Frames im aktuellen Seitenverhaeltnis
        self.state = "lädt"
        self.error = None
        self.bpl, self.bpl_auto = 1, True
        self.anchor = None      # None = staerkster Treffer
        self.snap, self.pingpong, self.reverse = True, False, False
        self.shift = 0.0
        self.plan = None
        self.photos = {}
        self.gen = 0            # erhoeht sich bei jedem Neuladen der Frames (verwirft veraltete Ergebnisse)

    @property
    def ready(self):
        return self.frames is not None and self.plan is not None

    def rebuild(self):
        if self.ana is None or self.frames is None:
            return
        self.plan = rl.ClipPlan(len(self.frames), self.ana["hits"], self.bpl, self.anchor, self.snap,
                                self.pingpong, self.reverse, self.shift)


# ------------------------------------------------------------------------------ Programm
class App:
    def __init__(self, root):
        self.root = root
        root.title("RhythmLoop  //  BD-Editor")
        root.configure(bg=C["bg"])
        root.geometry("1400x880")
        root.minsize(1120, 720)
        root.report_callback_exception = self._report
        self._init_fonts()
        self._init_style()

        self.clips, self.sel = [], None
        self.song = None                    # dict: path, name, bpm, bar, offset, dur
        self.wave, self.wave_step = None, 0.0
        self.audio = Audio()
        self.q = queue.Queue()
        self.offset_adj = 0.0
        self.pos, self.playing, self.clock0 = 0.0, False, 0.0
        self.view_t0, self.view_dur = 0.0, None
        self.taps = []
        self._lock = False                  # unterdrueckt Rueckwirkung beim Laden der Optionen
        self.tiles = {}
        self.exporting = False

        self.bpm_var = tk.DoubleVar(value=120.0)
        self.aspect_var = tk.StringVar(value="orig")
        self.fit_var = tk.StringVar(value="cover")
        self.fade_var = tk.DoubleVar(value=0.0)
        self.scan_var = tk.StringVar(value="vis")
        self.dens_var = tk.StringVar(value="Beat")
        self.magnet_var = tk.BooleanVar(value=True)
        self.o_bpl, self.o_anchor = tk.IntVar(value=1), tk.IntVar(value=0)
        self.o_shift = tk.DoubleVar(value=0.0)
        self.o_snap, self.o_pp, self.o_rev = tk.BooleanVar(value=True), tk.BooleanVar(value=False), tk.BooleanVar(value=False)

        self._build()
        self.bpm_var.trace_add("write", lambda *a: self._on_bpm())
        self.aspect_var.trace_add("write", lambda *a: self._reload_all())
        self.fit_var.trace_add("write", lambda *a: self._reload_all())
        self.scan_var.trace_add("write", lambda *a: self._refresh_preview(force=True))
        self.dens_var.trace_add("write", lambda *a: self._redraw_tl())
        self._bind_keys()
        root.after(30, self._poll)
        root.after(16, self._tick)
        self.set_status("Lied und Clips laden - jede Änderung wirkt sofort in der Vorschau.")

    # ---------------------------------------------------------------- Setup
    def _init_fonts(self):
        fams = set(tkfont.families(self.root))
        pick = lambda cands, d: next((c for c in cands if c in fams), d)
        ui, mono = pick(["Bahnschrift SemiBold", "Bahnschrift", "Rajdhani", "Segoe UI Semibold", "Segoe UI"], "TkDefaultFont"), \
            pick(["Consolas", "Share Tech Mono", "DejaVu Sans Mono", "Courier New"], "TkFixedFont")
        disp = pick(["Orbitron", "Bahnschrift", "Segoe UI Black", "Segoe UI"], ui)
        self.f_ui = tkfont.Font(family=ui, size=9, weight="bold")
        self.f_head = tkfont.Font(family=ui, size=11, weight="bold")
        self.f_mono = tkfont.Font(family=mono, size=10)
        self.f_small = tkfont.Font(family=mono, size=9)
        self.f_logo = tkfont.Font(family=disp, size=13, weight="bold")

    def _init_style(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure("TCombobox", fieldbackground=C["field"], background=C["panel"], foreground=C["text"],
                     arrowcolor=C["cyan"], bordercolor=C["line2"], lightcolor=C["field"], darkcolor=C["field"],
                     selectbackground=C["field"], selectforeground=C["text"])
        st.map("TCombobox", fieldbackground=[("readonly", C["field"])], foreground=[("readonly", C["text"])],
               bordercolor=[("focus", C["cyan"])])
        st.configure("Horizontal.TScrollbar", background=C["line2"], troughcolor=C["field"], bordercolor=C["field"],
                     arrowcolor=C["cyan"], lightcolor=C["line2"], darkcolor=C["line2"])
        st.configure("Horizontal.TProgressbar", background=C["accent"], troughcolor=C["field"], bordercolor=C["line2"])
        self.root.option_add("*TCombobox*Listbox.background", C["field"])
        self.root.option_add("*TCombobox*Listbox.foreground", C["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", C["cyan"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", C["on_accent"])

    def _panel(self, parent, title, edge=None):
        edge = edge or C["accent"]
        outer = tk.Frame(parent, bg=C["raised"], highlightthickness=1, highlightbackground=C["line"])
        tk.Frame(outer, bg=edge, width=4).pack(side="left", fill="y")
        inner = tk.Frame(outer, bg=C["raised"])
        inner.pack(side="left", fill="both", expand=True, padx=10, pady=8)
        tk.Label(inner, text="// " + title.upper(), fg=edge, bg=C["raised"], font=self.f_head).pack(anchor="w", pady=(0, 6))
        return outer, inner

    def _label(self, parent, text, dim=True, **kw):
        return tk.Label(parent, text=text, bg=C["raised"], fg=C["dim"] if dim else C["text"],
                        font=kw.pop("font", self.f_small), anchor="w", justify="left", **kw)

    def _spin(self, parent, var, lo, hi, inc, width=7, cmd=None, fmt=None):
        sp = tk.Spinbox(parent, textvariable=var, from_=lo, to=hi, increment=inc, width=width, font=self.f_mono,
                        bg=C["field"], fg=C["text"], insertbackground=C["cyan"], relief="flat", highlightthickness=1,
                        highlightbackground=C["line2"], highlightcolor=C["cyan"], buttonbackground=C["panel"],
                        command=cmd or (lambda: None), format=fmt or "")
        if cmd:
            sp.bind("<Return>", lambda e: cmd())
            sp.bind("<FocusOut>", lambda e: cmd())
        return sp

    def _check(self, parent, text, var, cmd):
        return tk.Checkbutton(parent, text=text, variable=var, command=cmd, bg=C["raised"], fg=C["text"],
                              selectcolor=C["field"], activebackground=C["raised"], activeforeground=C["cyan"],
                              font=self.f_small, highlightthickness=0, bd=0, anchor="w")

    def _combo(self, parent, var, values, width=12, labels=None):
        cb = ttk.Combobox(parent, textvariable=var, values=values, width=width, state="readonly", font=self.f_small)
        return cb

    def _btn(self, parent, text, cmd, primary=False, w=None, bg=None):
        return CutButton(parent, text, cmd, self.f_ui, w=w, primary=primary, bg=bg)

    def _build(self):
        r = self.root
        r.columnconfigure(1, weight=1)
        r.rowconfigure(1, weight=1)
        # ---- Kopfzeile
        top = tk.Frame(r, bg=C["bg"])
        top.grid(row=0, column=0, columnspan=3, sticky="ew", padx=14, pady=(12, 6))
        logo = tk.Canvas(top, width=190, height=34, bg=C["bg"], highlightthickness=0)
        logo.create_polygon(0, 0, 190, 0, 176, 34, 0, 34, fill=C["accent"], outline=C["accent"])
        logo.create_text(14, 17, text="RHYTHMLOOP", anchor="w", fill=C["on_accent"], font=self.f_logo)
        logo.pack(side="left")
        tk.Label(top, text=" BD // EDITOR ", fg=C["cyan"], bg=C["bg"], font=self.f_ui, highlightthickness=1,
                 highlightbackground=C["cyan"]).pack(side="left", padx=14)
        self.btn_song = self._btn(top, "Lied laden", self.load_song_dialog, bg=C["bg"])
        self.btn_clips = self._btn(top, "Clips hinzufügen", self.add_clips_dialog, bg=C["bg"])
        self.btn_song.pack(side="left", padx=(10, 6))
        self.btn_clips.pack(side="left", padx=6)
        self.btn_export = self._btn(top, "Exportieren ...", self.export_dialog, primary=True, bg=C["bg"])
        self.btn_export.pack(side="right")
        self.rec = tk.Label(top, text="", fg=C["red"], bg=C["bg"], font=self.f_ui)
        self.rec.pack(side="right", padx=14)

        # ---- links: Werte
        left = tk.Frame(r, bg=C["bg"], width=300)
        left.grid(row=1, column=0, sticky="ns", padx=(14, 7), pady=4)
        left.pack_propagate(False)
        p, f = self._panel(left, "01 Lied")
        p.pack(fill="x", pady=(0, 8))
        self.lbl_song = self._label(f, "kein Lied geladen", dim=False, wraplength=250)
        self.lbl_song.pack(fill="x")
        self.lbl_songinfo = self._label(f, "")
        self.lbl_songinfo.pack(fill="x", pady=(2, 6))
        row = tk.Frame(f, bg=C["raised"])
        row.pack(fill="x")
        self._label(row, "BPM").pack(side="left")
        self._spin(row, self.bpm_var, 30, 300, 0.5, width=8, fmt="%.2f").pack(side="left", padx=8)
        row2 = tk.Frame(f, bg=C["raised"])
        row2.pack(fill="x", pady=(6, 0))
        for t, cmd in (("Tap", self.tap), ("½×", lambda: self._scale_bpm(0.5)), ("2×", lambda: self._scale_bpm(2.0)),
                       ("-10ms", lambda: self._nudge(-0.01)), ("+10ms", lambda: self._nudge(0.01))):
            self._btn(row2, t, cmd, w=46, bg=C["raised"]).pack(side="left", padx=(0, 4))
        self.lbl_off = self._label(f, "Versatz: +0 ms")
        self.lbl_off.pack(fill="x", pady=(6, 0))

        p, f = self._panel(left, "02 Clips", edge=C["cyan"])
        p.pack(fill="both", expand=True, pady=(0, 8))
        self.lst = tk.Listbox(f, bg=C["field"], fg=C["text"], selectbackground=C["cyan"], selectforeground=C["on_accent"],
                              font=self.f_small, relief="flat", highlightthickness=1, highlightbackground=C["line2"],
                              activestyle="none", height=6, exportselection=False)
        self.lst.pack(fill="both", expand=True)
        self.lst.bind("<<ListboxSelect>>", lambda e: self._on_list_select())
        rowb = tk.Frame(f, bg=C["raised"])
        rowb.pack(fill="x", pady=(6, 0))
        self._btn(rowb, "Entfernen", self.remove_clip, w=96, bg=C["raised"]).pack(side="left")

        p, f = self._panel(left, "03 Analyse", edge=C["cyan"])
        p.pack(fill="x")
        self.lbl_ana = self._label(f, "Clip wählen", dim=False, wraplength=250)
        self.lbl_ana.pack(fill="x")
        self.mot = tk.Canvas(f, height=64, bg=C["field"], highlightthickness=1, highlightbackground=C["line"])
        self.mot.pack(fill="x", pady=(6, 0))

        # ---- Mitte: Vorschau + Timeline
        mid = tk.Frame(r, bg=C["bg"])
        mid.grid(row=1, column=1, sticky="nsew", padx=7, pady=4)
        mid.rowconfigure(0, weight=1)
        mid.columnconfigure(0, weight=1)
        self.pv = tk.Canvas(mid, bg=C["bg"], highlightthickness=1, highlightbackground=C["line"])
        self.pv.grid(row=0, column=0, sticky="nsew")
        self.pv.bind("<Configure>", lambda e: self._layout_tiles())
        self.pv.bind("<Button-1>", self._pv_click)

        tr = tk.Frame(mid, bg=C["bg"])
        tr.grid(row=1, column=0, sticky="ew", pady=(8, 4))
        self.btn_play = self._btn(tr, "Play", self.toggle_play, primary=True, w=80, bg=C["bg"])
        self.btn_play.pack(side="left")
        for t, cmd in (("|<", lambda: self.seek(0)), ("- Takt", lambda: self.step(-1, True)),
                       ("+ Takt", lambda: self.step(1, True))):
            self._btn(tr, t, cmd, w=70, bg=C["bg"]).pack(side="left", padx=(6, 0))
        self.lbl_time = tk.Label(tr, text="T+00:00.00  TAKT 1.1", fg=C["cyan"], bg=C["bg"], font=self.f_mono)
        self.lbl_time.pack(side="left", padx=16)
        tk.Label(tr, text="Raster", fg=C["dim"], bg=C["bg"], font=self.f_small).pack(side="left", padx=(8, 4))
        self._combo(tr, self.dens_var, ["Takt", "Beat", "Halber Beat"], width=11).pack(side="left")
        tk.Checkbutton(tr, text="Magnet", variable=self.magnet_var, bg=C["bg"], fg=C["text"], selectcolor=C["field"],
                       activebackground=C["bg"], activeforeground=C["cyan"], font=self.f_small, highlightthickness=0,
                       bd=0).pack(side="left", padx=10)

        tlf = tk.Frame(mid, bg=C["raised"], highlightthickness=1, highlightbackground=C["line"])
        tlf.grid(row=2, column=0, sticky="ew")
        tlf.columnconfigure(0, weight=1)
        self.tl = tk.Canvas(tlf, height=230, bg=C["field"], highlightthickness=0, cursor="sb_h_double_arrow")
        self.tl.grid(row=0, column=0, sticky="ew")
        self.sb = ttk.Scrollbar(tlf, orient="horizontal", command=self._tl_scroll)
        self.sb.grid(row=1, column=0, sticky="ew")
        self.tl.bind("<Configure>", lambda e: self._redraw_tl())
        self.tl.bind("<ButtonPress-1>", self._tl_press)
        self.tl.bind("<B1-Motion>", self._tl_drag)
        self.tl.bind("<ButtonRelease-1>", self._tl_release)
        self.tl.bind("<MouseWheel>", self._tl_wheel)
        self.tl.bind("<Button-4>", lambda e: self._tl_zoom(e.x, 1 / 1.25))
        self.tl.bind("<Button-5>", lambda e: self._tl_zoom(e.x, 1.25))
        self.tl.bind("<Shift-MouseWheel>", self._tl_wheel_pan)
        tk.Label(mid, text="Klick/Ziehen = scrubben  ·  Mausrad = zoomen  ·  Shift+Rad = verschieben  ·  "
                           "Leertaste Play  ·  Pfeiltasten Beat  ·  Shift+Pfeil Takt  ·  Pos1 Anfang",
                 fg=C["dim"], bg=C["bg"], font=self.f_small, anchor="w").grid(row=3, column=0, sticky="ew", pady=(4, 0))

        # ---- rechts: Optionen
        right = tk.Frame(r, bg=C["bg"], width=300)
        right.grid(row=1, column=2, sticky="ns", padx=(7, 14), pady=4)
        right.pack_propagate(False)
        p, f = self._panel(right, "04 Clip-Optionen")
        p.pack(fill="x", pady=(0, 8))
        self.lbl_opt = self._label(f, "kein Clip gewählt", dim=False, wraplength=250)
        self.lbl_opt.pack(fill="x", pady=(0, 4))
        grid = tk.Frame(f, bg=C["raised"])
        grid.pack(fill="x")
        self._label(grid, "Beats pro Loop").grid(row=0, column=0, sticky="w", pady=3)
        self._spin(grid, self.o_bpl, 1, 32, 1, width=5, cmd=self._apply_opts).grid(row=0, column=1, padx=6)
        self._btn(grid, "Auto", self._auto_bpl, w=52, bg=C["raised"]).grid(row=0, column=2)
        self._label(grid, "Anker-Frame").grid(row=1, column=0, sticky="w", pady=3)
        self._spin(grid, self.o_anchor, 0, 9999, 1, width=5, cmd=self._apply_opts).grid(row=1, column=1, padx=6)
        self._btn(grid, "Treffer", self._auto_anchor, w=52, bg=C["raised"]).grid(row=1, column=2)
        self._label(grid, "Versatz (Beats)").grid(row=2, column=0, sticky="w", pady=3)
        self._spin(grid, self.o_shift, -4, 4, 0.125, width=5, cmd=self._apply_opts, fmt="%.3f").grid(row=2, column=1, padx=6)
        self._check(f, "Treffer einzeln auf Beats ziehen", self.o_snap, self._apply_opts).pack(fill="x", pady=(6, 0))
        self._check(f, "Ping-Pong (vor und zurück)", self.o_pp, self._apply_opts).pack(fill="x")
        self._check(f, "Rückwärts", self.o_rev, self._apply_opts).pack(fill="x")

        p, f = self._panel(right, "05 Ausgabe & Ansicht", edge=C["cyan"])
        p.pack(fill="x", pady=(0, 8))
        g2 = tk.Frame(f, bg=C["raised"])
        g2.pack(fill="x")
        self._label(g2, "Seitenverhältnis").grid(row=0, column=0, sticky="w", pady=3)
        self._combo(g2, self.aspect_var, list(rl.ASPECTS), width=9).grid(row=0, column=1, padx=6)
        self._label(g2, "Anpassung").grid(row=1, column=0, sticky="w", pady=3)
        self._combo(g2, self.fit_var, ["cover", "contain"], width=9).grid(row=1, column=1, padx=6)
        self._label(g2, "Ein-/Ausblenden s").grid(row=2, column=0, sticky="w", pady=3)
        self._spin(g2, self.fade_var, 0, 10, 0.1, width=6, fmt="%.1f").grid(row=2, column=1, padx=6, sticky="w")
        self._label(g2, "Scan-Modus (Vorschau)").grid(row=3, column=0, sticky="w", pady=3)
        self._combo(g2, self.scan_var, ["vis", "thermal", "audio"], width=9).grid(row=3, column=1, padx=6)
        self._label(f, "cover = zuschneiden, contain = mit Balken").pack(fill="x", pady=(4, 0))

        # ---- Statusleiste
        self.status = tk.Label(r, text="", anchor="w", fg=C["text"], bg=C["panel"], font=self.f_small, padx=12, pady=5)
        self.status.grid(row=2, column=0, columnspan=3, sticky="ew")

    def _bind_keys(self):
        r = self.root

        def guard(fn):
            def h(e):
                if isinstance(e.widget, (tk.Entry, tk.Spinbox, ttk.Combobox)):
                    return
                fn()
                return "break"
            return h
        r.bind("<space>", guard(self.toggle_play))
        r.bind("<Left>", guard(lambda: self.step(-1, False)))
        r.bind("<Right>", guard(lambda: self.step(1, False)))
        r.bind("<Shift-Left>", guard(lambda: self.step(-1, True)))
        r.bind("<Shift-Right>", guard(lambda: self.step(1, True)))
        r.bind("<Home>", guard(lambda: self.seek(0)))
        r.protocol("WM_DELETE_WINDOW", self._close)

    def _close(self):
        self.audio.stop()
        self.root.destroy()

    # ---------------------------------------------------------------- Zustand
    @property
    def bpm(self):
        try:
            return min(300.0, max(30.0, float(self.bpm_var.get())))
        except (tk.TclError, ValueError):
            return 120.0

    @property
    def bar(self):
        return self.song["bar"] if self.song else 4

    def offset(self):
        return max(0.0, (self.song["offset"] if self.song else 0.0) + self.offset_adj)

    def total_t(self):
        if self.song and self.song["dur"]:
            return max(2.0, self.song["dur"] - self.offset())
        return 32 * 60.0 / self.bpm

    @property
    def clip(self):
        return self.clips[self.sel] if self.sel is not None and 0 <= self.sel < len(self.clips) else None

    def set_status(self, text, warn=False):
        self.status.configure(text=("  PROBLEM  //  " if warn else "  ") + text, fg=C["red"] if warn else C["text"],
                              bg=mix(C["red"], C["bg"], 0.8) if warn else C["panel"])

    def _report(self, exc, val, tb):
        import traceback
        txt = "".join(traceback.format_exception(exc, val, tb))
        try:
            with open(os.path.join(os.environ.get("TEMP", "/tmp"), "rhythmloop.log"), "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%F %T ") + txt + "\n")
        except OSError:
            pass
        self.set_status("Interner Fehler: %s (Details in %%TEMP%%\\rhythmloop.log)" % val, warn=True)

    # ---------------------------------------------------------------- Hintergrundarbeit
    def _bg(self, fn, *args):
        """Funktion im Thread ausfuehren; Ergebnis/Fehler landen in der Queue (SystemExit zaehlt als Fehler)."""
        def run():
            try:
                self.q.put(("ok", fn(*args)))
            except SystemExit as e:
                self.q.put(("err", str(e).splitlines()[0] if str(e) else "Fehler"))
            except Exception as e:  # noqa: BLE001
                self.q.put(("err", "%s: %s" % (type(e).__name__, e)))
        threading.Thread(target=run, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "call":
                    payload()
        except queue.Empty:
            pass
        self.root.after(30, self._poll)

    def _post(self, fn):
        self.q.put(("call", fn))

    # ---------------------------------------------------------------- Clips
    def add_clips_dialog(self):
        files = filedialog.askopenfilenames(title="GIFs / Videos wählen",
                                            filetypes=[("GIF / Video", VIDEO_EXT), ("Alle Dateien", "*.*")])
        if files:
            self.add_clips(files)

    def add_clips(self, paths):
        for p in paths:
            c = Clip(p)
            self.clips.append(c)
            self._load_clip(c)
        self._refresh_list()
        if self.sel is None and self.clips:
            self.select(0)
        self._layout_tiles()
        self._redraw_tl()

    def _load_clip(self, c, analyze=True):
        c.gen += 1
        gen = c.gen
        c.state = "lädt"
        c.frames = None
        c.plan = None
        c.photos = {}
        aspect, fit = self.aspect_var.get(), self.fit_var.get()

        def work():
            if analyze or c.ana is None:
                c.ana = rl.analyze(c.path)
            a = c.ana
            w, h, vf = rl._target(a["width"], a["height"], PREVIEW_W, aspect, fit)
            s, L = a["loop"]["start"], a["loop"]["length"]
            fr = rl.read_frames(c.path, a["fps"], w, h, max_frames=s + L, vf_scale=vf)[s:s + L]
            return gen, fr

        def done(res):
            kind, payload = res
            if gen != c.gen:
                return  # inzwischen neu geladen
            if kind == "err":
                c.state, c.error = "Fehler", payload
                self.set_status("%s: %s" % (c.name, payload), warn=True)
            else:
                _, fr = payload
                c.frames, c.state, c.error = fr, "bereit", None
                if c.bpl_auto:
                    self._default_bpl(c)
                c.rebuild()
                self.set_status("%s bereit - %d Frames, %d Treffer." % (c.name, len(fr), len(c.ana["hits"])))
            self._refresh_list()
            self._layout_tiles()
            self._redraw_tl()
            if self.clip is c:
                self._load_opts()
        self._run_async(work, done)

    def _run_async(self, work, done):
        def run():
            try:
                res = ("ok", work())
            except SystemExit as e:
                res = ("err", str(e).splitlines()[0] if str(e) else "Fehler")
            except Exception as e:  # noqa: BLE001
                res = ("err", "%s: %s" % (type(e).__name__, e))
            self._post(lambda: done(res))
        threading.Thread(target=run, daemon=True).start()

    def _default_bpl(self, c):
        sug = c.ana["suggested_beats_per_loop"]
        c.bpl = rl.fit_bpl(sug, self.bar) if self.song else sug

    def _reload_all(self):
        for c in self.clips:
            self._load_clip(c, analyze=False)

    def remove_clip(self):
        if self.clip is None:
            return
        del self.clips[self.sel]
        self.sel = min(self.sel, len(self.clips) - 1) if self.clips else None
        self._refresh_list()
        self._layout_tiles()
        self._redraw_tl()
        self._load_opts()

    def _refresh_list(self):
        self.lst.delete(0, "end")
        for i, c in enumerate(self.clips):
            info = "%d Fr." % len(c.frames) if c.frames is not None else c.state
            self.lst.insert("end", "%02d %s  [%s]" % (i + 1, c.name, info))
        if self.sel is not None:
            self.lst.selection_clear(0, "end")
            self.lst.selection_set(self.sel)

    def _on_list_select(self):
        s = self.lst.curselection()
        if s:
            self.select(s[0])

    def select(self, i):
        self.sel = i
        self.lst.selection_clear(0, "end")
        self.lst.selection_set(i)
        self._load_opts()
        self._layout_tiles()
        self._redraw_tl()

    # ---------------------------------------------------------------- Optionen (live)
    def _load_opts(self):
        c = self.clip
        self._lock = True
        try:
            if c is None:
                self.lbl_opt.configure(text="kein Clip gewählt")
                self.lbl_ana.configure(text="Clip wählen")
                self.mot.delete("all")
                return
            self.lbl_opt.configure(text=c.name)
            self.o_bpl.set(c.bpl)
            self.o_anchor.set(c.plan.anchor if c.plan else (c.anchor or 0))
            self.o_shift.set(c.shift)
            self.o_snap.set(c.snap)
            self.o_pp.set(c.pingpong)
            self.o_rev.set(c.reverse)
            self._show_analysis(c)
        finally:
            self._lock = False

    def _show_analysis(self, c):
        a = c.ana
        if not a:
            self.lbl_ana.configure(text="%s\n%s" % (c.name, c.state))
            self.mot.delete("all")
            return
        lp = a["loop"]
        self.lbl_ana.configure(text="%dx%d @ %.1f fps\nLoop: %d Frames = %.2f s (%s)\nKonfidenz: %d%% %s\nTreffer: %s\nAbstand: %s s\nEmpfehlung: %d Beat(s)/Loop" % (
            a["width"], a["height"], a["fps"], lp["length"], lp["seconds"],
            "wiederholt" if lp["mode"] == "periodic" else "ganzer Clip", round(lp["confidence"] * 100),
            "hoch" if lp["confidence"] > .6 else "niedrig", ", ".join("F%d" % h["frame"] for h in a["hits"]),
            " / ".join(str(x) for x in a["hit_gap_seconds"]), a["suggested_beats_per_loop"]))
        m = a["motion"]
        self.mot.update_idletasks()
        W, H = max(self.mot.winfo_width(), 100), 64
        self.mot.delete("all")
        mx = max(m + [1e-6])
        pts = []
        for i, v in enumerate(m):
            pts += [4 + i / max(len(m) - 1, 1) * (W - 8), H - 6 - v / mx * (H - 12)]
        if len(pts) >= 4:
            self.mot.create_line(*pts, fill=C["cyan"], width=2)
        for h in a["hits"]:
            x = 4 + h["frame"] / max(len(m) - 1, 1) * (W - 8)
            self.mot.create_line(x, 0, x, H, fill=C["accent"])

    def _apply_opts(self):
        c = self.clip
        if self._lock or c is None:
            return
        try:
            bpl, anc, sh = int(self.o_bpl.get()), int(self.o_anchor.get()), float(self.o_shift.get())
        except (tk.TclError, ValueError):
            return
        c.bpl, c.bpl_auto = max(1, min(32, bpl)), False
        if c.frames is not None:
            anc = anc % len(c.frames)
            if c.plan is None or anc != c.plan.anchor:
                c.anchor = anc
        c.shift, c.snap, c.pingpong, c.reverse = sh, bool(self.o_snap.get()), bool(self.o_pp.get()), bool(self.o_rev.get())
        c.rebuild()
        self._redraw_tl()
        self._refresh_preview(force=True)

    def _auto_bpl(self):
        c = self.clip
        if c and c.ana:
            c.bpl_auto = True
            self._default_bpl(c)
            c.rebuild()
            self._load_opts()
            self._redraw_tl()

    def _auto_anchor(self):
        c = self.clip
        if c and c.ana:
            c.anchor = None
            c.rebuild()
            self._load_opts()
            self._redraw_tl()
            self._refresh_preview(force=True)

    # ---------------------------------------------------------------- Lied / BPM
    def load_song_dialog(self):
        f = filedialog.askopenfilename(title="Lied wählen", filetypes=[("Audio", AUDIO_EXT), ("Alle Dateien", "*.*")])
        if f:
            self.load_song(f)

    def load_song(self, path):
        self.set_status("Lied wird analysiert ...")
        self.btn_song.set_enabled(False)

        def work():
            est = rl.estimate_bpm(path)
            dur = rl.audio_duration(path)
            wv = rl.waveform(path, 3000, est["downbeat_offset"], None)
            self.audio.load(path)
            return est, dur, wv

        def done(res):
            self.btn_song.set_enabled(True)
            kind, p = res
            if kind == "err":
                self.set_status("Lied: %s" % p, warn=True)
                return
            est, dur, wv = p
            self.stop()
            self.song = dict(path=path, name=os.path.basename(path), bpm=est["bpm"], bar=est["beats_per_bar"],
                             offset=est["downbeat_offset"], est_offset=est["downbeat_offset"], dur=dur)
            self.offset_adj = 0.0
            self.wave, self.wave_step = wv, max(dur - est["downbeat_offset"], 1.0) / len(wv)
            self.bpm_var.set(est["bpm"])
            self.view_dur = None
            for c in self.clips:
                if c.bpl_auto and c.ana:
                    self._default_bpl(c)
                    c.rebuild()
            self.lbl_song.configure(text=self.song["name"])
            self._update_song_info()
            self._load_opts()
            self._redraw_tl()
            self.set_status("Lied: %s BPM, %d/4-Takt, Schlag 1 bei %.3f s%s." % (
                est["bpm"], est["beats_per_bar"], est["downbeat_offset"],
                "" if self.audio.available else "  (Ton-Wiedergabe nur unter Windows)"))
        self._run_async(work, done)

    def _update_song_info(self):
        s = self.song
        self.lbl_songinfo.configure(text="%d/4-Takt · Schlag 1 bei %.3f s · %s" % (s["bar"], s["offset"], fmt_time(s["dur"]))
                                    if s else "")
        self.lbl_off.configure(text="Versatz: %+d ms" % round(self.offset_adj * 1000))

    def _on_bpm(self):
        self._redraw_tl()
        self._refresh_preview(force=True)

    def _scale_bpm(self, f):
        self.bpm_var.set(round(max(30.0, min(300.0, self.bpm * f)), 2))

    def _nudge(self, d):
        self.offset_adj += d
        self._update_song_info()
        self._redraw_tl()

    def tap(self):
        now = time.perf_counter()
        if self.taps and now - self.taps[-1] > 2.0:
            self.taps = []
        self.taps = (self.taps + [now])[-8:]
        if len(self.taps) >= 2:
            self.bpm_var.set(round(60.0 / ((self.taps[-1] - self.taps[0]) / (len(self.taps) - 1)), 2))

    # ---------------------------------------------------------------- Wiedergabe
    def toggle_play(self):
        self.pause() if self.playing else self.play()

    def play(self):
        if self.playing:
            return
        if self.pos >= self.total_t() - 0.05:
            self.pos = 0.0
        self.playing = True
        self.btn_play.set_text("Pause")
        self._start_audio()

    def _start_audio(self):
        self.audio.stop()
        ok = self.audio.play(self.pos + self.offset())
        if not ok and self.audio.failed and not getattr(self, "_warned_audio", False):
            self._warned_audio = True
            self.set_status("Kein Ton: %s - Vorschau läuft ohne Ton weiter." % self.audio.failed, warn=True)
        self.clock0 = time.perf_counter() - self.pos

    def pause(self):
        self.playing = False
        self.btn_play.set_text("Play")
        self.audio.stop()

    def stop(self):
        self.pause()
        self.pos = 0.0

    def seek(self, t):
        self.pos = max(0.0, min(t, self.total_t()))
        if self.playing:
            self._start_audio()
        self._follow()
        self._refresh_preview()
        self._move_playhead()

    def step(self, direction, bar):
        spb = 60.0 / self.bpm
        self.seek(self.pos + direction * spb * (self.bar if bar else 1))

    def _tick(self):
        if self.playing:
            self.pos = time.perf_counter() - self.clock0
            if self.pos >= self.total_t():
                self.pos = 0.0
                self._start_audio()
            self._follow()
        self._move_playhead()
        self._refresh_preview()
        beat = self.pos * self.bpm / 60.0
        bi = int(beat)
        self.lbl_time.configure(text="T+%s  TAKT %d.%d" % (fmt_time(self.pos), bi // self.bar + 1, bi % self.bar + 1))
        self.rec.configure(text="█ REC" if self.exporting and int(time.time() * 2) % 2 == 0 else "")
        self.root.after(16, self._tick)

    # ---------------------------------------------------------------- Vorschau
    def _tile_grid(self, n, W, H):
        cols = 1 if n <= 1 else 2 if n <= 4 else 3
        rows = max(1, math.ceil(n / cols))
        tw, th = W / cols, H / rows
        return [(int((i % cols) * tw) + 4, int((i // cols) * th) + 4, int(tw) - 8, int(th) - 8) for i in range(n)]

    def _layout_tiles(self):
        c = self.pv
        c.delete("all")
        self.tiles = {}
        W, H = c.winfo_width(), c.winfo_height()
        if W < 50 or H < 50:
            return
        if not self.clips:
            c.create_text(W / 2, H / 2 - 12, text="BD-BÜHNE", fill=C["cyan"], font=self.f_logo)
            c.create_text(W / 2, H / 2 + 14, text="Clips hinzufügen und ein Lied laden", fill=C["dim"], font=self.f_small)
            return
        for i, (x, y, w, h) in enumerate(self._tile_grid(len(self.clips), W, H)):
            clip = self.clips[i]
            sel = i == self.sel
            col = C["accent"] if sel else C["line2"]
            c.create_rectangle(x, y, x + w, y + h, outline=col, width=2 if sel else 1, fill=C["panel"])
            c.create_text(x + 8, y + 10, anchor="w", fill=C["text"] if sel else C["dim"], font=self.f_ui,
                          text="%02d  %s%s" % (i + 1, clip.name, "" if clip.ready else "   (%s)" % clip.state))
            t = dict(rect=(x, y, w, h), img=c.create_image(x + w / 2, y + 22 + (h - 26) / 2, anchor="center"),
                     hud=c.create_text(x + 14, y + 34, anchor="w", fill=C["cyan"], font=self.f_small, text=""), last=None)
            for (cx, cy, dx, dy) in ((x + 6, y + 22, 1, 1), (x + w - 6, y + 22, -1, 1),
                                     (x + 6, y + h - 6, 1, -1), (x + w - 6, y + h - 6, -1, -1)):
                c.create_line(cx, cy, cx + 14 * dx, cy, fill=C["cyan"])
                c.create_line(cx, cy, cx, cy + 14 * dy, fill=C["cyan"])
            self.tiles[i] = t
        self._refresh_preview(force=True)

    def _photo(self, clip, idx, tw, th):
        key = (idx, tw, th, self.scan_var.get())
        ph = clip.photos.get(key)
        if ph is None:
            fr = clip.frames[idx]
            if (fr.shape[1], fr.shape[0]) != (tw, th):
                ys = (np.arange(th) * fr.shape[0] / th).astype(int)
                xs = (np.arange(tw) * fr.shape[1] / tw).astype(int)
                fr = fr[ys][:, xs]
            fr = np.ascontiguousarray(tint(fr, self.scan_var.get()))
            ph = tk.PhotoImage(data=b"P6 %d %d 255\n" % (tw, th) + fr.tobytes(), format="PPM")
            if len(clip.photos) > 300:
                clip.photos.clear()
            clip.photos[key] = ph
        return ph

    def _refresh_preview(self, force=False):
        beat = self.pos * self.bpm / 60.0
        bi = int(beat)
        hud = "T+%s  TAKT %d.%d" % (fmt_time(self.pos), bi // self.bar + 1, bi % self.bar + 1)
        for i, t in self.tiles.items():
            clip = self.clips[i]
            if not clip.ready:
                continue
            x, y, w, h = t["rect"]
            bw, bh = w - 12, h - 30
            fh, fw = clip.frames.shape[1], clip.frames.shape[2]
            sc = min(bw / fw, bh / fh)
            tw, th = max(8, int(fw * sc)), max(8, int(fh * sc))
            idx = clip.plan.frame_at(beat)
            key = (idx, tw, th, self.scan_var.get(), id(clip.plan))
            if force or t["last"] != key:
                t["photo"] = self._photo(clip, idx, tw, th)  # Referenz halten
                self.pv.itemconfigure(t["img"], image=t["photo"])
                t["last"] = key
            self.pv.itemconfigure(t["hud"], text=hud)
            self.pv.coords(t["img"], x + w / 2, y + 24 + (h - 28) / 2)

    def _pv_click(self, e):
        for i, t in self.tiles.items():
            x, y, w, h = t["rect"]
            if x <= e.x <= x + w and y <= e.y <= y + h:
                self.select(i)
                return

    # ---------------------------------------------------------------- Timeline
    def _grid_step(self):
        spb = 60.0 / self.bpm
        d = self.dens_var.get()
        return spb * self.bar if d == "Takt" else spb / 2 if d == "Halber Beat" else spb

    def _view(self):
        total = self.total_t()
        if self.view_dur is None or self.view_dur > total:
            self.view_dur, self.view_t0 = total, 0.0
        self.view_dur = max(min(self.view_dur, total), min(total, 4 * 60.0 / self.bpm))
        self.view_t0 = max(0.0, min(self.view_t0, total - self.view_dur))
        return self.view_t0, self.view_dur, total

    def _follow(self):
        v0, vd, total = self._view()
        if self.pos > v0 + vd * 0.92 or self.pos < v0:
            self.view_t0 = max(0.0, min(self.pos - vd * 0.08, total - vd))
            self._redraw_tl()

    def _t_to_x(self, t, W):
        v0, vd, _ = self._view()
        return (t - v0) / vd * W

    def _redraw_tl(self):
        c = self.tl
        c.delete("all")
        W, H = c.winfo_width(), c.winfo_height()
        if W < 60:
            return
        v0, vd, total = self._view()
        spb, bar = 60.0 / self.bpm, self.bar
        X = lambda t: (t - v0) / vd * W
        top, song_h = 22, 52
        n = len(self.clips)
        rowh = min(32.0, (H - top - song_h - 6) / n) if n else 0
        ppb = W * spb / vd
        dens = self.dens_var.get()
        # Lied: Takt-Bloecke + Wellenform
        k0, k1 = int(v0 // (spb * bar)), int((v0 + vd) // (spb * bar)) + 1
        for k in range(k0, k1 + 1):
            c.create_rectangle(X(k * bar * spb), top, X((k + 1) * bar * spb), top + song_h - 4, width=0,
                               fill=mix(C["cyan"], C["field"], 0.88 if k % 2 else 0.8))
        if self.wave:
            mid, amp = top + (song_h - 4) / 2, (song_h - 8) / 2
            step = self.wave_step
            i0 = max(0, int((v0 + self.offset_adj) / step) - 1)
            i1 = min(len(self.wave), int((v0 + vd + self.offset_adj) / step) + 2)
            stride = max(1, int((i1 - i0) / max(W, 1)))
            idx = range(i0, i1, stride)
            up = [(X(i * step - self.offset_adj), mid - max(1.0, self.wave[i] * amp)) for i in idx]
            dn = [(x, 2 * mid - y) for x, y in reversed(up)]
            if len(up) > 1:
                c.create_polygon([p for xy in up + dn for p in xy], fill=mix(C["cyan"], C["field"], 0.4), outline="")
        c.create_text(6, top + 9, anchor="w", fill=C["dim"], font=self.f_small,
                      text="LIED %s BPM %d/4" % (("%g" % self.bpm), bar))
        # Raster
        b0, b1 = int(v0 // spb), int((v0 + vd) // spb) + 1
        for b in range(b0, b1 + 1):
            x = X(b * spb)
            down = b % bar == 0
            if dens == "Halber Beat" and ppb >= 14:
                c.create_line(X((b + .5) * spb), top, X((b + .5) * spb), H, fill=mix(C["accent"], C["field"], 0.85))
            if down or (dens != "Takt" and ppb >= 6):
                c.create_line(x, 4 if down else 14, x, H, fill=C["accent"] if down else mix(C["accent"], C["field"], 0.8))
            if down and ppb * bar >= 34:
                c.create_text(x + 3, 10, anchor="w", fill=C["accent"], font=self.f_small, text=str(b // bar + 1))
        # Clip-Spuren
        for i, clip in enumerate(self.clips):
            y0 = top + song_h + i * rowh
            sel = i == self.sel
            c.create_rectangle(0, y0, W, y0 + rowh - 2, width=0, fill=mix(C["accent"], C["field"], 0.93) if sel else C["field"])
            if clip.ready:
                pl = clip.plan
                loop_t = pl.bpl * spb
                kk0, kk1 = int((v0 - pl.shift * spb) // loop_t), int((v0 + vd - pl.shift * spb) // loop_t) + 1
                px_loop = W * loop_t / vd
                if px_loop < 3:
                    c.create_rectangle(0, y0 + 1, W, y0 + rowh - 3, outline="", fill=mix(C["cyan"], C["field"], 0.7))
                else:
                    for k in range(max(0, kk0), kk1 + 1):
                        xs = X((k * pl.bpl + pl.shift) * spb)
                        c.create_rectangle(xs + 1, y0 + 1, xs + px_loop - 1, y0 + rowh - 3, outline=C["cyan"],
                                           fill=mix(C["cyan"], C["field"], 0.82))
                        if px_loop >= 14:
                            for hb in pl.hit_beats():
                                mx_ = X((k * pl.bpl + hb + pl.shift) * spb)
                                c.create_rectangle(mx_ - 3, y0 + rowh / 2 - 4, mx_ + 3, y0 + rowh / 2 + 2, outline="",
                                                   fill=C["accent"])
            label = "%02d %s / %s Beat(s)" % (i + 1, clip.name, clip.bpl if clip.ready else "?")
            lw = self.f_small.measure(label) + 10
            c.create_rectangle(2, y0 + 2, 2 + lw, y0 + rowh - 4, outline="", fill=C["bg"])
            c.create_text(6, y0 + (rowh - 2) / 2, anchor="w", font=self.f_small, fill=C["accent"] if sel else C["text"], text=label)
        c.create_line(0, H - 1, W, H - 1, fill=C["line"])
        self._move_playhead(create=True)
        self._update_scrollbar()

    def _move_playhead(self, create=False):
        c = self.tl
        W, H = c.winfo_width(), c.winfo_height()
        if W < 60:
            return
        x = self._t_to_x(self.pos, W)
        if create or not c.find_withtag("ph"):
            c.delete("ph")
            c.create_line(x, 0, x, H, fill=C["text"], width=2, tags="ph")
            c.create_polygon(x - 6, 0, x + 6, 0, x, 9, fill=C["text"], outline="", tags="ph")
        else:
            c.coords(c.find_withtag("ph")[0], x, 0, x, H)
            c.coords(c.find_withtag("ph")[1], x - 6, 0, x + 6, 0, x, 9)

    def _update_scrollbar(self):
        v0, vd, total = self._view()
        self.sb.set(v0 / total, (v0 + vd) / total)

    def _tl_scroll(self, *a):
        v0, vd, total = self._view()
        if a[0] == "moveto":
            self.view_t0 = float(a[1]) * total
        elif a[0] == "scroll":
            self.view_t0 += int(a[1]) * vd * (0.9 if a[2] == "pages" else 0.1)
        self._redraw_tl()

    def _tl_zoom(self, x, factor):
        v0, vd, total = self._view()
        W = max(self.tl.winfo_width(), 1)
        t_at = v0 + x / W * vd
        new = max(min(total, 4 * 60.0 / self.bpm), min(total, vd * factor))
        self.view_t0 = max(0.0, min(t_at - x / W * new, total - new))
        self.view_dur = new
        self._redraw_tl()

    def _tl_wheel(self, e):
        self._tl_zoom(e.x, 1 / 1.25 if e.delta > 0 else 1.25)

    def _tl_wheel_pan(self, e):
        v0, vd, total = self._view()
        self.view_t0 = max(0.0, min(v0 - (e.delta / 120.0) * vd * 0.1, total - vd))
        self._redraw_tl()

    def _x_to_t(self, x):
        v0, vd, total = self._view()
        W = max(self.tl.winfo_width(), 1)
        t = v0 + max(0.0, min(1.0, x / W)) * vd
        if self.magnet_var.get():
            st = self._grid_step()
            t = round(t / st) * st
        return max(0.0, min(t, total))

    def _tl_press(self, e):
        self._was_playing = self.playing
        if self.playing:
            self.pause()
        top, song_h = 22, 52
        n = len(self.clips)
        if n and e.y > top + song_h:
            rowh = min(32.0, (self.tl.winfo_height() - top - song_h - 6) / n)
            i = int((e.y - top - song_h) // rowh)
            if 0 <= i < n and i != self.sel:
                self.select(i)
        self.seek(self._x_to_t(e.x))

    def _tl_drag(self, e):
        self.seek(self._x_to_t(e.x))

    def _tl_release(self, e):
        if getattr(self, "_was_playing", False):
            self.play()

    # ---------------------------------------------------------------- Export
    def export_dialog(self):
        ready = [c for c in self.clips if c.ready]
        if not ready:
            messagebox.showinfo("Export", "Zuerst mindestens einen Clip laden.")
            return
        if self.exporting:
            return
        d = tk.Toplevel(self.root)
        d.title("Exportieren")
        d.configure(bg=C["raised"])
        d.transient(self.root)
        d.grab_set()
        fmt, width, folder = tk.StringVar(value="mp4"), tk.StringVar(value="640"), tk.StringVar(value=os.path.join(os.path.expanduser("~"), "Videos"))
        pad = dict(padx=14, pady=4)
        tk.Label(d, text="// EXPORT (%d Clips)" % len(ready), fg=C["accent"], bg=C["raised"], font=self.f_head).grid(row=0, column=0, columnspan=2, sticky="w", **pad)
        for r, (lab, widget) in enumerate((("Format", self._combo(d, fmt, ["mp4", "gif"], 10)),
                                          ("Max. Breite", self._combo(d, width, ["320", "480", "640", "1080", "1920"], 10))), 1):
            self._label(d, lab).grid(row=r, column=0, sticky="w", **pad)
            widget.grid(row=r, column=1, sticky="w", **pad)
        self._label(d, "Zielordner").grid(row=3, column=0, sticky="w", **pad)
        ent = tk.Entry(d, textvariable=folder, width=42, bg=C["field"], fg=C["text"], insertbackground=C["cyan"], relief="flat",
                       highlightthickness=1, highlightbackground=C["line2"], highlightcolor=C["cyan"], font=self.f_small)
        ent.grid(row=3, column=1, sticky="w", **pad)
        self._btn(d, "...", lambda: folder.set(filedialog.askdirectory(parent=d, initialdir=folder.get()) or folder.get()),
                  w=40, bg=C["raised"]).grid(row=3, column=2, **pad)
        info = "Mit Lied: Länge = Liedlänge, Ton ab Schlag 1." if self.song else "Ohne Lied: 16 Beats, ohne Ton."
        self._label(d, info + "\nAspect/Fade/Clip-Optionen wie im Fenster eingestellt.").grid(row=4, column=0, columnspan=3, sticky="w", **pad)
        bar = tk.Frame(d, bg=C["raised"])
        bar.grid(row=5, column=0, columnspan=3, sticky="e", **pad)
        self._btn(bar, "Abbrechen", d.destroy, w=100, bg=C["raised"]).pack(side="left", padx=6)
        self._btn(bar, "Export starten", lambda: (d.destroy(), self.export(ready, fmt.get(), int(width.get()), folder.get())),
                  primary=True, w=130, bg=C["raised"]).pack(side="left")

    def export(self, clips, fmt, width, folder, on_done=None):
        os.makedirs(folder, exist_ok=True)
        self.exporting = True
        self.btn_export.set_enabled(False)
        aspect, fit, fade = self.aspect_var.get(), self.fit_var.get(), float(self.fade_var.get() or 0)
        bpm, song, off = self.bpm, self.song, self.offset()
        jobs = []
        for c in clips:
            base = os.path.splitext(c.name)[0]
            out, n = os.path.join(folder, "%s_rhythm.%s" % (base, fmt)), 1
            while os.path.exists(out):
                n += 1
                out = os.path.join(folder, "%s_rhythm_%d.%s" % (base, n, fmt))
            jobs.append((c, out))

        def work():
            res = []
            for i, (c, out) in enumerate(jobs):
                self._post(lambda i=i, c=c: self.set_status("Exportiere %d/%d: %s ..." % (i + 1, len(jobs), c.name)))
                rl.render(c.path, out, bpm, beats_per_loop=c.bpl, anchor=c.plan.anchor, max_width=width, aspect=aspect,
                          fit=fit, pingpong=c.pingpong, fade=fade, reverse=c.reverse, shift=c.shift, snap=c.snap,
                          analysis=c.ana, audio=song["path"] if song and fmt == "mp4" else None, audio_offset=off)
                res.append(out)
            return res

        def done(res):
            self.exporting = False
            self.btn_export.set_enabled(True)
            kind, p = res
            if kind == "err":
                self.set_status("Export fehlgeschlagen: %s" % p, warn=True)
            else:
                self.set_status("Export fertig: %d Datei(en) in %s" % (len(p), folder))
                if on_done is None:
                    if messagebox.askyesno("Export fertig", "%d Datei(en) gespeichert.\n\nOrdner öffnen?" % len(p)):
                        self._open_folder(folder)
            if on_done:
                on_done(res)
        self._run_async(work, done)

    @staticmethod
    def _open_folder(folder):
        try:
            if sys.platform == "win32":
                os.startfile(folder)  # noqa: S606
            elif sys.platform == "darwin":
                os.system('open "%s"' % folder)
            else:
                os.system('xdg-open "%s" >/dev/null 2>&1 &' % folder)
        except OSError:
            pass


# ------------------------------------------------------------------------------ Selbsttest
def selftest(app, ffmpeg_out):
    """Treibt das echte Fenster programmatisch: laden, abspielen, bearbeiten, exportieren. Wirft bei Fehlern."""
    import tempfile
    tmp = tempfile.mkdtemp(prefix="rl_selftest_")

    def pump(secs=0.0, until=None, timeout=90.0):
        end, t0 = time.time() + secs, time.time()
        while True:
            app.root.update()
            time.sleep(0.01)
            if until is not None:
                if until():
                    return True
                if time.time() - t0 > timeout:
                    raise AssertionError("Zeitüberschreitung")
            elif time.time() >= end:
                return True

    g1, g2, wv = os.path.join(tmp, "a.gif"), os.path.join(tmp, "b.gif"), os.path.join(tmp, "song.wav")
    for g, src in ((g1, "testsrc2=size=160x90:rate=25:duration=2"), (g2, "testsrc=size=120x120:rate=20:duration=2")):
        rl._run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-t", "2", g])
    bpm, sr = 128.0, 22050
    x = np.zeros(sr * 20, np.float32)
    rng = np.random.RandomState(1)
    for n, k in enumerate(np.arange(int(0.2 * sr), len(x) - 2000, 60 / bpm * sr).astype(int)):
        x[k:k + 1500] += (1.0 if n % 4 == 0 else 0.35) * (rng.randn(1500) * np.exp(-np.arange(1500) / 300)).astype(np.float32)
    with wave.open(wv, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())

    app.add_clips([g1, g2])
    app.load_song(wv)
    pump(until=lambda: all(c.ready for c in app.clips) and app.song is not None)
    assert abs(app.bpm - bpm) < 1.5, "BPM %s" % app.bpm
    assert app.song["bar"] == 4
    assert len(app.tiles) == 2, "Vorschau-Kacheln fehlen"
    assert app.tl.find_all(), "Timeline leer"

    # Abspielen: Position laeuft, Vorschau wechselt Frames
    shown = set()
    app.play()
    t_end = time.time() + 1.2
    while time.time() < t_end:
        app.root.update()
        shown.add(app.tiles[0]["last"][0])
        time.sleep(0.01)
    app.pause()
    assert app.pos > 0.8, "Wiedergabe lief nicht (pos=%.2f)" % app.pos
    assert len(shown) >= 3, "Vorschau zeigt keine wechselnden Frames: %s" % shown

    # Live-Bearbeitung eines einzelnen Clips (ohne Export): Plan aendert sich sofort
    app.select(1)
    c = app.clip
    before = [c.plan.frame_at(b / 4) for b in range(16)]
    app.o_pp.set(True)
    app.o_bpl.set(2)
    app.o_shift.set(0.25)
    app._apply_opts()
    after = [c.plan.frame_at(b / 4) for b in range(16)]
    assert c.pingpong and c.bpl == 2 and c.shift == 0.25
    assert before != after, "Optionen wirken nicht auf die Vorschau"
    assert not app.clips[0].pingpong and app.clips[0].shift == 0.0, "Optionen duerfen nur den gewaehlten Clip aendern"
    app.seek(2.0)
    assert abs(app.pos - 2.0) < 0.5

    # Seitenverhaeltnis live umstellen: Vorschau-Frames werden neu geladen
    app.aspect_var.set("9:16")
    pump(until=lambda: all(c.ready for c in app.clips))
    h, w_ = app.clips[0].frames.shape[1:3]
    assert abs(w_ / h - 9 / 16) < 0.03, "Seitenverhaeltnis %sx%s" % (w_, h)

    # Export
    out = os.path.join(tmp, "out")
    done = []
    app.export(app.clips, "mp4", 320, out, on_done=done.append)
    pump(until=lambda: bool(done))
    assert done[0][0] == "ok", done
    for p in done[0][1]:
        assert os.path.getsize(p) > 1000, p
    with open(ffmpeg_out, "w", encoding="utf-8") as fh:
        fh.write("SELFTEST OK\nBPM %.2f Takt %d/4 Schlag1 %.3f\nExport: %s\n" % (app.song["bpm"], app.song["bar"], app.song["offset"], ", ".join(os.path.basename(p) for p in done[0][1])))


def run(selftest_out=None, shot=None):
    root = tk.Tk()
    app = App(root)
    code = 0
    if selftest_out:
        try:
            root.update()
            selftest(app, selftest_out)
            if shot:
                root.update()
                _screenshot(root, shot)
        except BaseException as e:  # noqa: BLE001
            import traceback
            with open(selftest_out, "w", encoding="utf-8") as fh:
                fh.write("SELFTEST FEHLER\n" + traceback.format_exc())
            code = 1
        finally:
            app.audio.stop()
            root.destroy()
        return code
    try:
        root.mainloop()
    finally:
        app.audio.stop()
    return 0


def _screenshot(root, path):
    from PIL import ImageGrab
    root.update()
    x, y, w, h = root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height()
    ImageGrab.grab(bbox=(x, y, x + w, y + h), xdisplay=os.environ.get("DISPLAY") if sys.platform.startswith("linux") else None).save(path)
