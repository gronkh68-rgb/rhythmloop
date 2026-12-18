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
import re
import struct
import sys
import threading
import time
import types
import tkinter as tk
import wave
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

import numpy as np

import autocut as ac
import clipedit
import clipinfo
import compose as cp
import credits as crd
import creditsedit
import e621ui
import dnd
import effects as fxm
import rhythmloop as rl
import updater
from version import __version__ as VERSION

# ----------------------------------------------------------------- Design: ruhig, dunkel, ein Akzent (Cyan)
C = dict(bg="#0a0e14", panel="#0f151e", raised="#121a25", field="#0b1118", line="#1c2734", line2="#2b3a4d",
         btn="#182333", btn_hover="#213148", accent="#00cfff", on_accent="#02131b", cyan="#45c4e6", green="#39ff14",
         red="#ff5370", warn="#ff9f1c", text="#e6edf3", dim="#8493a6")
TAB = " "
RATE = 44100
PREVIEW_W = 480            # Breite, in der die Vorschau-Frames einmal gelesen werden
VIDEO_EXT = "*.gif *.mp4 *.mov *.webm *.mkv *.avi"
AUDIO_EXT = "*.mp3 *.wav *.m4a *.ogg *.flac"
PREVIEW_BYTES = 150e6      # Speichergrenze der Vorschau-Frames pro Clip (lange Videos -> kleinere Vorschau)
REF_LABELS = {"grid": "Raster (BPM)", "bass": "Bass-Hits"}
REF_BY_LABEL = {v: k for k, v in REF_LABELS.items()}
MODE_BY_LABEL = {v: k for k, v in rl.SUGGEST_MODES.items()}
FIT_BY_LABEL = {v: k for k, v in cp.FITS.items()}
TRANS_BY_LABEL = {v: k for k, v in cp.TRANSITIONS.items()}
POS_BY_LABEL = {v: k for k, v in cp.TEXT_POS.items()}
FONT_BY_LABEL = {v: k for k, v in cp.TEXT_FONT.items()}
AIN_BY_LABEL = {v: k for k, v in cp.TEXT_IN.items()}
AOUT_BY_LABEL = {v: k for k, v in cp.TEXT_OUT.items()}
FX_BY_LABEL = {v: k for k, v in fxm.EFFECTS.items()}
TRIG_BY_LABEL = {v: k for k, v in fxm.TRIGGERS.items()}
COLOR_LABELS = {"cyan": "Cyan", "gelb": "Gelb", "magenta": "Magenta", "rot": "Rot", "gruen": "Grün", "weiss": "Weiß"}
COLOR_BY_LABEL = {v: k for k, v in COLOR_LABELS.items()}
BLEND_BY_LABEL = {v: k for k, v in cp.BLENDS.items()}
TRACK_LABELS = ["Spur 1 (Hintergrund)"] + ["Spur %d" % i for i in range(2, cp.TRACKS)] + ["Spur %d (ganz oben)" % cp.TRACKS]
MASTER_LABEL = "Gesamtbild (alles)"
TRACK_BY_LABEL = {v: i for i, v in enumerate(TRACK_LABELS)}
SEG_DEFAULT_BEATS = 8.0


PROJECT_EXT = ".rlp"
AUTOSAVE_S = 30.0          # Sekunden zwischen automatischen Sicherungen (nur bei Aenderungen)
PROJECT_VERSION = 2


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


def wav_header(n):
    """44-Byte-WAV-Header fuer n Bytes 16-Bit-Stereo-PCM."""
    return (b"RIFF" + struct.pack("<I", 36 + n) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, RATE, RATE * 4, 4, 16)
            + b"data" + struct.pack("<I", n))


