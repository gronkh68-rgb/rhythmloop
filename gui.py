#!/usr/bin/env python3
"""RhythmLoop - Desktop-Editor (Tkinter, keine Browser-Oberflaeche).

Jede Aenderung wirkt sofort in der Vorschau (kein "Rendern"). Exportiert wird erst, wenn man es will.
Vorschau und Export nutzen dieselbe Logik (rhythmloop.ClipPlan).
"""
import bisect
import json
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
PREVIEW_BYTES = 150e6      # Speichergrenze der Vorschau-Frames pro Clip (lange Videos -> kleinere Vorschau)
REF_LABELS = {"grid": "Raster (BPM)", "bass": "Bass-Hits"}
REF_BY_LABEL = {v: k for k, v in REF_LABELS.items()}
MODE_BY_LABEL = {v: k for k, v in rl.SUGGEST_MODES.items()}


PROJECT_EXT = ".rlp"
PROJECT_VERSION = 1


def _settings_file():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "RhythmLoop", "settings.json")


def load_settings():
    try:
        with open(_settings_file(), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(d):
    try:
        os.makedirs(os.path.dirname(_settings_file()), exist_ok=True)
        with open(_settings_file(), "w", encoding="utf-8") as fh:
            json.dump(d, fh)
    except OSError:
        pass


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


class ScrollFrame(tk.Frame):
    """Senkrecht scrollbarer Bereich (Mausrad, wenn die Maus darueber ist) - fuer die Seitenleisten."""

    def __init__(self, master, width, bg):
        super().__init__(master, bg=bg, width=width)
        self.cv = tk.Canvas(self, bg=bg, highlightthickness=0, width=width - 14)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self.cv.yview)
        self.inner = tk.Frame(self.cv, bg=bg)
        self.win = self.cv.create_window((0, 0), window=self.inner, anchor="nw", width=width - 16)
        self.cv.configure(yscrollcommand=self.sb.set)
        self.cv.pack(side="left", fill="both", expand=True)
        self.sb.pack(side="right", fill="y")
        self.pack_propagate(False)
        self.inner.bind("<Configure>", lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.bind("<Enter>", lambda e: self._wheel_bind(True))
        self.bind("<Leave>", lambda e: self._wheel_bind(False))

    def _wheel_bind(self, on):
        for ev, fn in (("<MouseWheel>", self._wheel), ("<Button-4>", self._wheel), ("<Button-5>", self._wheel)):
            self.cv.bind_all(ev, fn) if on else self.cv.unbind_all(ev)

    def _wheel(self, e):
        # Mausrad nur hier scrollen, nicht ueber Listen/Timeline/Vorschau (haben eigene Bedeutung)
        if isinstance(e.widget, (tk.Listbox, tk.Spinbox, ttk.Combobox)):
            return
        d = -1 if (getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0) else 1
        self.cv.yview_scroll(d * 2, "units")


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
        self.ref = "grid"           # "grid" = BPM-Raster, "bass" = Bass-Hits des Liedes
        self.auto_mode = "balanced"  # Ziel der Automatik: balanced / bar / hits / tempo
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
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry("%dx%d" % (min(1440, sw - 40), min(900, sh - 90)))
        root.minsize(min(1120, sw - 40), min(640, sh - 90))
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
        self.project_path = None
        self._settings = load_settings()
        self._pending_snapshot = False
        self._song_gen = 0
        self._tick_n = 0
        self._sug = []
        self.song_band = None               # Band, aus dem Raster/Takt bestimmt wurden (all/bass)
        self.bass = None                    # (flux, zeiten) des Bassbereichs
        self.bass_abs = []                  # Bass-Hits in Liedzeit (s)
        self._bass_cache = None
        self._song_busy = False

        self.bpm_var = tk.DoubleVar(value=120.0)
        self.aspect_var = tk.StringVar(value="orig")
        self.fit_var = tk.StringVar(value="cover")
        self.fade_var = tk.DoubleVar(value=0.0)
        self.scan_var = tk.StringVar(value="vis")
        self.dens_var = tk.StringVar(value="Beat")
        self.magnet_var = tk.BooleanVar(value=True)
        self.o_bpl, self.o_anchor = tk.IntVar(value=1), tk.IntVar(value=0)
        self.o_shift = tk.DoubleVar(value=0.0)
        self.band_var = tk.StringVar(value="Auto")
        self.sens_var = tk.DoubleVar(value=1.0)
        self.o_ref = tk.StringVar(value=REF_LABELS["grid"])
        self.o_auto = tk.StringVar(value=rl.SUGGEST_MODES["balanced"])
        self.o_snap, self.o_pp, self.o_rev = tk.BooleanVar(value=True), tk.BooleanVar(value=False), tk.BooleanVar(value=False)

        self._build()
        self.bpm_var.trace_add("write", lambda *a: self._on_bpm())
        self.aspect_var.trace_add("write", lambda *a: self._reload_all())
        self.fit_var.trace_add("write", lambda *a: self._reload_all())
        self.scan_var.trace_add("write", lambda *a: self._refresh_preview(force=True))
        self.dens_var.trace_add("write", lambda *a: self._redraw_tl())
        self.sens_var.trace_add("write", lambda *a: self._on_sens())
        self.band_var.trace_add("write", lambda *a: self._reanalyze_song())
        self._saved_snap = self._snapshot()
        self._bind_keys()
        root.after(30, self._poll)
        root.after(16, self._tick)
        last = self._settings.get("last_project")
        hint = ("  Letztes Projekt: %s (Strg+O zum Öffnen)." % os.path.basename(last)) if last and os.path.exists(last) else ""
        self.set_status("Lied und Clips laden - jede Änderung wirkt sofort in der Vorschau." + hint)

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

    def _combo(self, parent, var, values, width=12, on_select=None):
        cb = ttk.Combobox(parent, textvariable=var, values=values, width=width, state="readonly", font=self.f_small)
        if on_select:
            cb.bind("<<ComboboxSelected>>", lambda e: on_select())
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
        self.btn_open = self._btn(top, "Projekt öffnen", self.open_project_dialog, bg=C["bg"])
        self.btn_save = self._btn(top, "Speichern", self.save_project, bg=C["bg"])
        self.btn_song.pack(side="left", padx=(10, 6))
        self.btn_clips.pack(side="left", padx=6)
        self.btn_open.pack(side="left", padx=(22, 6))
        self.btn_save.pack(side="left", padx=6)
        self.btn_export = self._btn(top, "Exportieren ...", self.export_dialog, primary=True, bg=C["bg"])
        self.btn_export.pack(side="right")
        self.rec = tk.Label(top, text="", fg=C["red"], bg=C["bg"], font=self.f_ui)
        self.rec.pack(side="right", padx=14)

        # ---- links: Werte
        left_sf = ScrollFrame(r, 330, C["bg"])
        left_sf.grid(row=1, column=0, sticky="ns", padx=(14, 7), pady=4)
        left = left_sf.inner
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
        row3 = tk.Frame(f, bg=C["raised"])
        row3.pack(fill="x", pady=(8, 0))
        self._label(row3, "Takt/BPM aus").pack(side="left")
        self._combo(row3, self.band_var, ["Auto", "Alle", "Bass"], width=7).pack(side="left", padx=8)
        row4 = tk.Frame(f, bg=C["raised"])
        row4.pack(fill="x", pady=(6, 0))
        self._label(row4, "Bass-Empfindlichkeit").pack(side="left")
        self._spin(row4, self.sens_var, 0.3, 3.0, 0.1, width=5, fmt="%.1f").pack(side="left", padx=8)
        self.lbl_bass = self._label(f, "Bass-Hits: -")
        self.lbl_bass.pack(fill="x", pady=(4, 0))

        p, f = self._panel(left, "02 Clips", edge=C["cyan"])
        p.pack(fill="x", pady=(0, 8))
        self.lst = tk.Listbox(f, bg=C["field"], fg=C["text"], selectbackground=C["cyan"], selectforeground=C["on_accent"],
                              font=self.f_small, relief="flat", highlightthickness=1, highlightbackground=C["line2"],
                              activestyle="none", height=6, exportselection=False)
        self.lst.pack(fill="x")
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
        right_sf = ScrollFrame(r, 330, C["bg"])
        right_sf.grid(row=1, column=2, sticky="ns", padx=(7, 14), pady=4)
        right = right_sf.inner
        p, f = self._panel(right, "04 Clip-Optionen")
        p.pack(fill="x", pady=(0, 8))
        self.lbl_opt = self._label(f, "kein Clip gewählt", dim=False, wraplength=270)
        self.lbl_opt.pack(fill="x", pady=(0, 4))
        g = tk.Frame(f, bg=C["raised"])
        g.pack(fill="x")
        self._label(g, "Ausrichten auf").grid(row=0, column=0, sticky="w", pady=3)
        self.cb_ref = self._combo(g, self.o_ref, list(REF_BY_LABEL), width=14, on_select=self._apply_opts)
        self.cb_ref.grid(row=0, column=1, columnspan=2, sticky="w", padx=6)
        self.lbl_bpl = self._label(g, "Beats pro Loop")
        self.lbl_bpl.grid(row=1, column=0, sticky="w", pady=3)
        self._spin(g, self.o_bpl, 1, 32, 1, width=5, cmd=self._apply_opts).grid(row=1, column=1, padx=6)
        self._btn(g, "Auto", self._auto_bpl, w=52, bg=C["raised"]).grid(row=1, column=2)
        self._label(g, "Auto-Ziel").grid(row=2, column=0, sticky="w", pady=3)
        self._combo(g, self.o_auto, list(MODE_BY_LABEL), width=14, on_select=self._on_auto_mode).grid(
            row=2, column=1, columnspan=2, sticky="w", padx=6)
        q = tk.Frame(f, bg=C["raised"])
        q.pack(fill="x", pady=(4, 0))
        self.quick = {}
        for text, kind in (("½ Takt", "half"), ("1 Takt", "bar"), ("2 Takte", "two"), ("= Treffer", "hits")):
            b_ = self._btn(q, text, lambda k=kind: self._quick_bpl(k), w=66, bg=C["raised"])
            b_.pack(side="left", padx=(0, 4))
            self.quick[kind] = b_
        self._label(f, "Vorschläge - Klick übernimmt").pack(fill="x", pady=(8, 2))
        self.lst_sug = tk.Listbox(f, bg=C["field"], fg=C["text"], selectbackground=C["cyan"], selectforeground=C["on_accent"],
                                  font=self.f_small, relief="flat", highlightthickness=1, highlightbackground=C["line2"],
                                  activestyle="none", height=5, exportselection=False)
        self.lst_sug.pack(fill="x")
        self.lst_sug.bind("<<ListboxSelect>>", lambda e: self._apply_suggestion())
        self.lbl_fit = self._label(f, "", dim=False, wraplength=270)
        self.lbl_fit.pack(fill="x", pady=(6, 0))
        grid = tk.Frame(f, bg=C["raised"])
        grid.pack(fill="x", pady=(6, 0))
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
        r.bind("<Control-s>", lambda e: (self.save_project(), "break")[1])
        r.bind("<Control-S>", lambda e: (self.save_project(save_as=True), "break")[1])
        r.bind("<Control-o>", lambda e: (self.open_project_dialog(), "break")[1])
        r.protocol("WM_DELETE_WINDOW", self._close)

    def _close(self):
        if self.exporting and not messagebox.askyesno("RhythmLoop", "Ein Export läuft noch. Trotzdem beenden?"):
            return
        if not self._confirm_discard():
            return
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
        self.set_status("Lade %s ... (Analyse und Vorschau)" % c.name)

        def work():
            if analyze or c.ana is None:
                c.ana = rl.analyze(c.path)
            a = c.ana
            s, L = a["loop"]["start"], a["loop"]["length"]
            pw = PREVIEW_W
            w, h, vf = rl._target(a["width"], a["height"], pw, aspect, fit)
            if L * w * h * 3 > PREVIEW_BYTES:   # lange Clips: kleinere Vorschau statt hunderte MB Speicher
                pw = max(96, int(pw * (PREVIEW_BYTES / (L * w * h * 3)) ** 0.5))
                w, h, vf = rl._target(a["width"], a["height"], pw, aspect, fit)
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
        """Automatik: bestes Ergebnis der Rangliste fuer das gewaehlte Ziel (Ausgewogen/Takt/Treffer/Tempo)."""
        if c.ana:
            c.bpl = rl.suggest_bpl(c.ana, self._bpm_eq(c), self._fit_bar(c), c.auto_mode)[0]["bpl"]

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
                self.lst_sug.delete(0, "end")
                self.lbl_fit.configure(text="")
                return
            self.lbl_opt.configure(text=c.name)
            self.o_bpl.set(c.bpl)
            self.o_anchor.set(c.plan.anchor if c.plan else (c.anchor or 0))
            self.o_shift.set(c.shift)
            self.o_snap.set(c.snap)
            self.o_pp.set(c.pingpong)
            self.o_rev.set(c.reverse)
            self.o_ref.set(REF_LABELS[c.ref])
            self.o_auto.set(rl.SUGGEST_MODES[c.auto_mode])
            self._show_analysis(c)
            self._refresh_suggestions()
        finally:
            self._lock = False

    def _show_analysis(self, c):
        a = c.ana
        if not a:
            self.lbl_ana.configure(text="%s\n%s" % (c.name, c.state))
            self.mot.delete("all")
            return
        lp = a["loop"]
        self.lbl_ana.configure(text="%dx%d @ %.1f fps\nLoop: %d Frames = %.2f s (%s)\nKonfidenz: %d%% %s\nTreffer: %s\nAbstand: %s s" % (
            a["width"], a["height"], a["fps"], lp["length"], lp["seconds"],
            "wiederholt" if lp["mode"] == "periodic" else "ganzer Clip", round(lp["confidence"] * 100),
            "hoch" if lp["confidence"] > .6 else "niedrig", ", ".join("F%d" % h["frame"] for h in a["hits"]),
            " / ".join(str(x) for x in a["hit_gap_seconds"])))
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
        ref = REF_BY_LABEL.get(self.o_ref.get(), "grid")
        if ref == "bass" and self.bass_clock() is None:
            self.set_status("Bass-Bezug braucht ein Lied mit erkannten Bass-Hits (Lied laden oder Empfindlichkeit erhöhen).", warn=True)
            ref = "grid"
        ref_changed = ref != c.ref
        c.ref = ref
        if ref_changed and c.bpl_auto:
            self._default_bpl(c)                      # neue Einheit (Beats <-> Bass-Hits): Automatik neu rechnen
        elif bpl != c.bpl:
            c.bpl, c.bpl_auto = max(1, min(32, bpl)), False   # von Hand gesetzt: Automatik aus
        if c.frames is not None:
            anc = anc % len(c.frames)
            if c.plan is None or anc != c.plan.anchor:
                c.anchor = anc
        c.shift, c.snap, c.pingpong, c.reverse = sh, bool(self.o_snap.get()), bool(self.o_pp.get()), bool(self.o_rev.get())
        c.rebuild()
        self._load_opts()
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
            self._refresh_preview(force=True)

    def _auto_anchor(self):
        c = self.clip
        if c and c.ana:
            c.anchor = None
            c.rebuild()
            self._load_opts()
            self._redraw_tl()
            self._refresh_preview(force=True)

    def _on_auto_mode(self):
        """Ziel der Automatik gewaehlt (Ausgewogen / Takt / Treffer / Tempo): sofort anwenden."""
        c = self.clip
        if c is None or self._lock:
            return
        c.auto_mode = MODE_BY_LABEL.get(self.o_auto.get(), "balanced")
        self._auto_bpl()

    # ---- Ausrichtung auf Takt / Bass
    def _eff_ref(self, c):
        return "bass" if c.ref == "bass" and self.bass_clock() is not None else "grid"

    def _bpm_eq(self, c):
        """Tempo, auf das sich 'natuerliche Beats' beziehen: BPM bzw. mittlere Bass-Hit-Rate."""
        if self._eff_ref(c) == "bass":
            return 60.0 / float(np.median(np.diff(self.bass_clock().T)))
        return self.bpm

    def _fit_bar(self, c):
        return 1 if self._eff_ref(c) == "bass" else self.bar

    @staticmethod
    def _sug_text(s, unit, eff):
        t = "%2d %s" % (s["bpl"], unit)
        if s["hits_relevant"]:
            t += " | Treffer " + ("ok" if s["hits_ok"] else "--")
        if eff == "grid":
            t += " | Takt " + ("ok" if s["bar_ok"] else "nach %d" % s["bars_cycle"])
        return t + " | Tempo x%.2f" % s["speed"]

    def _refresh_suggestions(self):
        c = self.clip
        self.lst_sug.delete(0, "end")
        self.lbl_fit.configure(text="")
        self._sug = []
        if c is None or not c.ana:
            return
        eff = self._eff_ref(c)
        unit = "Hits" if eff == "bass" else "Beats"
        self.lbl_bpl.configure(text="Bass-Hits pro Loop" if eff == "bass" else "Beats pro Loop")
        for k in ("half", "bar", "two"):
            self.quick[k].set_enabled(eff == "grid")
        eq, bar = self._bpm_eq(c), self._fit_bar(c)
        self._sug = rl.suggest_bpl(c.ana, eq, bar, c.auto_mode)
        for sg in self._sug:
            self.lst_sug.insert("end", self._sug_text(sg, unit, eff))
        info = rl.fit_info(c.ana, eq, bar, c.bpl, c.auto_mode)
        parts = ["Natürlich: %.1f %s  ·  Clip läuft x%.2f" % (info["natural"], unit, info["speed"])]
        if info["hits_relevant"]:
            parts.append("Treffer liegen auf Beats" if info["hits_ok"] else "Treffer liegen NICHT auf Beats")
        if eff == "grid":
            parts.append("passt in den Takt" if info["bar_ok"] else "kehrt nach %d Takten auf die 1 zurück" % info["bars_cycle"])
        self.lbl_fit.configure(text="\n".join(parts))

    def _apply_suggestion(self):
        sel = self.lst_sug.curselection()
        if not sel or self._lock or sel[0] >= len(getattr(self, "_sug", [])):
            return
        self.o_bpl.set(self._sug[sel[0]]["bpl"])
        self._apply_opts()

    def _quick_bpl(self, kind):
        c = self.clip
        if c is None or not c.ana:
            return
        bar = self.bar
        v = {"half": max(1, bar // 2), "bar": bar, "two": 2 * bar, "hits": max(1, len(c.ana["hits"]))}[kind]
        self.o_bpl.set(max(1, min(32, v)))
        self._apply_opts()

    # ---- Bass-Hits des Liedes
    def _sens(self):
        try:
            return min(3.0, max(0.3, float(self.sens_var.get())))
        except (tk.TclError, ValueError):
            return 1.0

    def _update_bass(self):
        self.bass_abs = rl.pick_onsets(self.bass[0], self.bass[1], self._sens()) if self.bass else []
        self._bass_cache = None
        self.lbl_bass.configure(text=("Bass-Hits: %d" % len(self.bass_abs)) if self.bass else "Bass-Hits: -")

    def bass_times_tl(self):
        """(Zeiten in Timeline-Sekunden, BassClock oder None). Timeline 0 = Schlag 1 (inkl. Versatz)."""
        off = self.offset()
        key = (id(self.bass_abs), round(off, 4))
        if self._bass_cache is None or self._bass_cache[0] != key:
            ts = [t - off for t in self.bass_abs if t - off >= -0.02]
            self._bass_cache = (key, ts, rl.BassClock(ts) if len(ts) >= 4 else None)
        return self._bass_cache[1], self._bass_cache[2]

    def bass_clock(self):
        return self.bass_times_tl()[1]

    def _on_sens(self):
        if self.bass is None:
            return
        self._update_bass()
        self._after_timing_change()

    def _after_timing_change(self):
        """BPM, Versatz oder Bass-Hits haben sich geaendert: Automatik neu rechnen, alles auffrischen."""
        for c in self.clips:
            if c.bpl_auto and c.ana:
                self._default_bpl(c)
            c.rebuild()
        self._refresh_suggestions()
        self._redraw_tl()
        self._refresh_preview(force=True)

    def _axis(self, clip):
        """(U, T): Zeit -> Beat-/Hit-Zaehler und zurueck, passend zum Bezug des Clips."""
        ck = self.bass_clock() if clip.ref == "bass" else None
        if ck is not None:
            return ck.u, ck.t
        spb = 60.0 / self.bpm
        return (lambda t: t / spb), (lambda u: u * spb)

    def _beat_at(self, clip, t):
        ck = self.bass_clock() if clip.ref == "bass" else None
        return ck.u(t) if ck is not None else t * self.bpm / 60.0

    # ---------------------------------------------------------------- Lied / BPM
    def load_song_dialog(self):
        f = filedialog.askopenfilename(title="Lied wählen", filetypes=[("Audio", AUDIO_EXT), ("Alle Dateien", "*.*")])
        if f:
            self.load_song(f)

    def load_song(self, path, restore=None, keep_audio=False):
        """restore: gespeicherte Werte (Projekt) {bpm, offset_adj}; keep_audio: nur neu analysieren (Band gewechselt)."""
        self.set_status("Lied wird analysiert ...")
        self.btn_song.set_enabled(False)
        self._song_busy = True
        self._song_gen += 1
        gen = self._song_gen
        band = {"Auto": "auto", "Alle": "all", "Bass": "bass"}.get(self.band_var.get(), "auto")

        def work():
            est = rl.estimate_bpm(path, band=band)
            dur = rl.audio_duration(path)
            wv = rl.waveform(path, 3000, est["downbeat_offset"], None)
            bf = None if keep_audio and self.bass is not None else rl.bass_flux(path)
            if not keep_audio:
                self.audio.load(path)
            return est, dur, wv, bf

        def done(res):
            self._song_busy = False
            self.btn_song.set_enabled(True)
            if gen != self._song_gen:
                return              # inzwischen anderes Lied/Projekt geladen
            kind, p = res
            if kind == "err":
                self.set_status("Lied: %s" % p, warn=True)
                return
            est, dur, wv, bf = p
            if not keep_audio:
                self.stop()
            adj = restore["offset_adj"] if restore else (self.offset_adj if keep_audio else 0.0)
            self.song = dict(path=path, name=os.path.basename(path), bpm=est["bpm"], bar=est["beats_per_bar"],
                             offset=est["downbeat_offset"], est_offset=est["downbeat_offset"], dur=dur)
            self.song_band = est.get("band", "all")
            self.offset_adj = adj
            self.wave, self.wave_step = wv, max(dur - est["downbeat_offset"], 1.0) / len(wv)
            if bf is not None:
                self.bass = bf
            self._update_bass()
            self.bpm_var.set(restore["bpm"] if restore else est["bpm"])
            self.view_dur = None
            self.lbl_song.configure(text=self.song["name"])
            self._update_song_info()
            self._after_timing_change()
            self._load_opts()
            self.set_status("Lied: %s BPM, %d/4-Takt, Schlag 1 bei %.3f s, %d Bass-Hits, Raster aus %s%s." % (
                est["bpm"], est["beats_per_bar"], est["downbeat_offset"], len(self.bass_abs),
                "dem Bass (Kicks)" if est.get("band") == "bass" else "dem ganzen Spektrum",
                "" if self.audio.available else "  (Ton-Wiedergabe nur unter Windows)"))
        self._run_async(work, done)

    def _reanalyze_song(self):
        """Erkennungsband gewechselt (Alle/Bass): BPM, Takt und Schlag 1 neu bestimmen."""
        if self.song and not self._song_busy:
            self.load_song(self.song["path"], keep_audio=True)

    def _update_song_info(self):
        s = self.song
        self.lbl_songinfo.configure(text="%d/4-Takt · Schlag 1 bei %.3f s · %s" % (s["bar"], s["offset"], fmt_time(s["dur"]))
                                    if s else "")
        self.lbl_off.configure(text="Versatz: %+d ms" % round(self.offset_adj * 1000))

    def _on_bpm(self):
        self._after_timing_change()

    def _scale_bpm(self, f):
        self.bpm_var.set(round(max(30.0, min(300.0, self.bpm * f)), 2))

    def _nudge(self, d):
        self.offset_adj += d
        self._update_song_info()
        self._after_timing_change()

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
        self._tick_n += 1
        if self._tick_n % 30 == 0:
            self._housekeeping()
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
            idx = clip.plan.frame_at(self._beat_at(clip, self.pos))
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
        ts, _ck = self.bass_times_tl()                 # Bass-Hits als gruene Striche am unteren Rand der Lied-Spur
        i0, i1 = bisect.bisect_left(ts, v0), bisect.bisect_right(ts, v0 + vd)
        if 0 < i1 - i0 <= 600:
            for t_ in ts[i0:i1]:
                c.create_line(X(t_), top + song_h - 14, X(t_), top + song_h - 4, fill=C["green"])
        c.create_text(6, top + 9, anchor="w", fill=C["dim"], font=self.f_small,
                      text="LIED %s BPM %d/4%s" % (("%g" % self.bpm), bar, ("  ·  %d Bass-Hits" % len(ts)) if ts else ""))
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
                U, T = self._axis(clip)
                u0, u1 = U(v0), U(v0 + vd)
                k0, k1 = int((u0 - pl.shift) // pl.bpl), int((u1 - pl.shift) // pl.bpl) + 1
                avg_px = (X(T(u1)) - X(T(u0))) / max(u1 - u0, 1e-9) * pl.bpl
                if avg_px < 3:
                    c.create_rectangle(0, y0 + 1, W, y0 + rowh - 3, outline="", fill=mix(C["cyan"], C["field"], 0.7))
                else:
                    for k in range(max(0, k0), k1 + 1):
                        xs, xe = X(T(k * pl.bpl + pl.shift)), X(T((k + 1) * pl.bpl + pl.shift))
                        c.create_rectangle(xs + 1, y0 + 1, xe - 1, y0 + rowh - 3, outline=C["cyan"],
                                           fill=mix(C["cyan"], C["field"], 0.82))
                        if xe - xs >= 14:
                            for hb in pl.hit_beats():
                                mx_ = X(T(k * pl.bpl + hb + pl.shift))
                                c.create_rectangle(mx_ - 3, y0 + rowh / 2 - 4, mx_ + 3, y0 + rowh / 2 + 2, outline="",
                                                   fill=C["accent"])
            label = "%02d %s / %s %s" % (i + 1, clip.name, clip.bpl if clip.ready else "?",
                                         "Bass-Hit(s)" if self._eff_ref(clip) == "bass" else "Beat(s)")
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

    # ---------------------------------------------------------------- Projekte (zum spaeter Weiterbearbeiten)
    def _fade(self):
        try:
            return max(0.0, min(10.0, float(self.fade_var.get())))
        except (tk.TclError, ValueError):
            return 0.0

    def project_dict(self, base=None):
        """Alles, was zum Weiterarbeiten noetig ist. base: Ordner der Projektdatei -> zusaetzlich relative Pfade."""
        def entry(path):
            d = {"path": path}
            if base:
                try:
                    d["rel"] = os.path.relpath(path, base)
                except ValueError:      # z. B. anderes Laufwerk unter Windows
                    pass
            return d
        return {
            "app": "RhythmLoop", "version": PROJECT_VERSION,
            "bpm": round(self.bpm, 3),
            "song": ({**entry(self.song["path"]), "offset_adj": round(self.offset_adj, 4)} if self.song else None),
            "settings": {"band": self.band_var.get(), "sens": round(self._sens(), 2), "aspect": self.aspect_var.get(),
                         "fit": self.fit_var.get(), "fade": round(self._fade(), 2), "scan": self.scan_var.get(),
                         "density": self.dens_var.get(), "magnet": bool(self.magnet_var.get())},
            "clips": [{**entry(c.path), "bpl": c.bpl, "bpl_auto": c.bpl_auto, "anchor": c.anchor, "snap": c.snap,
                       "pingpong": c.pingpong, "reverse": c.reverse, "shift": c.shift, "ref": c.ref,
                       "auto_mode": c.auto_mode} for c in self.clips],
            "selected": self.sel,
        }

    def _snapshot(self):
        return json.dumps(self.project_dict(), sort_keys=True)

    def is_dirty(self):
        return bool(self.clips or self.song) and self._snapshot() != self._saved_snap

    def _project_dir(self):
        d = self._settings.get("last_project_dir")
        return d if d and os.path.isdir(d) else os.path.expanduser("~")

    def _remember(self, path):
        self._settings["last_project"], self._settings["last_project_dir"] = path, os.path.dirname(os.path.abspath(path))
        save_settings(self._settings)

    def _update_title(self):
        name = os.path.basename(self.project_path) if self.project_path else "Neues Projekt"
        self.root.title("RhythmLoop  //  BD-Editor  -  %s%s" % (name, " *" if self.is_dirty() else ""))

    def _housekeeping(self):
        if self._pending_snapshot and not self._song_busy and all(c.state != "lädt" for c in self.clips):
            self._saved_snap, self._pending_snapshot = self._snapshot(), False   # Projekt fertig geladen: Bezugspunkt
        self._update_title()

    def save_project(self, save_as=False, path=None):
        path = path or (None if save_as else self.project_path)
        if not path:
            path = filedialog.asksaveasfilename(
                title="Projekt speichern", defaultextension=PROJECT_EXT, initialdir=self._project_dir(),
                initialfile=os.path.basename(self.project_path) if self.project_path else "projekt" + PROJECT_EXT,
                filetypes=[("RhythmLoop-Projekt", "*" + PROJECT_EXT), ("Alle Dateien", "*.*")])
            if not path:
                return False
        try:
            data = self.project_dict(os.path.dirname(os.path.abspath(path)))
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=1, ensure_ascii=False)
            os.replace(tmp, path)   # atomar: eine halb geschriebene Datei ersetzt nie ein intaktes Projekt
        except OSError as e:
            self.set_status("Speichern fehlgeschlagen: %s" % e, warn=True)
            return False
        self.project_path, self._saved_snap = path, self._snapshot()
        self._remember(path)
        self._update_title()
        self.set_status("Projekt gespeichert: %s" % path)
        return True

    def _confirm_discard(self):
        if not self.is_dirty():
            return True
        a = messagebox.askyesnocancel("RhythmLoop", "Das Projekt hat ungespeicherte Änderungen.\n\nJetzt speichern?")
        if a is None:
            return False
        return self.save_project() if a else True

    def open_project_dialog(self):
        if not self._confirm_discard():
            return
        path = filedialog.askopenfilename(title="Projekt öffnen", initialdir=self._project_dir(),
                                          filetypes=[("RhythmLoop-Projekt", "*" + PROJECT_EXT), ("Alle Dateien", "*.*")])
        if path:
            self.load_project(path)

    def _reset_project(self):
        self.stop()
        self._song_gen += 1                 # laufende Lied-Analyse verwerfen
        self.clips, self.sel = [], None
        self.song, self.wave, self.bass, self.bass_abs, self._bass_cache = None, None, None, [], None
        self.offset_adj, self.pos, self.view_dur = 0.0, 0.0, None
        self.lbl_song.configure(text="kein Lied geladen")
        self.lbl_songinfo.configure(text="")
        self.lbl_off.configure(text="Versatz: +0 ms")
        self.lbl_bass.configure(text="Bass-Hits: -")
        self._refresh_list()
        self._layout_tiles()
        self._redraw_tl()
        self._load_opts()

    def load_project(self, path):
        try:
            with open(path, encoding="utf-8") as fh:
                d = json.load(fh)
            if not isinstance(d, dict) or d.get("app") != "RhythmLoop":
                raise ValueError("keine RhythmLoop-Projektdatei")
            if int(d.get("version", 0)) > PROJECT_VERSION:
                raise ValueError("Projekt stammt aus einer neueren Programmversion")
        except (OSError, ValueError, TypeError) as e:
            self.set_status("Projekt konnte nicht geöffnet werden: %s" % e, warn=True)
            return False
        base = os.path.dirname(os.path.abspath(path))

        def find(e):    # absoluter Pfad, sonst relativ zur Projektdatei (Ordner wurde verschoben)
            for cand in (e.get("path"), os.path.join(base, e["rel"]) if e.get("rel") else None):
                if cand and os.path.exists(cand):
                    return cand
            return None

        def num(v, lo, hi, default):
            try:
                return min(hi, max(lo, float(v)))
            except (TypeError, ValueError):
                return default
        self._reset_project()
        st = d.get("settings") or {}
        pick = lambda v, ok, dflt: v if v in ok else dflt      # noqa: E731
        self.aspect_var.set(pick(st.get("aspect"), rl.ASPECTS, "orig"))
        self.fit_var.set(pick(st.get("fit"), ("cover", "contain"), "cover"))
        self.scan_var.set(pick(st.get("scan"), ("vis", "thermal", "audio"), "vis"))
        self.dens_var.set(pick(st.get("density"), ("Takt", "Beat", "Halber Beat"), "Beat"))
        self.band_var.set(pick(st.get("band"), ("Auto", "Alle", "Bass"), "Auto"))
        self.fade_var.set(num(st.get("fade"), 0, 10, 0.0))
        self.sens_var.set(num(st.get("sens"), 0.3, 3.0, 1.0))
        self.magnet_var.set(bool(st.get("magnet", True)))
        self.bpm_var.set(num(d.get("bpm"), 30, 300, 120.0))
        missing = []
        for e in d.get("clips") or []:
            p = find(e) if isinstance(e, dict) else None
            if not p:
                missing.append(os.path.basename(str(e.get("path", "?"))) if isinstance(e, dict) else "?")
                continue
            c = Clip(p)
            c.bpl, c.bpl_auto = int(num(e.get("bpl"), 1, 32, 1)), bool(e.get("bpl_auto", True))
            c.anchor = None if e.get("anchor") is None else int(num(e.get("anchor"), 0, 100000, 0))
            c.snap, c.pingpong, c.reverse = bool(e.get("snap", True)), bool(e.get("pingpong")), bool(e.get("reverse"))
            c.shift = num(e.get("shift"), -4, 4, 0.0)
            c.ref = pick(e.get("ref"), REF_LABELS, "grid")
            c.auto_mode = pick(e.get("auto_mode"), rl.SUGGEST_MODES, "balanced")
            self.clips.append(c)
            self._load_clip(c)
        self._refresh_list()
        sel = d.get("selected")
        if self.clips:
            self.select(sel if isinstance(sel, int) and 0 <= sel < len(self.clips) else 0)
        song = d.get("song")
        if isinstance(song, dict):
            sp = find(song)
            if sp:
                self.load_song(sp, restore={"bpm": self.bpm, "offset_adj": num(song.get("offset_adj"), -5, 5, 0.0)})
            else:
                missing.append(os.path.basename(str(song.get("path", "Lied"))))
        self.project_path = path
        self._remember(path)
        self._pending_snapshot = True
        self._update_title()
        if missing:
            self.set_status("Projekt geöffnet - FEHLENDE DATEIEN: %s (Ordner verschoben? Clips neu hinzufügen)" % ", ".join(missing), warn=True)
        else:
            self.set_status("Projekt geöffnet: %s (%d Clips%s)" % (os.path.basename(path), len(self.clips), ", mit Lied" if song else ""))
        return True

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
        clocks = {id(c): (self.bass_clock() if self._eff_ref(c) == "bass" else None) for c in clips}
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
                          analysis=c.ana, audio=song["path"] if song and fmt == "mp4" else None, audio_offset=off,
                          clock=clocks[id(c)])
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
    os.environ["APPDATA"] = tmp          # Einstellungen des Selbsttests nicht in die echten schreiben
    app._settings = {}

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
    kt = np.arange(int(0.18 * sr)) / sr
    kick = (np.sin(2 * np.pi * 60 * kt) * np.exp(-kt * 22)).astype(np.float32)     # Kick: 60-Hz-Ton (Bass)
    spb = 60.0 / bpm
    for n, tk_ in enumerate(np.arange(0.2, 19.5, spb)):
        k = int(tk_ * sr)
        x[k:k + len(kick)] += (1.0 if n % 4 == 0 else 0.6) * kick
        h = int((tk_ + spb / 2) * sr)                                                # Hi-Hat auf dem Zwischenschlag
        x[h:h + 899] += (np.diff(rng.randn(900)) * np.exp(-np.arange(899) / 120.0) * 0.5).astype(np.float32)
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

    # --- Bass-Hits des Liedes (nur Kicks, nicht die Hi-Hats)
    assert 25 <= len(app.bass_abs) <= 45, "Bass-Hits: %d" % len(app.bass_abs)      # ~37 Kicks in 20 s
    ts, ck = app.bass_times_tl()
    assert ck is not None and abs(ts[0]) < 0.05, "erster Bass-Hit nicht bei Schlag 1: %s" % ts[:2]
    assert app.song_band == "bass", "Auto haette das Bass-Raster waehlen muessen (laute Hi-Hats): %s" % app.song_band

    # --- Beats pro Loop: Vorschlaege, Auto-Ziel, Bezug Bass
    app.select(0)
    c0 = app.clip
    assert app.lst_sug.size() >= 3 and len(app._sug) >= 3, "keine Vorschlaege"
    app.lst_sug.selection_clear(0, "end")
    app.lst_sug.selection_set(1)
    app._apply_suggestion()
    assert c0.bpl == app._sug[1]["bpl"] and not c0.bpl_auto, "Vorschlag nicht uebernommen"
    app.o_auto.set("Takt")
    app._on_auto_mode()
    assert c0.auto_mode == "bar" and c0.bpl_auto and (4 % c0.bpl == 0 or c0.bpl % 4 == 0), "Auto-Ziel Takt: %s" % c0.bpl
    app.o_auto.set("Tempo")
    app._on_auto_mode()
    assert c0.auto_mode == "tempo"
    before_bpm = app.bpm
    app.bpm_var.set(64.0)               # halbes Tempo: bei aktiver Automatik muss sich die Beat-Zahl anpassen
    assert c0.bpl_auto
    assert abs(rl.fit_info(c0.ana, 64.0, 4, c0.bpl)["speed"] - 1.0) <= 0.5, "Automatik folgt dem Tempo nicht"
    app.bpm_var.set(before_bpm)
    app.o_ref.set("Bass-Hits")
    app._apply_opts()
    assert c0.ref == "bass" and app._eff_ref(c0) == "bass", "Bass-Bezug nicht aktiv"
    i = 2 * c0.bpl
    assert c0.plan.frame_at(ck.u(ts[i])) == c0.plan.anchor, "Treffer liegt nicht auf dem Bass-Hit"
    app.seek(ts[i] + 0.001)
    app._refresh_preview(force=True)
    assert app.tiles[0]["last"][0] == c0.plan.anchor, "Vorschau zeigt am Bass-Hit nicht den Treffer-Frame"
    old = len(app.bass_abs)
    app.sens_var.set(0.4)               # Empfindlichkeit live aendern
    assert len(app.bass_abs) <= old
    app.sens_var.set(1.0)
    app.select(1)
    app.o_pp.set(True), app.o_bpl.set(2), app.o_shift.set(0.25), app.o_rev.set(True)
    app._apply_opts()

    # --- Projekt speichern und spaeter weiterbearbeiten
    pj = os.path.join(tmp, "proj", "test" + PROJECT_EXT)
    os.makedirs(os.path.dirname(pj))
    assert app.is_dirty(), "geaenderter Zustand muss als ungespeichert gelten"
    assert app.save_project(path=pj), "Speichern fehlgeschlagen"
    assert not app.is_dirty() and app.project_path == pj
    state = lambda: ([(c.name, c.bpl, c.bpl_auto, c.pingpong, c.reverse, c.shift, c.ref, c.auto_mode, c.anchor, c.snap)
                      for c in app.clips], round(app.bpm, 2), round(app.offset_adj, 3), app.aspect_var.get(),
                     app.fit_var.get(), app.band_var.get(), round(app._sens(), 2), app.sel)
    saved = state()
    with open(pj, encoding="utf-8") as fh:
        data = json.load(fh)
    assert data["app"] == "RhythmLoop" and len(data["clips"]) == 2 and data["song"]["path"] == wv
    app._reset_project()
    assert not app.clips and app.song is None and not app.is_dirty()
    assert app.load_project(pj)
    pump(until=lambda: all(c.ready for c in app.clips) and app.song is not None and not app._song_busy)
    assert state() == saved, "Projekt nicht identisch wiederhergestellt:\n%s\n%s" % (state(), saved)
    pump(1.2)                           # Haushalt: Bezugspunkt setzen
    assert not app.is_dirty(), "frisch geoeffnetes Projekt darf nicht als geaendert gelten"
    app.select(0)
    app.o_rev.set(True)
    app._apply_opts()
    assert app.is_dirty(), "Aenderung wird nicht als ungespeichert erkannt"
    app.o_rev.set(False)
    app._apply_opts()
    # verschobener Ordner: relative Pfade finden die Dateien wieder
    moved = os.path.join(tmp, "moved")
    import shutil
    shutil.copytree(os.path.join(tmp, "proj"), os.path.join(moved, "proj"))
    for f_ in (g1, g2, wv):
        shutil.copy(f_, os.path.join(moved, "proj", os.path.basename(f_)))
    d2 = json.load(open(pj, encoding="utf-8"))
    for e_ in d2["clips"] + [d2["song"]]:
        e_["path"] = "/gibt/es/nicht/" + os.path.basename(e_["path"])
        e_["rel"] = os.path.basename(e_["path"])
    pj2 = os.path.join(moved, "proj", "moved" + PROJECT_EXT)
    json.dump(d2, open(pj2, "w", encoding="utf-8"))
    assert app.load_project(pj2)
    pump(until=lambda: all(c.ready for c in app.clips) and app.song is not None and not app._song_busy)
    assert len(app.clips) == 2 and "FEHLEND" not in app.status.cget("text").upper(), app.status.cget("text")
    # fehlende Datei: wird gemeldet, Rest laedt trotzdem
    d3 = json.load(open(pj, encoding="utf-8"))
    d3["clips"][0]["path"] = "/gibt/es/nicht/weg.gif"
    d3["clips"][0].pop("rel", None)
    pj3 = os.path.join(tmp, "proj", "missing" + PROJECT_EXT)
    json.dump(d3, open(pj3, "w", encoding="utf-8"))
    assert app.load_project(pj3)
    assert len(app.clips) == 1 and "weg.gif" in app.status.cget("text"), app.status.cget("text")
    # kaputte Datei: kein Absturz, alter Zustand bleibt
    bad = os.path.join(tmp, "proj", "bad" + PROJECT_EXT)
    open(bad, "w").write("{kein json")
    n_before = len(app.clips)
    assert not app.load_project(bad) and len(app.clips) == n_before
    assert app.load_project(pj)
    pump(until=lambda: all(c.ready for c in app.clips) and app.song is not None and not app._song_busy)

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


def run(selftest_out=None, shot=None, quit_after_start=False, root=None):
    root = root or tk.Tk()
    for w in root.winfo_children():     # evtl. Startbild entfernen
        w.destroy()
    app = App(root)
    code = 0
    if quit_after_start:                # Messung der Startzeit: Fenster aufbauen, zeichnen, beenden
        root.update()
        root.destroy()
        return 0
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