def fmt_time(t):
    return "%02d:%05.2f" % (int(t // 60), t % 60)


# ------------------------------------------------------------------------------ Audio
class Audio:
    """Wiedergabe der fertigen Tonmischung (Lied + Video-Ton) ab beliebiger Stelle. Windows: winsound aus einer WAV-Datei.

    Hinweis: winsound kann WAV-Daten aus dem Speicher NICHT asynchron abspielen (SND_MEMORY + SND_ASYNC
    wirft RuntimeError) - deshalb der Umweg ueber eine Datei. Zwei Dateien im Wechsel, damit die laufende
    Wiedergabe nicht ueberschrieben wird.
    """

    def __init__(self, ws="auto"):
        self.pcm = None             # 16-Bit-Stereo-Mischung ab Zeitleisten-Null (Bytes)
        self.failed = None          # Fehlertext, falls es kein Audiogeraet gibt
        self.last_prepare = 0.05    # gemessene Vorbereitungszeit (s) fuer einen nahtlosen Neustart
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

    def _tmp(self):
        import tempfile
        self._n ^= 1
        return os.path.join(tempfile.gettempdir(), "rhythmloop_play_%d.wav" % self._n)

    def play(self, t, ahead=0.0):
        """Ab Zeitleisten-Zeit t (+ ahead) abspielen; ersetzt eine laufende Wiedergabe. True, wenn gestartet.

        Die neue Datei wird geschrieben, WAEHREND der alte Ton noch laeuft, und erst dann umgeschaltet: so ist die
        Luecke beim Neuansetzen (z. B. Lautstaerke geaendert) so kurz wie moeglich. `ahead` = erwartete Vorbereitungszeit,
        damit der Ton an der Stelle einsetzt, an der das Bild dann ist.
        """
        if not (self.available and self.pcm) or self.failed:
            return False
        t0 = time.perf_counter()
        i = int(max(0.0, t + ahead) * RATE) * 4
        n = len(self.pcm) - i
        if n < 4:
            return False
        try:
            path = self._tmp()
            with open(path, "wb") as fh:
                fh.write(wav_header(n))
                fh.write(memoryview(self.pcm)[i:])
            self.ws.PlaySound(path, self.ws.SND_FILENAME | self.ws.SND_ASYNC)     # ersetzt den laufenden Ton
            self.last_prepare = 0.5 * self.last_prepare + 0.5 * (time.perf_counter() - t0)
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
    """Flacher Knopf mit leicht abgerundeten Ecken (Name aus Altlast)."""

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

    def _round(self, x0, y0, x1, y1, r, **kw):
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return self.create_polygon(pts, smooth=True, **kw)

    def _draw(self):
        self.delete("all")
        w, h = self.w, self.h
        if not self.enabled:
            fill, edge, fg = C["field"], C["line"], mix(C["dim"], C["bg"], 0.5)
        elif self.primary:
            fill = mix(C["accent"], "#ffffff", 0.82) if self.hover else C["accent"]
            edge, fg = fill, C["on_accent"]
        elif self.active:
            fill, edge, fg = mix(C["accent"], C["raised"], 0.22), C["accent"], C["accent"]
        elif self.hover:
            fill, edge, fg = C["btn_hover"], C["line2"], C["text"]
        else:
            fill, edge, fg = C["btn"], C["line"], C["text"]
        self._round(1, 1, w - 1, h - 1, 6, fill=fill, outline=edge)
        self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=self.f)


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
        self.cfx, self.cfy, self.czoom = 0.5, 0.5, 1.0        # Bildausschnitt im Quellenverzeichnis (Mitte x/y, Zoom)
        self.title, self.artist, self.source, self.credit = "", "", "", True      # Anzeigename, Kuenstler/Autor, Quelle (Link), im Quellenverzeichnis nennen
        self.trim = None            # von Hand zugeschnittener Loop-Bereich (Anfang, Laenge in Frames) oder None = automatisch erkannt
        self.auto_ana = None        # Analyse mit dem automatisch erkannten Loop (Grundlage fuer 'Loop automatisch' im Clip-Editor)
        self.plan = None
        self.photos = {}
        self.gen = 0            # erhoeht sich bei jedem Neuladen der Frames (verwirft veraltete Ergebnisse)

    @property
    def ready(self):
        return self.frames is not None and self.plan is not None

    @property
    def label(self):
        """Name fuer die Anzeige: eigener Titel, sonst der Dateiname."""
        return self.title or self.name

    def rebuild(self):
        if self.ana is None or self.frames is None:
            return
        self.plan = rl.ClipPlan(len(self.frames), self.ana["hits"], self.bpl, self.anchor, self.snap,
                                self.pingpong, self.reverse, self.shift)


class PreviewProvider:
    """Clip-Bilder fuer die Vorschau: kleine Frames aus dem Speicher, auf Bildgroesse gebracht (mit Cache)."""

    def __init__(self, app):
        self.app, self.size, self.cache = app, (640, 360), {}

    def set_size(self, size):
        if size != self.size:
            self.size = size
            self.cache.clear()

    def source(self, seg):
        """(ClipPlan, BassClock oder None) des Clips - fuer Effekt-Ausloeser 'Treffer des Clips' / 'Anker-Frame'."""
        a = self.app
        if not 0 <= seg.clip < len(a.clips) or not a.clips[seg.clip].ready:
            return None
        c = a.clips[seg.clip]
        return c.plan, (a.bass_clock() if a._eff_ref(c) == "bass" else None)

    def frame(self, seg, t, t0):
        a, (W, H) = self.app, self.size
        if not 0 <= seg.clip < len(a.clips) or not a.clips[seg.clip].ready:
            return np.zeros((H, W, 3), np.uint8)
        c = a.clips[seg.clip]
        ck = a.bass_clock() if a._eff_ref(c) == "bass" else None
        idx = c.plan.frame_at(cp.clip_position(t, t0, 60.0 / a.bpm, seg.restart, ck))
        key = (seg.clip, c.gen, idx, seg.fit, W, H) + ((round(seg.bg_blur, 3), round(seg.bg_dim, 3), seg.bg_color) if seg.fit in cp.FIT_BG else ())
        img = self.cache.get(key)
        if img is None:
            if len(self.cache) > 400:
                self.cache.clear()
            img = self.cache[key] = cp.fit_frame(c.frames[idx], W, H, seg.fit, seg.bg_blur, seg.bg_dim, seg.bg_color)
        return img


# ------------------------------------------------------------------------------ Effekt-Editor
class FxEditor:
    """Liste + Bearbeitung von Beat-Effekten fuer eine beliebige Effekt-Liste (eines Segments oder einer ganzen Spur).

    get_list(create) -> die (veraenderbare) Liste oder None, wenn nichts gewaehlt ist; changed() nach jeder Aenderung.
    """

    def __init__(self, app, parent, get_list, changed):
        self.app, self.get_list, self.changed, self.lock, self.sel = app, get_list, changed, False, 0
        nv = lambda v=0.0: tk.DoubleVar(value=v)                                # noqa: E731
        sv = lambda v="": tk.StringVar(value=v)                                 # noqa: E731
        self.v_type, self.v_trig, self.v_color = sv(fxm.EFFECTS["zoom"]), sv(fxm.TRIGGERS["beat"]), sv(COLOR_LABELS["cyan"])
        self.v_amount, self.v_offset, self.v_decay, self.v_pack = nv(60.0), nv(0.0), nv(1.0), sv(next(iter(fxm.PACKS)))
        self.lst = tk.Listbox(parent, bg=C["field"], fg=C["text"], selectbackground=C["cyan"], selectforeground=C["on_accent"], font=app.f_small,
                              relief="flat", highlightthickness=1, highlightbackground=C["line2"], activestyle="none", height=4, exportselection=False)
        self.lst.pack(fill="x")
        self.lst.bind("<<ListboxSelect>>", lambda e: self.on_select())
        g = tk.Frame(parent, bg=C["raised"])
        g.pack(fill="x", pady=(4, 0))
        rows = (("Effekt", app._combo(g, self.v_type, list(FX_BY_LABEL), width=18, on_select=self.edit)),
                ("Stärke %", app._spin(g, self.v_amount, 0, 100, 5, width=6, cmd=self.edit, fmt="%.0f")),
                ("Auslöser", app._combo(g, self.v_trig, list(TRIG_BY_LABEL), width=22, on_select=self.edit)),
                ("Versatz (Beats)", app._spin(g, self.v_offset, -4, 4, 0.125, width=6, cmd=self.edit, fmt="%.3f")),
                ("Länge ×", app._spin(g, self.v_decay, 0.25, 4, 0.25, width=6, cmd=self.edit, fmt="%.2f")),
                ("Farbe", app._combo(g, self.v_color, list(COLOR_BY_LABEL), width=18, on_select=self.edit)))
        for r, (lab, w) in enumerate(rows):
            app._label(g, lab).grid(row=r, column=0, sticky="w", pady=2)
            w.grid(row=r, column=1, padx=6, sticky="w")
        b = tk.Frame(parent, bg=C["raised"])
        b.pack(fill="x", pady=(4, 0))
        app._btn(b, "+ Neu", self.add, w=70, bg=C["raised"]).pack(side="left", padx=(0, 4))
        app._btn(b, "Entfernen", self.remove, w=96, bg=C["raised"]).pack(side="left", padx=(0, 4))
        app._btn(b, "Alle weg", self.clear, w=84, bg=C["raised"]).pack(side="left")
        p = tk.Frame(parent, bg=C["raised"])
        p.pack(fill="x", pady=(6, 0))
        app._combo(p, self.v_pack, list(fxm.PACKS), width=14).pack(side="left")
        app._btn(p, "Paket setzen", lambda: self.apply_pack(self.v_pack.get()), w=110, bg=C["raised"]).pack(side="left", padx=(6, 0))
        app._label(parent, "Auslöser: Lied (Beat, Takt, Bass-Hit) oder Clip (Treffer des Clips, Anker-Frame = Loop-Anfang; folgt Beats pro Loop, "
                           "Anker, Versatz, Ping-Pong). Versatz verschiebt den Puls, Länge streckt ihn. Stärke × Puls = Wirkung.", wraplength=270).pack(fill="x", pady=(2, 0))

    @staticmethod
    def text(e):
        off = "" if not e.get("offset") else " · %+g Beat" % e["offset"]
        return "%s · %s · %d %%%s" % (fxm.EFFECTS[e["type"]], fxm.TRIGGERS[e["trigger"]], round(e["amount"] * 100), off)

    def items(self):
        lst = self.get_list(False)
        return lst if lst is not None else []

    def refresh(self, select=None):
        lst = self.items()
        self.lst.delete(0, "end")
        for e in lst:
            self.lst.insert("end", self.text(e))
        if lst:
            self.sel = min(len(lst) - 1, max(0, select if select is not None else self.sel))
            self.lst.selection_set(self.sel)
            self.on_select()

    def index(self):
        s = self.lst.curselection()
        return s[0] if s else None

    def on_select(self):
        lst, k = self.items(), self.index()
        if k is None or k >= len(lst):
            return
        self.sel = k
        e = lst[k]
        self.lock = True
        try:
            self.v_type.set(fxm.EFFECTS[e["type"]])
            self.v_amount.set(round(e["amount"] * 100))
            self.v_trig.set(fxm.TRIGGERS[e["trigger"]])
            self.v_color.set(COLOR_LABELS[e["color"]])
            self.v_offset.set(e.get("offset", 0.0))
            self.v_decay.set(e.get("decay", 1.0))
        finally:
            self.lock = False

    def from_ui(self):
        return fxm.make_fx(FX_BY_LABEL.get(self.v_type.get(), "zoom"), min(1.0, max(0.0, float(self.v_amount.get()) / 100.0)),
                           TRIG_BY_LABEL.get(self.v_trig.get(), "beat"), COLOR_BY_LABEL.get(self.v_color.get(), "cyan"),
                           min(4.0, max(-4.0, float(self.v_offset.get()))), min(4.0, max(0.25, float(self.v_decay.get()))))

    def _changed(self, select=None):
        self.refresh(select)
        self.changed()

    def edit(self):
        lst, k = self.items(), self.index()
        if self.lock or k is None or k >= len(lst):
            return
        try:
            lst[k] = self.from_ui()
        except (tk.TclError, ValueError):
            return
        self.lst.delete(k)
        self.lst.insert(k, self.text(lst[k]))
        self.lst.selection_set(k)
        self.changed()

    def add(self):
        lst = self.get_list(True)
        if lst is None:
            self.app.set_status("Zuerst ein Clip-Segment bzw. eine Spur wählen.", warn=True)
            return
        if len(lst) >= fxm.MAX_FX:
            self.app.set_status("Höchstens %d Effekte." % fxm.MAX_FX, warn=True)
            return
        try:
            lst.append(self.from_ui())
        except (tk.TclError, ValueError):
            return
        self._changed(len(lst) - 1)

    def remove(self):
        lst, k = self.items(), self.index()
        if k is None or k >= len(lst):
            return
        del lst[k]
        self._changed(k)

    def clear(self):
        lst = self.items()
        if lst:
            del lst[:]
            self._changed()

    def apply_pack(self, name):
        lst = self.get_list(True)
        if lst is None:
            self.app.set_status("Zuerst ein Clip-Segment bzw. eine Spur wählen.", warn=True)
            return
        lst[:] = fxm.pack_fx(name) if name else []
        self._changed(0)


# ------------------------------------------------------------------------------ Programm
class App:
    def __init__(self, root):
        self.root = root
        root.title("RhythmLoop  //  BD-Editor  v%s" % VERSION)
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
        self.song_pcm = None                # Lied als int16 (n, 2), 44,1 kHz - Grundlage der Vorschau-Mischung
        self._aud_cache, self._audio_fp = {}, None
        self._live_fp, self._live_t = None, 0.0
        self._undo, self._redo, self._committed, self._pending, self._pending_t, self._mouse_down = [], [], None, None, 0.0, False
        self.ask_ync, self.ask_yn = messagebox.askyesnocancel, messagebox.askyesno      # (in Tests ersetzbar)
        self.bass = None                    # (flux, zeiten) des Bassbereichs
        self.bass_abs = []                  # Bass-Hits in Liedzeit (s)
        self._bass_cache = None
        self._song_busy = False

        self.bpm_var = tk.DoubleVar(value=120.0)
        self.aspect_var = tk.StringVar(value="16:9")
        self.res_var = tk.StringVar(value="720p")
        self.fps_var = tk.StringVar(value="30")
        self.view_var = tk.StringVar(value="Programm")
        self.fade_var = tk.DoubleVar(value=0.0)
        self.credits = dict(crd.DEFAULTS)           # Quellenverzeichnis am Videoende (Projekt-Einstellung)
        self._cr_cache = None
        self.cr_on, self.cr_thumbs, self.cr_links, self.cr_unknown = (tk.BooleanVar(value=False) for _ in range(4))
        self.cr_title, self.cr_per, self.cr_secs = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self._cr_set(self.credits)
        self.dens_var = tk.StringVar(value="Beat")
        self.magnet_var = tk.BooleanVar(value=True)
        self.ask_clip_info = tk.BooleanVar(value=bool(self._settings.get("ask_clip_info", True)))
        self.o_bpl, self.o_anchor = tk.IntVar(value=1), tk.IntVar(value=0)
        self.o_shift = tk.DoubleVar(value=0.0)
        self.band_var = tk.StringVar(value="Auto")
        self.vol_var = tk.DoubleVar(value=100.0)        # Lautstaerke des Liedes in %
        self.sens_var = tk.DoubleVar(value=1.0)
        self.o_ref = tk.StringVar(value=REF_LABELS["grid"])
        self.o_auto = tk.StringVar(value=rl.SUGGEST_MODES["balanced"])
        self.o_snap, self.o_pp, self.o_rev = tk.BooleanVar(value=True), tk.BooleanVar(value=False), tk.BooleanVar(value=False)

        self.segs, self.sel_seg, self._drag = [], None, None   # Zeitleiste: Segmente (Clips + Text), Auswahl, Ziehen
        self.clip_editor = None
        self.e621_client_fn = None                  # Tests: eigener Client statt Netz
        self.clip_info_fn = self.clip_info_dialog                  # (in Tests ersetzbar)
        self.sel_objs = []                  # Mehrfachauswahl (Seg-Objekte); sel_seg = Hauptauswahl (Index)
        self.n_tracks, self.active_track = 1, 0       # sichtbare Videospuren (1..4), Spur fuer neue Clips
        self.loop_a, self.loop_b = None, None         # Schleifenbereich A-B in Beats
        self.loop_var = tk.BooleanVar(value=False)
        self.bassmag_var = tk.BooleanVar(value=False)  # Schnitte rasten auch an Bass-Hits ein (optional)
        self._band, self._loopdrag, self._pvdrag = None, None, None
        self._onset_cache = None
        self._autosave_t = time.time()
        self.install_fn, self.exit_fn = updater.install, self._exit_for_update      # (in Tests ersetzbar)
        self._update_busy = False
        self._text_cache, self.prog, self.pv_size = {}, None, (640, 360)
        self._pv_key, self._pv_t, self.s_lock, self._was_playing = None, 0.0, False, False
        self.provider = PreviewProvider(self)
        nv = lambda v=0.0: tk.DoubleVar(value=v)                               # noqa: E731
        sv = lambda v="": tk.StringVar(value=v)                                # noqa: E731
        self.s_start, self.s_len, self.s_fin, self.s_fout, self.s_tbeats = nv(), nv(8.0), nv(), nv(), nv(1.0)
        self.s_fit, self.s_trans, self.s_color = sv(cp.FITS["cover"]), sv(cp.TRANSITIONS["none"]), sv("#ffffff")
        self.s_bgblur, self.s_bgdim, self.s_bgcolor = nv(50.0), nv(35.0), sv("#000000")
        self.s_restart, self.s_box = tk.BooleanVar(value=True), tk.BooleanVar(value=False)
        self.s_audio, self.s_vol = tk.BooleanVar(value=False), nv(100.0)
        self.s_size, self.s_abeats = nv(8.0), nv(0.5)
        self.s_pos, self.s_font = sv(cp.TEXT_POS["bottom"]), sv(cp.TEXT_FONT["bold"])
        self.s_ain, self.s_aout = sv(cp.TEXT_IN["fade"]), sv(cp.TEXT_OUT["fade"])
        self.s_track, self.s_blend = sv(TRACK_LABELS[0]), sv(cp.BLENDS["normal"])
        self.s_opac, self.s_scale, self.s_px, self.s_py = nv(100.0), nv(100.0), nv(50.0), nv(50.0)
        self.track_fx = {}                  # Effekte je Spur: {0..: [Effekte], "master": [Effekte]}
        self.tfx_target = sv(MASTER_LABEL)
        self.m_pack, self.m_trans = sv(next(iter(fxm.PACKS))), sv(cp.TRANSITIONS["fade"])
        self._build()
        self.bpm_var.trace_add("write", lambda *a: self._on_bpm())
        self.aspect_var.trace_add("write", lambda *a: self._on_canvas())
        self.res_var.trace_add("write", lambda *a: self._on_canvas())
        self.fps_var.trace_add("write", lambda *a: self._on_canvas())
        self.dens_var.trace_add("write", lambda *a: self._redraw_tl())
        self.sens_var.trace_add("write", lambda *a: self._on_sens())
        self.band_var.trace_add("write", lambda *a: self._reanalyze_song())
        self._saved_snap = self._snapshot()
        self._committed = self._capture()
        self._bind_keys()
        try:
            self.drop = dnd.DropTarget(root, self._on_drop)         # Dateien ins Fenster ziehen (Windows)
        except Exception:                                           # noqa: BLE001 - nie am Start scheitern
            self.drop = None
        root.after(30, self._poll)
        root.after(16, self._tick)
        last = self._settings.get("last_project")
        hint = ("  Letztes Projekt: %s (Strg+O zum Öffnen)." % os.path.basename(last)) if last and os.path.exists(last) else ""
        self.set_status("Lied und Clips laden - jede Änderung wirkt sofort in der Vorschau." + hint)

    # ---------------------------------------------------------------- Setup
    def _init_fonts(self):
        fams = set(tkfont.families(self.root))
        pick = lambda cands, d: next((c for c in cands if c in fams), d)
        ui = pick(["Segoe UI Variable Text", "Segoe UI", "Helvetica Neue", "DejaVu Sans"], "TkDefaultFont")
        semi = pick(["Segoe UI Semibold", "Segoe UI Variable Display Semib", ui], ui)
        mono = pick(["Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Courier New"], "TkFixedFont")
        self.f_ui = tkfont.Font(family=semi, size=9, weight="normal" if semi != ui else "bold")
        self.f_head = tkfont.Font(family=semi, size=10, weight="normal" if semi != ui else "bold")
        self.f_mono = tkfont.Font(family=mono, size=10)
        self.f_small = tkfont.Font(family=ui, size=9)
        self.f_logo = tkfont.Font(family=semi, size=14, weight="normal" if semi != ui else "bold")

    def _init_style(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure("TCombobox", fieldbackground=C["field"], background=C["panel"], foreground=C["text"],
                     arrowcolor=C["dim"], bordercolor=C["line2"], lightcolor=C["field"], darkcolor=C["field"],
                     selectbackground=C["field"], selectforeground=C["text"])
        st.map("TCombobox", fieldbackground=[("readonly", C["field"])], foreground=[("readonly", C["text"])],
               bordercolor=[("focus", C["cyan"])])
        st.configure("Horizontal.TScrollbar", background=C["line2"], troughcolor=C["field"], bordercolor=C["field"],
                     arrowcolor=C["cyan"], lightcolor=C["line2"], darkcolor=C["line2"])
        st.configure("Horizontal.TScale", background=C["cyan"], troughcolor=C["field"], bordercolor=C["line2"],
                     lightcolor=C["cyan"], darkcolor=C["cyan"], focuscolor=C["cyan"])
        st.map("Horizontal.TScale", background=[("active", C["text"])])
        st.configure("Horizontal.TProgressbar", background=C["accent"], troughcolor=C["field"], bordercolor=C["line2"])
        self.root.option_add("*TCombobox*Listbox.background", C["field"])
        self.root.option_add("*TCombobox*Listbox.foreground", C["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", C["cyan"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", C["on_accent"])

    def _panel(self, parent, title, edge=None):
        """Karte mit feinem Rand und Titel (Nummern und Zierrat aus alten Titeln werden entfernt; `edge` bleibt aus Kompatibilitaet)."""
        outer = tk.Frame(parent, bg=C["raised"], highlightthickness=1, highlightbackground=C["line"])
        inner = tk.Frame(outer, bg=C["raised"])
        inner.pack(fill="both", expand=True, padx=12, pady=(9, 10))
        tk.Label(inner, text=re.sub(r"^(//\s*)?\d+\s+", "", title), fg=C["text"], bg=C["raised"], font=self.f_head).pack(anchor="w", pady=(0, 7))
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
        # ---- Kopfzeile: Name, Datei | Bearbeiten | Hilfsmittel, rechts Export
        top = tk.Frame(r, bg=C["bg"])
        top.grid(row=0, column=0, columnspan=3, sticky="ew", padx=16, pady=(12, 8))
        tk.Label(top, text="RhythmLoop", fg=C["text"], bg=C["bg"], font=self.f_logo).pack(side="left")
        tk.Label(top, text="v%s" % VERSION, fg=C["dim"], bg=C["bg"], font=self.f_small).pack(side="left", padx=(8, 14), pady=(4, 0))
        sep = lambda: tk.Frame(top, bg=C["line2"], width=1, height=22).pack(side="left", padx=12)        # noqa: E731
        self.btn_song = self._btn(top, "Lied laden", self.load_song_dialog, bg=C["bg"])
        self.btn_clips = self._btn(top, "Clips hinzufügen", self.add_clips_dialog, bg=C["bg"])
        self.btn_e621 = self._btn(top, "e621-Suche", self.open_e621, bg=C["bg"])
        self.btn_song.pack(side="left", padx=(0, 6))
        self.btn_clips.pack(side="left", padx=(0, 6))
        self.btn_e621.pack(side="left", padx=(0, 6))
        sep()
        self.btn_open = self._btn(top, "Öffnen", self.open_project_dialog, bg=C["bg"])
        self.btn_save = self._btn(top, "Speichern", self.save_project, bg=C["bg"])
        self.btn_open.pack(side="left", padx=(0, 6))
        self.btn_save.pack(side="left", padx=(0, 6))
        sep()
        self.btn_undo = self._btn(top, "Rückgängig", self.undo, bg=C["bg"])
        self.btn_redo = self._btn(top, "Wiederholen", self.redo, bg=C["bg"])
        self.btn_undo.pack(side="left", padx=(0, 6))
        self.btn_redo.pack(side="left", padx=(0, 6))
        sep()
        self.btn_update = self._btn(top, "Updates", lambda: self.check_updates(manual=True), bg=C["bg"])
        self.btn_update.pack(side="left")
        self.btn_export = self._btn(top, "Exportieren", self.export_dialog, primary=True, bg=C["bg"], w=116)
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
        row5 = tk.Frame(f, bg=C["raised"])
        row5.pack(fill="x", pady=(8, 0))
        self._label(row5, "Lautstärke %").pack(side="left")
        ttk.Scale(row5, variable=self.vol_var, from_=0, to=200, orient="horizontal", length=140,
                  command=lambda v: self.vol_var.set(round(float(v)))).pack(side="left", padx=8)
        self.lbl_volv = tk.Label(row5, text="100", width=4, anchor="e", fg=C["cyan"], bg=C["raised"], font=self.f_mono)
        self.lbl_volv.pack(side="left")
        self.vol_var.trace_add("write", lambda *a: self.lbl_volv.configure(text="%d" % round(self._vol() * 100)))
        self._label(f, "Gilt für Vorschau und Export. 100 = unverändert, 0 = stumm.", wraplength=280).pack(fill="x")

        p, f = self._panel(left, "02 Clips (Bibliothek)", edge=C["cyan"])
        p.pack(fill="x", pady=(0, 8))
        self.lst = tk.Listbox(f, bg=C["field"], fg=C["text"], selectbackground=C["cyan"], selectforeground=C["on_accent"],
                              font=self.f_small, relief="flat", highlightthickness=1, highlightbackground=C["line2"],
                              activestyle="none", height=6, exportselection=False)
        self.lst.pack(fill="x")
        self.lst.bind("<<ListboxSelect>>", lambda e: self._on_list_select())
        rowb = tk.Frame(f, bg=C["raised"])
        rowb.pack(fill="x", pady=(6, 0))
        self._btn(rowb, "Clip entfernen", self.remove_clip, w=118, bg=C["raised"]).pack(side="left")
        self._btn(rowb, "Nochmal einsetzen", self.add_selected_to_timeline, w=140, bg=C["raised"]).pack(side="left", padx=(6, 0))
        self._btn(f, "Name / Künstler …", self.edit_clip_info, w=150, bg=C["raised"]).pack(anchor="w", pady=(6, 0))
        self._btn(f, "Clip bearbeiten …  (E)", self.open_clip_editor, w=170, bg=C["raised"]).pack(anchor="w", pady=(6, 0))
        self._check(f, "Beim Hinzufügen nach Name und Künstler fragen", self.ask_clip_info, self._save_ask_info).pack(fill="x", pady=(8, 0))
        self.lst.bind("<Double-Button-1>", lambda e: self.root.after(10, self.open_clip_editor))
        self._label(f, "Liste = alle geladenen Clips (×N = so oft in der Zeitleiste). Ein Clip darf beliebig oft in der Zeitleiste liegen.", wraplength=270).pack(fill="x", pady=(6, 0))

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
        self.pv.bind("<Button-1>", self._pv_press)
        self.pv.bind("<B1-Motion>", self._pv_drag)
        self.pv.bind("<ButtonRelease-1>", self._pv_release)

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

        tr2 = tk.Frame(mid, bg=C["bg"])                              # zweite Zeile: Schnitt-Werkzeuge
        tr2.grid(row=2, column=0, sticky="ew", pady=(0, 4))
        self._btn(tr2, "Text +", self.add_text, w=76, bg=C["bg"]).pack(side="left")
        self._btn(tr2, "Teilen (S)", self.split_seg, w=96, bg=C["bg"]).pack(side="left", padx=(6, 0))
        self._btn(tr2, "Aneinanderreihen", self.pack_video, w=140, bg=C["bg"]).pack(side="left", padx=(6, 0))
        tk.Label(tr2, text="Ansicht", fg=C["dim"], bg=C["bg"], font=self.f_small).pack(side="left", padx=(18, 4))
        self._combo(tr2, self.view_var, ["Programm", "Clips"], width=9, on_select=self._on_view).pack(side="left")
        tr3 = tk.Frame(mid, bg=C["bg"])                              # dritte Zeile: Spuren, Auto-Schnitt, Schleife
        tr3.grid(row=3, column=0, sticky="ew", pady=(0, 4))
        self._btn(tr3, "+ Spur", lambda: self.add_track(1), w=70, bg=C["bg"]).pack(side="left")
        self._btn(tr3, "- Spur", lambda: self.add_track(-1), w=70, bg=C["bg"]).pack(side="left", padx=(6, 0))
        self._btn(tr3, "Auto-Schnitt ...", self.autocut_dialog, w=130, bg=C["bg"]).pack(side="left", padx=(6, 0))
        tk.Label(tr3, text="Schleife", fg=C["dim"], bg=C["bg"], font=self.f_small).pack(side="left", padx=(16, 4))
        self._btn(tr3, "A", self.set_loop_a, w=30, bg=C["bg"]).pack(side="left")
        self._btn(tr3, "B", self.set_loop_b, w=30, bg=C["bg"]).pack(side="left", padx=(4, 0))
        tk.Checkbutton(tr3, text="an", variable=self.loop_var, command=self._on_loop, bg=C["bg"], fg=C["text"], selectcolor=C["field"],
                       activebackground=C["bg"], activeforeground=C["cyan"], font=self.f_small, highlightthickness=0,
                       bd=0).pack(side="left", padx=(6, 0))
        self._btn(tr3, "A-B = Auswahl", self.loop_from_selection, w=116, bg=C["bg"]).pack(side="left", padx=(2, 0))
        tk.Checkbutton(tr3, text="Bass-Magnet", variable=self.bassmag_var, bg=C["bg"], fg=C["text"], selectcolor=C["field"],
                       activebackground=C["bg"], activeforeground=C["cyan"], font=self.f_small, highlightthickness=0,
                       bd=0).pack(side="left", padx=10)
        tlf = tk.Frame(mid, bg=C["raised"], highlightthickness=1, highlightbackground=C["line"])
        tlf.grid(row=4, column=0, sticky="ew")
        tlf.columnconfigure(0, weight=1)
        self.tl = tk.Canvas(tlf, height=230, bg=C["field"], highlightthickness=0, cursor="sb_h_double_arrow")
        self.tl.grid(row=0, column=0, sticky="ew")
        self.sb = ttk.Scrollbar(tlf, orient="horizontal", command=self._tl_scroll)
        self.sb.grid(row=1, column=0, sticky="ew")
        self.tl.bind("<Configure>", lambda e: self._redraw_tl())
        self.tl.bind("<ButtonPress-1>", self._tl_press)
        self.tl.bind("<B1-Motion>", self._tl_drag)
        self.tl.bind("<ButtonRelease-1>", self._tl_release)
        self.tl.bind("<Motion>", self._tl_motion)
        self.tl.bind("<MouseWheel>", self._tl_wheel)
        self.tl.bind("<Button-4>", lambda e: self._tl_zoom(e.x, 1 / 1.25))
        self.tl.bind("<Button-5>", lambda e: self._tl_zoom(e.x, 1.25))
        self.tl.bind("<Shift-MouseWheel>", self._tl_wheel_pan)
        tk.Label(mid, text="Ziehen = verschieben · Kanten = Länge · Strg+Klick = mehrere · Umschalt+Ziehen = Schleife · Leertaste = Play · S = teilen · Entf = löschen",
                 fg=C["dim"], bg=C["bg"], font=self.f_small, anchor="w").grid(row=5, column=0, sticky="ew", pady=(4, 0))

        # ---- rechts: Optionen in Reitern (Segment | Effekte | Clip | Ausgabe)
        rw = tk.Frame(r, bg=C["bg"])
        rw.grid(row=1, column=2, sticky="ns", padx=(7, 14), pady=4)
        rw.rowconfigure(1, weight=1)
        tabs = tk.Frame(rw, bg=C["bg"])
        tabs.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.right_sf = right_sf = ScrollFrame(rw, 330, C["bg"])
        right_sf.grid(row=1, column=0, sticky="ns")
        self.rtab_frames, self.rtab_btns, self.rtab = {}, {}, None
        for key, label in (("segment", "Segment"), ("effekte", "Effekte"), ("spuren", "Spuren"), ("clip", "Clip"), ("ausgabe", "Ausgabe")):
            self.rtab_frames[key] = tk.Frame(right_sf.inner, bg=C["bg"])
            self.rtab_btns[key] = self._btn(tabs, label, lambda k=key: self.show_right_tab(k), w=62, bg=C["bg"])
            self.rtab_btns[key].pack(side="left", padx=(0, 4))
        right = self.rtab_frames["segment"]
        self._build_seg_panel(right)
        right = self.rtab_frames["effekte"]
        p, f = self._panel(right, "Segment-Effekte", edge=C["cyan"])
        p.pack(fill="x", pady=(0, 8))
        self._label(f, "Effekte des gewählten Clip-Segments (Segment in der Zeitleiste anklicken).", wraplength=270).pack(fill="x", pady=(0, 4))
        self.fx_seg = FxEditor(self, f, self._seg_fx_list, self._fx_changed)
        self.lst_fx, self.fx_type, self.fx_amount = self.fx_seg.lst, self.fx_seg.v_type, self.fx_seg.v_amount      # (Selbsttest)
        right = self.rtab_frames["spuren"]
        p, f = self._panel(right, "05 Spur-Effekte", edge=C["green"])
        p.pack(fill="x", pady=(0, 8))
        self._label(f, "Effekte für eine ganze Spur oder das Gesamtbild (liegen über allen Segmenten der Spur; Treffer/Anker gelten für den gerade laufenden Clip).",
                    wraplength=270).pack(fill="x", pady=(0, 4))
        rt = tk.Frame(f, bg=C["raised"])
        rt.pack(fill="x", pady=(0, 4))
        self._label(rt, "Ziel").pack(side="left")
        self._combo(rt, self.tfx_target, [MASTER_LABEL] + TRACK_LABELS, width=20, on_select=self._on_tfx_target).pack(side="left", padx=6)
        self.fx_track = FxEditor(self, f, self._track_fx_list, self._track_fx_changed)
        right = self.rtab_frames["clip"]
        p, f = self._panel(right, "06 Clip-Rhythmus")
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
        self._btn(grid, "Frame für Frame ...", self.open_clip_editor, w=170, bg=C["raised"]).grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self._label(grid, "Versatz (Beats)").grid(row=2, column=0, sticky="w", pady=3)
        self._spin(grid, self.o_shift, -4, 4, 0.125, width=5, cmd=self._apply_opts, fmt="%.3f").grid(row=2, column=1, padx=6)
        self._check(f, "Treffer einzeln auf Beats ziehen", self.o_snap, self._apply_opts).pack(fill="x", pady=(6, 0))
        self._check(f, "Ping-Pong (vor und zurück)", self.o_pp, self._apply_opts).pack(fill="x")
        self._check(f, "Rückwärts", self.o_rev, self._apply_opts).pack(fill="x")

        right = self.rtab_frames["ausgabe"]
        p, f = self._panel(right, "07 Projekt & Ausgabe", edge=C["cyan"])
        p.pack(fill="x", pady=(0, 8))
        g2 = tk.Frame(f, bg=C["raised"])
        g2.pack(fill="x")
        self._label(g2, "Bildformat").grid(row=0, column=0, sticky="w", pady=3)
        self._combo(g2, self.aspect_var, list(cp.CANVAS_ASPECTS), width=9).grid(row=0, column=1, padx=6)
        self._label(g2, "Auflösung").grid(row=1, column=0, sticky="w", pady=3)
        self._combo(g2, self.res_var, list(cp.RESOLUTIONS), width=9).grid(row=1, column=1, padx=6)
        self._label(g2, "Bilder pro Sekunde").grid(row=2, column=0, sticky="w", pady=3)
        self._combo(g2, self.fps_var, ["24", "25", "30", "50", "60"], width=9).grid(row=2, column=1, padx=6)
        self._label(g2, "Ein-/Ausblenden s").grid(row=3, column=0, sticky="w", pady=3)
        self._spin(g2, self.fade_var, 0, 10, 0.1, width=6, fmt="%.1f").grid(row=3, column=1, padx=6, sticky="w")
        self._label(f, "Auflösung = kurze Bildseite (1080p = 1920x1080). Ein-/Ausblenden gilt für das ganze Video.").pack(fill="x", pady=(4, 0))

        p, f = self._panel(right, "Quellenverzeichnis", edge=C["green"])
        p.pack(fill="x", pady=(0, 8))
        self._check(f, "Am Ende des Videos Quellen anzeigen", self.cr_on, self._cr_apply).pack(fill="x")
        g3 = tk.Frame(f, bg=C["raised"])
        g3.pack(fill="x", pady=(4, 0))
        self._label(g3, "Überschrift").grid(row=0, column=0, sticky="w", pady=3)
        self.e_cr_title = tk.Entry(g3, textvariable=self.cr_title, width=16, font=self.f_ui, bg=C["field"], fg=C["text"],
                                   insertbackground=C["cyan"], relief="flat", highlightthickness=1,
                                   highlightbackground=C["line2"], highlightcolor=C["cyan"])
        self.e_cr_title.grid(row=0, column=1, padx=6, sticky="w")
        self.e_cr_title.bind("<KeyRelease>", lambda e: self._cr_apply())
        self._label(g3, "Clips pro Seite").grid(row=1, column=0, sticky="w", pady=3)
        self._spin(g3, self.cr_per, 1, 12, 1, width=6, cmd=self._cr_apply, fmt="%.0f").grid(row=1, column=1, padx=6, sticky="w")
        self._label(g3, "Sekunden pro Seite").grid(row=2, column=0, sticky="w", pady=3)
        self._spin(g3, self.cr_secs, 1, 30, 0.5, width=6, cmd=self._cr_apply, fmt="%.1f").grid(row=2, column=1, padx=6, sticky="w")
        self._check(f, "Vorschaubilder zeigen", self.cr_thumbs, self._cr_apply).pack(fill="x")
        self._check(f, "Quell-Link unter dem Namen", self.cr_links, self._cr_apply).pack(fill="x")
        self._check(f, "Auch Clips ohne Künstler nennen", self.cr_unknown, self._cr_apply).pack(fill="x")
        self._btn(f, "Seiten bearbeiten …", self.open_credits_editor, primary=True).pack(anchor="w", pady=(6, 0))
        self._btn(f, "Ans Liedende setzen", self.cr_to_song_end).pack(anchor="w", pady=(4, 0))
        self.lbl_cr = self._label(f, "", wraplength=250)
        self.lbl_cr.pack(fill="x", pady=(4, 0))
        self._cr_info()

        self.show_right_tab("segment")

        # ---- Statusleiste
        self.status = tk.Label(r, text="", anchor="w", fg=C["text"], bg=C["panel"], font=self.f_small, padx=12, pady=5)
        self.status.grid(row=2, column=0, columnspan=3, sticky="ew")

    def show_right_tab(self, key):
        """Reiter der rechten Spalte wechseln."""
        for k, f in self.rtab_frames.items():
            f.pack_forget()
            self.rtab_btns[k].set_active(k == key)
        self.rtab_frames[key].pack(fill="both", expand=True)
        self.rtab = key
        self.right_sf.cv.yview_moveto(0)

    def _bind_keys(self):
        r = self.root

        def guard(fn):
            def h(e):
                if isinstance(e.widget, (tk.Entry, tk.Spinbox, ttk.Combobox, tk.Text)):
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
        r.bind("<Delete>", guard(self.delete_seg))
        r.bind("<Shift-Delete>", guard(lambda: self.delete_seg(ripple=True)))
        r.bind("<i>", guard(self.set_loop_a))
        r.bind("<o>", guard(self.set_loop_b))
        r.bind("<l>", guard(self.toggle_loop))
        r.bind("<e>", guard(self.open_clip_editor))
        r.bind("<s>", guard(self.split_seg))
        r.bind("<S>", guard(self.split_seg))
        r.bind("<Control-d>", lambda e: (self.duplicate_seg(), "break")[1])
        r.bind("<Control-a>", lambda e: (None if isinstance(e.widget, (tk.Entry, tk.Spinbox, ttk.Combobox, tk.Text)) else (self.select_all(), "break")[1]))
        r.bind("<Control-z>", lambda e: (self.undo(), "break")[1])
        r.bind("<Control-y>", lambda e: (self.redo(), "break")[1])
        r.bind("<Control-Z>", lambda e: (self.redo(), "break")[1])          # Strg+Umschalt+Z
        r.bind_all("<ButtonPress-1>", lambda e: setattr(self, "_mouse_down", True), add="+")
        r.bind_all("<ButtonRelease-1>", lambda e: setattr(self, "_mouse_down", False), add="+")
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
        self.clear_autosave()                       # normales Beenden: keine Wiederherstellung noetig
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
        spb = 60.0 / self.bpm
        seg_end = max((s.end for s in self.segs), default=0.0) * spb
        base = max(2.0, self.song["dur"] - self.offset()) if self.song and self.song["dur"] else 32 * spb
        return max(base, max(seg_end, self.credits_end()) + 2 * spb)

    @property
    def clip(self):
        return self.clips[self.sel] if self.sel is not None and 0 <= self.sel < len(self.clips) else None

    def set_status(self, text, warn=False):
        self.status.configure(text=("  Achtung  ·  " if warn else "  ") + text, fg=C["red"] if warn else C["text"],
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

    def add_clips(self, paths, info=None):
        """Clips in die Bibliothek laden UND hinten an die Aktive Spur haengen (Reihenfolge wie hinzugefuegt).

        Fuer jeden neuen Clip fragt ein Fenster nach Name und Kuenstler/Autor (abschaltbar, mit "Ueberspringen"). `info` = {Pfad: {title,
        artist, source}} (z. B. aus der e621-Suche): dann wird nicht gefragt.
        """
        info = info or {}
        todo = [p for p in paths if not any(os.path.abspath(c.path) == os.path.abspath(p) for c in self.clips)]
        asked, skip_rest = 0, False
        for p in paths:
            known = next((i for i, c in enumerate(self.clips) if os.path.abspath(c.path) == os.path.abspath(p)), None)
            if known is None:
                c = Clip(p)
                meta = info.get(p)
                if meta:
                    clipinfo.apply_info(c, meta.get("title") or clipinfo.default_title(p), meta.get("artist"), meta.get("source"), meta.get("credit", True))
                elif self.ask_clip_info.get() and not skip_rest:
                    asked += 1
                    res = self.clip_info_fn(c, asked, len(todo))
                    skip_rest = res == "skipall"
                self.clips.append(c)
                self._load_clip(c)
                known = len(self.clips) - 1
            else:
                self.set_status("%s ist schon in der Clip-Liste - als weiteres Segment in die Zeitleiste gelegt." % self.clips[known].label)
            self.segs.append(cp.Seg(kind="clip", clip=known, start=self._video_end(), length=SEG_DEFAULT_BEATS,
                                    track=self.active_track))
        self._refresh_list()
        if self.sel is None and self.clips:
            self.select(0)
        self._layout_tiles()
        self._redraw_tl()

    def clip_info_dialog(self, c, pos=None, total=None, allow_skip=True):
        """Fenster fuer Titel/Kuenstler/Quelle eines Clips; Rueckgabe "ok" / "skip" / "skipall"."""
        dlg = clipinfo.ClipInfoDialog(self, c, C, pos, total, allow_skip, modal=True, ask_var=self.ask_clip_info)
        res = dlg.run()
        self._settings["ask_clip_info"] = bool(self.ask_clip_info.get())
        save_settings(self._settings)
        return res

    def edit_clip_info(self):
        """Infos des gewaehlten Clips nachtraeglich aendern."""
        c = self.clip
        if c is None:
            self.set_status("Zuerst einen Clip in der Liste wählen.", warn=True)
            return None
        res = self.clip_info_fn(c, None, None, False)
        self._refresh_list()
        self._load_opts()
        self._redraw_tl()
        return res

    def save_settings(self):
        try:
            save_settings(self._settings)
        except OSError:
            pass

    def open_e621(self, client_fn=None):
        """Suchfenster fuer e621 (ein Fenster; erneuter Aufruf holt es nach vorn)."""
        dlg = getattr(self, "e621_win", None)
        if dlg is not None and dlg.win.winfo_exists():
            dlg.win.lift()
            return dlg
        self.e621_win = e621ui.E621Dialog(self, C, client_fn or self.e621_client_fn)
        return self.e621_win

    def _save_ask_info(self):
        self._settings["ask_clip_info"] = bool(self.ask_clip_info.get())
        save_settings(self._settings)

    def open_clip_editor(self, clip=None):
        """Eigenes Fenster: Frame fuer Frame durchgehen, Loop zuschneiden, Ankerframe finden."""
        c = clip or self.clip
        if c is None or not c.ready:
            self.set_status("Zuerst einen fertig geladenen Clip in der Liste wählen.", warn=True)
            return None
        if self.clip_editor is not None:
            try:
                self.clip_editor.win.lift()
                self.clip_editor.win.focus_force()
                return self.clip_editor
            except tk.TclError:
                self.clip_editor = None
        self.clip_editor = clipedit.ClipEditor(self, c, C, ScrollFrame, self.apply_clip_edit)
        return self.clip_editor

    def apply_clip_edit(self, c, start, length, anchor, frames, g):
        """Ergebnis des Clip-Editors uebernehmen: Loop-Bereich, Treffer, Vorschau-Frames, Anker; ein Verlaufsschritt."""
        base = c.auto_ana or c.ana
        auto = base["loop"]
        c.trim = None if (start, length) == (auto["start"], auto["length"]) else (int(start), int(length))
        region = rl.analyze_region(g, start, length, base["fps"])
        c.ana = {**base, **region} if c.trim else base
        c.frames = np.ascontiguousarray(frames[start:start + length])
        c.anchor = None if anchor is None else max(0, min(int(anchor) - start, length - 1))
        c.gen += 1
        c.photos = {}
        self.provider.cache.clear()
        for k in [k for k in self._aud_cache if k[0] == c.path]:
            del self._aud_cache[k]
        if c.bpl_auto:
            self._default_bpl(c)
        c.rebuild()
        self._refresh_list()
        self._layout_tiles()
        self._load_opts()
        self._redraw_tl()
        self._refresh_preview(force=True)
        self.set_status("%s: Loop Frame %d-%d (%d Frames), Anker Frame %s." % (
            c.name, start, start + length - 1, length, "automatisch" if anchor is None else anchor))

    def _attach_clip_payload(self, c):
        """Verlaufsschritte, die vor dem Fertigladen des Clips aufgenommen wurden, kennen seine Analyse/Frames noch nicht - nachtragen
        (nur dort, wo der Zuschnitt derselbe ist), damit 'Rueckgaengig' spaeter wieder auf diese Frames zurueckkommt."""
        for st in [self._committed] + self._undo + self._redo:
            for cc, p in (st["clips"] if st else []):
                if cc is c and "ana" not in p and p.get("trim") == c.trim:
                    p["ana"], p["frames"] = c.ana, c.frames

    def _load_clip(self, c, analyze=True):
        c.gen += 1
        gen = c.gen
        c.state = "lädt"
        c.frames = None
        c.plan = None
        c.photos = {}
        self.set_status("Lade %s ... (Analyse und Vorschau)" % c.name)

        def work():
            if analyze or c.ana is None:
                c.auto_ana = c.ana = rl.analyze(c.path)
            if c.trim and c.auto_ana is not None:              # von Hand zugeschnitten: Treffer und Bewegung fuer diesen Bereich neu rechnen
                gr = rl.read_frames(c.path, c.auto_ana["fps"], rl.ANALYSIS_SIZE, rl.ANALYSIS_SIZE, gray=True, max_frames=rl.ANALYSIS_MAX_FRAMES)
                ts, tl = c.trim
                if ts + tl <= len(gr):
                    c.ana = {**c.auto_ana, **rl.analyze_region(gr.reshape(len(gr), -1).astype(np.float32), ts, tl, c.auto_ana["fps"])}
                else:
                    c.trim, c.ana = None, c.auto_ana
            a = c.ana
            s, L = a["loop"]["start"], a["loop"]["length"]
            pw = PREVIEW_W
            w, h, vf = rl._target(a["width"], a["height"], pw, "orig", "cover")   # Quellformat; Anpassung erst beim Einsetzen
            if L * w * h * 3 > PREVIEW_BYTES:   # lange Clips: kleinere Vorschau statt hunderte MB Speicher
                pw = max(96, int(pw * (PREVIEW_BYTES / (L * w * h * 3)) ** 0.5))
                w, h, vf = rl._target(a["width"], a["height"], pw, "orig", "cover")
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
                self._attach_clip_payload(c)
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
        ci = self.sel
        uses = [i for i, sg in enumerate(self.segs) if sg.kind == "clip" and sg.clip == ci]
        if uses:                                    # der Clip liegt in der Zeitleiste: nicht stillschweigend alles loeschen
            name = self.clips[ci].label
            if self.sel_seg in uses:
                ans = self.ask_ync("Clip entfernen", "„%s“ liegt %d× in der Zeitleiste.\n\n"
                                   "Ja:  Clip UND alle %d Segmente entfernen\n"
                                   "Nein:  nur das gewählte Segment entfernen (der Clip bleibt in der Liste)\n"
                                   "Abbrechen:  nichts tun\n\nStrg+Z macht es rückgängig." % (name, len(uses), len(uses)))
                if ans is None:
                    return
                if ans is False:
                    self.delete_seg()
                    return
            elif not self.ask_yn("Clip entfernen", "„%s“ liegt %d× in der Zeitleiste.\n\nClip und alle %d Segmente entfernen?\n"
                                 "(Ein einzelnes Segment entfernst du mit Entf, nachdem du es angeklickt hast. "
                                 "Strg+Z macht alles rückgängig.)" % (name, len(uses), len(uses))):
                return
        del self.clips[ci]
        self.segs = [sg for sg in self.segs if not (sg.kind == "clip" and sg.clip == ci)]   # seine Segmente entfallen mit
        for sg in self.segs:
            if sg.kind == "clip" and sg.clip > ci:
                sg.clip -= 1
        self.sel_seg = None
        self._load_seg_ui()
        self.sel = min(ci, len(self.clips) - 1) if self.clips else None
        self._refresh_list()
        self._layout_tiles()
        self._redraw_tl()
        self._load_opts()

    def _refresh_list(self):
        self.lst.delete(0, "end")
        for i, c in enumerate(self.clips):
            info = "%d Fr." % len(c.frames) if c.frames is not None else c.state
            uses = sum(1 for sg in self.segs if sg.kind == "clip" and sg.clip == i)
            self.lst.insert("end", "%02d %s%s  [%s]  ×%d" % (i + 1, c.label, "  ·  %s" % c.artist if c.artist else "", info, uses))
        if self.sel is not None:
            self.lst.selection_clear(0, "end")
            self.lst.selection_set(self.sel)

    def _on_list_select(self):
        s = self.lst.curselection()
        if s:
            self.sel_seg = None
            self._load_seg_ui()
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
            self.lbl_opt.configure(text=c.label)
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
            self.lbl_ana.configure(text="%s\n%s" % (c.label, c.state))
            self.mot.delete("all")
            return
        lp = a["loop"]
        self.lbl_ana.configure(text="%dx%d @ %.1f fps\nLoop: %d Frames = %.2f s (%s)\nKonfidenz: %d%% %s\nTreffer: %s\nAbstand: %s s" % (
            a["width"], a["height"], a["fps"], lp["length"], lp["seconds"],
            "wiederholt" if lp["mode"] == "periodic" else "von Hand: Frame %d-%d" % (lp["start"], lp["start"] + lp["length"] - 1) if lp["mode"] == "manual" else "ganzer Clip",
            round(lp["confidence"] * 100),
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

    # ---------------------------------------------------------------- Ton: Lautstaerke, Video-Ton, Mischung
    def _vol(self):
        try:
            return min(200.0, max(0.0, float(self.vol_var.get()))) / 100.0
        except (tk.TclError, ValueError):
            return 1.0

    def build_mix_array(self):
        """Tonspur des ganzen Projekts (float32 (n, 2)) - dieselbe Funktion wie im Export (compose.build_mix)."""
        dur = max(self.play_end(), 0.5)
        song = None
        if self.song_pcm is not None:
            o = int(self.offset() * cp.RATE)
            song = self.song_pcm[o:o + int(dur * cp.RATE) + 1].astype(np.float32) / 32767.0   # ab Schlag 1
        clips = [types.SimpleNamespace(path=c.path, ana=c.ana) for c in self.clips]
        return cp.build_mix(dur, song, self._vol(), 60.0 / self.bpm, self.segs, clips, self._aud_cache)

    def _audio_fingerprint(self):
        """Alles, was die Tonmischung beeinflusst - aendert es sich, muss die Mischung neu gebaut werden."""
        return (round(self._vol(), 3), round(self.offset(), 4), round(self.bpm, 3), id(self.song_pcm), round(self.play_end(), 3),
                tuple((s.clip, s.start, s.length, s.volume, s.fade_in, s.fade_out) for s in self.segs if s.kind == "clip" and s.audio))

    def _live_audio_check(self):
        """Waehrend der Wiedergabe: Hat sich die Mischung geaendert (z. B. Lautstaerke), den Ton neu ansetzen - ohne Pause/Play.

        Erst nach 0,15 s ohne weitere Aenderung, sonst wuerde der Ton beim Ziehen des Reglers ständig neu starten.
        """
        fp = self._audio_fingerprint()
        if fp == self._audio_fp:
            self._live_fp = None
            return
        now = time.perf_counter()
        if fp != self._live_fp:
            self._live_fp, self._live_t = fp, now
        elif now - self._live_t >= 0.15:
            self._live_fp = None
            self._start_audio(live=True)

    def _sync_audio(self, force=False):
        """Wiedergabe-Mischung neu bauen, wenn sich etwas Ton-relevantes geaendert hat (Lautstaerke, Segmente, BPM ...)."""
        fp = self._audio_fingerprint()
        if not force and fp == self._audio_fp:
            return
        self._audio_fp = fp
        if self.audio.available:
            has_sound = self.song_pcm is not None or any(s.kind == "clip" and s.audio for s in self.segs)
            self.audio.pcm = (np.clip(self.build_mix_array(), -1.0, 1.0) * 32767.0).astype(np.int16).tobytes() if has_sound else None

    # ---------------------------------------------------------------- Zeitleiste: Segmente (Clips, Text)
    def _clip_segs(self):
        return [(i, s) for i, s in enumerate(self.segs) if s.kind == "clip"]

    def _video_end(self, track=None):
        """Ende der Clips einer Spur (ohne Angabe: der aktiven Spur) in Beats."""
        tr = self.active_track if track is None else track
        return max([s.end for _, s in self._clip_segs() if s.track == tr], default=0.0)

    def track_count(self):
        used = max([s.track for _, s in self._clip_segs()], default=0) + 1
        return max(1, min(cp.TRACKS, max(self.n_tracks, used)))

    def _onsets_beats(self):
        """Bass-Hits des Liedes in Beats (Ausloeser 'Bass-Hit' der Effekte, Magnet)."""
        ts, _ = self.bass_times_tl()
        key = (id(ts), len(ts), round(self.bpm, 3))
        if self._onset_cache is None or self._onset_cache[0] != key:
            spb = 60.0 / self.bpm
            self._onset_cache = (key, [t / spb for t in ts])
        return self._onset_cache[1]

    def _in_sel(self, seg):
        return any(seg is o for o in self.sel_objs)

    def sel_indices(self):
        return [i for i, s in enumerate(self.segs) if self._in_sel(s)]

    def play_end(self):
        """Ende der Wiedergabe: letztes Segment (ohne Segmente: Liedende)."""
        e = max((s.end for s in self.segs), default=0.0) * 60.0 / self.bpm
        return max(e, self.credits_end()) if e > 0 else self.total_t()

    def add_segment(self, ci, start=None, length=SEG_DEFAULT_BEATS):
        """Clip aus der Bibliothek als Segment hinten an die Video-Spur haengen (oder an `start`)."""
        if not 0 <= ci < len(self.clips):
            return
        self.segs.append(cp.Seg(kind="clip", clip=ci, start=self._video_end() if start is None else start, length=length,
                                track=self.active_track))
        self._refresh_list()                                        # Nutzungszaehler (xN) in der Clip-Liste
        self.select_seg(len(self.segs) - 1)

    def add_selected_to_timeline(self):
        if self.sel is None:
            self.set_status("Zuerst einen Clip in der Liste wählen.", warn=True)
            return
        self.add_segment(self.sel)

    def add_text(self):
        """Text als eigenes Segment an der Abspielposition (auf den Beat gerastet)."""
        self.segs.append(cp.Seg(kind="text", start=float(round(self.pos * self.bpm / 60.0)), length=4.0, text="Text", size=9.0))
        self.select_seg(len(self.segs) - 1)
        self.s_text.focus_set()
        self.s_text.tag_add("sel", "1.0", "end-1c")

    def select_seg(self, i, toggle=False):
        """Segment waehlen. toggle=True (Strg+Klick): zur Mehrfachauswahl hinzufuegen bzw. daraus entfernen."""
        i = i if i is not None and 0 <= i < len(self.segs) else None
        if toggle and i is not None:
            seg = self.segs[i]
            if self._in_sel(seg):
                self.sel_objs = [o for o in self.sel_objs if o is not seg]
                last = self.sel_objs[-1] if self.sel_objs else None
                i = next((k for k, s in enumerate(self.segs) if s is last), None)
            else:
                self.sel_objs.append(seg)
        else:
            self.sel_objs = [self.segs[i]] if i is not None else []
        self.sel_seg = i
        if i is not None and self.rtab not in (None, "segment", "effekte"):
            self.show_right_tab("segment")
        seg = self.segs[self.sel_seg] if self.sel_seg is not None else None
        if seg is not None and seg.kind == "clip" and 0 <= seg.clip < len(self.clips) and self.sel != seg.clip:
            self.select(seg.clip)           # Rhythmus-Optionen des zugehoerigen Clips anzeigen
        self._load_seg_ui()
        self._redraw_tl()

    def add_track(self, d):
        """Sichtbare Videospuren um d aendern (1..4). Spuren mit Clips bleiben immer sichtbar."""
        used = max([sg.track for _, sg in self._clip_segs()], default=0) + 1
        new = max(used, min(cp.TRACKS, self.n_tracks + d)) if d > 0 else max(used, 1, self.n_tracks + d)
        if d < 0 and self.n_tracks + d < used:
            self.set_status("Die oberste Spur enthält noch Clips - zuerst verschieben oder löschen.", warn=True)
        self.n_tracks = new
        self.active_track = min(self.active_track, self.track_count() - 1)
        if d > 0:
            self.active_track = self.track_count() - 1
        self._redraw_tl()

    def _snap_beat(self, b):
        step = self._grid_step() * self.bpm / 60.0
        return round(b / step) * step if self.magnet_var.get() and step > 0 else b

    def set_loop_a(self):
        a = max(0.0, self._snap_beat(self.pos * self.bpm / 60.0))
        self.loop_a = a
        if self.loop_b is None or self.loop_b <= a + 0.25:
            self.loop_b = a + float(self.bar)
        self.loop_var.set(True)
        self._redraw_tl()

    def set_loop_b(self):
        b = self._snap_beat(self.pos * self.bpm / 60.0)
        self.loop_b = b
        if self.loop_a is None or self.loop_a >= b - 0.25:
            self.loop_a = max(0.0, b - float(self.bar))
        self.loop_var.set(True)
        self._redraw_tl()

    def loop_from_selection(self):
        sel = [sg for sg in self.segs if self._in_sel(sg)]
        if not sel:
            self.set_status("Zuerst Segment(e) wählen.", warn=True)
            return
        self.loop_a, self.loop_b = min(sg.start for sg in sel), max(sg.end for sg in sel)
        self.loop_var.set(True)
        self._redraw_tl()

    def toggle_loop(self):
        self.loop_var.set(not self.loop_var.get())
        self._on_loop()

    def _on_loop(self):
        if self.loop_var.get() and (self.loop_a is None or self.loop_b is None or self.loop_b <= self.loop_a):
            self.loop_var.set(False)
            self.set_status("Erst den Bereich festlegen: Umschalt+Ziehen in der Zeitleiste, oder A/B-Tasten (I/O).", warn=True)
        self._redraw_tl()

    def select_all(self):
        self.sel_objs = list(self.segs)
        self.sel_seg = len(self.segs) - 1 if self.segs else None
        self._load_seg_ui()
        self._redraw_tl()

    def delete_seg(self, ripple=False):
        """Segment(e) loeschen. ripple=True: die folgenden Clip-Segmente der Spur rutschen nach vorn (nur bei einem Segment)."""
        i = self.sel_seg
        if i is None or i >= len(self.segs):
            return
        multi = [s for s in self.segs if self._in_sel(s)]
        if len(multi) > 1:
            self.segs = [s for s in self.segs if not self._in_sel(s)]
            self._refresh_list()
            self.select_seg(None)
            self._refresh_preview(force=True)
            self.set_status("%d Segmente gelöscht." % len(multi))
            return
        gone = self.segs[i]
        del self.segs[i]
        if ripple and gone.kind == "clip":
            for sg in self.segs:
                if sg.kind == "clip" and sg.track == gone.track and sg.start >= gone.end - 1e-9:
                    sg.start = max(0.0, sg.start - gone.length)
        self._refresh_list()
        self.select_seg(None)
        self._refresh_preview(force=True)

    def split_seg(self):
        """Segment an der Abspielposition teilen (auf das Raster gerastet)."""
        i = self.sel_seg
        if i is None:
            self.set_status("Zum Teilen zuerst ein Segment wählen.", warn=True)
            return
        seg = self.segs[i]
        b = self.pos * self.bpm / 60.0
        step = self._grid_step() * self.bpm / 60.0
        if self.magnet_var.get() and step > 0:
            b = round(b / step) * step
        if not seg.start + 0.125 <= b <= seg.end - 0.125:
            self.set_status("Die Abspielposition liegt nicht im gewählten Segment.", warn=True)
            return
        second = cp.Seg.from_dict(seg.to_dict())
        second.start, second.length, second.trans, second.fade_in = b, seg.end - b, "none", 0.0
        seg.length, seg.fade_out = b - seg.start, 0.0
        self.segs.insert(i + 1, second)
        self._refresh_list()
        self.select_seg(i + 1)
        self._refresh_preview(force=True)

    def duplicate_seg(self):
        i = self.sel_seg
        if i is None:
            return
        multi = [s for s in self.segs if self._in_sel(s)]
        if len(multi) > 1:                                          # Gruppe direkt hinter sich selbst kopieren
            lo, hi = min(s.start for s in multi), max(s.end for s in multi)
            copies = []
            for s in multi:
                n = cp.Seg.from_dict(s.to_dict())
                n.start = s.start + (hi - lo)
                copies.append(n)
            self.segs.extend(copies)
            self._refresh_list()
            self.sel_objs, self.sel_seg = list(copies), len(self.segs) - 1
            self._load_seg_ui()
            self._redraw_tl()
            self._refresh_preview(force=True)
            self.set_status("%d Segmente dupliziert." % len(copies))
            return
        seg = self.segs[i]
        new = cp.Seg.from_dict(seg.to_dict())
        new.start = self._video_end(seg.track) if seg.kind == "clip" else seg.end
        new.trans = "none"
        self.segs.append(new)
        self._refresh_list()
        self.select_seg(len(self.segs) - 1)
        self._refresh_preview(force=True)

    def pack_video(self):
        """Aneinanderreihen: Luecken in der Video-Spur schliessen (Reihenfolge bleibt)."""
        for tr in range(cp.TRACKS):
            order = sorted((s for _, s in self._clip_segs() if s.track == tr), key=lambda s: s.start)
            if not order:
                continue
            t = order[0].start
            for s in order:
                s.start = t
                t += s.length
        self._load_seg_ui()
        self._redraw_tl()
        self._refresh_preview(force=True)
        self.set_status("Segmente aneinandergereiht.")

    def move_seg_order(self, d):
        """Reihenfolge in der Video-Spur: Segment mit dem Nachbarn tauschen (Luecke bleibt erhalten)."""
        i = self.sel_seg
        if i is None or self.segs[i].kind != "clip":
            return
        seg = self.segs[i]
        order = sorted((s for _, s in self._clip_segs() if s.track == seg.track), key=lambda s: s.start)
        k = order.index(seg)
        if not 0 <= k + d < len(order):
            return
        a, b = (order[k + d], seg) if d < 0 else (seg, order[k + d])     # a liegt vor b
        gap = b.start - a.end
        start = a.start
        b.start = start
        a.start = start + b.length + max(0.0, gap)
        self._load_seg_ui()
        self._redraw_tl()
        self._refresh_preview(force=True)

    # ---- Segment-Bereich (rechts)
    def _build_seg_panel(self, right):
        p, f = self._panel(right, "04 Segment")
        p.pack(fill="x", pady=(0, 8))
        self.lbl_seg = self._label(f, "", dim=False, wraplength=270)
        self.lbl_seg.pack(fill="x")
        body = self.seg_body = tk.Frame(f, bg=C["raised"])
        g = self.seg_grid = tk.Frame(body, bg=C["raised"])
        g.pack(fill="x", pady=(6, 0))
        self._label(g, "Start (Beats)").grid(row=0, column=0, sticky="w", pady=3)
        self._spin(g, self.s_start, 0, 100000, 0.25, width=8, cmd=self._apply_seg, fmt="%.2f").grid(row=0, column=1, padx=6)
        self._label(g, "Länge (Beats)").grid(row=1, column=0, sticky="w", pady=3)
        self._spin(g, self.s_len, 0.125, 100000, 0.25, width=8, cmd=self._apply_seg, fmt="%.2f").grid(row=1, column=1, padx=6)

        cf = self.seg_clip_f = tk.Frame(body, bg=C["raised"])
        gc = self.seg_gc = tk.Frame(cf, bg=C["raised"])
        gc.pack(fill="x")
        self._label(gc, "Anpassung").grid(row=0, column=0, sticky="w", pady=3)
        self._combo(gc, self.s_fit, list(FIT_BY_LABEL), width=30, on_select=self._apply_seg).grid(row=0, column=1, padx=6, sticky="w")
        gb = self.seg_fitbg_f = tk.Frame(cf, bg=C["raised"])           # Hintergrund-Optionen (nur bei Einpassen + Hintergrund)
        self.fitbg_rows = {}
        r = tk.Frame(gb, bg=C["raised"])
        self._label(r, "Hintergrund weich %").pack(side="left")
        self._spin(r, self.s_bgblur, 0, 100, 5, width=6, cmd=self._apply_seg, fmt="%.0f").pack(side="left", padx=6)
        self.fitbg_rows["blur"] = r
        r = tk.Frame(gb, bg=C["raised"])
        self._label(r, "Hintergrund dunkler %").pack(side="left")
        self._spin(r, self.s_bgdim, 0, 100, 5, width=6, cmd=self._apply_seg, fmt="%.0f").pack(side="left", padx=6)
        self.fitbg_rows["dim"] = r
        r = tk.Frame(gb, bg=C["raised"])
        self._label(r, "Hintergrundfarbe").pack(side="left")
        be = tk.Entry(r, textvariable=self.s_bgcolor, width=8, bg=C["field"], fg=C["text"], insertbackground=C["cyan"], relief="flat", highlightthickness=1,
                      highlightbackground=C["line2"], highlightcolor=C["cyan"], font=self.f_small)
        be.pack(side="left", padx=6)
        be.bind("<Return>", lambda e: self._apply_seg())
        be.bind("<FocusOut>", lambda e: self._apply_seg())
        self._btn(r, "...", self._pick_bg_color, w=34, bg=C["raised"]).pack(side="left")
        self.fitbg_rows["color"] = r
        self._label(gc, "Einblenden (Beats)").grid(row=1, column=0, sticky="w", pady=3)
        self._spin(gc, self.s_fin, 0, 64, 0.25, width=6, cmd=self._apply_seg, fmt="%.2f").grid(row=1, column=1, padx=6, sticky="w")
        self._label(gc, "Ausblenden (Beats)").grid(row=2, column=0, sticky="w", pady=3)
        self._spin(gc, self.s_fout, 0, 64, 0.25, width=6, cmd=self._apply_seg, fmt="%.2f").grid(row=2, column=1, padx=6, sticky="w")
        self._label(gc, "Übergang davor").grid(row=3, column=0, sticky="w", pady=3)
        self._combo(gc, self.s_trans, list(TRANS_BY_LABEL), width=18, on_select=self._apply_seg).grid(row=3, column=1, padx=6, sticky="w")
        self._label(gc, "Dauer (Beats)").grid(row=4, column=0, sticky="w", pady=3)
        self._spin(gc, self.s_tbeats, 0.25, 64, 0.25, width=6, cmd=self._apply_seg, fmt="%.2f").grid(row=4, column=1, padx=6, sticky="w")
        self._check(cf, "Loop startet am Segmentanfang", self.s_restart, self._apply_seg).pack(fill="x", pady=(4, 0))
        self.chk_vaud = self._check(cf, "Ton des Videos mitspielen", self.s_audio, self._apply_seg)
        self.chk_vaud.pack(fill="x", pady=(2, 0))
        gv = tk.Frame(cf, bg=C["raised"])
        gv.pack(fill="x")
        self._label(gv, "Video-Lautstärke %").grid(row=0, column=0, sticky="w", pady=3)
        self.spin_vvol = self._spin(gv, self.s_vol, 0, 200, 5, width=6, cmd=self._apply_seg, fmt="%.0f")
        self.spin_vvol.grid(row=0, column=1, padx=6, sticky="w")
        self.lbl_vaud = self._label(cf, "", wraplength=270)
        self.lbl_vaud.pack(fill="x")
        gtr = self.seg_track_f = tk.Frame(cf, bg=C["raised"])
        gtr.pack(fill="x", pady=(6, 0))
        self._label(gtr, "Videospur").grid(row=0, column=0, sticky="w", pady=3)
        self._combo(gtr, self.s_track, TRACK_LABELS, width=18, on_select=self._apply_seg).grid(row=0, column=1, padx=6, sticky="w")
        lay = self.seg_layer_f = tk.Frame(cf, bg=C["raised"])
        self._label(lay, "Deckkraft %").grid(row=0, column=0, sticky="w", pady=3)
        self._spin(lay, self.s_opac, 0, 100, 5, width=6, cmd=self._apply_seg, fmt="%.0f").grid(row=0, column=1, padx=6, sticky="w")
        self._label(lay, "Mischmodus").grid(row=1, column=0, sticky="w", pady=3)
        self._combo(lay, self.s_blend, list(BLEND_BY_LABEL), width=16, on_select=self._apply_seg).grid(row=1, column=1, padx=6, sticky="w")
        self._label(lay, "Größe %").grid(row=2, column=0, sticky="w", pady=3)
        self._spin(lay, self.s_scale, 10, 100, 5, width=6, cmd=self._apply_seg, fmt="%.0f").grid(row=2, column=1, padx=6, sticky="w")
        self._label(lay, "Mitte X % / Y %").grid(row=3, column=0, sticky="w", pady=3)
        xy = tk.Frame(lay, bg=C["raised"])
        xy.grid(row=3, column=1, padx=6, sticky="w")
        self._spin(xy, self.s_px, 0, 100, 5, width=5, cmd=self._apply_seg, fmt="%.0f").pack(side="left")
        self._spin(xy, self.s_py, 0, 100, 5, width=5, cmd=self._apply_seg, fmt="%.0f").pack(side="left", padx=(4, 0))
        self._label(lay, "Bild-in-Bild: Größe unter 100 % - im Programmfenster mit der Maus verschieben.", wraplength=270).grid(
            row=4, column=0, columnspan=2, sticky="w")

        tf = self.seg_text_f = tk.Frame(body, bg=C["raised"])
        self._label(tf, "Text").pack(fill="x")
        self.s_text = tk.Text(tf, height=3, width=28, wrap="word", font=self.f_mono, bg=C["field"], fg=C["text"],
                              insertbackground=C["cyan"], relief="flat", highlightthickness=1,
                              highlightbackground=C["line2"], highlightcolor=C["cyan"])
        self.s_text.pack(fill="x", pady=(2, 4))
        self.s_text.bind("<KeyRelease>", lambda e: self._apply_seg())
        gt = tk.Frame(tf, bg=C["raised"])
        gt.pack(fill="x")
        self._label(gt, "Größe (% Bildhöhe)").grid(row=0, column=0, sticky="w", pady=3)
        self._spin(gt, self.s_size, 1, 50, 0.5, width=6, cmd=self._apply_seg, fmt="%.1f").grid(row=0, column=1, padx=6, sticky="w")
        self._label(gt, "Farbe").grid(row=1, column=0, sticky="w", pady=3)
        cfr = tk.Frame(gt, bg=C["raised"])
        cfr.grid(row=1, column=1, padx=6, sticky="w")
        ce = tk.Entry(cfr, textvariable=self.s_color, width=8, bg=C["field"], fg=C["text"], insertbackground=C["cyan"],
                      relief="flat", highlightthickness=1, highlightbackground=C["line2"], highlightcolor=C["cyan"], font=self.f_small)
        ce.pack(side="left")
        ce.bind("<Return>", lambda e: self._apply_seg())
        ce.bind("<FocusOut>", lambda e: self._apply_seg())
        self._btn(cfr, "...", self._pick_color, w=34, bg=C["raised"]).pack(side="left", padx=(4, 0))
        self._label(gt, "Position").grid(row=2, column=0, sticky="w", pady=3)
        self._combo(gt, self.s_pos, list(POS_BY_LABEL), width=10, on_select=self._apply_seg).grid(row=2, column=1, padx=6, sticky="w")
        self._label(gt, "Schrift").grid(row=3, column=0, sticky="w", pady=3)
        self._combo(gt, self.s_font, list(FONT_BY_LABEL), width=10, on_select=self._apply_seg).grid(row=3, column=1, padx=6, sticky="w")
        self._label(gt, "Einblenden").grid(row=4, column=0, sticky="w", pady=3)
        self._combo(gt, self.s_ain, list(AIN_BY_LABEL), width=14, on_select=self._apply_seg).grid(row=4, column=1, padx=6, sticky="w")
        self._label(gt, "Ausblenden").grid(row=5, column=0, sticky="w", pady=3)
        self._combo(gt, self.s_aout, list(AOUT_BY_LABEL), width=14, on_select=self._apply_seg).grid(row=5, column=1, padx=6, sticky="w")
        self._label(gt, "Animation (Beats)").grid(row=6, column=0, sticky="w", pady=3)
        self._spin(gt, self.s_abeats, 0.125, 16, 0.25, width=6, cmd=self._apply_seg, fmt="%.2f").grid(row=6, column=1, padx=6, sticky="w")
        self._btn(gt, "Position zurücksetzen", self._text_pos_reset, w=170, bg=C["raised"]).grid(row=7, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.lbl_tpos = self._label(gt, "", wraplength=270)
        self.lbl_tpos.grid(row=8, column=0, columnspan=2, sticky="w")
        self._check(tf, "Dunkle Box hinter dem Text", self.s_box, self._apply_seg).pack(fill="x", pady=(4, 0))

        mf = self.seg_multi_f = tk.Frame(body, bg=C["raised"])
        self._label(mf, "Gemeinsam ändern (Strg+Klick wählt mehrere, Strg+A alle, Strg+Rahmen ziehen):", wraplength=270).pack(fill="x", pady=(6, 2))
        rm = tk.Frame(mf, bg=C["raised"])
        rm.pack(fill="x", pady=(2, 0))
        self._combo(rm, self.m_pack, list(fxm.PACKS), width=14).pack(side="left")
        self._btn(rm, "Effekte setzen", lambda: self._fx_pack_apply(self.m_pack.get(), True), w=120, bg=C["raised"]).pack(side="left", padx=(6, 0))
        rm2 = tk.Frame(mf, bg=C["raised"])
        rm2.pack(fill="x", pady=(4, 0))
        self._combo(rm2, self.m_trans, list(TRANS_BY_LABEL), width=14).pack(side="left")
        self._btn(rm2, "Übergang setzen", self._multi_trans, w=130, bg=C["raised"]).pack(side="left", padx=(6, 0))
        self._btn(mf, "Alle Effekte der Auswahl entfernen", lambda: self._fx_pack_apply(None, True), w=250, bg=C["raised"]).pack(anchor="w", pady=(4, 0))
        acts = self.seg_acts = tk.Frame(body, bg=C["raised"])
        r1 = tk.Frame(acts, bg=C["raised"])
        r1.pack(fill="x", pady=(8, 0))
        for text, cmd in (("Teilen", self.split_seg), ("Duplizieren", self.duplicate_seg), ("Löschen", self.delete_seg)):
            self._btn(r1, text, cmd, w=86, bg=C["raised"]).pack(side="left", padx=(0, 4))
        self._btn(acts, "Löschen + Lücke schließen", lambda: self.delete_seg(ripple=True), w=190, bg=C["raised"]).pack(anchor="w", pady=(4, 0))
        self.seg_order = tk.Frame(acts, bg=C["raised"])
        self._btn(self.seg_order, "◀ Reihenfolge", lambda: self.move_seg_order(-1), w=120, bg=C["raised"]).pack(side="left", padx=(0, 4))
        self._btn(self.seg_order, "Reihenfolge ▶", lambda: self.move_seg_order(1), w=120, bg=C["raised"]).pack(side="left")
        acts.pack(fill="x")
        self._load_seg_ui()

    def _update_fitbg_ui(self, fit):
        """Hintergrund-Optionen nur zeigen, wenn die Anpassung einen Hintergrund hat (unscharf / gespiegelt / Kacheln / Farbe)."""
        for w in (self.seg_fitbg_f, *self.fitbg_rows.values()):
            w.pack_forget()
        if fit not in cp.FIT_BG:
            return
        self.seg_fitbg_f.pack(fill="x", after=self.seg_gc, pady=(2, 4))
        if fit == "color":
            self.fitbg_rows["color"].pack(fill="x", pady=2)
        else:
            self.fitbg_rows["blur"].pack(fill="x", pady=2)
            self.fitbg_rows["dim"].pack(fill="x", pady=2)

    def _pick_bg_color(self):
        from tkinter import colorchooser
        rgb, hexv = colorchooser.askcolor(color=self.s_bgcolor.get(), title="Hintergrundfarbe")
        if hexv:
            self.s_bgcolor.set(hexv)
            self._apply_seg()

    def _pick_color(self):
        from tkinter import colorchooser
        rgb, hexv = colorchooser.askcolor(color=self.s_color.get(), title="Textfarbe")
        if hexv:
            self.s_color.set(hexv)
            self._apply_seg()

    def _load_seg_ui(self):
        """Werte des gewaehlten Segments in den Segment-Bereich laden und passende Felder zeigen."""
        i = self.sel_seg
        self.s_lock = True
        try:
            self.seg_clip_f.pack_forget()
            self.seg_text_f.pack_forget()
            self.seg_order.pack_forget()
            self.seg_multi_f.pack_forget()
            multi = [sg for sg in self.segs if self._in_sel(sg)]
            if len(multi) > 1 and i is not None and i < len(self.segs):
                self.seg_body.pack(fill="x")
                self.seg_grid.pack_forget()
                self.lbl_seg.configure(text="%d Segmente gewählt  (verschieben: Ziehen · Entf = alle löschen · Strg+D = duplizieren)" % len(multi))
                self.seg_multi_f.pack(fill="x", before=self.seg_acts)
                return
            if i is None or i >= len(self.segs):
                self.seg_body.pack_forget()
                self.lbl_seg.configure(text="Kein Segment gewählt. Ein Segment in der Zeitleiste anklicken - oder mit „Text +“ "
                                            "einen Text anlegen. Clips liegen nach dem Hinzufügen hinten in der Video-Spur.")
                return
            seg = self.segs[i]
            self.seg_body.pack(fill="x")
            self.seg_grid.pack_forget()
            self.seg_grid.pack(fill="x", pady=(6, 0), before=self.seg_acts)
            self.s_start.set(round(seg.start, 3))
            self.s_len.set(round(seg.length, 3))
            if seg.kind == "clip":
                name = self.clips[seg.clip].label if 0 <= seg.clip < len(self.clips) else "?"
                self.lbl_seg.configure(text="Clip-Segment: %s" % name)
                self.s_fit.set(cp.FITS[seg.fit])
                self.s_bgblur.set(round(seg.bg_blur * 100))
                self.s_bgdim.set(round(seg.bg_dim * 100))
                self.s_bgcolor.set(seg.bg_color)
                self._update_fitbg_ui(seg.fit)
                self.s_fin.set(seg.fade_in)
                self.s_fout.set(seg.fade_out)
                self.s_trans.set(cp.TRANSITIONS[seg.trans])
                self.s_tbeats.set(seg.trans_beats)
                self.s_restart.set(seg.restart)
                ana = self.clips[seg.clip].ana if 0 <= seg.clip < len(self.clips) else None
                has = bool(ana and ana.get("has_audio"))
                self.s_audio.set(seg.audio and has)
                self.s_vol.set(round(seg.volume * 100))
                self.chk_vaud.configure(state="normal" if has else "disabled")
                self.spin_vvol.configure(state="normal" if has else "disabled")
                self.lbl_vaud.configure(text="" if has else "Diese Quelle hat keinen Ton (GIFs haben nie Ton).")
                self.s_track.set(TRACK_LABELS[seg.track])
                self.s_opac.set(round(seg.opacity * 100))
                self.s_blend.set(cp.BLENDS[seg.blend])
                self.s_scale.set(round(seg.scale * 100))
                self.s_px.set(round(seg.px * 100))
                self.s_py.set(round(seg.py * 100))
                self.seg_layer_f.pack_forget()
                if seg.track > 0:
                    self.seg_layer_f.pack(fill="x", after=self.seg_track_f)
                self.seg_clip_f.pack(fill="x", before=self.seg_acts)
                self.seg_order.pack(fill="x", pady=(4, 0))
                self.fx_seg.refresh(0)
            else:
                self.lbl_seg.configure(text="Text-Segment")
                self.s_text.delete("1.0", "end")
                self.s_text.insert("1.0", seg.text)
                self.s_size.set(seg.size)
                self.s_color.set(seg.color)
                self.s_box.set(seg.box)
                self.s_pos.set(cp.TEXT_POS[seg.pos])
                self.s_font.set(cp.TEXT_FONT[seg.font])
                self.s_ain.set(cp.TEXT_IN[seg.anim_in])
                self.s_aout.set(cp.TEXT_OUT[seg.anim_out])
                self.s_abeats.set(seg.anim_beats)
                self.lbl_tpos.configure(text="Text im Programmfenster mit der Maus verschieben." if seg.tx < 0 else
                                        "Eigene Position: X %d %%, Y %d %%" % (round(seg.tx * 100), round(seg.ty * 100)))
                self.seg_text_f.pack(fill="x", before=self.seg_acts)
        finally:
            self.s_lock = False

    def _apply_seg(self):
        i = self.sel_seg
        if self.s_lock or i is None or i >= len(self.segs):
            return
        seg = self.segs[i]
        num = lambda v, lo, hi: min(hi, max(lo, float(v.get())))     # noqa: E731
        reload_ui = False
        try:
            seg.start, seg.length = num(self.s_start, 0.0, 100000.0), num(self.s_len, 0.125, 100000.0)
            if seg.kind == "clip":
                fit_before = seg.fit
                seg.fit = FIT_BY_LABEL.get(self.s_fit.get(), seg.fit)
                seg.bg_blur, seg.bg_dim = num(self.s_bgblur, 0.0, 100.0) / 100.0, num(self.s_bgdim, 0.0, 100.0) / 100.0
                bgc = self.s_bgcolor.get().strip()
                if len(bgc) == 7 and bgc.startswith("#"):
                    seg.bg_color = bgc
                if seg.fit != fit_before:
                    reload_ui = True
                seg.fade_in, seg.fade_out = num(self.s_fin, 0.0, 64.0), num(self.s_fout, 0.0, 64.0)
                seg.trans = TRANS_BY_LABEL.get(self.s_trans.get(), seg.trans)
                seg.trans_beats = num(self.s_tbeats, 0.25, 64.0)
                seg.restart = bool(self.s_restart.get())
                ana = self.clips[seg.clip].ana if 0 <= seg.clip < len(self.clips) else None
                seg.audio = bool(self.s_audio.get()) and bool(ana and ana.get("has_audio"))
                seg.volume = num(self.s_vol, 0.0, 200.0) / 100.0
                tr = TRACK_BY_LABEL.get(self.s_track.get(), seg.track)
                if tr != seg.track:
                    seg.track = self.active_track = tr
                    seg.start = self._free_start(tr, seg.start, seg.length, seg)
                    reload_ui = True
                seg.opacity = num(self.s_opac, 0.0, 100.0) / 100.0
                seg.blend = BLEND_BY_LABEL.get(self.s_blend.get(), seg.blend)
                seg.scale = num(self.s_scale, 10.0, 100.0) / 100.0
                seg.px, seg.py = num(self.s_px, 0.0, 100.0) / 100.0, num(self.s_py, 0.0, 100.0) / 100.0
            else:
                seg.text = self.s_text.get("1.0", "end-1c")[:500]
                seg.size = num(self.s_size, 1.0, 50.0)
                col = self.s_color.get().strip()
                if len(col) == 7 and col.startswith("#"):
                    seg.color = col
                seg.box = bool(self.s_box.get())
                seg.pos = POS_BY_LABEL.get(self.s_pos.get(), seg.pos)
                seg.font = FONT_BY_LABEL.get(self.s_font.get(), seg.font)
                seg.anim_in = AIN_BY_LABEL.get(self.s_ain.get(), seg.anim_in)
                seg.anim_out = AOUT_BY_LABEL.get(self.s_aout.get(), seg.anim_out)
                seg.anim_beats = num(self.s_abeats, 0.125, 16.0)
        except (tk.TclError, ValueError):
            return                                          # halb getippte Zahl: spaeter erneut
        if reload_ui:
            self._load_seg_ui()
        self._redraw_tl()
        self._refresh_preview(force=True)

    # ---- Effekte, Mehrfachauswahl, Textposition
    def _cur_clip_seg(self):
        i = self.sel_seg
        seg = self.segs[i] if i is not None and 0 <= i < len(self.segs) else None
        return seg if seg is not None and seg.kind == "clip" else None

    def _seg_fx_list(self, create=False):
        seg = self._cur_clip_seg()
        return seg.fx if seg is not None else None

    def _fx_changed(self):
        self._redraw_tl()
        self._refresh_preview(force=True)

    def _refresh_fx_list(self, select=None):
        self.fx_seg.refresh(select)

    def _on_fx_select(self):
        self.fx_seg.on_select()

    def _fx_edit(self):
        self.fx_seg.edit()

    def _fx_add(self):
        self.fx_seg.add()

    def _fx_remove(self):
        self.fx_seg.remove()

    def _fx_clear(self):
        self.fx_seg.clear()

    def _fx_pack_apply(self, name, to_selection):
        """Effekt-Paket (name; None = alle Effekte entfernen) auf das Segment bzw. die ganze Auswahl anwenden."""
        if to_selection:
            targets = [sg for sg in self.segs if self._in_sel(sg) and sg.kind == "clip"]
        else:
            seg = self._cur_clip_seg()
            targets = [seg] if seg else []
        if not targets:
            self.set_status("Kein Clip-Segment gewählt.", warn=True)
            return
        for sg in targets:
            sg.fx = fxm.pack_fx(name) if name else []
        self.fx_seg.refresh(0)
        self._fx_changed()
        self.set_status("%s auf %d Segment(e) angewendet." % ("Effekt-Paket „%s“" % name if name else "Effekte entfernt", len(targets)))

    # ---- Spur-Effekte (ganze Spur bzw. Gesamtbild)
    @staticmethod
    def _tfx_from(d):
        """Spur-Effekte aus einem (evtl. fremden) Dict uebernehmen: nur gueltige Spuren, bereinigte Effekte."""
        out = {}
        if isinstance(d, dict):
            for k, v in d.items():
                key = "master" if k == "master" else (int(k) if str(k).isdigit() and 0 <= int(k) < cp.TRACKS else None)
                lst = fxm.clean_fx(v)
                if key is not None and lst:
                    out[key] = lst
        return out

    def _tfx_key(self):
        v = self.tfx_target.get()
        return "master" if v == MASTER_LABEL else TRACK_LABELS.index(v) if v in TRACK_LABELS else "master"

    def _track_fx_list(self, create=False):
        key = self._tfx_key()
        if create:
            return self.track_fx.setdefault(key, [])
        return self.track_fx.get(key)

    def _track_fx_changed(self):
        self.track_fx = {k: v for k, v in self.track_fx.items() if v}          # leere Listen entfernen
        self._redraw_tl()
        self._refresh_preview(force=True)

    def _on_tfx_target(self):
        self.fx_track.refresh(0)

    def set_track_fx_target(self, key):
        self.tfx_target.set(MASTER_LABEL if key == "master" else TRACK_LABELS[key])
        self._on_tfx_target()

    def _multi_trans(self):
        kind = TRANS_BY_LABEL.get(self.m_trans.get(), "fade")
        n = 0
        for sg in self.segs:
            if self._in_sel(sg) and sg.kind == "clip":
                sg.trans, n = kind, n + 1
        self._redraw_tl()
        self._refresh_preview(force=True)
        self.set_status("Übergang auf %d Segment(e) gesetzt (wirkt nur zwischen direkt aneinander liegenden Segmenten)." % n)

    def _text_pos_reset(self):
        i = self.sel_seg
        if i is not None and self.segs[i].kind == "text":
            self.segs[i].tx = self.segs[i].ty = -1.0
            self._load_seg_ui()
            self._refresh_preview(force=True)

    # ---------------------------------------------------------------- Vorschau: Programm (fertiges Bild) und Clips
    def _on_view(self):
        self._layout_tiles()

    def _on_canvas(self):
        self._layout_tiles()

    def _layout_tiles(self):
        if self.view_var.get() == "Programm":
            self._layout_program()
        else:
            self.prog = None
            self._layout_clip_tiles()

    def _layout_program(self):
        c = self.pv
        c.delete("all")
        self.tiles, self.prog = {}, None
        W, H = c.winfo_width(), c.winfo_height()
        if W < 50 or H < 50:
            return
        x, y, w, h = 2, 2, W - 4, H - 4
        aspect = self.aspect_var.get() if self.aspect_var.get() in cp.CANVAS_ASPECTS else "16:9"
        cw, ch = cp.canvas_size(aspect, 360)
        sc = min((w - 24) / cw, (h - 40) / ch)
        pw, ph = max(32, int(cw * sc) // 2 * 2), max(18, int(ch * sc) // 2 * 2)
        self.pv_size = (pw, ph)
        self.provider.set_size(self.pv_size)
        ex, ey = cp.canvas_size(aspect, cp.RESOLUTIONS.get(self.res_var.get(), 720))
        c.create_rectangle(x, y, x + w, y + h, outline=C["line"], width=1, fill=C["bg"])
        cx, cy = x + w / 2, y + (h - 22) / 2
        img = c.create_image(cx, cy, anchor="center")
        c.create_rectangle(cx - pw / 2 - 1, cy - ph / 2 - 1, cx + pw / 2 + 1, cy + ph / 2 + 1, outline=C["line2"], width=1)
        c.create_text(cx, y + h - 12, fill=C["dim"], font=self.f_small, text="%s  ·  %d×%d  ·  %s fps" % (aspect, ex, ey, self.fps_var.get()))
        hud = c.create_text(cx - pw / 2 + 10, cy - ph / 2 + 14, anchor="w", fill=C["cyan"], font=self.f_small, text="", state="hidden")
        self.prog = dict(img=img, hud=hud, photo=None)
        self._pv_key = None
        self._refresh_program(force=True)

    def _render_program(self, t, size=None):
        comp = cp.Composer(self.segs, self.bpm, size or self.pv_size, self.provider, self._fade(),
                           onsets=self._onsets_beats(), bar_beats=self.bar, track_fx=self.track_fx,
                           credits=self.credits_obj(size or self.pv_size))
        comp._text_cache = self._text_cache             # Text-Bitmaps ueber Frames hinweg behalten
        return comp.render(t)

    def _refresh_program(self, force=False):
        pr = self.prog
        if pr is None:
            return
        now = time.perf_counter()
        key = (round(self.pos, 4), self.playing)
        if not force:
            if self.playing and now - self._pv_t < 0.024:
                return                                  # hoechstens ~40 Bilder/s berechnen
            if not self.playing and self._pv_key == key:
                return
        self._pv_key, self._pv_t = key, now
        img = self._render_program(self.pos)
        pw, ph = self.pv_size
        pr["photo"] = tk.PhotoImage(data=b"P6 %d %d 255\n" % (pw, ph) + np.ascontiguousarray(img).tobytes(), format="PPM")
        self.pv.itemconfigure(pr["img"], image=pr["photo"])
        bi = int(max(0.0, self.pos * self.bpm / 60.0))
        self.pv.itemconfigure(pr["hud"], text="T+%s  TAKT %d.%d" % (fmt_time(self.pos), bi // self.bar + 1, bi % self.bar + 1))

    def _refresh_preview(self, force=False):
        if self.view_var.get() == "Programm":
            self._refresh_program(force)
        else:
            self._refresh_clip_tiles(force)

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
            pcm = None
            if not keep_audio:
                f32 = cp.decode_pcm(path, 0.0, 600)                       # max. 10 Minuten
                pcm = (np.clip(f32, -1.0, 1.0) * 32767.0).astype(np.int16)
            return est, dur, wv, bf, pcm

        def done(res):
            self._song_busy = False
            self.btn_song.set_enabled(True)
            if gen != self._song_gen:
                return              # inzwischen anderes Lied/Projekt geladen
            kind, p = res
            if kind == "err":
                self.set_status("Lied: %s" % p, warn=True)
                return
            est, dur, wv, bf, pcm = p
            if not keep_audio:
                self.stop()
                self.song_pcm = pcm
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
            self._sync_audio(force=True)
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
        if self.pos >= self.play_end() - 0.05:
            self.pos = 0.0
        if self.loop_var.get() and self.loop_a is not None and self.loop_b is not None:
            spb = 60.0 / self.bpm
            if not self.loop_a * spb <= self.pos < self.loop_b * spb:
                self.pos = self.loop_a * spb
        self.playing = True
        self.btn_play.set_text("Pause")
        self._start_audio()

    def _start_audio(self, live=False):
        """Ton starten. live=True: Wiedergabe laeuft schon - Mischung neu bauen und an der aktuellen Stelle neu ansetzen.
        Die Bild-Uhr (clock0) laeuft dabei unveraendert weiter."""
        if live:
            self._sync_audio()
            ok = self.audio.play(time.perf_counter() - self.clock0, ahead=self.audio.last_prepare)
        else:
            self.audio.stop()
            self._sync_audio()
            ok = self.audio.play(self.pos)
        if not ok and self.audio.failed and not getattr(self, "_warned_audio", False):
            self._warned_audio = True
            self.set_status("Kein Ton: %s - Vorschau läuft ohne Ton weiter." % self.audio.failed, warn=True)
        if not live:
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
            if self.loop_var.get() and self.loop_a is not None and self.loop_b is not None and self.loop_b > self.loop_a \
                    and self.pos >= self.loop_b * 60.0 / self.bpm:
                self.pos = self.loop_a * 60.0 / self.bpm                    # Schleife: zurueck an den Anfang von A
                self._start_audio()
            elif self.pos >= self.play_end():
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
        if self.playing and self._tick_n % 5 == 0:
            self._live_audio_check()
        if self._tick_n % 6 == 0:
            self._undo_tick()
        if self._tick_n % 30 == 0:
            self._housekeeping()
        self.root.after(16, self._tick)

    # ---------------------------------------------------------------- Vorschau
    def _tile_grid(self, n, W, H):
        cols = 1 if n <= 1 else 2 if n <= 4 else 3
        rows = max(1, math.ceil(n / cols))
        tw, th = W / cols, H / rows
        return [(int((i % cols) * tw) + 4, int((i // cols) * th) + 4, int(tw) - 8, int(th) - 8) for i in range(n)]

    def _layout_clip_tiles(self):
        c = self.pv
        c.delete("all")
        self.tiles = {}
        W, H = c.winfo_width(), c.winfo_height()
        if W < 50 or H < 50:
            return
        if not self.clips:
            c.create_text(W / 2, H / 2 - 12, text="Noch keine Clips", fill=C["text"], font=self.f_logo)
            c.create_text(W / 2, H / 2 + 14, text="Clips hinzufügen oder per Drag & Drop ins Fenster ziehen, dann ein Lied laden", fill=C["dim"], font=self.f_small)
            return
        for i, (x, y, w, h) in enumerate(self._tile_grid(len(self.clips), W, H)):
            clip = self.clips[i]
            sel = i == self.sel
            col = C["accent"] if sel else C["line2"]
            c.create_rectangle(x, y, x + w, y + h, outline=col, width=2 if sel else 1, fill=C["panel"])
            c.create_text(x + 8, y + 10, anchor="w", fill=C["text"] if sel else C["dim"], font=self.f_ui,
                          text="%d  %s%s" % (i + 1, clip.label, "" if clip.ready else "   (%s)" % clip.state))
            t = dict(rect=(x, y, w, h), img=c.create_image(x + w / 2, y + 22 + (h - 26) / 2, anchor="center"),
                     hud=c.create_text(x + 14, y + 34, anchor="w", fill=C["cyan"], font=self.f_small, text="", state="hidden"), last=None)
            self.tiles[i] = t
        self._refresh_preview(force=True)

    def _photo(self, clip, idx, tw, th):
        key = (idx, tw, th)
        ph = clip.photos.get(key)
        if ph is None:
            fr = clip.frames[idx]
            if (fr.shape[1], fr.shape[0]) != (tw, th):
                ys = (np.arange(th) * fr.shape[0] / th).astype(int)
                xs = (np.arange(tw) * fr.shape[1] / tw).astype(int)
                fr = fr[ys][:, xs]
            fr = np.ascontiguousarray(fr)
            ph = tk.PhotoImage(data=b"P6 %d %d 255\n" % (tw, th) + fr.tobytes(), format="PPM")
            if len(clip.photos) > 300:
                clip.photos.clear()
            clip.photos[key] = ph
        return ph

    def _refresh_clip_tiles(self, force=False):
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
            key = (idx, tw, th, id(clip.plan))
            if force or t["last"] != key:
                t["photo"] = self._photo(clip, idx, tw, th)  # Referenz halten
                self.pv.itemconfigure(t["img"], image=t["photo"])
                t["last"] = key
            self.pv.itemconfigure(t["hud"], text=hud)
            self.pv.coords(t["img"], x + w / 2, y + 24 + (h - 28) / 2)

    def _pv_origin(self):
        """Obere linke Ecke des Programmbildes in Canvas-Koordinaten (oder None)."""
        if not self.prog:
            return None
        cx, cy = self.pv.coords(self.prog["img"])[:2]
        return cx - self.pv_size[0] / 2, cy - self.pv_size[1] / 2

    def pv_hit(self, mx, my):
        """Verschiebbares Objekt an Bildposition (mx, my): (Segment, 'text'|'pip', Rechteck) oder None."""
        comp = cp.Composer(self.segs, self.bpm, self.pv_size, self.provider, 0.0)
        comp._text_cache = self._text_cache
        for sg, (x, y, w, h) in reversed(comp.text_rects(self.pos)):
            if x <= mx <= x + w and y <= my <= y + h:
                return sg, "text", (x, y, w, h)
        b = self.pos * self.bpm / 60.0
        W, H = self.pv_size
        for sg in sorted((q for q in self.segs if q.kind == "clip" and q.track > 0 and q.scale < 0.999 and q.start <= b < q.end),
                         key=lambda q: -q.track):
            w, h = max(2, int(W * sg.scale)), max(2, int(H * sg.scale))
            x, y = int(round(sg.px * W - w / 2)), int(round(sg.py * H - h / 2))
            if x <= mx <= x + w and y <= my <= y + h:
                return sg, "pip", (x, y, w, h)
        return None

    def _pv_press(self, e):
        if self.view_var.get() != "Programm":
            self._pv_click(e)
            return
        org = self._pv_origin()
        self._pvdrag = None
        if org is None:
            return
        mx, my = e.x - org[0], e.y - org[1]
        hit = self.pv_hit(mx, my)
        if hit is None:
            return
        sg, kind, (x, y, w, h) = hit
        self.select_seg(next(i for i, q in enumerate(self.segs) if q is sg))
        self._pvdrag = dict(seg=sg, kind=kind, dx=mx - (x + w / 2), dy=my - (y + h / 2), org=org)

    def _pv_drag(self, e):
        d = self._pvdrag
        if not d:
            return
        W, H = self.pv_size
        cx = min(1.0, max(0.0, (e.x - d["org"][0] - d["dx"]) / W))
        cy = min(1.0, max(0.0, (e.y - d["org"][1] - d["dy"]) / H))
        if abs(cx - 0.5) < 0.02:
            cx = 0.5                                        # Magnet auf die Bildmitte
        if abs(cy - 0.5) < 0.02:
            cy = 0.5
        sg = d["seg"]
        if d["kind"] == "text":
            sg.tx, sg.ty = cx, cy
        else:
            sg.px, sg.py = cx, cy
        self._load_seg_ui()
        self._refresh_program(force=True)
        self._redraw_tl()

    def _pv_release(self, e):
        self._pvdrag = None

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

    TL_TOP, TL_SONG, TL_VID, TL_LANE, TL_OV = 22, 52, 50, 24, 32

    def _text_lanes(self):
        """Text-Segmente auf Zeilen verteilen (ueberlappende untereinander): {Segment-Index: Zeile}."""
        lanes, ends = {}, []
        for i in sorted((i for i, s in enumerate(self.segs) if s.kind == "text"), key=lambda i: self.segs[i].start):
            s = self.segs[i]
            for li, e in enumerate(ends):
                if e <= s.start + 1e-9:
                    ends[li], lanes[i] = s.end, li
                    break
            else:
                ends.append(s.end)
                lanes[i] = len(ends) - 1
        return lanes

    def _redraw_tl(self):
        c = self.tl
        c.delete("all")
        W, H = c.winfo_width(), c.winfo_height()
        if W < 60:
            return
        v0, vd, total = self._view()
        spb, bar = 60.0 / self.bpm, self.bar
        X = lambda t: (t - v0) / vd * W
        top, song_h, vid_h, lane_h = self.TL_TOP, self.TL_SONG, self.TL_VID, self.TL_LANE
        ov_h = self.TL_OV
        n_tr = self.track_count()
        lanes = self._text_lanes()
        n_lanes = max(1, min(3, (max(lanes.values()) + 1) if lanes else 1))
        need = top + song_h + 2 + (n_tr - 1) * ov_h + vid_h + 4 + n_lanes * lane_h + 8
        if int(float(c.cget("height"))) != need:
            c.configure(height=need)
            H = need
        ppb = W * spb / vd
        dens = self.dens_var.get()
        # ---- Lied: Takt-Bloecke + Wellenform + Bass-Hits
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
        ts, _ck = self.bass_times_tl()
        i0, i1 = bisect.bisect_left(ts, v0), bisect.bisect_right(ts, v0 + vd)
        if 0 < i1 - i0 <= 600:
            for t_ in ts[i0:i1]:
                c.create_line(X(t_), top + song_h - 14, X(t_), top + song_h - 4, fill=C["green"])
        if self.track_fx.get("master"):
            c.create_text(W - 6, top + 9, anchor="e", fill=C["green"], font=self.f_small, text="GESAMTBILD FX%d" % len(self.track_fx["master"]))
        c.create_text(6, top + 9, anchor="w", fill=C["dim"], font=self.f_small,
                      text="LIED %s BPM %d/4%s" % (("%g" % self.bpm), bar, ("  ·  %d Bass-Hits" % len(ts)) if ts else ""))
        # ---- Raster
        b0, b1 = int(v0 // spb), int((v0 + vd) // spb) + 1
        for b in range(b0, b1 + 1):
            x = X(b * spb)
            down = b % bar == 0
            if dens == "Halber Beat" and ppb >= 14:
                c.create_line(X((b + .5) * spb), top, X((b + .5) * spb), H, fill=mix(C["accent"], C["field"], 0.85))
            if down or (dens != "Takt" and ppb >= 6):
                c.create_line(x, 4 if down else 14, x, H, fill=mix(C["accent"], C["field"], 0.45) if down else mix(C["accent"], C["field"], 0.9))
            if down and ppb * bar >= 34:
                c.create_text(x + 3, 10, anchor="w", fill=C["accent"], font=self.f_small, text=str(b // bar + 1))
        # ---- Video-Spuren (hoechste oben, V1 = Hintergrund unten): Clip-Segmente
        y_vid = top + song_h + 2
        y_txt = y_vid + (n_tr - 1) * ov_h + vid_h + 4
        self._tl_items = []
        self._tl_cr = None
        has_clip = False
        for tr in range(n_tr - 1, -1, -1):
            hv = vid_h if tr == 0 else ov_h
            yv = y_vid + (n_tr - 1 - tr) * ov_h
            yb = yv + hv - 2
            c.create_rectangle(0, yv, W, yb, width=1 if tr == self.active_track and n_tr > 1 else 0,
                               outline=mix(C["accent"], C["field"], 0.5), fill=C["field"])
            if n_tr > 1 or self.track_fx.get(tr):
                c.create_text(4, yv + hv - 9, anchor="w", font=self.f_small, fill=C["accent"] if tr == self.active_track else C["dim"],
                              text="V%d" % (tr + 1) + ("  FX%d" % len(self.track_fx[tr]) if self.track_fx.get(tr) else ""))
            for idx, seg in enumerate(self.segs):
                if seg.kind != "clip" or seg.track != tr:
                    continue
                has_clip = True
                clip = self.clips[seg.clip] if 0 <= seg.clip < len(self.clips) else None
                x0, x1 = X(seg.start * spb), X(seg.end * spb)
                if x1 < -5 or x0 > W + 5:
                    continue
                sel = self._in_sel(seg)
                clip = self.clips[seg.clip] if 0 <= seg.clip < len(self.clips) else None
                yb = yv + hv - 2
                c.create_rectangle(x0, yv, x1, yb, fill=mix(C["cyan"], C["field"], 0.72),
                                   outline=C["accent"] if sel else mix(C["cyan"], C["field"], 0.5), width=2 if sel else 1)
                if clip is not None and clip.ready and tr == 0:               # Loop-Grenzen und Treffer innerhalb des Segments
                    pl = clip.plan
                    U, T = self._axis(clip)
                    t0, t1 = seg.start * spb, seg.end * spb
                    ub = U(t0) if seg.restart else 0.0
                    avg = (x1 - x0) / max(U(t1) - U(t0), 1e-9) * pl.bpl
                    if avg >= 10:
                        u_lo, u_hi = U(max(t0, v0)), U(min(t1, v0 + vd))
                        for k in range(math.floor((u_lo - ub - pl.shift) / pl.bpl), math.ceil((u_hi - ub - pl.shift) / pl.bpl) + 1):
                            tb = T(ub + k * pl.bpl + pl.shift)
                            if t0 - 1e-9 <= tb <= t1 + 1e-9:
                                c.create_line(X(tb), yv + 2, X(tb), yb - 2, fill=mix(C["cyan"], C["field"], 0.35))
                            for hb in pl.hit_beats():
                                th = T(ub + k * pl.bpl + hb + pl.shift)
                                if t0 - 1e-9 <= th <= t1 + 1e-9:
                                    c.create_rectangle(X(th) - 3, yb - 12, X(th) + 3, yb - 6, outline="", fill=C["accent"])
                for beats, left in ((seg.fade_in, True), (seg.fade_out, False)):      # Ein-/Ausblend-Rampen
                    if beats > 0:
                        fw = min(X((seg.start + beats) * spb) - x0, x1 - x0)
                        if left:
                            c.create_polygon(x0, yv, x0 + fw, yv, x0, yb, fill=C["bg"], outline="")
                        else:
                            c.create_polygon(x1, yv, x1 - fw, yv, x1, yb, fill=C["bg"], outline="")
                if seg.trans != "none" and seg.trans_beats > 0:                          # Uebergang auf dem Schnitt
                    prev = next((p for p in self.segs if p.kind == "clip" and p.track == tr and p is not seg and abs(p.end - seg.start) < 1e-6), None)
                    if prev is not None:
                        half = min(seg.trans_beats, prev.length, seg.length) / 2.0
                        xa, xb = X((seg.start - half) * spb), X((seg.start + half) * spb)
                        c.create_polygon(xa, yv, xb, yb, xb, yv, xa, yb, fill=mix(C["accent"], C["field"], 0.45),
                                         outline=C["accent"])
                        if xb - xa > 46:
                            c.create_text((xa + xb) / 2, yv + hv / 2 - 1, text=cp.TRANSITIONS[seg.trans], fill=C["on_accent"],
                                          font=self.f_small)
                if seg.fx:
                    c.create_text(x1 - 4, yv + 9, anchor="e", font=self.f_small, fill=C["green"], text="FX%d" % len(seg.fx))
                if x1 - x0 > 40:
                    label = "%02d %s%s" % (seg.clip + 1, clip.label if clip else "?", ("  %d%%" % round(seg.opacity * 100)) if tr and seg.opacity < 1 else "")
                    c.create_text(x0 + 6, yv + 9, anchor="w", font=self.f_small, fill=C["accent"] if sel else C["text"], text=label)
                self._tl_items.append((x0, yv, x1, yb, idx))
        cdur = self.credits_dur()
        if cdur > 0:                                                     # Quellenverzeichnis hinter dem letzten Segment
            cs = self.credits_start()
            xa, xb = X(cs), X(cs + cdur)
            yv = y_vid + (n_tr - 1) * ov_h
            c.create_rectangle(xa, yv, xb, yv + vid_h - 2, fill=mix(C["green"], C["field"], 0.82), outline=mix(C["green"], C["field"], 0.5),
                               width=2 if self._drag and self._drag.get("kind") == "credits" else 1)
            self._tl_cr = (xa, yv, xb, yv + vid_h - 2)
            if xb - xa > 60:
                c.create_text(xa + 6, yv + 9, anchor="w", font=self.f_small, fill=C["green"],
                              text="QUELLEN · %d Seite%s" % (self.credits_obj().n_pages, "" if self.credits_obj().n_pages == 1 else "n"))
        if not has_clip:
            c.create_text(8, y_vid + (n_tr - 1) * ov_h + vid_h / 2 - 1, anchor="w", font=self.f_small, fill=C["dim"],
                          text="VIDEO  -  Clips hinzufügen: sie reihen sich hier hintereinander an")
        # ---- Text-Spur
        for li in range(n_lanes):
            c.create_rectangle(0, y_txt + li * lane_h, W, y_txt + (li + 1) * lane_h - 2, width=0, fill=C["field"])
        if not lanes:
            c.create_text(8, y_txt + lane_h / 2 - 1, anchor="w", font=self.f_small, fill=C["dim"],
                          text="TEXT  -  „Text +“ legt einen Text als eigenes Segment an")
        for idx, lane in lanes.items():
            seg = self.segs[idx]
            lane = min(lane, 2)
            x0, x1 = X(seg.start * spb), X(seg.end * spb)
            if x1 < -5 or x0 > W + 5:
                continue
            y0 = y_txt + lane * lane_h
            sel = self._in_sel(seg)
            c.create_rectangle(x0, y0, x1, y0 + lane_h - 2, fill=mix(C["accent"], C["field"], 0.7),
                               outline=C["accent"], width=2 if sel else 1)
            if x1 - x0 > 30:
                first = (seg.text.strip().splitlines() or [""])[0]
                c.create_text(x0 + 5, y0 + (lane_h - 2) / 2, anchor="w", font=self.f_small, fill=C["on_accent"],
                              text=first[:int((x1 - x0) / 7)])
            self._tl_items.append((x0, y0, x1, y0 + lane_h - 2, idx))
        if self.loop_a is not None and self.loop_b is not None and self.loop_b > self.loop_a:
            xa, xb = X(self.loop_a * spb), X(self.loop_b * spb)
            on = self.loop_var.get()
            col = C["green"] if on else C["dim"]
            c.create_rectangle(xa, 0, xb, H, outline="", fill=col, stipple="gray12")
            c.create_rectangle(xa, 0, xb, 6, outline="", fill=col)
            c.create_line(xa, 0, xa, H, fill=col, dash=(4, 3))
            c.create_line(xb, 0, xb, H, fill=col, dash=(4, 3))
            c.create_text(xa + 3, 15, anchor="w", font=self.f_small, fill=col, text="A")
            c.create_text(xb - 3, 15, anchor="e", font=self.f_small, fill=col, text="B")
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

    def _tl_hit(self, x, y):
        """Segment unter der Maus: (Index, Zone) mit Zone l = linke Kante, r = rechte Kante, m = Mitte."""
        for (x0, y0, x1, y1, idx) in reversed(getattr(self, "_tl_items", [])):
            if x0 - 3 <= x <= x1 + 3 and y0 <= y <= y1:
                wide = x1 - x0 > 24
                return idx, ("l" if wide and x <= x0 + 7 else "r" if wide and x >= x1 - 7 else "m")
        cr = getattr(self, "_tl_cr", None)
        if cr and cr[0] <= x <= cr[2] and cr[1] <= y <= cr[3]:
            return "cr", "m"                                    # Quellenverzeichnis (verschiebbar)
        return None, None

    def _tl_motion(self, e):
        idx, zone = self._tl_hit(e.x, e.y)
        self.tl.configure(cursor="sb_h_double_arrow" if zone in ("l", "r") else "fleur" if idx is not None else "crosshair")

    def _track_at(self, y):
        """Videospur an der Hoehe y der Zeitleiste (None ausserhalb der Spuren)."""
        n = self.track_count()
        y0 = self.TL_TOP + self.TL_SONG + 2
        if y < y0 or y > y0 + (n - 1) * self.TL_OV + self.TL_VID:
            return None
        k = min(n - 1, int((y - y0) // self.TL_OV))
        return n - 1 - k

    def _drag_context(self, idx, x, zone):
        """Ausgangslage fuer das Ziehen von Segment idx (Nachbarn in derselben Spur, Luecken, Grenzen)."""
        seg = self.segs[idx]
        others, k0, gaps, t0 = [], 0, [], 0.0
        if seg.kind == "clip":
            order0 = sorted((s for s in self.segs if s.kind == "clip" and s.track == seg.track), key=lambda s: s.start)
            others = [(s, s.start, s.length) for s in order0 if s is not seg]       # Ausgangslage der Nachbarn
            k0 = order0.index(seg)                                                  # Platz in der Reihenfolge
            gaps = [max(0.0, b.start - a.end) for a, b in zip(order0, order0[1:])]  # Luecken zwischen den Plaetzen
            t0 = order0[0].start
        return dict(idx=idx, zone=zone, x=x, start=seg.start, length=seg.length, kind=seg.kind,
                    others=others, k0=k0, gaps=gaps, t0=t0,
                    lo=(others[k0 - 1][1] + others[k0 - 1][2]) if k0 > 0 else 0.0,
                    hi=others[k0][1] if k0 < len(others) else float("inf"))

    def _free_start(self, track, start, length, exclude):
        """Naechste freie Stelle in `track` fuer ein Segment der Laenge `length` (moeglichst nahe an `start`)."""
        order = sorted((s for s in self.segs if s.kind == "clip" and s.track == track and s is not exclude), key=lambda s: s.start)
        gaps, prev = [], 0.0
        for o in order:
            gaps.append((prev, o.start))
            prev = max(prev, o.end)
        gaps.append((prev, float("inf")))
        best = None
        for lo, hi in gaps:
            if hi - lo >= length - 1e-9:
                pos = max(lo, min(start, hi - length))
                if best is None or abs(pos - start) < abs(best - start):
                    best = pos
        return best if best is not None else prev

    def _tl_press(self, e):
        st = getattr(e, "state", 0)
        ctrl, shift = bool(st & 0x4), bool(st & 0x1)
        self._band = self._loopdrag = None
        idx, zone = self._tl_hit(e.x, e.y)
        if idx == "cr" and not ctrl and not shift:  # Quellenverzeichnis anfassen
            self._was_playing = False
            self._drag = dict(kind="credits", x=e.x, start=self.credits_start() * self.bpm / 60.0)
            return
        if idx is not None:                         # Segment: auswaehlen, verschieben, umsortieren oder Laenge aendern
            self._was_playing = False
            if ctrl:                                # Strg+Klick: zur Auswahl hinzufuegen / entfernen
                self.select_seg(idx, toggle=True)
                self._drag = None
                return
            seg = self.segs[idx]
            if len(self.sel_objs) > 1 and self._in_sel(seg) and zone == "m":      # Gruppe gemeinsam verschieben
                self._drag = dict(kind="group", idx=idx, zone="m", x=e.x,
                                  items=[(s, s.start) for s in self.segs if self._in_sel(s)])
                return
            self.select_seg(idx)
            if seg.kind == "clip":
                self.active_track = seg.track
            self._drag = self._drag_context(idx, e.x, zone)
            return
        self._drag = None
        if shift:                                   # Umschalt+Ziehen: Schleifenbereich A-B
            self._loopdrag = self._x_to_t(e.x) * self.bpm / 60.0
            return
        if ctrl:                                    # Strg+Ziehen: Auswahlrahmen
            self._band = (e.x, e.y)
            return
        tr = self._track_at(e.y)                    # Klick in eine Spur macht sie zur aktiven Spur (fuer neue Clips)
        if tr is not None and tr != self.active_track:
            self.active_track = tr
            self._redraw_tl()
        self._was_playing = self.playing           # sonst: Abspielposition setzen (scrubben)
        if self.playing:
            self.pause()
        self.seek(self._x_to_t(e.x))

    def _snap_edges(self, start, length, exclude, thr):
        """Magnet an Segmentkanten: Start oder Ende rasten an der Kante eines anderen Segments (oder am Abspielkopf) ein,
        wenn sie naeher als `thr` Beats sind. Sonst bleibt `start` unveraendert."""
        edges = [e for s in self.segs if s is not exclude for e in (s.start, s.end)] + [self.pos * self.bpm / 60.0]
        if self.bassmag_var.get():
            edges += self._onsets_beats()                                   # Bass-Hits als Magnetpunkte
        best = None
        for edge in edges:
            for off in (0.0, length):
                dist = abs(start + off - edge)
                if dist <= thr and (best is None or dist < best[0]):
                    best = (dist, edge - off)
        return best[1] if best else start

    def _tl_drag(self, e):
        if self._band is not None:
            self.tl.delete("band")
            self.tl.create_rectangle(self._band[0], self._band[1], e.x, e.y, outline=C["cyan"], dash=(3, 2), tags="band")
            return
        if self._loopdrag is not None:
            b = self._x_to_t(e.x) * self.bpm / 60.0
            self.loop_a, self.loop_b = min(self._loopdrag, b), max(self._loopdrag, b)
            self._redraw_tl()
            return
        if self._drag is None:
            self.seek(self._x_to_t(e.x))
            return
        d = self._drag
        v0, vd, _ = self._view()
        W = max(self.tl.winfo_width(), 1)
        spb = 60.0 / self.bpm
        step = (self._grid_step() / spb) if self.magnet_var.get() else 0.0625      # in Beats
        snap = lambda v: round(v / step) * step                                   # noqa: E731
        delta = (e.x - d["x"]) / W * vd / spb
        if d["kind"] == "credits":
            ve = self.video_end_t() / spb
            self.credits["start"] = max(ve, snap(d["start"] + delta))
            self._cr_cache = None
            self._redraw_tl()
            self._refresh_preview(force=True)
            return
        if d["kind"] == "group":
            delta = max(snap(delta), -min(st for _, st in d["items"]))
            for sg, st0 in d["items"]:
                sg.start = st0 + delta
            self._load_seg_ui()
            self._redraw_tl()
            self._refresh_preview(force=True)
            return
        seg = self.segs[d["idx"]]
        if d["zone"] == "m" and d["kind"] == "clip" and getattr(e, "y", None) is not None:
            tr = self._track_at(e.y)
            if tr is not None and tr != seg.track:          # in eine andere Spur ziehen
                for (o, os_, _) in d["others"]:
                    o.start = os_
                seg.track = self.active_track = tr
                seg.start = self._free_start(tr, max(0.0, d["start"] + snap(delta)), seg.length, seg)
                self._drag = self._drag_context(d["idx"], e.x, "m")
                self._load_seg_ui()
                self._redraw_tl()
                self._refresh_preview(force=True)
                return
        minlen = max(step, 0.25)
        thr = 7.0 / max(W / vd * spb, 1e-9)                                       # 7 Pixel in Beats
        if d["zone"] == "m":
            s = max(0.0, snap(d["start"] + delta))
            dc = s + seg.length / 2.0
            # Ueber die Mitte eines Nachbarn gezogen = Platz tauschen (Reihenfolge aendern)
            k = sum(1 for (_, os_, ol) in d["others"] if os_ + ol / 2.0 < dc) if d["kind"] == "clip" else d["k0"]
            for (o, os_, _) in d["others"]:
                o.start = os_                                                     # Ausgangslage (falls schon umsortiert)
            if d["kind"] == "clip" and k != d["k0"]:
                order = [o for (o, _, _) in d["others"][:k]] + [seg] + [o for (o, _, _) in d["others"][k:]]
                pos = d["t0"]
                for j, sg in enumerate(order):                                    # Segmente rutschen in die Plaetze
                    sg.start = pos
                    pos = sg.end + (d["gaps"][j] if j < len(d["gaps"]) else 0.0)
            else:                                                                 # gleiche Reihenfolge: frei in der Luecke
                if self.magnet_var.get():
                    s = self._snap_edges(s, seg.length, seg, thr)
                seg.start = max(d["lo"], min(s, d["hi"] - seg.length))
        elif d["zone"] == "r":
            seg.length = max(minlen, min(snap(d["start"] + d["length"] + delta) - d["start"], d["hi"] - d["start"]))
        else:
            end = d["start"] + d["length"]
            ns = max(d["lo"], min(snap(d["start"] + delta), end - minlen))
            seg.start, seg.length = ns, end - ns
        self._load_seg_ui()
        self._redraw_tl()
        self._refresh_preview(force=True)

    def _tl_release(self, e):
        if self._band is not None:
            x0, y0 = self._band
            lo_x, hi_x, lo_y, hi_y = min(x0, e.x), max(x0, e.x), min(y0, e.y), max(y0, e.y)
            self._band = None
            self.tl.delete("band")
            hit = [it[4] for it in self._tl_items if it[2] >= lo_x and it[0] <= hi_x and it[3] >= lo_y and it[1] <= hi_y]
            if hit:
                self.sel_objs = [self.segs[i] for i in hit]
                self.sel_seg = hit[-1]
                self._load_seg_ui()
            self._redraw_tl()
            return
        if self._loopdrag is not None:
            self._loopdrag = None
            if self.loop_a is not None and self.loop_b is not None and self.loop_b - self.loop_a < 0.5:
                self.loop_a = self.loop_b = None                                  # nur geklickt: Bereich loeschen
                self.loop_var.set(False)
            else:
                self.loop_var.set(True)
            self._redraw_tl()
            return
        if self._drag is not None:
            self._drag = None
            return
        if getattr(self, "_was_playing", False):
            self.play()

    # ---------------------------------------------------------------- Rueckgaengig / Wiederholen (Strg+Z / Strg+Y)
    def _capture(self):
        """Bearbeitbarer Zustand: Clip-Objekte samt Einstellungen, Segmente, BPM/Versatz/Lautstaerke/Format.

        Das Lied selbst (Datei, Analyse) gehoert NICHT dazu - es laesst sich nicht rueckgaengig machen.
        Automatisch berechnete Werte (Beats pro Loop bei aktiver Automatik) zaehlen nicht zur Signatur, damit
        das Nachladen eines Clips keinen Verlaufsschritt erzeugt.
        """
        clips = [(c, dict(bpl=c.bpl, bpl_auto=c.bpl_auto, anchor=c.anchor, snap=c.snap, pingpong=c.pingpong,
                          reverse=c.reverse, shift=c.shift, ref=c.ref, auto_mode=c.auto_mode, trim=c.trim,
                          title=c.title, artist=c.artist, source=c.source, credit=c.credit, cfx=c.cfx, cfy=c.cfy, czoom=c.czoom,
                          **(dict(ana=c.ana, frames=c.frames) if c.ready else {}))) for c in self.clips]
        segs = [s.to_dict() for s in self.segs]
        vars_ = dict(bpm=round(self.bpm, 3), adj=round(self.offset_adj, 4), vol=round(self._vol() * 100.0, 1),
                     aspect=self.aspect_var.get(), res=self.res_var.get(), fps=self.fps_var.get(), fade=round(self._fade(), 2),
                     tfx=json.dumps({str(k): v for k, v in self.track_fx.items()}, sort_keys=True),
                     cr=json.dumps(self._cr_read(), sort_keys=True))
        sig = (tuple(id(c) for c, _ in clips),
               tuple((p["bpl_auto"], None if p["bpl_auto"] else p["bpl"], p["anchor"], p["snap"], p["pingpong"], p["reverse"],
                      p["shift"], p["ref"], p["auto_mode"], p["trim"], p["title"], p["artist"], p["source"], p["credit"], p["cfx"], p["cfy"], p["czoom"]) for _, p in clips),
               tuple(tuple(sorted(d.items())) for d in segs), tuple(sorted(vars_.items())))
        return {"sig": sig, "clips": clips, "segs": segs, "vars": vars_}

    def _undo_reset(self):
        """Verlauf leeren (z. B. nach dem Oeffnen eines Projekts)."""
        self._undo, self._redo, self._pending = [], [], None
        self._committed = self._capture()

    def _undo_tick(self, force=False):
        """Aenderungen automatisch als Verlaufsschritt festhalten - gebuendelt: erst wenn 0,4 s Ruhe ist und keine
        Maustaste gedrueckt (Ziehen, Reglerbewegen, Tippen = EIN Schritt)."""
        cur = self._capture()
        if cur["sig"] == self._committed["sig"]:
            self._pending = None
            return
        now = time.perf_counter()
        if not force:
            if self._drag is not None or self._mouse_down:
                self._pending = None
                return
            if self._pending != cur["sig"]:
                self._pending, self._pending_t = cur["sig"], now
                return
            if now - self._pending_t < 0.4:
                return
        self._undo.append(self._committed)
        del self._undo[:-200]
        self._redo.clear()
        self._committed, self._pending = cur, None

    @staticmethod
    def _describe_change(a, b):
        """Kurze Beschreibung, was zwischen zwei Zustaenden anders ist (fuer die Statusmeldung)."""
        if len(a["clips"]) != len(b["clips"]):
            return "Clip hinzugefügt" if len(b["clips"]) > len(a["clips"]) else "Clip entfernt"
        if len(a["segs"]) != len(b["segs"]):
            return "Segment hinzugefügt" if len(b["segs"]) > len(a["segs"]) else "Segment entfernt"
        if a["segs"] != b["segs"]:
            return "Segment geändert"
        if [p.get("trim") for _, p in a["clips"]] != [p.get("trim") for _, p in b["clips"]]:
            return "Clip-Zuschnitt geändert"
        if [{k: v for k, v in p.items() if k not in ("ana", "frames")} for _, p in a["clips"]] != \
                [{k: v for k, v in p.items() if k not in ("ana", "frames")} for _, p in b["clips"]]:
            return "Clip-Rhythmus geändert"
        if a["vars"].get("tfx") != b["vars"].get("tfx"):
            return "Spur-Effekte geändert"
        if a["vars"].get("cr") != b["vars"].get("cr"):
            return "Quellenverzeichnis geändert"
        for k, name in (("bpm", "BPM"), ("vol", "Lautstärke"), ("adj", "Versatz")):
            if a["vars"][k] != b["vars"][k]:
                return name + " geändert"
        return "Einstellung geändert"

    def _restore(self, st):
        v = st["vars"]
        self.bpm_var.set(v["bpm"])
        self.vol_var.set(v["vol"])
        self.aspect_var.set(v["aspect"])
        self.res_var.set(v["res"])
        self.fps_var.set(v["fps"])
        self.fade_var.set(v["fade"])
        self.offset_adj = v["adj"]
        self.clips = [c for c, _ in st["clips"]]
        for c, p in st["clips"]:
            p = dict(p)
            if p.get("trim") == c.trim:                      # Zuschnitt unveraendert: Analyse/Frames nicht anfassen (koennen neu geladen sein)
                p.pop("ana", None), p.pop("frames", None)
            for k, val in p.items():
                setattr(c, k, val)
            if "frames" in p:                               # Zuschnitt rueckgaengig: andere Frames -> Vorschau-Cache verwerfen
                c.gen += 1
                c.photos = {}
                self.provider.cache.clear()
            c.rebuild()
        self.segs = [cp.Seg.from_dict(d) for d in st["segs"]]
        self.track_fx = self._tfx_from(json.loads(v.get("tfx") or "{}"))
        self._cr_set(json.loads(v.get("cr") or "{}"))
        self._cr_cache = None
        self._cr_info()
        self.fx_track.refresh(0)
        self.sel = min(self.sel, len(self.clips) - 1) if self.clips and self.sel is not None else (0 if self.clips else None)
        self.sel_seg, self.sel_objs = None, []
        self._refresh_list()
        self._layout_tiles()
        self._update_song_info()
        self._load_seg_ui()
        self._load_opts()
        self._after_timing_change()

    def undo(self):
        self._undo_tick(force=True)                 # die letzte (noch nicht gebuendelte) Aenderung zaehlt als eigener Schritt
        if not self._undo:
            self.set_status("Nichts zum Rückgängigmachen.")
            return False
        cur = self._capture()
        target = self._undo.pop()
        self._redo.append(cur)
        self._restore(target)
        self._committed, self._pending = self._capture(), None
        self.set_status("Rückgängig: %s (Strg+Y = wiederholen)" % self._describe_change(cur, target))
        return True

    def redo(self):
        self._undo_tick(force=True)
        if not self._redo:
            self.set_status("Nichts zum Wiederholen.")
            return False
        cur = self._capture()
        target = self._redo.pop()
        self._undo.append(cur)
        self._restore(target)
        self._committed, self._pending = self._capture(), None
        self.set_status("Wiederholt: %s" % self._describe_change(cur, target))
        return True

    # ---------------------------------------------------------------- Projekte (zum spaeter Weiterbearbeiten)
    # ---- Quellenverzeichnis
    def _cr_set(self, d):
        """Einstellungen (Dict) in Variablen und self.credits uebernehmen."""
        self.credits = crd.clean_settings(d)
        c = self.credits
        self.cr_on.set(c["on"]), self.cr_thumbs.set(c["thumbs"]), self.cr_links.set(c["links"]), self.cr_unknown.set(c["unknown"])
        self.cr_title.set(c["title"]), self.cr_per.set(str(c["per_page"])), self.cr_secs.set("%.1f" % c["page_seconds"])

    def _cr_read(self):
        c = dict(self.credits)

        def num_(var, key):
            try:
                return float(var.get().replace(",", "."))
            except (tk.TclError, ValueError):
                return c[key]
        c.update(on=bool(self.cr_on.get()), thumbs=bool(self.cr_thumbs.get()), links=bool(self.cr_links.get()),
                 unknown=bool(self.cr_unknown.get()), title=self.cr_title.get(),
                 per_page=num_(self.cr_per, "per_page"), page_seconds=num_(self.cr_secs, "page_seconds"))
        return crd.clean_settings(c)

    def _cr_apply(self):
        new = self._cr_read()
        if new != self.credits:
            self.credits = new
            self._cr_cache = None
            self._cr_info()
            self._redraw_tl()
            self._refresh_preview(force=True)

    def _cr_entries(self):
        return crd.collect_entries(self.clips, self.segs, self.credits["unknown"], self.credits.get("order")) if self.credits["on"] else []

    def _cr_info(self):
        if not hasattr(self, "lbl_cr"):
            return
        n = len(self._cr_entries())
        pages = len(crd.paginate(range(n), self.credits["per_page"]))
        txt = ("%d Einträge auf %d Seite%s, +%s" % (n, pages, "" if pages == 1 else "n", fmt_time(pages * self.credits["page_seconds"]))
               if n else ("Noch kein Clip mit Künstler im Video (Künstler mit „Name / Künstler …“ eintragen)." if self.credits["on"]
                          else "Aus. Zeigt die benutzten Clips mit Titel und Künstler als letzte Seiten."))
        if n:
            txt += " Beginn: %s (in der Zeitleiste ziehen)" % fmt_time(self.credits_start())
        self.lbl_cr.configure(text=txt)

    def credits_obj(self, size=None):
        """Quellenverzeichnis fuer die Vorschau (None, wenn aus oder nichts zu zeigen). Wird zwischengespeichert."""
        entries = self._cr_entries() if self.segs else []
        if not entries:
            return None
        size = tuple(size or self.pv_size)
        key = (tuple((e["clip"], e["title"], e["artist"], e["source"], e["view"]) for e in entries), tuple(sorted(self.credits.items())), size,
               tuple((c.gen, c.ready, c.plan.anchor if c.plan else 0) for c in self.clips), round(self.credits_start(), 4))
        if self._cr_cache is None or self._cr_cache[0] != key:
            self._cr_cache = (key, crd.Credits(entries, size, self.credits, self._cr_thumb, self.credits_start()))
        return self._cr_cache[1]

    def _cr_thumb(self, ci, t=0.0):
        """Bewegtes Vorschaubild fuer das Quellenverzeichnis: der Clip laeuft im Takt weiter."""
        c = self.clips[ci]
        if not c.ready:
            return None
        return c.frames[min(c.plan.frame_at(t * self.bpm / 60.0), len(c.frames) - 1)]

    def open_credits_editor(self):
        """Bearbeitungsfenster fuer das Quellenverzeichnis (schaltet es bei Bedarf ein)."""
        if not self.cr_on.get():
            self.cr_on.set(True)
            self._cr_apply()
        if not self._cr_entries():
            self.set_status("Noch kein Clip mit Künstler im Video – Künstler über „Name / Künstler …“ eintragen.", warn=True)
            return None
        ed = getattr(self, "credits_win", None)
        if ed is not None and ed.win.winfo_exists():
            ed.win.lift()
            ed.refresh()
            return ed
        self.credits_win = creditsedit.CreditsEditor(self, C)
        return self.credits_win

    def credits_dur(self):
        cr = self.credits_obj()
        return cr.duration if cr is not None else 0.0

    def video_end_t(self):
        return max((sg.end for sg in self.segs), default=0.0) * 60.0 / self.bpm

    def credits_start(self):
        """Beginn des Quellenverzeichnisses in Sekunden: von Hand gesetzt, sonst am Ende des Liedes - nie vor dem Videoende."""
        ve, st = self.video_end_t(), self.credits.get("start")
        if st is None:
            song_end = (self.song["dur"] - self.offset()) if self.song and self.song.get("dur") else 0.0
            return max(ve, song_end)
        return max(ve, st * 60.0 / self.bpm)

    def credits_end(self):
        """Ende des Verzeichnisses (0, wenn keins angezeigt wird)."""
        d = self.credits_dur()
        return self.credits_start() + d if d > 0 else 0.0

    def cr_to_song_end(self):
        """Verzeichnis wieder automatisch ans Liedende setzen."""
        self.credits["start"] = None
        self._cr_cache = None
        self._redraw_tl()
        self._refresh_preview(force=True)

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
                         "res": self.res_var.get(), "fps": self.fps_var.get(), "fade": round(self._fade(), 2),
                         "density": self.dens_var.get(), "magnet": bool(self.magnet_var.get()),
                         "volume": round(self._vol() * 100.0, 1)},
            "clips": [{**entry(c.path), "bpl": c.bpl, "bpl_auto": c.bpl_auto, "anchor": c.anchor, "snap": c.snap,
                       "pingpong": c.pingpong, "reverse": c.reverse, "shift": c.shift, "ref": c.ref,
                       "auto_mode": c.auto_mode, "trim": list(c.trim) if c.trim else None,
                       "title": c.title, "artist": c.artist, "source": c.source, "credit": c.credit,
                       "cview": [round(c.cfx, 4), round(c.cfy, 4), round(c.czoom, 3)]} for c in self.clips],
            "segments": [sg.to_dict() for sg in self.segs],
            "selected": self.sel, "selected_seg": self.sel_seg,
            "loop": {"a": self.loop_a, "b": self.loop_b, "on": bool(self.loop_var.get())},
            "track_fx": {str(k): v for k, v in self.track_fx.items()},
            "credits": self._cr_read(),
            "tracks": self.track_count(),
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
        self.root.title("RhythmLoop  //  BD-Editor  v%s  -  %s%s" % (VERSION, name, " *" if self.is_dirty() else ""))

    # ---- Automatische Sicherung
    def _autosave_path(self):
        return os.path.join(os.path.dirname(_settings_file()), "autosave.rlp")

    def autosave(self, force=False):
        """Projekt in die Sicherungsdatei schreiben (nur wenn es ungespeicherte Aenderungen gibt). Rueckgabe: geschrieben?"""
        self._autosave_t = time.time()
        if self.exporting or not (self.clips or self.song or self.segs):
            return False
        if not force and not self.is_dirty():
            return False
        path = self._autosave_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.project_dict(), fh, indent=1)
            os.replace(tmp, path)
            return True
        except OSError:
            return False

    def clear_autosave(self):
        try:
            os.remove(self._autosave_path())
        except OSError:
            pass

    def restore_autosave(self):
        """Beim Start: gesichertes Projekt anbieten (Programm wurde nicht normal beendet). Rueckgabe: wiederhergestellt?"""
        path = self._autosave_path()
        if not os.path.exists(path):
            return False
        try:
            with open(path, encoding="utf-8") as fh:
                d = json.load(fh)
            ok = isinstance(d, dict) and (d.get("clips") or d.get("segments") or d.get("song"))
            when = time.strftime("%d.%m.%Y %H:%M", time.localtime(os.path.getmtime(path)))
        except (OSError, ValueError):
            ok, when = False, ""
        if not ok:
            self.clear_autosave()
            return False
        if not self.ask_yn("RhythmLoop", "Es gibt eine automatische Sicherung vom %s (das Programm wurde nicht normal beendet).\n\n"
                                        "Wiederherstellen?" % when):
            self.clear_autosave()
            return False
        keep = {k: self._settings.get(k) for k in ("last_project", "last_project_dir")}
        if not self.load_project(path):
            return False
        for k, v in keep.items():
            if v is None:
                self._settings.pop(k, None)
            else:
                self._settings[k] = v
        save_settings(self._settings)
        self.project_path = None                           # beim Speichern nach einem Namen fragen
        self._pending_snapshot, self._saved_snap = False, ""      # gilt als ungespeichert
        self._update_title()
        self.set_status("Automatische Sicherung vom %s wiederhergestellt - bitte speichern (Strg+S)." % when)
        return True

    # ---- Dateien ins Fenster ziehen
    def _on_drop(self, paths):
        """Abgelegte Dateien: Videos/GIFs -> Clips, Audio -> Lied, .rlp -> Projekt."""
        cl = dnd.classify_drop(paths)
        done = []
        if cl["project"]:
            if self._confirm_discard():
                self.load_project(cl["project"][0])
            return cl
        if cl["audio"]:
            self.load_song(cl["audio"][0])
            done.append("Lied")
        if cl["clips"]:
            self.add_clips(cl["clips"])
            done.append("%d Clip(s)" % len(cl["clips"]))
        if cl["other"]:
            self.set_status("Nicht unterstützt: %s" % ", ".join(os.path.basename(p) for p in cl["other"][:3]), warn=True)
        elif done:
            self.set_status("Abgelegt: %s." % " + ".join(done))
        return cl

    # ---- Updates (GitHub-Releases)
    def _can_install(self):
        return updater.is_frozen() and sys.platform == "win32" and updater.can_write(updater.app_dir())

    def auto_update_check(self):
        """Beim Start (hoechstens alle 12 Stunden, abschaltbar): leise nach einer neueren Version schauen."""
        st = self._settings
        if not st.get("auto_update", True) or os.environ.get("RHYTHMLOOP_NO_UPDATE"):
            return
        if time.time() - float(st.get("last_update_check", 0) or 0) < 12 * 3600:
            return
        self.check_updates(manual=False)

    def check_updates(self, manual=False, opener=None):
        """Im Hintergrund fragen, ob es ein neueres Release gibt; manual: auch "aktuell"/Fehler melden."""
        if self._update_busy:
            return
        self._update_busy = True
        if manual:
            self.set_status("Suche nach Updates ...")
        kw = {"opener": opener} if opener else {}

        def done(res):
            self._update_busy = False
            self._settings["last_update_check"] = time.time()
            save_settings(self._settings)
            kind, val = res
            if kind == "err":
                if manual:
                    self.set_status("Update-Suche fehlgeschlagen: %s" % val, warn=True)
                return
            if val is None:
                if manual:
                    self.set_status("RhythmLoop ist aktuell (Version %s)." % VERSION)
                return
            if not manual and val["tag"] == self._settings.get("skip_update"):
                return
            self.update_dialog(val)
        self._run_async(lambda: updater.check(VERSION, **kw), done)

    def update_dialog(self, info):
        d = tk.Toplevel(self.root)
        d.title("Update verfügbar")
        d.configure(bg=C["raised"])
        d.transient(self.root)
        d.grab_set()
        self._update_dlg = d
        pad = dict(padx=14, pady=4)
        tk.Label(d, text="// UPDATE VERFÜGBAR", fg=C["accent"], bg=C["raised"], font=self.f_head).grid(row=0, column=0, columnspan=2, sticky="w", **pad)
        self._label(d, "Installiert: v%s     Neu: %s" % (VERSION, info["tag"]), dim=False).grid(row=1, column=0, columnspan=2, sticky="w", **pad)
        txt = tk.Text(d, height=9, width=64, wrap="word", bg=C["field"], fg=C["text"], relief="flat", font=self.f_small, highlightthickness=1,
                      highlightbackground=C["line2"])
        txt.insert("1.0", (info.get("notes") or "Keine Versionshinweise.")[:2500])
        txt.configure(state="disabled")
        txt.grid(row=2, column=0, columnspan=2, sticky="ew", **pad)
        can = self._can_install() and bool(info.get("zip_url") and info.get("sha_url"))
        why = "" if can else ("Automatisch installieren geht nur in der Windows-EXE" if not updater.is_frozen() else
                              "Der Programmordner ist nicht beschreibbar oder das Release hat keine Prüfsumme - bitte von der Release-Seite laden.")
        info_lbl = tk.Label(d, text=why or "Das Update wird geladen, per SHA256-Prüfsumme geprüft und installiert; danach startet RhythmLoop neu. "
                            "Projekte und Einstellungen bleiben unberührt.", fg=C["dim"], bg=C["raised"], font=self.f_small, wraplength=520, justify="left", anchor="w")
        info_lbl.grid(row=3, column=0, columnspan=2, sticky="w", **pad)
        bar = tk.Canvas(d, height=10, bg=C["field"], highlightthickness=1, highlightbackground=C["line2"])
        bar.grid(row=4, column=0, columnspan=2, sticky="ew", **pad)
        auto = tk.BooleanVar(value=bool(self._settings.get("auto_update", True)))

        def toggle():
            self._settings["auto_update"] = bool(auto.get())
            save_settings(self._settings)
        self._check(d, "Beim Start automatisch nach Updates suchen", auto, toggle).grid(row=5, column=0, columnspan=2, sticky="w", **pad)
        row = tk.Frame(d, bg=C["raised"])
        row.grid(row=6, column=0, columnspan=2, sticky="e", **pad)
        btns = []

        def skip():
            self._settings["skip_update"] = info["tag"]
            save_settings(self._settings)
            d.destroy()

        def release_page():
            import webbrowser
            if info.get("page", "").startswith("https://github.com/"):
                webbrowser.open(info["page"])

        def go():
            for b in btns:
                b.set_enabled(False)
            self.start_update(info, bar, info_lbl, d, btns)
        btns.append(self._btn(row, "Später", d.destroy, w=90, bg=C["raised"]))
        btns.append(self._btn(row, "Version überspringen", skip, w=170, bg=C["raised"]))
        btns.append(self._btn(row, "Release-Seite", release_page, w=120, bg=C["raised"]))
        self.btn_install = self._btn(row, "Installieren + neu starten", go, primary=True, w=210, bg=C["raised"])
        self.btn_install.set_enabled(can)
        btns.append(self.btn_install)
        for b in btns:
            b.pack(side="left", padx=4)
        return d

    def start_update(self, info, bar=None, lbl=None, dlg=None, btns=(), opener=None):
        """Update laden, pruefen, entpacken, dann Skript starten und beenden."""
        if not self._confirm_discard():                 # ungespeicherte Aenderungen: erst fragen
            for b in btns:
                b.set_enabled(True)
            return False
        kw = {"opener": opener} if opener else {}

        def prog(got, total):
            def ui():
                if bar is not None and total:
                    bar.delete("all")
                    bar.create_rectangle(0, 0, bar.winfo_width() * got / total, 10, fill=C["green"], width=0)
                if lbl is not None:
                    lbl.configure(text="Lade Update ... %d %%" % (100 * got // total) if total else "Lade Update ...")
            self._post(ui)

        def done(res):
            kind, val = res
            if kind == "err":
                if lbl is not None:
                    lbl.configure(text="Update fehlgeschlagen: %s" % val, fg=C["red"])
                self.set_status("Update fehlgeschlagen: %s" % val, warn=True)
                for b in btns:
                    b.set_enabled(True)
                return
            work, src = val
            try:
                self.install_fn(work, src)
            except Exception as e:  # noqa: BLE001
                self.set_status("Update konnte nicht gestartet werden: %s" % e, warn=True)
                return
            self.exit_fn()
        if lbl is not None:
            lbl.configure(text="Lade Update ...")
        self._run_async(lambda: updater.prepare(info, progress=prog, **kw), done)
        return True

    def _exit_for_update(self):
        self.audio.stop()
        self.clear_autosave()
        self.root.destroy()
        if updater.is_frozen():
            os._exit(0)                     # sicher beenden (kein haengender Hintergrund-Thread): das Update-Skript braucht freie Dateien

    # ---- Auto-Schnitt
    def run_autocut(self, clip_ids, start, end, grid="bar", step=1, order="seq", track=0, trans="none", trans_beats=1.0,
                    pack=None, replace=True, fit="cover"):
        """Clips automatisch auf Takte/Beats/Bass-Hits verteilen. Rueckgabe: Anzahl neuer Segmente."""
        clip_ids = [i for i in clip_ids if 0 <= i < len(self.clips)]
        if not clip_ids or end <= start:
            self.set_status("Auto-Schnitt: Clips wählen und Bereich Start < Ende angeben.", warn=True)
            return 0
        new = ac.plan(clip_ids, start, end, grid, step, order, track, trans, trans_beats, pack, fit, bar_beats=self.bar,
                      onsets=self._onsets_beats(), seed=int(time.time()) & 0xFFFF)
        if not new:
            return 0
        if replace:
            self.segs = [sg for sg in self.segs if not (sg.kind == "clip" and sg.track == track and sg.start < end and sg.end > start)]
        self.segs.extend(new)
        self.n_tracks = max(self.n_tracks, track + 1)
        self.active_track = track
        self._refresh_list()
        self.sel_objs, self.sel_seg = list(new), len(self.segs) - 1
        self._load_seg_ui()
        self._redraw_tl()
        self._refresh_preview(force=True)
        self.set_status("Auto-Schnitt: %d Schnitte (Strg+Z macht es rückgängig)." % len(new))
        return len(new)

    def autocut_dialog(self):
        if not self.clips:
            messagebox.showinfo("Auto-Schnitt", "Zuerst Clips laden.")
            return
        spb = 60.0 / self.bpm
        if self.loop_a is not None and self.loop_b is not None and self.loop_b > self.loop_a:
            a0, b0 = self.loop_a, self.loop_b
        else:
            a0, b0 = 0.0, (self.total_t() / spb if self.song else 32.0)
        d = tk.Toplevel(self.root)
        d.title("Auto-Schnitt")
        d.configure(bg=C["raised"])
        d.transient(self.root)
        d.grab_set()
        grid_by = {"Takte": "bar", "Beats": "beat", "Bass-Hits": "bass"}
        order_by = {"der Reihe nach": "seq", "zufällig (keine direkte Wiederholung)": "random"}
        grid, step = tk.StringVar(value="Takte"), tk.IntVar(value=1)
        order = tk.StringVar(value="der Reihe nach")
        start, end = tk.DoubleVar(value=round(a0, 2)), tk.DoubleVar(value=round(b0, 2))
        track = tk.StringVar(value=TRACK_LABELS[self.active_track])
        trans = tk.StringVar(value=cp.TRANSITIONS["none"])
        pack = tk.StringVar(value="(keine)")
        replace = tk.BooleanVar(value=True)
        pad = dict(padx=14, pady=4)
        tk.Label(d, text="// AUTO-SCHNITT", fg=C["accent"], bg=C["raised"], font=self.f_head).grid(row=0, column=0, columnspan=2, sticky="w", **pad)
        rows = [("Schnitt auf", self._combo(d, grid, list(grid_by), 12)),
                ("jeden n-ten", self._spin(d, step, 1, 16, 1, width=5)),
                ("Reihenfolge", self._combo(d, order, list(order_by), 34)),
                ("Start (Beat)", self._spin(d, start, 0, 100000, 1, width=8, fmt="%.2f")),
                ("Ende (Beat)", self._spin(d, end, 0, 100000, 1, width=8, fmt="%.2f")),
                ("Videospur", self._combo(d, track, TRACK_LABELS, 20)),
                ("Übergang", self._combo(d, trans, list(TRANS_BY_LABEL), 18)),
                ("Effekt-Paket", self._combo(d, pack, ["(keine)"] + list(fxm.PACKS), 18))]
        for r_, (lab, w_) in enumerate(rows, 1):
            self._label(d, lab).grid(row=r_, column=0, sticky="w", **pad)
            w_.grid(row=r_, column=1, sticky="w", **pad)
        self._label(d, "Clips (Strg/Umschalt = mehrere)").grid(row=9, column=0, sticky="nw", **pad)
        lb = tk.Listbox(d, selectmode="extended", height=min(8, max(3, len(self.clips))), width=36, bg=C["field"], fg=C["text"],
                        selectbackground=C["cyan"], selectforeground=C["on_accent"], font=self.f_small, relief="flat",
                        highlightthickness=1, highlightbackground=C["line2"], activestyle="none", exportselection=False)
        for i, c_ in enumerate(self.clips):
            lb.insert("end", "%02d  %s" % (i + 1, c_.label))
        lb.selection_set(0, "end")
        lb.grid(row=9, column=1, sticky="w", **pad)
        self._check(d, "Vorhandene Segmente dieser Spur im Bereich ersetzen", replace, lambda: None).grid(row=10, column=0, columnspan=2, sticky="w", **pad)
        self._label(d, "Bass-Hits: nur mit geladenem Lied. Zu kurze Schnitte (unter ½ Beat) werden zusammengelegt.", wraplength=420).grid(
            row=11, column=0, columnspan=2, sticky="w", **pad)

        def go():
            try:
                ids = list(lb.curselection())
                n = self.run_autocut(ids, float(start.get()), float(end.get()), grid_by[grid.get()], int(step.get()),
                                     order_by[order.get()], TRACK_BY_LABEL.get(track.get(), 0), TRANS_BY_LABEL.get(trans.get(), "none"),
                                     1.0, None if pack.get() == "(keine)" else pack.get(), bool(replace.get()))
            except (tk.TclError, ValueError):
                return
            if n:
                d.destroy()
        bar = tk.Frame(d, bg=C["raised"])
        bar.grid(row=12, column=0, columnspan=2, sticky="e", **pad)
        self._btn(bar, "Abbrechen", d.destroy, w=100, bg=C["raised"]).pack(side="left", padx=6)
        self._btn(bar, "Erzeugen", go, primary=True, w=110, bg=C["raised"]).pack(side="left")

    def _housekeeping(self):
        if self._pending_snapshot and not self._song_busy and all(c.state != "lädt" for c in self.clips):
            self._saved_snap, self._pending_snapshot = self._snapshot(), False   # Projekt fertig geladen: Bezugspunkt
        self._update_title()
        self._cr_info()
        if not self.playing:
            self._sync_audio()
        if time.time() - self._autosave_t >= AUTOSAVE_S:
            self.autosave()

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
        self.clear_autosave()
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
        self.clips, self.sel, self.segs, self.sel_seg = [], None, [], None
        self.sel_objs, self.n_tracks, self.active_track = [], 1, 0
        self.track_fx = {}
        self._cr_set(crd.DEFAULTS)
        self._cr_cache = None
        self.loop_a = self.loop_b = None
        self.loop_var.set(False)
        self.song, self.wave, self.bass, self.bass_abs, self._bass_cache = None, None, None, [], None
        self.song_pcm, self._aud_cache, self._audio_fp, self.audio.pcm = None, {}, None, None
        self.offset_adj, self.pos, self.view_dur = 0.0, 0.0, None
        self.lbl_song.configure(text="kein Lied geladen")
        self.lbl_songinfo.configure(text="")
        self.lbl_off.configure(text="Versatz: +0 ms")
        self.lbl_bass.configure(text="Bass-Hits: -")
        self._refresh_list()
        self._layout_tiles()
        self._redraw_tl()
        self._load_opts()
        self._undo_reset()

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
        self.aspect_var.set(pick(st.get("aspect"), cp.CANVAS_ASPECTS, "16:9"))      # alte Werte ("orig") -> 16:9
        self.res_var.set(pick(st.get("res"), cp.RESOLUTIONS, "720p"))
        self.fps_var.set(pick(str(st.get("fps", "30")), ("24", "25", "30", "50", "60"), "30"))
        self.dens_var.set(pick(st.get("density"), ("Takt", "Beat", "Halber Beat"), "Beat"))
        self.band_var.set(pick(st.get("band"), ("Auto", "Alle", "Bass"), "Auto"))
        self.fade_var.set(num(st.get("fade"), 0, 10, 0.0))
        self.sens_var.set(num(st.get("sens"), 0.3, 3.0, 1.0))
        self.vol_var.set(num(st.get("volume"), 0, 200, 100.0))
        self.magnet_var.set(bool(st.get("magnet", True)))
        self.bpm_var.set(num(d.get("bpm"), 30, 300, 120.0))
        lp = d.get("loop") if isinstance(d.get("loop"), dict) else {}
        la, lb = lp.get("a"), lp.get("b")
        ok_loop = all(isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 for v in (la, lb)) and lb > la
        self.loop_a, self.loop_b = (float(la), float(lb)) if ok_loop else (None, None)
        self.loop_var.set(bool(lp.get("on")) and ok_loop)
        self.n_tracks = int(num(d.get("tracks"), 1, cp.TRACKS, 1))
        self.track_fx = self._tfx_from(d.get("track_fx"))
        self._cr_set(d.get("credits"))
        self._cr_cache = None
        self.active_track = 0
        missing, idx_map = [], {}
        for old_i, e in enumerate(d.get("clips") or []):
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
            clipinfo.apply_info(c, e.get("title"), e.get("artist"), e.get("source"), e.get("credit", True))
            c.cfx, c.cfy, c.czoom = crd.clamp_view(e.get("cview"))
            tr = e.get("trim")
            c.trim = (int(tr[0]), int(tr[1])) if isinstance(tr, list) and len(tr) == 2 and all(isinstance(x, int) and not isinstance(x, bool) for x in tr) \
                and tr[0] >= 0 and tr[1] >= 1 else None
            idx_map[old_i] = len(self.clips)             # Index in der Bibliothek kann sich verschieben (fehlende Dateien)
            self.clips.append(c)
            self._load_clip(c)
        dropped = 0
        if isinstance(d.get("segments"), list):
            for sd in d["segments"]:
                sg = cp.Seg.from_dict(sd)
                if sg.kind == "clip":
                    if sg.clip not in idx_map:
                        dropped += 1                      # gehoert zu einer fehlenden Datei
                        continue
                    sg.clip = idx_map[sg.clip]
                self.segs.append(sg)
        else:                                             # Projekt aus Version 1: Clips der Reihe nach auf die Zeitleiste
            for ci in range(len(self.clips)):
                self.segs.append(cp.Seg(kind="clip", clip=ci, start=ci * SEG_DEFAULT_BEATS, length=SEG_DEFAULT_BEATS))
        if dropped:
            missing.append("%d Segment(e) ohne Clip" % dropped)
        self._refresh_list()
        sel = d.get("selected")
        if self.clips:
            self.select(sel if isinstance(sel, int) and 0 <= sel < len(self.clips) else 0)
        ss = d.get("selected_seg")
        self.select_seg(ss if isinstance(ss, int) and 0 <= ss < len(self.segs) else None)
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
        self._undo_reset()
        self._update_title()
        if missing:
            self.set_status("Projekt geöffnet - FEHLENDE DATEIEN: %s (Ordner verschoben? Clips neu hinzufügen)" % ", ".join(missing), warn=True)
        else:
            self.set_status("Projekt geöffnet: %s (%d Clips, %d Segmente%s)" % (os.path.basename(path), len(self.clips),
                                                                           len(self.segs), ", mit Lied" if song else ""))
        return True

    # ---------------------------------------------------------------- Export: das ganze Projekt als EIN Video
    def _export_info(self, res):
        """(Text, Warnung) fuer den Export-Dialog: Bildgroesse, Segmente, Dauer, kleine Quellen."""
        clip_segs = [s for _, s in self._clip_segs() if 0 <= s.clip < len(self.clips)]
        w, h = cp.canvas_size(self.aspect_var.get(), cp.RESOLUTIONS.get(res, 720))
        dur = max([s.end for s in self.segs], default=0.0) * 60.0 / self.bpm
        n_aud = sum(1 for s in clip_segs if s.audio and s.volume > 0 and (self.clips[s.clip].ana or {}).get("has_audio"))
        text = "%dx%d  ·  %d Clip-Segmente, %d Text(e)  ·  Dauer %s\nTon: %s%s" % (
            w, h, len(clip_segs), sum(1 for s in self.segs if s.kind == "text"), fmt_time(dur),
            ("Lied %d %%" % round(self._vol() * 100)) if self.song else "kein Lied",
            (", Video-Ton in %d Segment(en)" % n_aud) if n_aud else "")
        widths = [self.clips[s.clip].ana["width"] for s in clip_segs if self.clips[s.clip].ana]
        warn = ""
        if widths and w > 2 * max(widths):
            warn = ("Hinweis: Die Quellen sind höchstens %d px breit. Bei %d px Breite werden sie stark hochskaliert und wirken "
                    "weich - eine niedrigere Auflösung ist hier meist sinnvoller." % (max(widths), w))
        return text, warn

    def export_dialog(self):
        if self.exporting:
            return
        clip_segs = [s for _, s in self._clip_segs() if 0 <= s.clip < len(self.clips)]
        if not clip_segs:
            messagebox.showinfo("Export", "Die Zeitleiste enthält noch keine Clip-Segmente.")
            return
        if any(not self.clips[s.clip].ready for s in clip_segs):
            messagebox.showinfo("Export", "Einige Clips werden noch geladen. Bitte einen Moment warten.")
            return
        d = tk.Toplevel(self.root)
        d.title("Exportieren")
        d.configure(bg=C["raised"])
        d.transient(self.root)
        d.grab_set()
        fmt, res, fps = tk.StringVar(value="mp4"), tk.StringVar(value=self.res_var.get()), tk.StringVar(value=self.fps_var.get())
        until = tk.StringVar(value="Ende der Segmente")
        name = tk.StringVar(value=os.path.splitext(os.path.basename(self.project_path))[0] if self.project_path else "rhythmloop")
        folder = tk.StringVar(value=os.path.join(os.path.expanduser("~"), "Videos"))
        pad = dict(padx=14, pady=4)
        tk.Label(d, text="// EXPORT - ein fertiges Video", fg=C["accent"], bg=C["raised"], font=self.f_head).grid(
            row=0, column=0, columnspan=3, sticky="w", **pad)
        info = self._label(d, "", dim=False, wraplength=420)
        warn = tk.Label(d, text="", fg=C["accent"], bg=C["raised"], font=self.f_small, wraplength=420, justify="left", anchor="w")

        def refresh(*_):
            t, w = self._export_info(res.get())
            info.configure(text=t)
            warn.configure(text=w)
        res.trace_add("write", refresh)
        rows = (("Format", self._combo(d, fmt, ["mp4", "gif"], 10)),
                ("Auflösung", self._combo(d, res, list(cp.RESOLUTIONS), 10)),
                ("Bilder/Sekunde", self._combo(d, fps, ["24", "25", "30", "50", "60"], 10)),
                ("Länge", self._combo(d, until, ["Ende der Segmente", "Bis Liedende"], 20)))
        for r, (lab, widget) in enumerate(rows, 1):
            self._label(d, lab).grid(row=r, column=0, sticky="w", **pad)
            widget.grid(row=r, column=1, sticky="w", **pad)
        info.grid(row=5, column=0, columnspan=3, sticky="w", **pad)
        warn.grid(row=6, column=0, columnspan=3, sticky="w", **pad)
        self._label(d, "Dateiname").grid(row=7, column=0, sticky="w", **pad)
        mk = lambda v, w_: tk.Entry(d, textvariable=v, width=w_, bg=C["field"], fg=C["text"], insertbackground=C["cyan"], relief="flat",    # noqa: E731
                                    highlightthickness=1, highlightbackground=C["line2"], highlightcolor=C["cyan"], font=self.f_small)
        mk(name, 30).grid(row=7, column=1, columnspan=2, sticky="w", **pad)
        self._label(d, "Zielordner").grid(row=8, column=0, sticky="w", **pad)
        mk(folder, 42).grid(row=8, column=1, sticky="w", **pad)
        self._btn(d, "...", lambda: folder.set(filedialog.askdirectory(parent=d, initialdir=folder.get()) or folder.get()),
                  w=40, bg=C["raised"]).grid(row=8, column=2, **pad)
        self._label(d, "Mit Lied: Ton ab Schlag 1 (nur MP4). GIF hat keinen Ton.").grid(row=9, column=0, columnspan=3, sticky="w", **pad)
        bar = tk.Frame(d, bg=C["raised"])
        bar.grid(row=10, column=0, columnspan=3, sticky="e", **pad)
        self._btn(bar, "Abbrechen", d.destroy, w=100, bg=C["raised"]).pack(side="left", padx=6)
        self._btn(bar, "Export starten", lambda: (d.destroy(), self.export(fmt.get(), res.get(), int(fps.get()), folder.get(),
                                                                          name.get(), until.get() == "Bis Liedende")),
                  primary=True, w=130, bg=C["raised"]).pack(side="left")
        refresh()

    def export(self, fmt, res, fps, folder, name, until_song=False, on_done=None):
        """Das gesamte Projekt (alle Segmente, Uebergaenge, Text, Lied) als EIN Video schreiben."""
        os.makedirs(folder, exist_ok=True)
        size = cp.canvas_size(self.aspect_var.get(), cp.RESOLUTIONS.get(res, 720))
        base = re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "rhythmloop"
        out, n = os.path.join(folder, "%s.%s" % (base, fmt)), 1
        while os.path.exists(out):                      # nie ein vorhandenes Video ueberschreiben
            n += 1
            out = os.path.join(folder, "%s_%d.%s" % (base, n, fmt))
        self.exporting = True
        self.btn_export.set_enabled(False)
        # Momentaufnahme: waehrend des Exports darf man weiterarbeiten, ohne das Ergebnis zu veraendern
        segs = [cp.Seg.from_dict(s.to_dict()) for s in self.segs]
        clips = [types.SimpleNamespace(path=c.path, ana=c.ana, plan=c.plan) for c in self.clips]
        clocks = {i: self.bass_clock() for i, c in enumerate(self.clips) if self._eff_ref(c) == "bass"}
        bpm, song, off, fade, vol = self.bpm, self.song, self.offset(), self._fade(), self._vol()
        onsets, bar_beats = list(self._onsets_beats()), self.bar
        track_fx = {k: [dict(e) for e in v] for k, v in self.track_fx.items()}
        cr_entries = self._cr_entries() if segs else []
        cr_spec = {"entries": cr_entries, "settings": dict(self.credits), "start": self.credits_start()} if cr_entries else None

        def work():
            def prog(k, total):
                self._post(lambda: self.set_status("Exportiere %s ... %d %%" % (os.path.basename(out), 100 * k // max(total, 1))))
            return cp.export_project(segs, clips, bpm, size, int(fps), out,
                                     audio=song["path"] if song and fmt == "mp4" else None, audio_offset=off,
                                     clocks=clocks, fade=fade, until_song=until_song, progress=prog, song_volume=vol,
                                     onsets=onsets, bar_beats=bar_beats, track_fx=track_fx, credits=cr_spec)

        def done(res_):
            self.exporting = False
            self.btn_export.set_enabled(True)
            kind, p = res_
            if kind == "err":
                self.set_status("Export fehlgeschlagen: %s" % p, warn=True)
            else:
                self.set_status("Export fertig: %s (%dx%d, %s)" % (p["out"], p["size"][0], p["size"][1], fmt_time(p["duration"])))
                if on_done is None and messagebox.askyesno("Export fertig", "%s\n%dx%d, %s\n\nOrdner öffnen?" % (
                        p["out"], p["size"][0], p["size"][1], fmt_time(p["duration"]))):
                    self._open_folder(folder)
            if on_done:
                on_done(res_)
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
    """Treibt das echte Fenster programmatisch wie ein Mensch. Wirft AssertionError bei Fehlern."""
    import shutil
    import tempfile
    import updater as up_
    tmp = tempfile.mkdtemp(prefix="rl_selftest_")
    os.environ["APPDATA"] = tmp          # Einstellungen des Selbsttests nicht in die echten schreiben
    app._settings = {}
    app.ask_clip_info.set(False)                                  # kein Dialog beim Hinzufuegen (blockiert den Test)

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

    ready = lambda: all(c.ready for c in app.clips) and not app._song_busy        # noqa: E731
    ev = lambda x, y: types.SimpleNamespace(x=x, y=y)                              # noqa: E731
    tt = lambda b: b * 60.0 / app.bpm                                              # Beats -> Sekunden   # noqa: E731
    csegs = lambda: sorted((s for s in app.segs if s.kind == "clip"), key=lambda s: s.start)   # noqa: E731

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

    # ---- 1) Clips landen fest hintereinander auf der Video-Spur; Lied wird analysiert
    app.add_clips([g1, g2])
    app.load_song(wv)
    pump(until=ready and (lambda: ready() and app.song is not None))
    assert abs(app.bpm - bpm) < 1.5, "BPM %s" % app.bpm
    assert app.song["bar"] == 4
    assert app.song_band == "bass", "Auto haette das Bass-Raster waehlen muessen (laute Hi-Hats): %s" % app.song_band
    assert 25 <= len(app.bass_abs) <= 45, "Bass-Hits: %d" % len(app.bass_abs)
    assert len(app.segs) == 2 and [s.start for s in app.segs] == [0.0, SEG_DEFAULT_BEATS], [(s.start, s.length) for s in app.segs]
    assert len(app._tl_items) == 2 and app.prog is not None, "Zeitleiste/Programm-Vorschau fehlen"
    p0 = app._render_program(tt(2.0))
    assert p0.shape == (app.pv_size[1], app.pv_size[0], 3) and p0.max() > 0, "Programm-Bild leer"

    # ---- 2) Abspielen: Programm-Vorschau wechselt Bilder, Position laeuft
    shown = set()
    app.play()
    t_end = time.time() + 1.2
    while time.time() < t_end:
        app.root.update()
        shown.add(app.pv.itemcget(app.prog["img"], "image"))
        time.sleep(0.01)
    app.pause()
    assert app.pos > 0.8, "Wiedergabe lief nicht (pos=%.2f)" % app.pos
    assert len(shown) >= 3, "Programm-Vorschau zeigt keine wechselnden Bilder: %s" % shown
    app.seek(0.0)

    # ---- 2b) Lautstaerke WAEHREND der Wiedergabe: Ton setzt nahtlos neu an, ohne Pause/Play
    class FakeWS:                                                  # Attrappe fuer winsound: merkt sich jede abgespielte Datei
        SND_PURGE, SND_FILENAME, SND_ASYNC, SND_MEMORY = 0x40, 0x20000, 1, 4

        def __init__(self):
            self.plays = []

        def PlaySound(self, sound, flags):
            if sound is None:
                return
            with wave.open(sound, "rb") as w:
                data = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768.0
            self.plays.append((len(data) // 2, float(np.sqrt(np.mean(np.square(data))))))

    real_audio, fake = app.audio, FakeWS()
    app.audio = Audio(fake)
    app.vol_var.set(100)
    app._sync_audio(force=True)
    assert app.audio.pcm, "Mischung fuer die Wiedergabe fehlt"
    app.seek(0.0)
    app.play()
    pump(0.5)
    assert len(fake.plays) == 1, "Wiedergabe startet genau einmal: %d" % len(fake.plays)
    pump(0.6)
    assert len(fake.plays) == 1, "ohne Aenderung darf der Ton nicht neu ansetzen"
    first, pos_before = fake.plays[-1], app.pos
    app.vol_var.set(40)                                            # Regler waehrend der Wiedergabe
    pump(until=lambda: len(fake.plays) > 1, timeout=5)
    second = fake.plays[-1]
    assert app.playing, "Wiedergabe darf nicht stoppen"
    assert abs(second[1] / first[1] - 0.4) < 0.1, "neue Lautstaerke nicht in der neuen Wiedergabe: %.2f" % (second[1] / first[1])
    start_t = (len(app.audio.pcm) // 4 - second[0]) / cp.RATE      # an welcher Zeitleisten-Stelle setzt der neue Ton ein?
    assert pos_before <= start_t <= app.pos + 0.5, "Ton setzt an falscher Stelle ein: %.2f (Bild bei %.2f)" % (start_t, app.pos)
    assert app.pos > pos_before, "Bild lief nicht weiter"
    n_plays = len(fake.plays)
    for v in (30, 35, 45, 20, 60):                                 # Regler ziehen: nur EIN Neustart am Ende
        app.vol_var.set(v)
        pump(0.04)
    pump(until=lambda: len(fake.plays) > n_plays, timeout=5)
    pump(0.5)
    assert len(fake.plays) == n_plays + 1, "Reglerziehen: %d statt 1 Neustart" % (len(fake.plays) - n_plays)
    app.pause()
    app.audio, _ = real_audio, app.vol_var.set(100)
    app.seek(0.0)

    # ---- 2c) Rueckgaengig / Wiederholen (Strg+Z / Strg+Y) und Bibliothek vs. Zeitleiste
    app.select_seg(None)
    app._undo_tick(force=True)
    base_sig, base_depth = app._capture()["sig"], len(app._undo)
    ppb0 = app.tl.winfo_width() / app._view()[1] * spb

    # Segment loeschen -> rueckgaengig -> wiederholen
    n = len(app.segs)
    app.select_seg(1)
    app.delete_seg()
    assert len(app.segs) == n - 1
    assert app.undo() and len(app.segs) == n and app._capture()["sig"] == base_sig, "Undo: Loeschen"
    assert app.redo() and len(app.segs) == n - 1, "Redo"
    assert app.undo() and app._capture()["sig"] == base_sig
    assert len(app._undo) == base_depth, "Verlauf waechst nach Undo nicht weiter: %d statt %d" % (len(app._undo), base_depth)

    # Ein Ziehen = EIN Schritt (auch mit vielen Mausbewegungen)
    app.select_seg(None)
    app._undo_tick(force=True)
    d0 = len(app._undo)
    start0 = app.segs[1].start
    item1 = next(it for it in app._tl_items if it[4] == 1)
    cx, cy = (item1[0] + item1[2]) / 2, (item1[1] + item1[3]) / 2
    app._tl_press(ev(cx, cy))
    for k in range(1, 8):
        app._tl_drag(ev(cx + k * 0.6 * ppb0, cy))
        pump(0.02)
    app._tl_release(ev(cx, cy))
    app._undo_tick(force=True)
    assert app.segs[1].start != start0 and len(app._undo) == d0 + 1, "Ziehen muss EIN Verlaufsschritt sein (%d)" % (len(app._undo) - d0)
    assert app.undo() and app.segs[1].start == start0, "Undo nach Ziehen"
    assert app.redo() and app.segs[1].start != start0
    assert app.undo()

    # Tippen im Text: mehrere schnelle Aenderungen = EIN Schritt; Hinzufuegen ist ein eigener Schritt
    app.pos = tt(2.0)
    app.add_text()
    pump(0.7)
    ti = app.sel_seg
    for txt in ("A", "AB", "ABC", "ABCD"):
        app.s_text.delete("1.0", "end")
        app.s_text.insert("1.0", txt)
        app._apply_seg()
    pump(0.7)
    assert app.segs[ti].text == "ABCD"
    assert app.undo() and app.segs[ti].text == "Text", "Tippen: ein Undo muss den ganzen Text zuruecknehmen"
    assert app.undo() and not any(sg.kind == "text" for sg in app.segs), "Undo: Text-Segment entfernen"
    assert app._capture()["sig"] == base_sig

    # BPM und Lautstaerke
    app.bpm_var.set(100.0)
    pump(0.7)
    assert app.undo() and abs(app.bpm - 128.0) < 1e-6, "Undo: BPM"
    assert app.redo() and abs(app.bpm - 100.0) < 1e-6
    assert app.undo() and abs(app.bpm - 128.0) < 1e-6

    # Bibliothek vs. Zeitleiste: derselbe Clip mehrfach, gezieltes Entfernen, nichts geht ungefragt verloren
    ca = app.clips[0]
    app.select(0)
    app.add_selected_to_timeline()                                  # 'Nochmal einsetzen'
    pump(0.7)
    uses = lambda: [i for i, sg in enumerate(app.segs) if sg.kind == "clip" and sg.clip == 0]     # noqa: E731
    assert len(uses()) == 2 and len(app.clips) == 2, "Nochmal einsetzen legt kein zweites Segment an"
    assert "×2" in app.lst.get(0), "Liste zeigt die Nutzung nicht: %r" % app.lst.get(0)
    n_clips, n_segs = len(app.clips), len(app.segs)
    app.add_clips([g1])                                             # dieselbe Datei nochmal: KEIN zweiter Listeneintrag
    assert len(app.clips) == n_clips and len(app.segs) == n_segs + 1 and len(uses()) == 3, "doppelter Listeneintrag"
    assert app.undo() and len(uses()) == 2
    # 'Abbrechen': nichts passiert
    app.select_seg(uses()[0])
    app.ask_ync = lambda *a, **k: None
    app.remove_clip()
    assert len(app.clips) == 2 and len(uses()) == 2, "Abbrechen darf nichts entfernen"
    # 'Nein': nur das gewaehlte Segment, der Clip bleibt in der Liste
    app.ask_ync = lambda *a, **k: False
    app.remove_clip()
    assert len(app.clips) == 2 and len(uses()) == 1, "Nur-Segment-Entfernen: %d Segmente" % len(uses())
    assert app.undo() and len(uses()) == 2
    # 'Ja': Clip UND alle Segmente - rueckgaengig stellt dasselbe Clip-Objekt samt Segmenten wieder her
    app.select_seg(uses()[0])
    app.ask_ync = lambda *a, **k: True
    other_segs = sum(1 for sg in app.segs if sg.kind == "clip" and sg.clip == 1)              # Segmente des anderen Clips
    assert other_segs >= 1
    app.remove_clip()
    assert len(app.clips) == 1 and ca not in app.clips, "Ja: Clip muss aus der Liste verschwinden"
    assert sum(1 for sg in app.segs if sg.kind == "clip") == other_segs and all(sg.clip == 0 for sg in app.segs if sg.kind == "clip"), \
        "Ja: alle Segmente des Clips muessen weg sein, die des anderen Clips bleiben (Index nachgezogen)"
    assert app.undo()
    assert app.clips[0] is ca and ca.ready and len(uses()) == 2, "Undo muss denselben (schon geladenen) Clip wiederherstellen"
    assert app.redo() and ca not in app.clips
    assert app.undo() and app.clips[0] is ca
    # Clip ohne Segment: entfernen ohne Rueckfrage
    app.ask_ync = app.ask_yn = lambda *a, **k: (_ for _ in ()).throw(AssertionError("unerwartete Rueckfrage"))
    for i in reversed(uses()):
        del app.segs[i]
    app.select(0)
    app.remove_clip()
    assert ca not in app.clips
    assert app.undo()
    # zurueck auf den Ausgangszustand
    while len(app._undo) > base_depth:
        assert app.undo()
    assert app._capture()["sig"] == base_sig, "Verlauf fuehrt nicht auf den Ausgangszustand zurueck"
    app.ask_ync, app.ask_yn = messagebox.askyesnocancel, messagebox.askyesno
    assert app.redo(), "Wiederholen nach dem Zurueckrollen muss moeglich sein"
    assert app.undo()
    assert app._capture()["sig"] == base_sig

    # ---- 3) Segmente mit der Maus bedienen: verschieben (rastet auf Beats), Kanten ziehen, Nachbarn blockieren
    W = app.tl.winfo_width()
    ppb = W / app._view()[1] * spb                                  # Pixel pro Beat
    item = lambda i: next(it for it in app._tl_items if it[4] == i)   # noqa: E731
    x0, y0, x1, y1, _ = item(1)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    app._tl_press(ev(cx, cy))
    assert app.sel_seg == 1 and app._drag["zone"] == "m", "Segment nicht ausgewaehlt"
    assert app.clip is app.clips[1], "Rhythmus-Optionen gehoeren nicht zum gewaehlten Segment"
    app._tl_drag(ev(cx + 2.2 * ppb, cy))
    assert app.segs[1].start == SEG_DEFAULT_BEATS + 2, "Verschieben rastet nicht auf Beats: %s" % app.segs[1].start
    app._tl_drag(ev(cx - 2 * ppb, cy))                              # nach links, aber nicht ueber die Mitte: Nachbar (Ende bei 8) haelt an
    assert app.segs[1].start == SEG_DEFAULT_BEATS, "Segment ueberlappt den Nachbarn: %s" % app.segs[1].start
    app._tl_drag(ev(cx - 9 * ppb, cy))                              # ueber die Mitte des Nachbarn: Plaetze werden getauscht
    assert app.segs[1].start == 0.0 and app.segs[0].start == app.segs[1].end, "Tausch beim Ziehen nach links"
    app._tl_drag(ev(cx - 2 * ppb, cy))                              # zurueck: Ausgangslage
    assert app.segs[1].start == SEG_DEFAULT_BEATS and app.segs[0].start == 0.0
    app._tl_release(ev(cx, cy))
    x0, y0, x1, y1, _ = item(1)
    app._tl_press(ev(x1 - 3, (y0 + y1) / 2))                        # rechte Kante
    assert app._drag["zone"] == "r"
    app._tl_drag(ev(x1 - 3 + 3.1 * ppb, cy))
    app._tl_release(ev(0, 0))
    assert app.segs[1].length == SEG_DEFAULT_BEATS + 3, "Verlaengern: %s" % app.segs[1].length
    x0, y0, x1, y1, _ = item(1)
    end_before = app.segs[1].end
    app._tl_press(ev(x0 + 3, (y0 + y1) / 2))                        # linke Kante
    assert app._drag["zone"] == "l"
    app._tl_drag(ev(x0 + 3 + 2.1 * ppb, cy))
    app._tl_release(ev(0, 0))
    assert app.segs[1].start == SEG_DEFAULT_BEATS + 2 and abs(app.segs[1].end - end_before) < 1e-9, (app.segs[1].start, app.segs[1].end)
    x0, y0, x1, y1, _ = item(0)
    app._tl_press(ev(x1 - 3, (y0 + y1) / 2))                        # rechte Kante von Segment 1: darf Segment 2 nicht beruehren
    app._tl_drag(ev(x1 - 3 + 6 * ppb, cy))
    app._tl_release(ev(0, 0))
    assert app.segs[0].end <= app.segs[1].start + 1e-9, "Segmente ueberlappen: %s / %s" % (app.segs[0].end, app.segs[1].start)
    app.segs[0].length = SEG_DEFAULT_BEATS
    app.pack_video()                                                # Aneinanderreihen schliesst Luecken
    cs = csegs()
    assert cs[0].start == 0.0 and abs(cs[1].start - cs[0].end) < 1e-9, [(s.start, s.end) for s in cs]
    app._tl_press(ev(-50, 5))
    app._tl_release(ev(0, 0))                                       # Klick ins Leere = Scrubben (kein Segment gewaehlt/gezogen)

    # ---- 3b) Umsortieren per Ziehen: ueber den Nachbarn ziehen = Plaetze tauschen (auch an mehreren vorbei)
    app.select_seg(None)
    app._undo_tick(force=True)
    sig_3b, depth_3b = app._capture()["sig"], len(app._undo)
    ppb = app.tl.winfo_width() / app._view()[1] * spb
    item = lambda s: next(it for it in app._tl_items if it[4] == app.segs.index(s))   # noqa: E731
    first, second = csegs()[0], csegs()[1]
    la, lb, clip_first, clip_second = first.length, second.length, first.clip, second.clip
    x0, y0, x1, y1, _ = item(first)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    app._tl_press(ev(cx, cy))
    app._tl_drag(ev(cx + 0.5 * ppb, cy))                            # kaum bewegt: gleiche Reihenfolge
    assert csegs()[0] is first, "zu frueh umsortiert"
    app._tl_drag(ev(cx + (la / 2 + lb / 2 + 1) * ppb, cy))          # ueber die Mitte des Nachbarn
    cs = csegs()
    assert cs[0] is second and cs[1] is first, "Plaetze nicht getauscht"
    assert cs[0].start == 0.0 and abs(cs[1].start - cs[0].end) < 1e-9, "nach dem Tausch Luecke/Ueberlappung: %s" % [(s.start, s.end) for s in cs]
    app._tl_drag(ev(cx, cy))                                        # zurueck an die Ausgangsstelle: alles wie vorher
    assert csegs()[0] is first and first.start == 0.0 and abs(second.start - first.end) < 1e-9, "Umsortieren nicht umkehrbar"
    app._tl_drag(ev(cx + (la / 2 + lb / 2 + 1) * ppb, cy))
    app._tl_release(ev(cx, cy))
    app._undo_tick(force=True)
    assert [s.clip for s in csegs()[:2]] == [clip_second, clip_first]
    assert len(app._undo) == depth_3b + 1, "Umsortieren muss EIN Verlaufsschritt sein"
    assert app.undo() and [s.clip for s in csegs()[:2]] == [clip_first, clip_second], "Undo: Umsortieren"
    # an ZWEI Segmenten vorbei: letztes Segment nach ganz vorn ziehen
    app.select_seg(app.segs.index(csegs()[0]))
    app.duplicate_seg()                                             # dritter Clip hinten
    pump(0.7)
    cs = csegs()
    assert len(cs) == 3, "Duplizieren: %d Clip-Segmente (%s)" % (len(cs), [(x.clip, x.start, x.length) for x in cs])
    order_before = [s.clip for s in cs]
    last = cs[2]
    x0, y0, x1, y1, _ = item(last)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    app._tl_press(ev(cx, cy))
    app._tl_drag(ev(cx - (last.start + 2) * ppb, cy))               # weit nach links, ueber beide Nachbarn
    app._tl_release(ev(cx, cy))
    cs = csegs()
    assert cs[0] is last and [s.clip for s in cs] == [order_before[2], order_before[0], order_before[1]], "an zwei Segmenten vorbei"
    assert cs[0].start == 0.0 and all(abs(b.start - a.end) < 1e-9 for a, b in zip(cs, cs[1:])), "Luecken nach dem Umsortieren"
    # Luecken zwischen Segmenten bleiben beim Tausch erhalten
    app.undo()
    app.undo()
    # Magnet an Segmentkanten
    a, b = csegs()[0], csegs()[1]
    app.pos = 0.0
    app.magnet_var.set(True)
    assert app._snap_edges(b.start + 0.1, 4.0, b, 0.2) == a.end, "Magnet: Start soll an Kante rasten"
    assert app._snap_edges(a.end - 4.0 - 0.1, 4.0, b, 0.2) == a.end - 4.0, "Magnet: Ende soll an Kante rasten"
    assert app._snap_edges(a.end + 5.0, 2.0, b, 0.2) == a.end + 5.0, "ausserhalb der Reichweite nichts aendern"
    # Loeschen + Luecke schliessen
    app.select_seg(app.segs.index(csegs()[0]))
    app.duplicate_seg()
    pump(0.7)
    cs = csegs()
    assert len(cs) == 3, "Duplizieren: %d Clip-Segmente" % len(cs)
    mid, tail = cs[1], cs[2]
    tail_start, mid_len = tail.start, mid.length
    app.select_seg(app.segs.index(mid))
    app.delete_seg(ripple=True)
    cs = csegs()
    assert len(cs) == 2 and abs(cs[1].start - (tail_start - mid_len)) < 1e-9 and abs(cs[1].start - cs[0].end) < 1e-9, \
        "Luecke wurde nicht geschlossen: %s" % [(s.start, s.end) for s in cs]
    app.undo()
    app.select_seg(app.segs.index(csegs()[1]))
    app.delete_seg()                                                # ohne Ripple bleibt die Luecke
    cs = csegs()
    assert len(cs) == 2 and cs[1].start > cs[0].end + 1e-9, "normales Loeschen darf nachfolgende Segmente nicht verschieben"
    while len(app._undo) > depth_3b:
        assert app.undo()
    assert app._capture()["sig"] == sig_3b, "Zustand nach den Umsortier-Tests nicht wiederhergestellt"

    # ---- 4) Uebergang, Ein-/Ausblenden und Text (Text = eigenes Segment)
    cs = csegs()                                                    # frisch: nach Undo sind die Segment-Objekte neu aufgebaut
    app.select_seg(app.segs.index(cs[1]))
    cut = cs[1].start
    app.s_trans.set(cp.TRANSITIONS["fade"])
    app.s_tbeats.set(2.0)
    app.s_fin.set(0.5)
    app._apply_seg()
    assert cs[1].trans == "fade" and cs[1].trans_beats == 2.0 and cs[1].fade_in == 0.5
    before, mid, after = (app._render_program(tt(b)) for b in (cut - 2.0, cut, cut + 2.0))
    assert not np.array_equal(mid, before) and not np.array_equal(mid, after), "Uebergang wirkt nicht"
    app.pos = tt(cut + 1)
    app.add_text()
    ti = app.sel_seg
    assert app.segs[ti].kind == "text" and app.seg_text_f.winfo_manager(), "Text-Segment nicht angelegt"
    app.s_text.delete("1.0", "end")
    app.s_text.insert("1.0", "HALLO\nWELT")
    app.s_size.set(14.0)
    app.s_ain.set(cp.TEXT_IN["none"])
    app.s_aout.set(cp.TEXT_OUT["none"])
    app._apply_seg()
    assert app.segs[ti].text == "HALLO\nWELT" and app.segs[ti].size == 14.0
    with_text = app._render_program(tt(cut + 2.0))
    keep = app.segs.pop(ti)
    without = app._render_program(tt(cut + 2.0))
    app.segs.insert(ti, keep)
    assert np.abs(with_text.astype(int) - without.astype(int)).sum() > 1000, "Text ist im Programm-Bild nicht sichtbar"
    assert np.array_equal(app._render_program(tt(cut + 20.0)), app._render_program(tt(cut + 21.0))), "Text steht ausserhalb seines Segments"
    app.select_seg(ti)
    assert app._text_lanes() == {ti: 0}
    assert any(it[4] == ti for it in app._tl_items), "Text-Segment fehlt in der Zeitleiste"

    # ---- 5) Teilen, Duplizieren, Reihenfolge, Loeschen
    first = csegs()[0]
    app.select_seg(app.segs.index(first))
    app.seek(tt(4.0))
    n_before = len(csegs())
    app.split_seg()
    cs = csegs()
    assert len(cs) == n_before + 1 and (cs[0].start, cs[0].length, cs[1].start) == (0.0, 4.0, 4.0), [(s.start, s.length) for s in cs]
    assert cs[1].trans == "none", "Teil 2 darf keinen Uebergang erben"
    app.select_seg(app.segs.index(cs[0]))
    c0_clip, c1_clip = cs[0].clip, cs[1].clip
    app.move_seg_order(1)                                            # erstes Segment hinter das zweite
    cs2 = csegs()
    assert cs2[0].start == 0.0 and abs(cs2[1].start - cs2[0].end) < 1e-9, "Reihenfolge-Tausch laesst Luecke/Ueberlappung"
    app.move_seg_order(-1)
    assert csegs()[0] is cs[0], "Tausch nicht umkehrbar"
    n_before = len(app.segs)
    app.duplicate_seg()
    assert len(app.segs) == n_before + 1
    app.delete_seg()
    assert len(app.segs) == n_before and app.sel_seg is None

    # ---- 6) Ansichten + Projektformat
    app.view_var.set("Clips")
    app._on_view()
    assert len(app.tiles) == 2 and app.prog is None, "Clip-Ansicht"
    app.view_var.set("Programm")
    app._on_view()
    assert app.prog is not None
    app.aspect_var.set("9:16")
    pump(0.3)
    pw, ph = app.pv_size
    assert abs(pw / ph - 9 / 16) < 0.08, "Vorschau folgt dem Bildformat nicht: %s" % (app.pv_size,)

    # ---- 7) Bass-Hits, Beats pro Loop (Bibliotheks-Clip), Bezug Bass
    ts, ck = app.bass_times_tl()
    assert ck is not None and abs(ts[0]) < 0.05, "erster Bass-Hit nicht bei Schlag 1: %s" % ts[:2]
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
    app.o_ref.set("Bass-Hits")
    app._apply_opts()
    assert c0.ref == "bass" and app._eff_ref(c0) == "bass", "Bass-Bezug nicht aktiv"
    i = 2 * c0.bpl
    assert c0.plan.frame_at(ck.u(ts[i])) == c0.plan.anchor, "Treffer liegt nicht auf dem Bass-Hit"
    old = len(app.bass_abs)
    app.sens_var.set(0.4)
    assert len(app.bass_abs) <= old
    app.sens_var.set(1.0)

    # ---- 8) Projekt speichern und spaeter weiterbearbeiten (inkl. Segmente, Uebergang, Text)
    pj = os.path.join(tmp, "proj", "test" + PROJECT_EXT)
    os.makedirs(os.path.dirname(pj))
    app.vol_var.set(80)                  # Lautstaerke gehoert zum Projekt
    assert app.is_dirty(), "geaenderter Zustand muss als ungespeichert gelten"
    assert app.save_project(path=pj), "Speichern fehlgeschlagen"
    assert not app.is_dirty() and app.project_path == pj
    state = lambda: ([(c.name, c.bpl, c.bpl_auto, c.pingpong, c.reverse, c.shift, c.ref, c.auto_mode, c.anchor, c.snap)       # noqa: E731
                      for c in app.clips], [s.to_dict() for s in app.segs], round(app.bpm, 2), round(app.offset_adj, 3),
                     app.aspect_var.get(), app.res_var.get(), app.fps_var.get(), app.band_var.get(), round(app._sens(), 2), round(app._vol(), 2))
    saved = state()
    with open(pj, encoding="utf-8") as fh:
        data = json.load(fh)
    assert data["version"] == 2 and len(data["segments"]) == len(app.segs) and data["song"]["path"] == wv
    assert any(s["kind"] == "text" and s["text"] == "HALLO\nWELT" for s in data["segments"])
    app._reset_project()
    assert not app.clips and not app.segs and app.song is None and not app.is_dirty()
    assert app.load_project(pj)
    pump(until=lambda: ready() and app.song is not None)
    assert state() == saved, "Projekt nicht identisch wiederhergestellt:\n%s\n%s" % (state(), saved)
    pump(1.2)
    assert not app.is_dirty(), "frisch geoeffnetes Projekt darf nicht als geaendert gelten"
    seg = csegs()[0]
    app.select_seg(app.segs.index(seg))
    seg.length += 1
    assert app.is_dirty(), "Segment-Aenderung wird nicht als ungespeichert erkannt"
    seg.length -= 1
    # verschobener Ordner: relative Pfade
    moved = os.path.join(tmp, "moved", "proj")
    shutil.copytree(os.path.join(tmp, "proj"), moved)
    for f_ in (g1, g2, wv):
        shutil.copy(f_, os.path.join(moved, os.path.basename(f_)))
    d2 = json.load(open(pj, encoding="utf-8"))
    for e_ in d2["clips"] + [d2["song"]]:
        e_["rel"] = os.path.basename(e_["path"])
        e_["path"] = "/gibt/es/nicht/" + os.path.basename(e_["path"])
    pj2 = os.path.join(moved, "moved" + PROJECT_EXT)
    json.dump(d2, open(pj2, "w", encoding="utf-8"))
    assert app.load_project(pj2)
    pump(until=lambda: ready() and app.song is not None)
    assert len(app.clips) == 2 and len(app.segs) == len(saved[1]) and "FEHLEND" not in app.status.cget("text").upper()
    # fehlende Datei: ihre Segmente entfallen, Index der anderen Clips wird nachgezogen
    d3 = json.load(open(pj, encoding="utf-8"))
    d3["clips"][0]["path"] = "/gibt/es/nicht/weg.gif"
    d3["clips"][0].pop("rel", None)
    pj3 = os.path.join(tmp, "proj", "missing" + PROJECT_EXT)
    json.dump(d3, open(pj3, "w", encoding="utf-8"))
    assert app.load_project(pj3)
    assert len(app.clips) == 1 and "weg.gif" in app.status.cget("text"), app.status.cget("text")
    assert all(s.clip == 0 for s in app.segs if s.kind == "clip"), "Segment-Indizes nicht nachgezogen"
    assert len([s for s in app.segs if s.kind == "clip"]) == sum(1 for s in saved[1] if s["kind"] == "clip" and s["clip"] == 1)
    assert any(s.kind == "text" for s in app.segs), "Text-Segment ging verloren"
    # kaputte Datei: kein Absturz, alter Zustand bleibt
    bad = os.path.join(tmp, "proj", "bad" + PROJECT_EXT)
    open(bad, "w").write("{kein json")
    n_before = len(app.clips)
    assert not app.load_project(bad) and len(app.clips) == n_before
    # Projekt aus Version 1 (ohne Segmente): Clips werden der Reihe nach auf die Zeitleiste gelegt
    v1 = {"app": "RhythmLoop", "version": 1, "bpm": 128, "song": None,
          "settings": {"aspect": "orig", "fit": "cover", "fade": 0},
          "clips": [{"path": g1, "bpl": 2, "bpl_auto": False}, {"path": g2, "bpl": 4, "bpl_auto": False}]}
    pj1 = os.path.join(tmp, "proj", "v1" + PROJECT_EXT)
    json.dump(v1, open(pj1, "w", encoding="utf-8"))
    assert app.load_project(pj1)
    pump(until=ready)
    assert [(s.clip, s.start) for s in csegs()] == [(0, 0.0), (1, SEG_DEFAULT_BEATS)] and app.aspect_var.get() == "16:9"
    assert app.load_project(pj)
    pump(until=lambda: ready() and app.song is not None)
    app.vol_var.set(100)

    # ---- 9) Ton: Lied-Lautstaerke und Video-Ton (an/aus, Lautstaerke); Vorschau-Mischung = Export-Mischung
    app.vol_var.set(100)
    rms = lambda a: float(np.sqrt(np.mean(np.square(a)))) if len(a) else 0.0     # noqa: E731
    tonvid = os.path.join(tmp, "ton.mp4")
    rl._run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=96x54:rate=25:duration=2",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2", "-shortest",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", tonvid])
    app.add_clips([tonvid])
    pump(until=ready)
    vseg, gseg = csegs()[-1], csegs()[0]
    assert app.clips[vseg.clip].ana["has_audio"], "Video mit Ton nicht erkannt"
    app.select_seg(app.segs.index(gseg))
    assert str(app.chk_vaud.cget("state")) == "disabled", "GIF hat keinen Ton: Schalter muss gesperrt sein"
    app.select_seg(app.segs.index(vseg))
    assert str(app.chk_vaud.cget("state")) == "normal" and app.lbl_vaud.cget("text") == ""
    i0, i1 = int(tt(vseg.start) * cp.RATE), int(tt(vseg.end) * cp.RATE)
    base = app.build_mix_array()
    pre = slice(int(tt(1) * cp.RATE), int(tt(5) * cp.RATE))                         # nur Lied
    app.vol_var.set(50)
    assert abs(rms(app.build_mix_array()[pre]) / rms(base[pre]) - 0.5) < 0.05, "Lied-Lautstaerke wirkt nicht in der Mischung"
    app.vol_var.set(0)
    assert float(np.abs(app.build_mix_array()[pre]).max()) == 0.0, "Lautstaerke 0 muss stumm sein"
    app.vol_var.set(100)
    app.s_audio.set(True)
    app.s_vol.set(100)
    app._apply_seg()
    assert vseg.audio and vseg.volume == 1.0
    on = app.build_mix_array()
    assert rms(on[i0:i1]) > rms(base[i0:i1]) * 1.03, "Video-Ton nicht in der Mischung"
    assert np.array_equal(on[:i0 - 2000], base[:i0 - 2000]), "Video-Ton darf vor seinem Segment nichts aendern"
    app.s_vol.set(0)
    app._apply_seg()
    assert np.allclose(app.build_mix_array()[i0:i1], base[i0:i1]), "Video-Lautstaerke 0 muss wie 'aus' sein"
    app.s_vol.set(150)
    app._apply_seg()
    assert vseg.volume == 1.5
    pj4 = os.path.join(tmp, "proj", "ton" + PROJECT_EXT)
    assert app.save_project(path=pj4)
    app._reset_project()
    assert app.load_project(pj4)
    pump(until=lambda: ready() and app.song is not None)
    vs2 = csegs()[-1]
    assert vs2.audio and vs2.volume == 1.5 and abs(app._vol() - 1.0) < 1e-9, "Ton-Einstellungen nicht im Projekt gespeichert"
    app.select_seg(app.segs.index(vs2))
    app.s_audio.set(False)
    app._apply_seg()

    # ---- 10) Export: EIN Video aus der ganzen Zeitleiste, gewaehlte Aufloesung, mit Lied
    out = os.path.join(tmp, "out")
    export = lambda name, **kw: _export_and_wait(app, pump, out, name, **kw)         # noqa: E731
    path = export("mein_video")
    assert os.listdir(out) == ["mein_video.mp4"], "Export muss genau EINE Datei liefern: %s" % os.listdir(out)
    info = rl.probe(path)
    want = cp.canvas_size(app.aspect_var.get(), 480)
    assert (info["width"], info["height"]) == want, "Aufloesung %sx%s statt %s" % (info["width"], info["height"], want)
    assert abs(info["duration"] - app.play_end()) < 0.3, "Dauer %.2f statt %.2f" % (info["duration"], app.play_end())
    assert "Audio:" in rl._ffmpeg_info(path), "Lied fehlt im Export"
    export("mein_video")                                                       # gleicher Name: nichts ueberschreiben
    assert sorted(os.listdir(out)) == ["mein_video.mp4", "mein_video_2.mp4"], os.listdir(out)
    # Lautstaerke aus dem Fenster kommt im Export an (gemessen in der Datei)
    arms = lambda p: rms(rl._decode_mono(p, 22050)) if "Audio:" in rl._ffmpeg_info(p) else None   # noqa: E731
    full = arms(path)
    app.vol_var.set(30)
    soft = arms(export("leise"))
    assert abs(soft / full - 0.3) < 0.08, "Lied-Lautstaerke im Export: %.2f statt 0.30" % (soft / full)
    app.vol_var.set(0)
    app.s_audio.set(True)
    app.s_vol.set(100)
    app._apply_seg()
    only_video = arms(export("nur_video_ton"))
    assert only_video is not None and only_video > 0.01, "Video-Ton im Export fehlt (Lied stumm)"
    app.s_audio.set(False)
    app._apply_seg()
    assert arms(export("stumm")) is None, "Lied stumm und Video-Ton aus: es darf keine Tonspur entstehen"
    app.vol_var.set(100)                 # fuer den Screenshot: Normalzustand
    # ---- 11) Mehrere Spuren, Effekte, Mehrfachauswahl, Schleife A-B, Mausposition, Autosave, Drop, Auto-Schnitt
    evs = lambda x, y, st=0: types.SimpleNamespace(x=x, y=y, state=st)             # noqa: E731
    app.view_var.set("Programm")
    app._layout_tiles()
    app.select_seg(None)
    app.pos = 0.0
    h1 = int(float(app.tl.cget("height")))
    app.add_track(1)
    pump(0.05)
    assert app.track_count() == 2 and app.active_track == 1, "Spur hinzufuegen"
    assert int(float(app.tl.cget("height"))) > h1, "Zeitleiste muss mit einer Spur hoeher werden"
    base_clip = csegs()[0].clip
    app.add_segment(base_clip, start=0.0, length=4.0)
    ov = app.segs[-1]
    assert ov.track == 1 and ov.start == 0.0, "Neuer Clip gehoert in die aktive Spur"
    app.select_seg(len(app.segs) - 1)
    pump(0.05)
    assert app.seg_layer_f.winfo_manager() == "pack", "Bild-in-Bild-Felder fehlen bei Spur 2"
    ref0 = app._render_program(tt(1.0)).copy()
    app.s_opac.set(100), app.s_scale.set(40), app.s_px.set(75), app.s_py.set(25)
    app.s_blend.set(cp.BLENDS["add"])
    app._apply_seg()
    assert (ov.opacity, ov.scale, ov.px, ov.py, ov.blend) == (1.0, 0.4, 0.75, 0.25, "add"), (ov.opacity, ov.scale, ov.px)
    assert not np.array_equal(app._render_program(tt(1.0)), ref0), "Overlay-Spur ist in der Vorschau nicht sichtbar"
    # Ziehen in eine andere Spur
    app._redraw_tl()
    it = next(i for i in app._tl_items if i[4] == app.segs.index(ov))
    cx, cy = (it[0] + it[2]) / 2, (it[1] + it[3]) / 2
    y_v1 = app.TL_TOP + app.TL_SONG + 2 + (app.track_count() - 1) * app.TL_OV + 10
    app._tl_press(evs(cx, cy))
    app._tl_drag(evs(cx + 2, y_v1))
    app._tl_release(evs(cx, y_v1))
    assert ov.track == 0, "Ziehen in die untere Spur"
    same = sorted((s for s in csegs() if s.track == 0), key=lambda s: s.start)
    assert all(b.start >= a.end - 1e-9 for a, b in zip(same, same[1:])), "Spur 1 darf sich nicht ueberlappen: %s" % [(s.start, s.end) for s in same]
    app._redraw_tl()
    it = next(i for i in app._tl_items if i[4] == app.segs.index(ov))
    y_v2 = app.TL_TOP + app.TL_SONG + 2 + 10
    app._tl_press(evs((it[0] + it[2]) / 2, (it[1] + it[3]) / 2))
    app._tl_drag(evs((it[0] + it[2]) / 2 + 1, y_v2))
    app._tl_release(evs(0, 0))
    assert ov.track == 1, "Ziehen zurueck in die obere Spur"
    ov.start = 0.0
    # Bild-in-Bild und Text mit der Maus verschieben (im Programmfenster)
    app.pos = tt(1.0)
    app._refresh_program(force=True)
    org = app._pv_origin()
    W_, H_ = app.pv_size
    hit = app.pv_hit(0.75 * W_, 0.25 * H_)
    assert hit and hit[0] is ov and hit[1] == "pip", "PiP-Treffer fehlt: %s" % (hit,)
    app._pv_press(ev(org[0] + 0.75 * W_, org[1] + 0.25 * H_))
    app._pv_drag(ev(org[0] + 0.3 * W_, org[1] + 0.7 * H_))
    app._pv_release(ev(0, 0))
    assert abs(ov.px - 0.3) < 0.02 and abs(ov.py - 0.7) < 0.02, "PiP wurde nicht verschoben: %.2f/%.2f" % (ov.px, ov.py)
    ov.px = ov.py = 0.5
    app.add_text()
    tseg = app.segs[-1]
    tseg.start, tseg.length, tseg.anim_in, tseg.anim_out, tseg.text = 0.0, 8.0, "none", "none", "TEST"
    app.pos = tt(1.0)
    app._refresh_program(force=True)
    cmp_ = cp.Composer(app.segs, app.bpm, app.pv_size, app.provider, 0.0)
    (t_seg, (rx, ry, rw, rh)), = [r for r in cmp_.text_rects(app.pos) if r[0] is tseg]
    app._pv_press(ev(org[0] + rx + rw / 2, org[1] + ry + rh / 2))
    assert app.segs[app.sel_seg] is tseg and app._pvdrag, "Text-Treffer fehlt"
    app._pv_drag(ev(org[0] + 0.25 * W_, org[1] + 0.2 * H_))
    app._pv_release(ev(0, 0))
    assert abs(tseg.tx - 0.25) < 0.03 and abs(tseg.ty - 0.2) < 0.03, "Text wurde nicht verschoben: %.2f/%.2f" % (tseg.tx, tseg.ty)
    app._text_pos_reset()
    assert tseg.tx == -1.0 and tseg.ty == -1.0
    app.delete_seg()                                                              # Text wieder weg

    # Effekte: Paket, einzeln bearbeiten, Wirkung im Bild, Projekt
    seg = csegs()[0]
    app.select_seg(app.segs.index(seg))
    app._fx_pack_apply("Cyberpunk", False)
    assert len(seg.fx) == 4 and app.lst_fx.size() == 4, "Effekt-Paket"
    app.fx_type.set(fxm.EFFECTS["glitch"])
    app._fx_add()
    assert len(seg.fx) == 5 and seg.fx[-1]["type"] == "glitch"
    app.lst_fx.selection_clear(0, "end")
    app.lst_fx.selection_set(0)
    app._on_fx_select()
    app.fx_amount.set(10)
    app._fx_edit()
    assert abs(seg.fx[0]["amount"] - 0.1) < 1e-9 and "10 %" in app.lst_fx.get(0), "Effekt bearbeiten"
    app._fx_remove()
    assert len(seg.fx) == 4
    seg.fx = [fxm.make_fx("strobe", 1.0, "always")]
    app.pos = tt(2.0)
    dark = app._render_program(app.pos)
    seg.fx = []
    bright = app._render_program(app.pos)
    assert dark.mean() < bright.mean() * 0.5, "Strobe-Effekt wirkt in der Vorschau nicht"
    seg.fx = fxm.pack_fx("Neon-Nacht")
    pj5 = os.path.join(tmp, "proj", "fx" + PROJECT_EXT)
    app.loop_a, app.loop_b = 2.0, 6.0
    app.loop_var.set(True)
    assert app.save_project(path=pj5)
    n_segs, fx_ref = len(app.segs), [dict(e) for e in seg.fx]
    app._reset_project()
    assert app.load_project(pj5)
    pump(until=lambda: ready() and app.song is not None)
    assert len(app.segs) == n_segs and app.track_count() == 2, "Spuren/Segmente nach dem Laden"
    assert any(s.fx == fx_ref for s in app.segs), "Effekte nicht im Projekt gespeichert"
    assert any(s.track == 1 and s.scale == 0.4 for s in app.segs), "Ebenen-Werte nicht im Projekt"
    assert (app.loop_a, app.loop_b, app.loop_var.get()) == (2.0, 6.0, True), "Schleife nicht im Projekt"

    # Mehrfachauswahl: Strg+Klick, Rahmen, Gruppe verschieben/kopieren/loeschen
    app._redraw_tl()
    cs = [s for s in csegs() if s.track == 0]
    a_, b_ = app.segs.index(cs[0]), app.segs.index(cs[1])
    app.select_seg(a_)
    app.select_seg(b_, toggle=True)
    assert sorted(app.sel_indices()) == sorted([a_, b_]), "Strg+Klick"
    app._load_seg_ui()
    assert app.seg_multi_f.winfo_manager() == "pack", "Panel fuer Mehrfachauswahl"
    st0 = [cs[0].start, cs[1].start]
    ppb2 = app.tl.winfo_width() * (60.0 / app.bpm) / app._view()[1]
    itm = next(i for i in app._tl_items if i[4] == a_)
    cx, cy = (itm[0] + itm[2]) / 2, (itm[1] + itm[3]) / 2
    app._tl_press(evs(cx, cy))
    app._tl_drag(evs(cx + 2.1 * ppb2, cy))
    app._tl_release(evs(cx, cy))
    d0, d1 = cs[0].start - st0[0], cs[1].start - st0[1]
    assert d0 > 1.5 and abs(d0 - d1) < 1e-6, "Gruppe muss gemeinsam wandern: %.2f %.2f" % (d0, d1)
    hh = int(float(app.tl.cget("height")))
    app._tl_press(evs(1, 1, 0x4))
    app._tl_drag(evs(app.tl.winfo_width() - 2, hh - 2, 0x4))
    app._tl_release(evs(app.tl.winfo_width() - 2, hh - 2, 0x4))
    assert len(app.sel_indices()) == len(app._tl_items) > 2, "Auswahlrahmen: %d von %d" % (len(app.sel_indices()), len(app._tl_items))
    app.select_all()
    assert len(app.sel_indices()) == len(app.segs)
    app._fx_pack_apply("Strobe", True)
    assert all(s.fx and s.fx[0]["type"] == "strobe" for s in csegs()), "Paket auf die ganze Auswahl"
    app._fx_pack_apply(None, True)
    assert all(not s.fx for s in csegs())
    app.select_seg(a_)
    app.select_seg(b_, toggle=True)
    n_now = len(app.segs)
    app.duplicate_seg()
    assert len(app.segs) == n_now + 2, "Gruppe duplizieren"
    app._undo_tick(force=True)
    app.select_seg(a_)
    app.select_seg(b_, toggle=True)
    app.delete_seg()
    assert len(app.segs) == n_now, "Gruppe loeschen"
    app._undo_tick(force=True)
    assert app.undo() and len(app.segs) == n_now + 2, "Undo nach Gruppen-Loeschen"
    app.select_seg(None)

    # Schleife A-B: Umschalt+Ziehen setzt den Bereich, die Wiedergabe springt bei B zurueck nach A
    app.loop_var.set(False)
    app.loop_a = app.loop_b = None
    W_tl = app.tl.winfo_width()
    xa, xb = app._t_to_x(tt(2.0), W_tl), app._t_to_x(tt(6.0), W_tl)
    app._tl_press(evs(xa, 3, 0x1))
    app._tl_drag(evs(xb, 3, 0x1))
    app._tl_release(evs(xb, 3, 0x1))
    assert app.loop_var.get() and abs(app.loop_a - 2.0) < 0.6 and abs(app.loop_b - 6.0) < 0.6, (app.loop_a, app.loop_b)
    la, lb = app.loop_a, app.loop_b
    app.pos = tt(lb) - 0.05
    app.play()
    pump(0.45)
    assert app.playing and tt(la) - 1e-6 <= app.pos < tt(lb) + 0.05, "Schleife: pos %.2f nicht in [%.2f, %.2f]" % (app.pos, tt(la), tt(lb))
    app.pause()
    app.pos = 0.0
    app.play()                                                                    # Start ausserhalb: springt nach A
    pump(0.1)
    assert app.pos >= tt(la) - 0.02, "Wiedergabe muss in der Schleife starten (pos %.2f, A %.2f)" % (app.pos, tt(la))
    app.pause()
    app.loop_var.set(False)

    # Auto-Schnitt: auf Takte, Beats und Bass-Hits; Ersetzen; Pakete
    ids = list(range(len(app.clips)))
    n = app.run_autocut(ids, 0.0, 16.0, "bar", 1, "seq", 2, "none", 1.0, "Cyberpunk", True)
    new = sorted((s for s in app.segs if s.track == 2), key=lambda s: s.start)
    assert n == 4 and [s.start for s in new] == [0, 4, 8, 12] and all(s.length == 4 for s in new), [(s.start, s.length) for s in new]
    assert all(len(s.fx) == 4 for s in new) and app.track_count() == 3
    n2 = app.run_autocut(ids, 0.0, 16.0, "beat", 4, "random", 2, "fade", 1.0, None, True)
    again = sorted((s for s in app.segs if s.track == 2), key=lambda s: s.start)
    assert n2 == 4 and len(again) == 4 and again[1].trans == "fade" and not again[0].fx, "Ersetzen"
    n3 = app.run_autocut(ids, 0.0, 12.0, "bass", 2, "seq", 2, "none", 1.0, None, True)
    bass_segs = sorted((s for s in app.segs if s.track == 2 and s.end <= 12.0 + 1e-6), key=lambda s: s.start)
    assert n3 >= 3 and abs(bass_segs[0].start) < 1e-9 and abs(bass_segs[-1].end - 12.0) < 1e-6, "Auto-Schnitt auf Bass-Hits (%d)" % n3
    assert all(abs(a.end - b.start) < 1e-6 for a, b in zip(bass_segs, bass_segs[1:])), "Auto-Schnitt muss luecken- und ueberlappungsfrei sein"
    assert app.run_autocut([], 0, 8) == 0
    app.autocut_dialog()                                                          # Dialog baut sich ohne Fehler auf
    app.root.update()
    dlg = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
    assert dlg, "Auto-Schnitt-Dialog fehlt"
    for w in dlg:
        w.destroy()

    # Bass-Magnet (optional): Schnittkanten rasten an Bass-Hits ein
    ons = app._onsets_beats()
    assert len(ons) > 10, "Bass-Hits in Beats: %d" % len(ons)
    mid = ons[5] + 0.04
    app.bassmag_var.set(True)
    got = app._snap_edges(mid, 100.0, None, 0.1)
    assert abs(got - ons[5]) < 1e-9 or min(abs(got - e) for s in app.segs for e in (s.start, s.end)) < 1e-9, "Bass-Magnet"
    app.bassmag_var.set(False)

    # Automatische Sicherung und Wiederherstellung
    app.clear_autosave()
    assert not os.path.exists(app._autosave_path())
    app.segs[0].start += 0.5
    assert app.autosave() and os.path.exists(app._autosave_path()), "Autosave schreibt nicht"
    n_save = len(app.segs)
    start_save = app.segs[0].start
    app._reset_project()
    assert not app.segs
    app.ask_yn = lambda *a, **k: True
    assert app.restore_autosave(), "Wiederherstellung"
    pump(until=lambda: ready() and app.song is not None)
    assert len(app.segs) == n_save and app.segs[0].start == start_save and app.project_path is None and app.is_dirty(), "Wiederhergestellter Zustand"
    app.ask_yn = messagebox.askyesno
    pj6 = os.path.join(tmp, "proj", "nach_sicherung" + PROJECT_EXT)
    assert app.save_project(path=pj6)
    assert not os.path.exists(app._autosave_path()), "Speichern raeumt die Sicherung weg"
    app.autosave(force=True)
    app.ask_yn = lambda *a, **k: False
    assert not app.restore_autosave() and not os.path.exists(app._autosave_path()), "Ablehnen loescht die Sicherung"
    app.ask_yn = messagebox.askyesno

    # Dateien ins Fenster ziehen
    n_clips = len(app.clips)
    cl = app._on_drop([g1, os.path.join(tmp, "notiz.txt")])
    assert cl["clips"] == [g1] and cl["other"] and "Nicht unterstützt" in app.status.cget("text"), "Drop-Klassifizierung"
    pump(until=ready)
    assert len(app.clips) == n_clips, "bekannter Clip wird nicht doppelt in die Bibliothek geladen"
    if sys.platform == "win32":                    # echte Fensternachricht WM_DROPFILES mit einem HDROP
        import ctypes
        k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [ctypes.c_void_p]
        k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        u32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        g3 = os.path.join(tmp, "drop.gif")
        shutil.copy(g2, g3)
        data = struct.pack("<IiiII", 20, 0, 0, 0, 1) + (g3 + "\0\0").encode("utf-16-le")
        h = k32.GlobalAlloc(0x42, len(data))
        ptr = k32.GlobalLock(h)
        ctypes.memmove(ptr, data, len(data))
        k32.GlobalUnlock(h)
        assert app.drop is not None and app.drop.ok, "Drag&Drop-Ziel nicht eingerichtet"
        u32.SendMessageW(app.drop.hwnds[0], 0x233, h, 0)
        pump(0.3)
        pump(until=ready)
        assert any(os.path.abspath(c.path) == os.path.abspath(g3) for c in app.clips), "Datei per WM_DROPFILES nicht angenommen"

    # ---- 13) Spur-Effekte, Effekte am Clip (Treffer/Anker, Versatz, Laenge), bis zu 8 Spuren
    assert len(TRACK_LABELS) == cp.TRACKS == 8, "8 Spuren"
    app.select_seg(None)
    app.track_fx = {}
    app.set_track_fx_target("master")
    app.fx_track.v_type.set(fxm.EFFECTS["strobe"])
    app.fx_track.v_amount.set(100)
    app.fx_track.v_trig.set(fxm.TRIGGERS["always"])
    app.fx_track.add()
    assert list(app.track_fx) == ["master"] and app.track_fx["master"][0]["type"] == "strobe", "Gesamtbild-Effekt angelegt"
    app.pos = tt(2.0)
    dark_m = app._render_program(app.pos)
    app.fx_track.clear()
    assert app.track_fx == {}, "leere Listen werden entfernt"
    bright_m = app._render_program(app.pos)
    assert dark_m.mean() < bright_m.mean() * 0.4, "Gesamtbild-Effekt wirkt in der Vorschau"
    app.set_track_fx_target(1)
    app.fx_track.apply_pack("Cyberpunk")
    assert len(app.track_fx[1]) == 4 and app.fx_track.lst.size() == 4
    app._redraw_tl()                                                       # Spur-Marke wird gezeichnet
    app.fx_track.clear()
    assert 1 not in app.track_fx
    # Effekte am Clip: Anker-Frame mit Versatz und Laenge
    seg = [s for s in csegs() if s.track == 0][0]
    app.select_seg(app.segs.index(seg))
    ck = app.clips[seg.clip]
    seg.fx = []
    app.fx_seg.v_type.set(fxm.EFFECTS["strobe"])
    app.fx_seg.v_amount.set(100)
    app.fx_seg.v_trig.set(fxm.TRIGGERS["anchor"])
    app.fx_seg.v_offset.set(0.5)
    app.fx_seg.v_decay.set(2.0)
    app.fx_seg.add()
    e0 = seg.fx[0]
    assert (e0["trigger"], e0["offset"], e0["decay"]) == ("anchor", 0.5, 2.0), e0
    assert "Beat" in app.lst_fx.get(0) and "Anker" in app.lst_fx.get(0), app.lst_fx.get(0)
    ev = cp.clip_event_beats(seg, ck.plan, app.bass_clock() if app._eff_ref(ck) == "bass" else None, 60.0 / app.bpm, "anchor", seg.start, seg.end)
    assert ev and abs(ev[0] - seg.start) < 1e-6, "Anker-Ereignis am Segmentanfang: %s" % ev[:3]
    keep = app.segs
    app.segs = [seg]
    try:
        before = app._render_program(tt(ev[0])).mean()                      # Puls beginnt erst nach dem Versatz
        peak = app._render_program(tt(ev[0] + 0.5)).mean()
        later = app._render_program(tt(ev[0] + 0.5 + 0.9 * ck.plan.bpl)).mean() if ck.plan.bpl > 1 else peak
    finally:
        app.segs = keep
    assert peak < before * 0.5, "Anker-Ausloeser: Spitze %.1f gegen %.1f vor dem Versatz" % (peak, before)
    seg.fx = []
    # Projekt: Spur-Effekte, Versatz und Laenge bleiben erhalten
    seg.fx = [fxm.make_fx("zoom", 0.7, "hit", "gelb", 0.25, 1.5)]
    app.set_track_fx_target(0)
    app.fx_track.apply_pack("Hologramm")
    pj7 = os.path.join(tmp, "proj", "tfx" + PROJECT_EXT)
    assert app.save_project(path=pj7)
    want_t = [dict(e) for e in app.track_fx[0]]
    app._reset_project()
    assert app.track_fx == {}
    assert app.load_project(pj7)
    pump(until=lambda: ready() and app.song is not None)
    assert app.track_fx.get(0) == want_t, "Spur-Effekte im Projekt"
    got = next(s for s in csegs() if s.fx and s.fx[0]["trigger"] == "hit")
    assert (got.fx[0]["offset"], got.fx[0]["decay"], got.fx[0]["color"]) == (0.25, 1.5, "gelb"), got.fx
    # Rueckgaengig fuer Spur-Effekte
    app._undo_tick(force=True)
    app.set_track_fx_target("master")
    app.fx_track.apply_pack("Strobe")
    app._undo_tick(force=True)
    assert "master" in app.track_fx
    assert app.undo() and "master" not in app.track_fx and 0 in app.track_fx, "Undo der Spur-Effekte"
    assert app.redo() and "master" in app.track_fx, "Redo der Spur-Effekte"
    app.track_fx = {}
    app.fx_track.refresh(0)
    # bis zu 8 Spuren
    app.n_tracks, app.active_track = 1, 0
    h3 = None
    for _ in range(12):
        app.add_track(1)
    assert app.track_count() == cp.TRACKS and app.active_track == cp.TRACKS - 1, "8 Spuren erreichbar, nicht mehr"
    app.add_segment(csegs()[0].clip, start=0.0, length=4.0)
    top = app.segs[-1]
    assert top.track == 7
    app.pos = tt(1.0)
    assert app._render_program(app.pos).shape[2] == 3
    app._redraw_tl()
    app.add_track(-1)
    assert app.track_count() == cp.TRACKS, "Spur mit Clip bleibt sichtbar"
    app.select_seg(app.segs.index(top))
    app.delete_seg()
    app.add_track(-1)
    assert app.track_count() == cp.TRACKS - 1
    assert app.run_autocut(list(range(len(app.clips))), 0.0, 8.0, "bar", 1, "seq", 7) == 2 and app.track_count() == cp.TRACKS
    # Export: Gesamtbild-Effekt kommt im Video an
    app.track_fx = {"master": [fxm.make_fx("strobe", 1.0, "always")]}
    pth = export("spurfx")
    inf = rl.probe(pth)
    frs = rl.read_frames(pth, 5, inf["width"], inf["height"])
    assert float(frs.mean()) < 25, "Gesamtbild-Effekt im Export (Mittel %.1f)" % float(frs.mean())
    app.track_fx = {}

    # ---- 14) Clip-Editor: Frame fuer Frame, zuschneiden, Anker, Naht
    app.select(0)
    c14 = app.clips[0]
    assert c14.ready and c14.auto_ana is not None
    n_loop0, loop0 = len(c14.frames), dict(c14.ana["loop"])
    app._undo_tick(force=True)
    ed = app.open_clip_editor(c14)
    pump(until=lambda: ed.loaded)
    assert ed.n >= 2 and ed.frames.shape[0] == ed.n and len(ed.steps) == ed.n, "Editor hat alle Frames geladen"
    assert app.open_clip_editor(c14) is ed, "nur ein Editor-Fenster"
    ed.goto(5)
    assert ed.cur == 5 and int(ed.slider.get()) == 5, "springen"
    ed.step(1)
    ed.step(-2)
    assert ed.cur == 4
    ed.goto(10 ** 6)
    assert ed.cur == ed.n - 1, "am Ende anhalten"
    ed.goto(-3)
    assert ed.cur == 0
    for m in clipedit.MODES:                                                   # alle Darstellungen zeichnen sich
        ed.v_mode.set(m)
        ed.goto(3)
        ed._draw_view()
        img = ed.compose_image()
        assert img.shape[0] == ed.frames.shape[1] and img.dtype == np.uint8, m
        if m.startswith("Vor"):
            assert img.shape[1] == 3 * ed.frames.shape[2], "Dreifach-Ansicht"
    ed.v_mode.set(clipedit.MODES[0])
    ed.zoom(2.0)
    assert ed.view1 - ed.view0 < ed.n or ed.n <= 8
    ed.zoom_loop()
    ed.zoom_all()
    assert (ed.view0, ed.view1) == (0.0, float(ed.n))
    # Treffer: Sprung zum naechsten/vorherigen Treffer
    ed.goto(0)
    hit_frames = sorted({ed.a_in + h["frame"] for h in ed.hits})
    assert hit_frames and ed.cands, "Treffer und Anker-Vorschlaege"
    ed.jump_hit(1)
    assert ed.cur in hit_frames and ed.cur == next((f for f in hit_frames if f > 0), hit_frames[0])
    # Zuschneiden: Anfang/Ende setzen
    lo, hi = 4, min(ed.n - 1, 30)
    ed.set_in(lo)
    ed.set_out(hi)
    assert (ed.a_in, ed.a_out) == (lo, hi + 1) and ed.v_out.get() == hi, "Anfang/Ende gesetzt"
    ed.set_in(hi + 5)                                                          # Anfang hinter das Ende: Ende wird mitgenommen, mind. 2 Frames
    assert ed.a_out - ed.a_in >= 2
    ed.set_in(lo)
    ed.set_out(hi)
    ed.goto(lo + 3)
    ed.set_in_here()
    assert ed.a_in == lo + 3
    ed.set_in(lo)
    sc0 = ed.seam()
    ed.optimize()
    assert ed.a_out - ed.a_in >= 4 and abs(ed.a_in - lo) <= 12, "Naht optimieren bleibt in der Naehe"
    assert rl.seam_cost(ed.g, ed.a_in, ed.a_out - ed.a_in) <= rl.seam_cost(ed.g, lo, hi + 1 - lo) + 1e-9, "Optimierung wird nie schlechter"
    ed.set_in(lo)
    ed.set_out(hi)
    # Anker: von Hand, automatisch
    ed.goto(lo + 7)
    ed.set_anchor_here()
    assert ed.anchor == lo + 7 and ed.eff_anchor() == lo + 7 and "Anker: Frame %d" % (lo + 7) in ed.lbl_anchor.cget("text")
    ed.set_anchor(10 ** 6)
    assert ed.anchor == hi, "Anker bleibt im Loop"
    ed.set_anchor(lo + 7)
    ed.lst.selection_set(0)
    ed._cand_anchor()
    assert ed.anchor == ed.cands[0]["frame"], "Doppelklick auf Vorschlag setzt den Anker"
    ed.set_anchor(lo + 7)
    # Abspielen
    ed.goto(ed.a_in)
    ed.play()
    pump(0.35)
    assert ed.playing and ed.a_in <= ed.cur < ed.a_out, "Abspielen bleibt im Loop"
    ed.pause()
    assert not ed.playing
    # Uebernehmen
    exp_len = ed.a_out - ed.a_in
    ed.apply()
    assert app.clip_editor is None and not ed.win.winfo_exists(), "Fenster geschlossen"
    assert c14.trim == (lo, exp_len) and len(c14.frames) == exp_len and c14.plan.L == exp_len, (c14.trim, len(c14.frames))
    assert c14.ana["loop"]["mode"] == "manual" and c14.ana["loop"]["start"] == lo and c14.ana["loop"]["length"] == exp_len
    assert c14.anchor == 7 and c14.plan.anchor == 7, "Anker relativ zum neuen Loop-Anfang"
    assert "von Hand" in app.lbl_ana.cget("text"), app.lbl_ana.cget("text")
    assert len(c14.ana["motion"]) == exp_len and c14.ana["hits"], "Treffer neu berechnet"
    img_a = app.provider.frame(next(s for s in app.segs if s.kind == "clip" and s.clip == 0), 0.3, 0.0)
    assert img_a.shape[:2] == (app.pv_size[1], app.pv_size[0]), "Vorschau benutzt den Zuschnitt"
    # Export liest genau den zugeschnittenen Bereich
    prov = cp.ExportProvider([types.SimpleNamespace(path=c14.path, ana=c14.ana, plan=c14.plan)], (96, 54), 0.5, {}, tmp)
    try:
        assert len(prov._frames(0, "cover")) == exp_len, "Export-Frames = Zuschnitt"
    finally:
        prov.close()
    # Projekt: Zuschnitt und Anker bleiben erhalten
    pj8 = os.path.join(tmp, "proj", "trim" + PROJECT_EXT)
    assert app.save_project(path=pj8)
    app._reset_project()
    assert app.load_project(pj8)
    pump(until=lambda: ready() and app.song is not None)
    c14b = app.clips[0]
    assert c14b.trim == (lo, exp_len) and len(c14b.frames) == exp_len and c14b.ana["loop"]["mode"] == "manual", "Zuschnitt im Projekt"
    assert c14b.anchor == 7, "Anker im Projekt"
    # Rueckgaengig / Wiederholen
    app._undo_tick(force=True)
    ed = app.open_clip_editor(c14b)
    pump(until=lambda: ed.loaded)
    assert (ed.a_in, ed.a_out) == (lo, lo + exp_len) and ed.anchor == lo + 7, "Editor zeigt den gespeicherten Zuschnitt"
    ed.reset_auto()
    assert (ed.a_in, ed.a_out - ed.a_in) == (loop0["start"], loop0["length"]) and ed.anchor is None, "'Loop automatisch'"
    ed.apply()
    assert c14b.trim is None and len(c14b.frames) == n_loop0 and c14b.ana["loop"]["mode"] != "manual", "zurueck auf automatisch"
    app._undo_tick(force=True)
    assert app.undo()
    assert c14b.trim == (lo, exp_len) and len(c14b.frames) == exp_len and c14b.plan.L == exp_len, "Undo bringt den Zuschnitt zurueck"
    assert app.redo()
    assert c14b.trim is None and len(c14b.frames) == n_loop0, "Redo"
    app.select_seg(None)

    # ---- 15) Einpassen mit Hintergrund: unscharf / gespiegelt / Kacheln / Farbe (Vorschau, Bedienung, Export)
    old_aspect = app.aspect_var.get()
    app.aspect_var.set("9:16")                                              # hochkant: Querformat-Clips bekommen oben/unten freie Flaeche
    pump(0.3)
    seg = [s for s in csegs() if s.track == 0][0]
    app.select_seg(app.segs.index(seg))
    keep_segs, keep_fx = app.segs, app.track_fx
    app.segs, app.track_fx = [seg], {}
    pos15 = tt(seg.start + 1.0)
    sz15 = (180, 320)                                                       # feste Hochkant-Groesse: unabhaengig davon, wann das Fenster sein Layout nachzieht
    keep_pv = app.pv_size
    app.pv_size = sz15
    app.provider.set_size(sz15)
    shots = {}
    try:
        for fit_key, label in cp.FITS.items():
            app.s_fit.set(label)
            app._apply_seg()
            assert seg.fit == fit_key, (seg.fit, fit_key)
            shots[fit_key] = app._render_program(pos15, sz15)
            shown = app.seg_fitbg_f.winfo_manager() == "pack"
            assert shown == (fit_key in cp.FIT_BG), "Hintergrund-Optionen nur bei Einpassen+Hintergrund (%s)" % fit_key
        top = lambda im: int(im[:6].max())                                       # noqa: E731
        assert top(shots["contain"]) == 0, "Einpassen: schwarze Balken (Bild %s, Seg %s/%s, Spuren %s, fx %s)" % (shots["contain"].shape, seg.fit, seg.track, len(app.segs), seg.fx)
        for k in ("blur", "mirror", "tile"):
            assert top(shots[k]) > 25, "%s fuellt die Balken (%d)" % (k, top(shots[k]))
        assert top(shots["cover"]) > 25
        app.s_fit.set(cp.FITS["blur"])
        app.s_bgdim.set(100)
        app._apply_seg()
        assert seg.bg_dim == 1.0 and top(app._render_program(pos15, sz15)) == 0, "Abdunkeln 100 %"
        app.s_bgdim.set(0)
        app.s_bgblur.set(0)
        app._apply_seg()
        assert (seg.bg_dim, seg.bg_blur) == (0.0, 0.0) and top(app._render_program(pos15, sz15)) > top(shots["blur"]), "ohne Abdunkeln heller"
        app.s_fit.set(cp.FITS["color"])
        app.s_bgcolor.set("#ff2a55")
        app._apply_seg()
        px = app._render_program(pos15, sz15)[2, 2]
        assert tuple(int(v) for v in px) == (255, 42, 85) and seg.bg_color == "#ff2a55", "Hintergrundfarbe: %s" % (px,)
        assert app.fitbg_rows["color"].winfo_manager() == "pack" and app.fitbg_rows["blur"].winfo_manager() != "pack"
        # Projekt
        pj9 = os.path.join(tmp, "proj", "fit" + PROJECT_EXT)
        app.s_fit.set(cp.FITS["mirror"])
        app.s_bgblur.set(20)
        app._apply_seg()
        app.segs = keep_segs
        assert app.save_project(path=pj9)
        want = (seg.fit, seg.bg_blur, seg.bg_dim, seg.bg_color)
        app._reset_project()
        assert app.load_project(pj9)
        pump(until=lambda: ready() and app.song is not None)
        got = [s for s in csegs() if s.fit == "mirror"]
        assert got and (got[0].fit, got[0].bg_blur, got[0].bg_dim, got[0].bg_color) == want, "Anpassung im Projekt"
        # Export (Hintergrund wird aus den Frames auf der Festplatte zusammengesetzt)
        c15 = app.clips[got[0].clip]
        clips15 = [types.SimpleNamespace(path=cc.path, ana=cc.ana, plan=cc.plan) for cc in app.clips]
        s15 = cp.Seg.from_dict(dict(got[0].to_dict(), start=0.0, length=2.0, track=0, fx=[]))
        out15 = os.path.join(tmp, "out", "fit_export.mp4")
        os.makedirs(os.path.dirname(out15), exist_ok=True)
        cp.export_project([s15], clips15, app.bpm, (180, 320), 10, out15)
        fr15 = rl.read_frames(out15, 10, 180, 320)
        assert int(fr15[3][:20].max()) > 25, "Export: Hintergrund statt schwarzer Balken"
    finally:
        app.aspect_var.set(old_aspect)
        pump(0.2)
        app.pv_size = keep_pv
        app.provider.set_size(keep_pv)
        app._layout_tiles()

    # ---- 16) Clip-Infos: Dialog beim Hinzufuegen, Titel/Kuenstler/Quelle, Projekt, Rueckgaengig
    import clipinfo as ci_
    app.ask_clip_info.set(True)
    new_files = []
    for k in range(4):
        pth = os.path.join(tmp, "neu_%d.gif" % k)
        shutil.copy(g1, pth)
        new_files.append(pth)
    calls16 = []

    def fake_info(c, pos, total, allow_skip=True):
        calls16.append((c.name, pos, total, allow_skip))
        if pos == 1:
            ci_.apply_info(c, "  Mein   Titel ", "Künstler A", "https://example.org/a", True)
            return "ok"
        return "skipall"
    app.clip_info_fn = fake_info
    n_before = len(app.clips)
    app.add_clips(new_files[:3])
    assert calls16 == [("neu_0.gif", 1, 3, True), ("neu_1.gif", 2, 3, True)], "gefragt wird bis 'Alle ueberspringen': %s" % calls16
    c0, c1, c2 = app.clips[n_before:n_before + 3]
    assert (c0.title, c0.artist, c0.source, c0.credit) == ("Mein Titel", "Künstler A", "https://example.org/a", True), "Eingaben bereinigt uebernommen"
    assert (c1.title, c1.artist) == ("", "") and c1.label == "neu_1.gif" and c2.label == "neu_2.gif", "uebersprungene Clips behalten den Dateinamen"
    app._refresh_list()
    assert "Mein Titel" in app.lst.get(n_before) and "Künstler A" in app.lst.get(n_before), app.lst.get(n_before)
    pump(until=ready)
    app.select(n_before)
    assert app.lbl_opt.cget("text") == "Mein Titel", "Anzeigename im Rhythmus-Bereich"
    seg_c0 = next(s for s in app.segs if s.clip == n_before)
    assert "Mein Titel" in "".join(str(x) for x in [app.clips[seg_c0.clip].label]), "Anzeigename fuer Zeitleiste"
    # info= (z. B. e621): keine Rueckfrage
    calls16.clear()
    app.add_clips([new_files[3]], info={new_files[3]: {"title": "e621 #42", "artist": "Künstler B", "source": "https://e621.net/posts/42"}})
    assert not calls16, "mit info= wird nicht gefragt"
    c3 = app.clips[-1]
    assert (c3.title, c3.artist, c3.source, c3.credit) == ("e621 #42", "Künstler B", "https://e621.net/posts/42", True)
    pump(until=ready)
    # Dialog selbst (nicht modal)
    dlg = ci_.ClipInfoDialog(app, c1, C, 2, 5, True, modal=False, ask_var=app.ask_clip_info)
    app.root.update()
    assert dlg.v_title.get() == "neu_1" and dlg.v_artist.get() == "" and dlg.v_credit.get() is True, "Vorgabe: Dateiname ohne Endung"
    assert "Künstler A" in dlg.e_artist.cget("values") and "Künstler B" in dlg.e_artist.cget("values"), "Kuenstler-Vorschlaege aus den vorhandenen Clips"
    dlg.v_title.set("Zweiter Clip")
    dlg.v_artist.set("Künstler C")
    dlg.v_credit.set(False)
    dlg.ok()
    assert dlg.result == "ok" and (c1.title, c1.artist, c1.credit) == ("Zweiter Clip", "Künstler C", False) and not dlg.win.winfo_exists()
    dlg = ci_.ClipInfoDialog(app, c2, C, 1, 1, True, modal=False)
    dlg.v_artist.set("wird verworfen")
    dlg.skip()
    assert dlg.result == "skip" and c2.artist == "", "Ueberspringen aendert nichts"
    dlg = ci_.ClipInfoDialog(app, c2, C, 1, 3, True, modal=False)
    dlg.skip_all()
    assert dlg.result == "skipall"
    # Nachtraeglich aendern
    app.select(n_before + 2)
    seen = []
    app.clip_info_fn = lambda c, pos, total, allow_skip=True: (seen.append((c.name, allow_skip)), ci_.apply_info(c, "Dritter", "Künstler D", "", True), "ok")[2]
    assert app.edit_clip_info() == "ok" and seen == [("neu_2.gif", False)] and app.clips[n_before + 2].artist == "Künstler D", "Name/Kuenstler nachtraeglich"
    # Rueckgaengig + Projekt
    app._undo_tick(force=True)
    app.clip_info_fn = lambda c, pos, total, allow_skip=True: (ci_.apply_info(c, "Dritter geaendert", "Künstler E", "", False), "ok")[1]
    app.edit_clip_info()
    app._undo_tick(force=True)
    assert app.clips[n_before + 2].artist == "Künstler E"
    assert app.undo() and app.clips[n_before + 2].artist == "Künstler D" and app.clips[n_before + 2].title == "Dritter", "Undo der Clip-Infos"
    assert app.redo() and app.clips[n_before + 2].artist == "Künstler E"
    pj10 = os.path.join(tmp, "proj", "infos" + PROJECT_EXT)
    assert app.save_project(path=pj10)
    want16 = [(c.title, c.artist, c.source, c.credit) for c in app.clips]
    app._reset_project()
    assert app.load_project(pj10)
    pump(until=lambda: ready() and app.song is not None)
    assert [(c.title, c.artist, c.source, c.credit) for c in app.clips] == want16, "Clip-Infos im Projekt"
    app.clip_info_fn = app.clip_info_dialog
    app.ask_clip_info.set(False)

    # ---- 17) Quellenverzeichnis: Einstellungen, Dauer, Vorschau, Zeitleiste, Rueckgaengig, Projekt, Export
    app.track_fx = {}
    for i, c in enumerate(app.clips):
        c.title, c.artist, c.source, c.credit = "Clip %d" % i, ("Künstler %d" % i if i % 3 != 2 else ""), "https://e621.net/posts/%d" % (100 + i), True
    app.segs = [cp.Seg(kind="clip", clip=i, start=4 * i, length=4) for i in range(len(app.clips))]
    app.sel_seg, app.sel_objs = None, []
    app._refresh_list()
    app._redraw_tl()
    spb17 = 60.0 / app.bpm
    vend17 = max(s_.end for s_ in app.segs) * spb17
    n_art = sum(1 for c in app.clips if c.artist)
    assert app.credits_obj() is None and abs(app.play_end() - vend17) < 1e-6, "Standard: aus"
    app._undo_tick(force=True)
    app.cr_on.set(True)
    app.cr_per.set("2")
    app.cr_secs.set("3.0")
    app._cr_apply()
    cr17 = app.credits_obj()
    assert cr17 is not None and len(cr17.entries) == n_art and cr17.n_pages == -(-n_art // 2), (len(cr17.entries), n_art)
    song_end17 = (app.song["dur"] - app.offset()) if app.song else 0.0
    assert abs(app.credits_dur() - 3.0 * cr17.n_pages) < 1e-9, "Dauer"
    assert abs(app.credits_start() - max(vend17, song_end17)) < 1e-9 and abs(cr17.start_t - app.credits_start()) < 1e-9, "Beginn automatisch am Liedende"
    assert abs(app.play_end() - app.credits_start() - app.credits_dur()) < 1e-6, "Ende = Beginn + Dauer"
    app.credits["start"] = (vend17 + 2.0) / spb17
    assert abs(app.credits_start() - (vend17 + 2.0)) < 1e-6, "Beginn von Hand"
    app.credits["start"] = 0.0
    assert abs(app.credits_start() - vend17) < 1e-9, "nie vor dem Videoende"
    app.credits["start"] = None
    app._redraw_tl()
    app.root.update()
    xa17, ya17, xb17, yb17 = app._tl_cr
    assert app._tl_hit((xa17 + xb17) / 2, (ya17 + yb17) / 2) == ("cr", "m"), "Verzeichnis in der Zeitleiste anfassbar"
    app.credits["start"] = vend17 / spb17                      # ans Videoende ziehen und dann nach rechts verschieben
    app._redraw_tl()
    xa17, ya17, xb17, yb17 = app._tl_cr
    ev = lambda x: types.SimpleNamespace(x=x, y=(ya17 + yb17) / 2, state=0)       # noqa: E731
    app._tl_press(ev((xa17 + xb17) / 2))
    assert app._drag and app._drag["kind"] == "credits"
    app._tl_drag(ev((xa17 + xb17) / 2 + 80))
    app._tl_release(ev((xa17 + xb17) / 2 + 80))
    assert app.credits["start"] > vend17 / spb17 + 0.5 and app.credits_start() > vend17, "Verzeichnis per Maus verschoben"
    app.cr_to_song_end()
    assert app.credits["start"] is None
    assert "%d Einträge" % n_art in app.lbl_cr.cget("text"), app.lbl_cr.cget("text")
    assert app.total_t() >= app.play_end()
    img_v = app._render_program(vend17 - 0.2, (320, 180))
    img_c = app._render_program(app.credits_start() + 1.5, (320, 180))
    assert img_c.shape == (180, 320, 3) and abs(int(img_c.mean()) - int(img_v.mean())) > 0 and int((img_c > 200).all(axis=2).sum()) > 30, "Seite mit Text in der Vorschau"
    assert app.cr_title.get() == "Quellen"
    app._redraw_tl()
    texts = [app.tl.itemcget(i_, "text") for i_ in app.tl.find_all() if app.tl.type(i_) == "text"]
    assert any(t_.startswith("QUELLEN") for t_ in texts), "Block in der Zeitleiste"
    app.cr_unknown.set(True)
    app._cr_apply()
    assert len(app.credits_obj().entries) == len(app.clips), "auch ohne Künstler"
    app.cr_unknown.set(False)
    app._cr_apply()
    app.cr_secs.set("abc")                                     # ungueltige Eingabe: alter Wert bleibt
    app._cr_apply()
    assert app.credits["page_seconds"] == 3.0
    app._undo_tick(force=True)
    assert app.undo() and not app.cr_on.get() and app.credits_obj() is None, "Undo schaltet das Verzeichnis wieder aus"
    assert app.redo() and app.cr_on.get() and app.credits["per_page"] == 2
    pj17 = os.path.join(tmp, "proj", "quellen" + PROJECT_EXT)
    assert app.save_project(path=pj17)
    want17 = dict(app.credits)
    app._reset_project()
    assert app.credits == crd.DEFAULTS and not app.cr_on.get(), "Neues Projekt: Standard"
    assert app.load_project(pj17)
    pump(until=lambda: ready() and app.song is not None)
    assert app.credits == want17 and app.cr_per.get() == "2", "Quellenverzeichnis im Projekt"
    app.segs = [cp.Seg(kind="clip", clip=i, start=4 * i, length=1) for i in range(min(2, len(app.clips)))]
    app.cr_per.set("6")
    app.cr_secs.set("1.0")
    app._cr_apply()
    pump(until=ready)
    out17 = _export_and_wait(app, pump, os.path.join(tmp, "exp17"), "quellen")
    dur17 = rl.probe(out17)["duration"]
    assert abs(dur17 - app.play_end()) < 0.35 and app.credits_dur() == 1.0, "Export-Dauer %.2f statt %.2f" % (dur17, app.play_end())
    app.cr_on.set(False)
    app._cr_apply()

    # ---- 18) e621-Suche: Fenster, Anfrage, Auswahl, Download, Einfuegen mit Kuenstler (ohne Netz, mit Ersatz-Client)
    import io as io_
    from PIL import Image as Img_
    import e621 as e6_
    jpg = io_.BytesIO()
    Img_.new("RGB", (80, 60), (200, 40, 90)).save(jpg, "JPEG")

    class FakeClient:
        def __init__(self):
            self.queries, self.dl = [], []

        def search(self, q, page=1, limit=30):
            self.queries.append((q, page))
            base = 1000 + 10 * (page - 1)
            return [{"id": base + k, "url": "https://static1.e621.net/x%d.gif" % (base + k), "ext": "gif", "size": 10, "width": 8, "height": 6,
                     "preview": "https://static1.e621.net/p%d.jpg" % (base + k), "rating": "s", "score": 3, "duration": 1.0,
                     "artists": ["Zeichner %d" % k], "artist": "Zeichner %d" % k, "page": "https://e621.net/posts/%d" % (base + k)} for k in range(3)]

        def preview(self, p):
            return jpg.getvalue()

        def download(self, p, folder, progress=None):
            os.makedirs(folder, exist_ok=True)
            dest = os.path.join(folder, "e621_%d.gif" % p["id"])
            shutil.copy(g1, dest)
            self.dl.append(p["id"])
            return dest
    fc = FakeClient()
    app._settings["e621_dir"] = os.path.join(tmp, "e621dl")
    dlg = app.open_e621(lambda: fc)
    assert app.open_e621() is dlg, "nur ein Fenster"
    dlg.v_tags.set("  cat   loop ")
    dlg.v_rating.set("Nur Safe")
    dlg.v_webm.set(False)
    dlg.v_dur.set("12")
    dlg.v_order.set("Beste Bewertung")
    assert dlg.query_text() == "cat loop rating:s type:gif duration:<=12 order:score", dlg.query_text()
    dlg.search()
    pump(until=lambda: len(dlg.posts) == 3 and not dlg.busy)
    assert fc.queries == [("cat loop rating:s type:gif duration:<=12 order:score", 1)] and len(dlg.cells) == 3 and all(dlg.photos[i] for i in range(3)), "Treffer mit Vorschau"
    dlg.more()
    pump(until=lambda: len(dlg.posts) == 6 and not dlg.busy)
    assert fc.queries[-1][1] == 2, "naechste Seite"
    dlg.toggle(0)
    dlg.toggle(4)
    dlg.toggle(4)
    dlg.toggle(5)
    assert dlg.sel == {0, 5}
    n18 = len(app.clips)
    app.ask_clip_info.set(True)
    asked18 = []
    app.clip_info_fn = lambda *a, **k: asked18.append(1) or "ok"
    dlg.add_selected()
    pump(until=lambda: len(app.clips) == n18 + 2 and not dlg.busy)
    assert not asked18, "e621-Clips werden ohne Rueckfrage uebernommen"
    assert fc.dl == [1000, 1012] and [c.artist for c in app.clips[-2:]] == ["Zeichner 0", "Zeichner 2"], [c.artist for c in app.clips[-2:]]
    assert app.clips[-2].title == "e621 #1000" and app.clips[-2].source == "https://e621.net/posts/1000" and app.clips[-2].credit
    assert not dlg.sel and "2 Clip" in dlg.lbl.cget("text"), dlg.lbl.cget("text")
    pump(until=ready)
    assert app._settings.get("e621_dir") == os.path.join(tmp, "e621dl")
    dlg.close()
    app.clip_info_fn = app.clip_info_dialog
    app.ask_clip_info.set(False)

    # ---- 19) Quellenverzeichnis bearbeiten: Seiten, Plaetze tauschen, auf andere Seite setzen, Reihenfolge im Projekt/Undo
    for i, c in enumerate(app.clips):
        c.title, c.artist, c.credit = "Clip %d" % i, "Zeichner %d" % i, True
    app.segs = [cp.Seg(kind="clip", clip=i, start=4 * i, length=4) for i in range(len(app.clips))]
    app.credits["order"] = []
    app.cr_on.set(False)
    app._cr_apply()
    app.cr_per.set("2")
    app.cr_secs.set("3.0")
    ed = app.open_credits_editor()
    assert ed is not None and app.cr_on.get() and app.open_credits_editor() is ed, "Editor oeffnet (ein Fenster)"
    n19 = len(app.clips)
    ents = ed.entries()
    assert len(ents) == n19 and ed.cr.n_pages == -(-n19 // 2) and "Seite 1 von" in ed.lbl_page.cget("text")
    app._undo_tick(force=True)
    k0, k1 = ents[0]["key"], ents[1]["key"]
    cells = ed.cr.cells(2)
    ev19 = lambda x, y: types.SimpleNamespace(x=x, y=y, x_root=0, y_root=0)       # noqa: E731
    ed._press(ev19(cells[0][0] + 5, cells[0][1] + 5))
    assert ed.sel == 0
    ed._motion(ev19(cells[1][0] + 20, cells[1][1] + 20))
    ed._release(ev19(cells[1][0] + 20, cells[1][1] + 20))
    now = ed.entries()
    assert (now[0]["key"], now[1]["key"]) == (k1, k0) and app.credits["order"][:2] == [k1, k0], "Ziehen tauscht die Plaetze"
    assert [e["key"] for e in app.credits_obj().entries[:2]] == [k1, k0], "Vorschau/Export folgen der Reihenfolge"
    assert app.project_dict()["credits"]["order"][:2] == [k1, k0], "Reihenfolge im Projekt"
    app._undo_tick(force=True)
    assert app.undo() and ed.entries()[0]["key"] == k0, "Undo der Reihenfolge"
    ed.refresh()
    assert app.redo() and ed.entries()[0]["key"] == k1
    ed.refresh()
    if ed.cr.n_pages >= 2:
        ed.goto(0)
        ed.sel = 0
        moved = ed.entries()[0]["key"]
        ed.page_move(1)
        assert ed.page == 1 and ed.entries()[min(n19 - 1, 3)]["key"] == moved and ed.sel is not None, "auf die naechste Seite setzen"
        ed.shift(-1)
        assert ed.entries()[min(n19 - 1, 3) - 1]["key"] == moved, "einen Platz fruehner"
        ed.goto(1)
        ed._press(ev19(*(lambda c_: (c_[0] + 5, c_[1] + 5))(ed.cr.cells(len(ed.cr.pages[1]))[0])))
        src_key = ed.entries()[ed.gidx(0)]["key"]
        ed.move_to_page_end(ed.gidx(0), 0)
        assert ed.page == 0 and ed.entries()[1]["key"] == src_key, "auf Seite 1 ans Ende"
    # Bild im Kasten verschieben / vergroessern
    ed.goto(0)
    ed.mode.set("pan")
    cell0 = ed.cr.cells(len(ed.cr.pages[0]))[0]
    e0 = ed.entries()[0]
    c0_ = app.clips[e0["clip"]]
    assert c0_.czoom == 1.0
    ed._wheel(ev19(cell0[0] + 8, cell0[1] + 8), 1)
    assert abs(c0_.czoom - 1.1) < 1e-9 and app.credits_obj().entries[0]["view"][2] == 1.1, "Mausrad vergroessert"
    cell0 = ed.cr.cells(len(ed.cr.pages[0]))[0]
    ed._press(ev19(cell0[0] + 8, cell0[1] + 8))
    ed._motion(ev19(cell0[0] + 8 - 30, cell0[1] + 8))
    assert ed.drag and "pan" in ed.drag and c0_.cfx != 0.5, "Bild im Kasten verschoben (cfx %.3f)" % c0_.cfx
    ed._release(ev19(cell0[0] + 8 - 30, cell0[1] + 8))
    assert app.credits_obj().entries[0]["view"][0] == round(c0_.cfx, 12) or abs(app.credits_obj().entries[0]["view"][0] - c0_.cfx) < 1e-9
    assert app.project_dict()["clips"][e0["clip"]]["cview"][2] == 1.1, "Ausschnitt im Projekt"
    app._undo_tick(force=True)
    ed.sel = 0
    ed.reset_view()
    assert (c0_.cfx, c0_.cfy, c0_.czoom) == (0.5, 0.5, 1.0), "Ausschnitt zuruecksetzen"
    ed.mode.set("swap")
    ed.sel = 0
    nb = len(ed.entries())
    app._undo_tick(force=True)
    ed.hide_sel()
    assert len(ed.entries()) == nb - 1
    app._undo_tick(force=True)
    ed.undo()
    assert len(ed.entries()) == nb, "Rueckgaengig holt ausgenommenen Clip zurueck"
    ed.redo()
    assert len(ed.entries()) == nb - 1, "Wiederholen nimmt ihn wieder aus"
    ed.restore_hidden()
    assert len(ed.entries()) == nb, "Entfernte wieder aufnehmen"
    ed.sel = 0
    ed.hide_sel()
    assert len(ed.entries()) == nb - 1, "Nicht nennen"
    app.clips[ents[0]["clip"]].credit = True
    seen19 = []
    app.clip_info_fn = lambda c, pos, total, allow_skip=True: (seen19.append((c.name, allow_skip)), "ok")[1]
    ed.refresh()
    ed.sel = 0
    assert ed.edit_info() == "ok" and seen19 and seen19[0][1] is False, "Name/Kuenstler aus dem Editor"
    app.clip_info_fn = app.clip_info_dialog
    ed.reset_order()
    assert app.credits["order"] == []
    ed.close()
    app.cr_on.set(False)
    app._cr_apply()

    # ---- 12) Updates: Release finden, Dialog, Pruefsumme, Installation anstossen (ohne echtes Netz)
    import hashlib
    import io
    import json as _json
    import zipfile
    assert ("v" + VERSION) in app.root.title(), "Version im Fenstertitel"
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("RhythmLoop/RhythmLoop.exe", b"MZ-neu")
        zf.writestr("RhythmLoop/_internal/x.dll", b"d")
    zdata = zbuf.getvalue()
    zurl = "https://github.com/o/r/releases/download/v99.0.0/RhythmLoop-win64.zip"

    class Rsp(io.BytesIO):
        def __init__(self, data, url):
            super().__init__(data)
            self.headers, self._u = {"Content-Length": str(len(data))}, url

        def geturl(self):
            return self._u

    def make_net(tag, sha=None):
        rel = _json.dumps({"tag_name": tag, "name": tag, "body": "Neu: Test", "html_url": "https://github.com/o/r/releases/tag/" + tag,
                           "assets": [{"name": "RhythmLoop-win64.zip", "browser_download_url": zurl, "size": len(zdata)},
                                      {"name": "RhythmLoop-win64.zip.sha256", "browser_download_url": zurl + ".sha256", "size": 87}]}).encode()
        hv = sha or hashlib.sha256(zdata).hexdigest()
        routes = {"https://api.github.com/repos/%s/releases/latest" % up_.REPO: rel, zurl: zdata, zurl + ".sha256": (hv + " *RhythmLoop-win64.zip\n").encode()}
        return lambda url, timeout=20: Rsp(routes[url], url)

    shown = []
    real_dialog = app.update_dialog
    app.update_dialog = lambda info: shown.append(info)
    app._settings.pop("skip_update", None)
    app.check_updates(manual=True, opener=make_net("v99.0.0"))
    pump(until=lambda: shown and not app._update_busy)
    assert shown[0]["tag"] == "v99.0.0" and shown[0]["notes"] == "Neu: Test", "neueres Release gefunden"
    shown.clear()
    app.check_updates(manual=True, opener=make_net("v" + VERSION))
    pump(until=lambda: not app._update_busy)
    assert not shown and "aktuell" in app.status.cget("text"), "gleiche Version: kein Dialog, Meldung 'aktuell'"
    app.check_updates(manual=False, opener=make_net("v1.0.0"))
    pump(until=lambda: not app._update_busy)
    assert not shown, "aeltere Version: nichts anzeigen"

    def offline(url, timeout=20):
        raise OSError("kein Netz")
    app.check_updates(manual=True, opener=offline)
    pump(until=lambda: not app._update_busy)
    assert "fehlgeschlagen" in app.status.cget("text") and not shown, "Netzfehler wird gemeldet, kein Absturz"
    app._settings["skip_update"] = "v99.0.0"
    app.check_updates(manual=False, opener=make_net("v99.0.0"))
    pump(until=lambda: not app._update_busy)
    assert not shown, "uebersprungene Version meldet sich beim Start nicht erneut"
    app.check_updates(manual=True, opener=make_net("v99.0.0"))
    pump(until=lambda: shown and not app._update_busy)
    app._settings.pop("skip_update", None)
    app.update_dialog = real_dialog
    calls_chk = []
    real_chk = app.check_updates
    app.check_updates = lambda manual=False, opener=None: calls_chk.append(manual)
    app._settings.update(auto_update=True, last_update_check=time.time())
    app.auto_update_check()
    assert not calls_chk, "nicht oefter als alle 12 Stunden"
    app._settings["last_update_check"] = 0
    app.auto_update_check()
    assert calls_chk == [False], "Start-Pruefung laeuft leise"
    app._settings["auto_update"] = False
    app.auto_update_check()
    assert calls_chk == [False], "abschaltbar"
    app.check_updates = real_chk
    # Dialog baut sich auf; ausserhalb der EXE ist 'Installieren' gesperrt
    dlg = app.update_dialog(shown[0])
    app.root.update()
    want_install = bool(app._can_install() and shown[0].get("zip_url") and shown[0].get("sha_url"))
    assert str(dlg.winfo_exists()) == "1" and app.btn_install.enabled == want_install, "Dialog: Installieren nur in der beschreibbaren EXE (%s)" % want_install
    if not updater.is_frozen():
        assert not app.btn_install.enabled, "ausserhalb der EXE gesperrt"
    dlg.destroy()
    # Installation: Pruefsumme richtig -> install_fn + Beenden; falsch -> Fehler, kein Beenden
    app._confirm_discard = lambda: True
    done_calls, exits = [], []
    app.install_fn = lambda work, src: done_calls.append((work, src, os.path.isfile(os.path.join(src, "RhythmLoop.exe"))))
    app.exit_fn = lambda: exits.append(1)
    assert app.start_update(shown[0], opener=make_net("v99.0.0"))
    pump(until=lambda: exits)
    assert done_calls and done_calls[0][2], "Update entpackt und Installation angestossen"
    shutil.rmtree(done_calls[0][0], ignore_errors=True)
    done_calls.clear()
    exits.clear()
    assert app.start_update(shown[0], opener=make_net("v99.0.0", sha="0" * 64))
    pump(until=lambda: "fehlgeschlagen" in app.status.cget("text"))
    pump(0.2)
    assert not done_calls and not exits, "falsche Pruefsumme: nichts installieren, Programm bleibt offen"
    app._confirm_discard = App._confirm_discard.__get__(app)
    app.install_fn, app.exit_fn = updater.install, app._exit_for_update
    with open(ffmpeg_out, "w", encoding="utf-8") as fh:
        fh.write("SELFTEST OK\nBPM %.2f Takt %d/4 Schlag1 %.3f\nSegmente %d, Export %dx%d %.1fs\n" % (
            app.song["bpm"], app.song["bar"], app.song["offset"], len(app.segs), info["width"], info["height"], info["duration"]))


def _export_and_wait(app, pump, out, name, **kw):
    """Hilfsfunktion des Selbsttests: Export ueber die Fenster-Funktion starten und auf das Ergebnis warten."""
    done = []
    app.export("mp4", "480p", 25, out, name, on_done=done.append, **kw)
    pump(until=lambda: bool(done))
    assert done[0][0] == "ok", done
    return done[0][1]["out"]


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
        root.after(400, app.restore_autosave)           # nach einem Absturz: letzte Sicherung anbieten
        root.after(4000, app.auto_update_check)         # leise nach neuer Version schauen (hoechstens alle 12 h)
        root.mainloop()
    finally:
        app.audio.stop()
    return 0


def _screenshot(root, path):
    from PIL import ImageGrab
    root.update()
    x, y, w, h = root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height()
    ImageGrab.grab(bbox=(x, y, x + w, y + h), xdisplay=os.environ.get("DISPLAY") if sys.platform.startswith("linux") else None).save(path)
