#!/usr/bin/env python3
"""rhythmloop - GIF/Video erkennen (Loop + Treffer) und auf einen Beat legen.

Ablauf:
  1. analyze: findet die Loop-Laenge (Abstand, nach dem sich das Bild wiederholt)
     und die "Treffer" im Loop (Stellen mit maximaler Bewegung, z.B. Aufprall).
  2. render:  dreht den Loop so, dass ein Treffer auf Beat 1 liegt, streckt/staucht
     ihn auf die gewuenschte BPM und wiederholt ihn. Mehrere Treffer pro Loop
     werden einzeln exakt auf ihre Beats gezogen (piecewise Zeitverzerrung).
  3. bpm:     (optional) schaetzt BPM und Beat-Versatz einer Audiodatei.

Abhaengigkeiten: Python 3.8+, numpy, ffmpeg im PATH (oder RHYTHMLOOP_FFMPEG).
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys

import numpy as np

ANALYSIS_SIZE = 32          # Kantenlaenge der Graustufen-Thumbnails fuer die Analyse
ANALYSIS_MAX_FRAMES = 1500  # laengere Clips werden fuer die Analyse gekappt


# --------------------------------------------------------------------------- ffmpeg

# Fenster-EXE (ohne Konsole): Unterprozesse brauchen ein explizites stdin/stdout (sonst "The handle is invalid")
# und duerfen kein Konsolenfenster aufblitzen lassen.
_NOWIN = {"creationflags": 0x08000000} if os.name == "nt" else {}  # CREATE_NO_WINDOW


def _ffmpeg():
    """ffmpeg aus RHYTHMLOOP_FFMPEG (gebuendelt in der .exe), sonst aus dem PATH."""
    p = os.environ.get("RHYTHMLOOP_FFMPEG")
    return p if p and os.path.exists(p) else (shutil.which("ffmpeg") or "ffmpeg")


def _run(cmd, **kw):
    if cmd[0] == "ffmpeg":
        cmd = [_ffmpeg()] + list(cmd[1:])
    try:
        return subprocess.run(cmd, check=True, capture_output=True, stdin=subprocess.DEVNULL, **_NOWIN, **kw)
    except FileNotFoundError:
        raise SystemExit("ffmpeg nicht gefunden - bitte installieren.")
    except subprocess.CalledProcessError as e:
        raise SystemExit("%s fehlgeschlagen:\n%s" % (cmd[0], e.stderr.decode("utf-8", "replace")[-800:]))


def _rate(s):
    try:
        a, b = str(s).split("/")
        return float(a) / float(b) if float(b) else 0.0
    except (ValueError, TypeError):
        return 0.0


def _ffmpeg_info(path):
    """stderr von `ffmpeg -i` (gibt Exit-Code 1, weil keine Ausgabe angegeben ist - gewollt)."""
    try:
        r = subprocess.run([_ffmpeg(), "-hide_banner", "-i", path], capture_output=True, stdin=subprocess.DEVNULL, **_NOWIN)
    except FileNotFoundError:
        raise SystemExit("ffmpeg nicht gefunden - bitte installieren.")
    return r.stderr.decode("utf-8", "replace")


def _duration(info):
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", info)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0


def probe(path):
    """Breite, Hoehe (wie angezeigt, also nach Drehung), FPS (auf 1..60 begrenzt), Dauer."""
    info = _ffmpeg_info(path)
    m = re.search(r"Video:[^\n]*?,\s*(\d{2,5})x(\d{2,5})", info)
    if not m:
        raise SystemExit("Keine Videospur in %s" % path)
    w, h = int(m.group(1)), int(m.group(2))
    rot = re.search(r"rotation of (-?[\d.]+) degrees", info) or re.search(r"rotate\s*:\s*(-?\d+)", info)
    if rot and int(round(abs(float(rot.group(1))))) % 180 == 90:  # ffmpeg dreht beim Dekodieren selbst
        w, h = h, w
    fm = re.search(r"([\d.]+) fps", info) or re.search(r"([\d.]+) tbr", info)
    fps = min(max(float(fm.group(1)) if fm else 25.0, 1.0), 60.0)
    has_audio = bool(re.search(r"Stream #\d+:\d+[^\n]*: Audio:", info))   # GIFs haben nie Ton, Videos oft
    return {"width": w, "height": h, "fps": fps, "duration": _duration(info), "has_audio": has_audio}


def audio_duration(path):
    return _duration(_ffmpeg_info(path))


def waveform(path, n=800, start=0.0, dur=None):
    """n Spitzenwerte (0..1) des Audios ab `start` Sekunden, fuer die Timeline."""
    cmd = ["ffmpeg", "-v", "error", "-ss", "%.3f" % max(0.0, start)]
    if dur:
        cmd += ["-t", "%.3f" % dur]
    raw = _run(cmd + ["-i", path, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"]).stdout
    x = np.abs(np.frombuffer(raw, np.int16).astype(np.float32))
    if len(x) < n:
        return [0.0] * n
    peaks = np.array([c.max() for c in np.array_split(x, n)])
    return [round(float(v), 3) for v in peaks / (peaks.max() or 1.0)]


def read_frames(path, fps, w, h, gray=False, max_frames=None, vf_scale=None):
    vf = "fps=%s," % fps + (vf_scale or "scale=%d:%d:flags=area" % (w, h))
    cmd = ["ffmpeg", "-v", "error", "-i", path, "-an", "-vf", vf]
    if max_frames:
        cmd += ["-frames:v", str(int(max_frames))]
    cmd += ["-f", "rawvideo", "-pix_fmt", "gray" if gray else "rgb24", "-"]
    raw = _run(cmd).stdout
    c = 1 if gray else 3
    n = len(raw) // (w * h * c)
    if n == 0:
        raise SystemExit("Keine Frames lesbar in %s" % path)
    a = np.frombuffer(raw[: n * w * h * c], np.uint8)
    return a.reshape(n, h, w) if gray else a.reshape(n, h, w, 3)


class RawFrames:
    """Frames aus einer Roh-Datei auf der Festplatte, einzeln gelesen (rgb24, n x h x w x 3).

    Bewusst KEIN Speicher-Mapping (np.memmap): unter Windows laesst sich eine gemappte Datei nicht loeschen,
    solange das Mapping offen ist (WinError 32) - das Aufraeumen nach dem Export wuerde scheitern.
    """

    def __init__(self, path, n, h, w, start=0, count=None):
        self.path, self.h, self.w, self.start = path, h, w, start
        self.n = max(0, n - start) if count is None else max(0, min(count, n - start))
        self.size = h * w * 3
        self._f = open(path, "rb")

    def __len__(self):
        return self.n

    def __getitem__(self, i):
        if not 0 <= i < self.n:
            raise IndexError(i)
        self._f.seek((self.start + i) * self.size)
        return np.frombuffer(self._f.read(self.size), np.uint8).reshape(self.h, self.w, 3)

    def close(self):
        self._f.close()


def read_frames_file(path, fps, w, h, tmpdir, vf_scale=None, max_frames=None, start=0, count=None):
    """Wie read_frames, aber auf die Festplatte statt in den Speicher (grosse Aufloesungen, z. B. 1080p-Export).

    Gibt RawFrames zurueck; die Datei liegt in `tmpdir`. Der Aufrufer ruft close() und entfernt dann den Ordner.
    """
    vf = "fps=%s," % fps + (vf_scale or "scale=%d:%d:flags=area" % (w, h))
    raw_path = os.path.join(tmpdir, "f%d.raw" % abs(hash((path, w, h, vf, max_frames, start))))
    cmd = [_ffmpeg(), "-v", "error", "-y", "-i", path, "-an", "-vf", vf]
    if max_frames:
        cmd += ["-frames:v", str(int(max_frames))]
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", raw_path]
    try:
        subprocess.run(cmd, check=True, capture_output=True, stdin=subprocess.DEVNULL, **_NOWIN)
    except FileNotFoundError:
        raise SystemExit("ffmpeg nicht gefunden - bitte installieren.")
    except subprocess.CalledProcessError as e:
        raise SystemExit("ffmpeg fehlgeschlagen:\n%s" % e.stderr.decode("utf-8", "replace")[-800:])
    n = os.path.getsize(raw_path) // (w * h * 3)
    if n == 0:
        raise SystemExit("Keine Frames lesbar in %s" % path)
    return RawFrames(raw_path, n, h, w, start, count)


# ------------------------------------------------------------------------ Analyse

def _mad(a, b):
    return float(np.abs(a - b).mean())


def find_loop(g, min_len=3):
    """g: (n, d) float32. Gibt Loop-Start, -Laenge, Konfidenz und Modus zurueck.

    Modus 'periodic': der Clip enthaelt den Loop mehrfach -> kleinste Wiederholungsdistanz.
    Modus 'whole':    der Clip ist ein einzelner Loop (typisches GIF).
    """
    n = len(g)
    max_lag = n // 2
    if max_lag > min_len + 1:
        d = np.array([_mad(g[:-l], g[l:]) for l in range(1, max_lag + 1)])  # d[l-1]
        tail = d[min_len - 1:]
        base, dmin = float(np.median(tail)), float(tail.min())
        if base > 1e-3 and (base - dmin) > 0.25 * base:
            thr = dmin + 0.3 * (base - dmin)
            for l in range(min_len, max_lag):
                if d[l - 1] <= thr and d[l - 1] <= d[l - 2] and d[l - 1] <= d[l]:
                    c = np.array([_mad(g[s], g[s + l]) for s in range(min(l, n - l))])
                    return {"mode": "periodic", "length": l, "start": int(c.argmin()),
                            "confidence": round(max(0.0, 1.0 - d[l - 1] / base), 3)}
    # ganzer Clip = ein Loop; Konfidenz = wie nahtlos Ende -> Anfang
    # Naht Ende->Anfang soll nicht groesser sein als ein normaler Frame-Schritt
    closure = _mad(g[-1], g[0])
    step = float(np.mean([_mad(g[i], g[i + 1]) for i in range(n - 1)] or [0.0]))
    if step < 1e-6:
        conf = 1.0 if closure < 1e-6 else 0.0
    else:
        conf = min(1.0, max(0.0, 1.0 - (closure / step - 1.0) / 3.0))
    return {"mode": "whole", "length": n, "start": 0, "confidence": round(float(conf), 3)}


def find_hits(seg):
    """Treffer = Maxima der Bildaenderung im (zyklischen) Loop.

    Rueckgabe: (hits, motion) - hits als Liste {frame, strength} sortiert nach Position,
    motion[i] = Aenderung, die auf Frame i landet.
    """
    L = len(seg)
    if L < 4:
        return [{"frame": 0, "strength": 1.0}], np.zeros(L)
    m = np.abs(np.roll(seg, -1, axis=0) - seg).reshape(L, -1).mean(1)
    m = np.roll(m, 1)
    sm = (np.roll(m, 1) + 2 * m + np.roll(m, -1)) / 4.0
    peak = float(sm.max())
    if peak < 1e-6:
        return [{"frame": 0, "strength": 0.0}], m
    thr = float(sm.mean() + 1.0 * sm.std())
    cand = [i for i in range(L)
            if sm[i] >= sm[i - 1] and sm[i] >= sm[(i + 1) % L] and sm[i] > thr]
    cand.sort(key=lambda i: -sm[i])
    min_dist = max(2, L // 10)
    chosen = []
    for i in cand:
        if all(min(abs(i - j), L - abs(i - j)) >= min_dist for j in chosen):
            chosen.append(i)
    if not chosen:
        chosen = [int(sm.argmax())]
    hits = [{"frame": int(i), "strength": round(float(sm[i] / peak), 3)} for i in sorted(chosen)]
    return hits, m


def _is_even(hits, L):
    if len(hits) < 2:
        return False
    f = [h["frame"] for h in hits]
    gaps = [(f[(i + 1) % len(f)] - f[i]) % L or L for i in range(len(f))]
    return float(np.std(gaps)) <= 0.25 * float(np.mean(gaps))


def analyze(path, max_frames=ANALYSIS_MAX_FRAMES):
    info = probe(path)
    fr = read_frames(path, info["fps"], ANALYSIS_SIZE, ANALYSIS_SIZE, gray=True, max_frames=max_frames)
    g = fr.reshape(len(fr), -1).astype(np.float32)
    loop = find_loop(g)
    s, L = loop["start"], loop["length"]
    hits, motion = find_hits(g[s:s + L])
    for h in hits:
        h["time"] = round(h["frame"] / info["fps"], 3)
    f = [h["frame"] for h in hits]
    gaps = [(f[(i + 1) % len(f)] - f[i]) % L or L for i in range(len(f))] if len(f) > 1 else [L]
    beats = len(hits) if _is_even(hits, L) else 1
    return {
        "file": path, "fps": info["fps"], "width": info["width"], "height": info["height"], "has_audio": info["has_audio"],
        "frames_analyzed": len(g), "loop": {**loop, "seconds": round(L / info["fps"], 3)},
        "hits": hits, "hit_gap_frames": gaps,
        "hit_gap_seconds": [round(x / info["fps"], 3) for x in gaps],
        "suggested_beats_per_loop": beats,
        "motion": [round(float(x), 3) for x in motion],
    }


# --------------------------------------------------------------------- Clip-Editor: Bereich von Hand

def frame_steps(g):
    """Aenderung jedes Frames gegenueber dem vorherigen (mittlere Pixelabweichung); [0] = 0. Grundlage der Frame-fuer-Frame-Anzeige."""
    out = np.zeros(len(g), np.float32)
    if len(g) > 1:
        out[1:] = np.abs(g[1:] - g[:-1]).reshape(len(g) - 1, -1).mean(1)
    return out


def seam_score(g, start, length):
    """Sprung am Loop-Uebergang (letztes -> erstes Frame) im Verhaeltnis zum mittleren Frame-Schritt im Loop.
    ~1 = so glatt wie jeder andere Schritt (nahtlos), 2 und mehr = sichtbarer Sprung."""
    seg = g[start:start + length]
    if len(seg) < 2:
        return 0.0
    step = float(np.abs(seg[1:] - seg[:-1]).mean())
    closure = float(np.abs(seg[-1] - seg[0]).mean())
    if step < 1e-6:
        return 0.0 if closure < 1e-6 else 99.0
    return closure / step


def seam_badness(score):
    """Wie weit der Seam-Score von 'nahtlos' (= 1) entfernt ist, in beide Richtungen: ein Sprung (score > 1) ist schlecht, ein Doppelbild
    an der Naht (score ~ 0: letztes und erstes Frame fast gleich, der Clip steht kurz still) auch. 1 = ideal."""
    return score if score >= 1.0 else 1.0 / max(score, 0.05)


def loop_confidence(score):
    """Seam-Score -> Konfidenz 0..1 (wie bei 'ganzer Clip' in find_loop)."""
    return round(float(min(1.0, max(0.0, 1.0 - (seam_badness(score) - 1.0) / 3.0))), 3)


def analyze_region(g, start, length, fps):
    """Treffer, Bewegung und Loop-Angaben fuer einen von Hand gewaehlten Bereich g[start:start+length] (wie `analyze`, nur ohne Suche)."""
    n = len(g)
    start = max(0, min(int(start), n - 1))
    length = max(1, min(int(length), n - start))
    hits, motion = find_hits(g[start:start + length])
    for h in hits:
        h["time"] = round(h["frame"] / fps, 3)
    f = [h["frame"] for h in hits]
    gaps = [(f[(i + 1) % len(f)] - f[i]) % length or length for i in range(len(f))] if len(f) > 1 else [length]
    return {"loop": {"mode": "manual", "length": length, "start": start, "confidence": loop_confidence(seam_score(g, start, length)),
                     "seconds": round(length / fps, 3)},
            "hits": hits, "hit_gap_frames": gaps, "hit_gap_seconds": [round(x / fps, 3) for x in gaps],
            "suggested_beats_per_loop": len(hits) if _is_even(hits, length) else 1,
            "motion": [round(float(x), 3) for x in motion], "frames_analyzed": n}


def seam_cost(g, start, length):
    """Kosten eines Loop-Uebergangs fuer die Suche (kleiner = besser): Abweichung des Seam-Scores von 1 und - wenn es hinter dem Loop noch
    ein Frame gibt - wie weit dieses natuerliche Folge-Frame vom ersten Frame abweicht (0 = der Clip laeuft dort ohnehin in den Anfang)."""
    seg = g[start:start + length]
    if len(seg) < 2:
        return 99.0
    step = float(np.abs(seg[1:] - seg[:-1]).mean())
    cost = seam_badness(seam_score(g, start, length)) - 1.0
    if start + length < len(g) and step > 1e-6:
        cost += 3.0 * float(np.abs(g[start + length] - g[start]).mean()) / step
    return cost


def optimize_loop(g, start, length, radius=12, min_len=4):
    """Anfang und Ende um bis zu `radius` Frames verschieben, so dass der Loop-Uebergang am glattesten ist.
    Rueckgabe (start, laenge, score). Bei gleichem Ergebnis gewinnt die kleinere Abweichung vom Wunsch."""
    n = len(g)
    end0 = start + length
    best = None
    for s0 in range(max(0, start - radius), min(n - min_len, start + radius) + 1):
        for e0 in range(max(s0 + min_len, end0 - radius), min(n, end0 + radius) + 1):
            sc = seam_score(g, s0, e0 - s0)
            key = (round(seam_cost(g, s0, e0 - s0), 4) + 0.01 * (abs(s0 - start) + abs(e0 - end0)), s0, e0)
            if best is None or key < best[0]:
                best = (key, s0, e0 - s0, sc)
    return (best[1], best[2], best[3]) if best else (start, length, seam_score(g, start, length))


def anchor_candidates(g, start, length, limit=6):
    """Rangliste sinnvoller Ankerframes (absolute Framenummern) im Bereich: die Treffer, staerkste zuerst, plus das Frame mit der
    groessten Aenderung, falls es kein Treffer ist. [{frame, strength (0..1), kind}]"""
    hits, motion = find_hits(g[start:start + length])
    out = [{"frame": start + h["frame"], "strength": float(h["strength"]), "kind": "Treffer"} for h in sorted(hits, key=lambda h: -h["strength"])]
    if len(motion):
        k = int(np.argmax(motion))
        if all(o["frame"] != start + k for o in out):
            out.append({"frame": start + k, "strength": 1.0, "kind": "größte Änderung"})
    return out[:limit]


# ---------------------------------------------------------------------- Audio/BPM

def _spectral_flux(x, sr, hop, win, fmin=0.0, fmax=None, chunk=2048):
    """Spektralfluss (Summe der positiven Aenderungen der Log-Magnitude), optional nur im Band fmin..fmax.

    In Bloecken berechnet, damit lange Lieder keinen riesigen Index-Array brauchen.
    """
    nfr = (len(x) - win) // hop
    w = np.hanning(win).astype(np.float32)
    lo = int(fmin * win / sr)
    hi = int(fmax * win / sr) + 1 if fmax else win // 2 + 1
    mags = []
    for st in range(0, nfr, chunk):
        n = min(chunk, nfr - st)
        idx = np.arange(win)[None, :] + hop * (st + np.arange(n))[:, None]
        mags.append(np.log1p(10.0 * np.abs(np.fft.rfft(x[idx] * w, axis=1))[:, lo:hi]))
    mag = np.concatenate(mags)
    return np.maximum(0, np.diff(mag, axis=0)).sum(1)


def _decode_mono(path, sr, seconds=None):
    cmd = ["ffmpeg", "-v", "error", "-i", path]
    if seconds:
        cmd += ["-t", str(seconds)]
    raw = _run(cmd + ["-ac", "1", "-ar", str(sr), "-f", "s16le", "-"]).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


def _grid_hit_rate(onsets, bpm, offset, tol=0.04):
    """Anteil der Raster-Schlaege, bei denen ein Bass-Hit (+-tol s) liegt: wie gut sitzt das Raster auf den Kicks?"""
    if len(onsets) < 4:
        return 0.0
    on = np.asarray(onsets, dtype=float)
    beats = np.arange(offset, on[-1], 60.0 / bpm)
    if len(beats) < 4:
        return 0.0
    i = np.searchsorted(on, beats)
    left = np.abs(beats - on[np.clip(i - 1, 0, len(on) - 1)])
    right = np.abs(on[np.clip(i, 0, len(on) - 1)] - beats)
    return float((np.minimum(left, right) <= tol).mean())


def estimate_bpm(path, lo=80.0, hi=160.0, seconds=90, band="auto"):
    """BPM, Takt und Schlag 1. band: "all" (ganzes Spektrum), "bass" (20-160 Hz) oder "auto".

    auto: beides berechnen und das Raster nehmen, das besser auf den Bass-Hits (Kicks) sitzt. Das faengt Lieder
    ab, in denen z. B. Hi-Hats auf den Zwischenschlaegen lauter sind als die Kicks (das Raster rastet sonst
    um einen halben Beat daneben ein).
    """
    if band != "auto":
        return _estimate_band(path, lo, hi, seconds, band)
    a = _estimate_band(path, lo, hi, seconds, "all")
    try:
        b = _estimate_band(path, lo, hi, seconds, "bass")
        flux, times = bass_flux(path, seconds)
        on = pick_onsets(flux, times, 1.0)
    except SystemExit:
        return a
    ra, rb = _grid_hit_rate(on, a["bpm"], a["downbeat_offset"]), _grid_hit_rate(on, b["bpm"], b["downbeat_offset"])
    use_bass = rb > ra + 0.05             # Bass nur, wenn er klar besser sitzt
    best = dict(b if use_bass else a)
    best["grid_hit_rate"] = round(rb if use_bass else ra, 2)
    best["grid_hit_rate_other"] = round(ra if use_bass else rb, 2)
    return best


def _estimate_band(path, lo, hi, seconds, band):
    """BPM + Beat-Versatz (Sekunden bis zum ersten Beat) per Spektralfluss + Kamm-Suche fuer ein Band."""
    sr, hop = 22050, 512
    win = 2048 if band == "bass" else 1024
    x = _decode_mono(path, sr, seconds)
    if len(x) < win * 8:
        raise SystemExit("Audio zu kurz fuer BPM-Schaetzung.")
    flux = _spectral_flux(x, sr, hop, win, 20.0, 160.0) if band == "bass" else _spectral_flux(x, sr, hop, win)
    flux = np.maximum(0, flux - np.convolve(flux, np.ones(43) / 43, "same"))
    best = (-1.0, 0.0, 0.0)
    for bpm in np.arange(lo, hi, 0.25):
        p = 60.0 / bpm * sr / hop
        ks = np.arange(0, int((len(flux) - p) / p))
        for ph in np.arange(0, p, 1.0):
            pos = np.rint(ph + ks * p).astype(int)
            pos = pos[pos < len(flux)]
            sc = flux[pos].mean()
            if sc > best[0]:
                best = (sc, float(bpm), float(ph))
    _, bpm, ph0 = best                    # ganzzahlige Phase: Basis fuer die Takt-Bestimmung (Beat-Staerken)
    p = 60.0 / bpm * sr / hop
    pos = np.rint(ph0 + np.arange(int((len(flux) - ph0) / p)) * p).astype(int)
    st = flux[pos[pos < len(flux)]]
    bar, down = _find_bar(st)
    # Feine Phase NUR fuer die Zeitangabe: Stufe 1 Frame = 23 ms waere zu grob (lineare Interpolation, 1/8 Frame)
    fx = np.arange(len(flux), dtype=float)
    ks = np.arange(0, int((len(flux) - p) / p))
    ph = max((float(np.interp(q + ks * p, fx, flux).mean()), q)
             for q in np.arange(ph0 - 1.0, ph0 + 1.001, 0.125) if q >= 0)[1]
    beat = 60.0 / bpm
    # Fluss-Index i = Uebergang Frame i -> i+1; Zeitpunkt = Fenstermitte von Frame i+1
    # Bassband: langes Fenster (93 ms) -> Fluss-Peak liegt spaeter im Fenster; gemessen konstant -26 ms ohne Korrektur
    off = (ph + 1) * hop / sr + ((0.78 if band == "bass" else 0.5) * win) / sr
    return {"bpm": round(bpm, 2), "offset": round(off, 3), "beats_per_bar": bar,
            "downbeat_offset": round(off + down * beat, 3), "bar_seconds": round(bar * beat, 3), "band": band}


# ------------------------------------------------------------------------- Bass-Hits (Kick)

ONSET_FRAC = 0.86   # Lage des Fluss-Peaks im Analysefenster (Bruchteil der Fensterlaenge)

def bass_flux(path, seconds=None):
    """Spektralfluss des Bassbereichs mit feiner Zeitaufloesung. Rueckgabe: (flux, zeiten in s).

    Wird einmal berechnet; pick_onsets() waehlt daraus je nach Empfindlichkeit die Hits (schnell, live).
    """
    sr, hop, win = 22050, 256, 2048
    x = _decode_mono(path, sr, seconds)
    if len(x) < win * 4:
        raise SystemExit("Audio zu kurz fuer die Bass-Erkennung.")
    flux = _spectral_flux(x, sr, hop, win, 20.0, 160.0)
    flux = np.maximum(0, flux - np.convolve(flux, np.ones(int(0.5 * sr / hop)) / int(0.5 * sr / hop), "same"))
    # Der Fluss-Peak liegt dort, wo ein Anschlag am rechten Fensterrand auftaucht (~0,86 Fensterlaengen nach dem
    # Frame-Anfang), nicht in der Fenstermitte. Gemessen an synthetischen Kicks: konstant, Streuung ~3 ms.
    times = (np.arange(len(flux)) + 1) * hop / sr + ONSET_FRAC * win / sr
    return flux.astype(np.float32), times


def pick_onsets(flux, times, sens=1.0, min_gap=0.12):
    """Bass-Hits (Sekunden) aus dem Bass-Fluss. sens>1 = mehr Hits, sens<1 = nur die kraeftigsten."""
    if len(flux) < 5 or float(flux.max()) <= 0:
        return []
    thr = float(flux.mean() + (1.6 / max(sens, 0.1)) * flux.std())
    cand = [i for i in range(2, len(flux) - 2)
            if flux[i] > thr and flux[i] >= flux[i - 1] and flux[i] >= flux[i - 2]
            and flux[i] > flux[i + 1] and flux[i] >= flux[i + 2]]
    cand.sort(key=lambda i: -flux[i])
    chosen = []
    for i in cand:
        if all(abs(times[i] - times[j]) >= min_gap for j in chosen):
            chosen.append(i)
    return [round(float(times[i]), 4) for i in sorted(chosen)]


class BassClock:
    """Zeitachse in Bass-Hits statt in Beats: u(t) = Index des letzten Hits + Anteil bis zum naechsten.

    Statt `t * bpm / 60` an den ClipPlan uebergeben -> die Treffer des Clips landen auf den Bass-Hits
    des Liedes, auch wenn diese nicht gleichmaessig liegen.
    """

    def __init__(self, onsets):
        self.T = np.asarray(sorted(onsets), dtype=float)
        if len(self.T) < 2:
            raise ValueError("mindestens 2 Bass-Hits noetig")

    def u(self, t):
        T = self.T
        i = int(np.searchsorted(T, t, side="right")) - 1
        if i < 0:                         # vor dem ersten Hit: mit dem ersten Abstand zurueck extrapolieren
            return (t - T[0]) / (T[1] - T[0])
        if i >= len(T) - 1:               # nach dem letzten Hit: mit dem letzten Abstand fortsetzen
            return (len(T) - 1) + (t - T[-1]) / (T[-1] - T[-2])
        return i + (t - T[i]) / (T[i + 1] - T[i])

    def t(self, u):
        T, n = self.T, len(self.T)
        if u < 0:
            return float(T[0] + u * (T[1] - T[0]))
        if u > n - 1:
            return float(T[-1] + (u - (n - 1)) * (T[-1] - T[-2]))
        return float(np.interp(u, np.arange(n), T))


def _find_bar(st):
    """Takt (4 oder 3 Schlaege) und Index des Schlags 1 aus den Beat-Staerken.
    4/4 ist Standard; 3/4 nur, wenn der Akzent dort deutlich klarer ist."""
    if len(st) < 12:
        return 4, 0
    m = float(st.mean()) or 1.0

    def contrast(bar):
        n = len(st) // bar * bar
        a = st[:n].reshape(-1, bar).mean(0)
        return (a.max() - np.delete(a, a.argmax()).mean()) / m, int(a.argmax())

    c4, o4 = contrast(4)
    c3, o3 = contrast(3)
    return (3, o3) if c3 > c4 * 1.3 and c3 > 0.25 else (4, o4)


# ------------------------------------------------------------------------ Rendern

def build_warp(L, hits, beats_per_loop, anchor=None, snap=True):
    """Gibt (rotierte Frame-Reihenfolge-Offset, xs, ys) fuer np.interp(phase->Quellframe)."""
    frames = [h["frame"] for h in hits] or [0]
    if anchor is None:
        a = frames[int(np.argmax([h["strength"] for h in hits]))] if hits else 0
    else:
        a = anchor % L
    # Snapping nur, wenn Treffer-Anzahl = Beats und der Anker selbst ein Treffer ist
    if snap and beats_per_loop >= 2 and len(frames) == beats_per_loop and a in frames:
        rel = sorted((f - a) % L for f in frames)  # rel[0] == 0
        xs = [j / beats_per_loop for j in range(beats_per_loop)] + [1.0]
        ys = [float(r) for r in rel] + [float(L)]
    else:
        xs, ys = [0.0, 1.0], [0.0, float(L)]
    return a, xs, ys


class ClipPlan:
    """Beat-Position -> Loop-Frame. Wird von Vorschau UND Export benutzt (beides zeigt dasselbe).

    L          Anzahl Frames des Loops
    hits       Treffer aus analyze()
    bpl        Beats pro Loop
    anchor     Frame, der auf die Beat-Zaehlzeit 0 faellt (None = staerkster Treffer)
    snap       mehrere Treffer einzeln auf ihre Beats ziehen
    pingpong   vor und zurueck
    reverse    rueckwaerts
    shift      Versatz des Clips gegen das Raster in Beats (z. B. 0.25 = Viertelbeat spaeter)
    """

    def __init__(self, L, hits, bpl, anchor=None, snap=True, pingpong=False, reverse=False, shift=0.0):
        self.L, self.bpl, self.reverse, self.shift = L, max(1, int(bpl)), bool(reverse), float(shift)
        self.hits = list(hits)
        a, xs, ys = build_warp(L, hits, self.bpl, anchor, snap)
        self.anchor = a
        self.order = [(a + i) % L for i in range(L)]  # Frame-Indizes, Anker zuerst
        if pingpong and L >= 3:
            self.order += self.order[-2:0:-1]
            xs, ys = [0.0, 1.0], [0.0, float(len(self.order))]
        self.xs, self.ys = xs, ys
        self.snapped = len(xs) > 2  # jeder Treffer liegt auf einem eigenen Beat

    def phase(self, beat):
        p = ((beat - self.shift) / self.bpl) % 1.0
        return (1.0 - p) % 1.0 if self.reverse else p

    def frame_at(self, beat):
        i = min(int(np.interp(self.phase(beat), self.xs, self.ys)), len(self.order) - 1)
        return self.order[i]

    def hit_beats(self):
        """Beats innerhalb des Loops, auf denen ein Treffer liegt (fuer die Timeline)."""
        return list(range(self.bpl)) if self.snapped else [0]

    def hit_phases(self):
        """Phasen (0..1 im Loop) der Treffer-Frames, so wie der Clip sie abspielt (mit Treffer-Ziehen, Ping-Pong, Rueckwaerts).
        Daraus werden die Zeitpunkte der Effekt-Ausloeser 'Treffer des Clips' berechnet."""
        frames = {h["frame"] for h in self.hits} or {0}
        ph = {round(float(np.interp(i, self.ys, self.xs)), 6) % 1.0 for i, f in enumerate(self.order) if f in frames}
        if self.reverse:
            ph = {round((1.0 - p) % 1.0, 6) for p in ph}
        return sorted(ph)


ASPECTS = {"orig": None, "16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5)}


def scale_filter(w, h, fit="cover"):
    """ffmpeg-Filter: Quelle auf genau w x h bringen. cover = mittig zuschneiden, contain = mit schwarzen Balken."""
    if fit == "contain":
        return "scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:black" % (w, h, w, h)
    return "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d" % (w, h, w, h)


def _target(src_w, src_h, max_width, aspect="orig", fit="cover"):
    """Ausgabegroesse + ffmpeg-Skalierungsfilter. cover = mittig zuschneiden, contain = mit schwarzen Balken einpassen."""
    if aspect not in ASPECTS:
        raise SystemExit("Unbekanntes Seitenverhaeltnis: %s" % aspect)
    if ASPECTS[aspect] is None:
        w = min(src_w, max_width)
        w -= w % 2
        h = int(round(src_h * w / src_w))
        return w, h - h % 2, "scale=%d:%d:flags=area" % (w, h - h % 2)
    a, b = ASPECTS[aspect]
    w = max_width - max_width % 2
    h = int(round(w * b / a))
    h -= h % 2
    return w, h, scale_filter(w, h, fit)


def encode_frames(frames, n_out, w, h, fps, out, audio=None, audio_offset=0.0, audio_fade=0.0, progress=None):
    """Roh-Frames (rgb24-Bytes, ein Eintrag pro Bild) zu MP4/GIF kodieren, optional mit Lied ab `audio_offset`.

    audio_fade: Ein-/Ausblenden des Tons in Sekunden (das Bild blendet der Aufrufer selbst aus).
    """
    is_gif = out.lower().endswith(".gif")
    dur = n_out / fps
    cmd = [_ffmpeg(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", "%dx%d" % (w, h), "-r", str(fps), "-i", "-"]
    if audio and not is_gif:
        cmd += ["-ss", "%.3f" % audio_offset, "-i", audio, "-map", "0:v", "-map", "1:a",
                "-c:a", "aac", "-b:a", "192k", "-t", "%.3f" % dur]
        if audio_fade:
            cmd += ["-af", "afade=t=in:st=0:d=%.3f,afade=t=out:st=%.3f:d=%.3f" % (audio_fade, max(0.0, dur - audio_fade), audio_fade)]
    if is_gif:
        cmd += ["-vf", "split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse", "-loop", "0"]
    else:
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart"]
    cmd.append(out)
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, **_NOWIN)
    try:
        for k, blob in enumerate(frames):
            if progress and k % 15 == 0:
                progress(k, n_out)
            p.stdin.write(blob)
        p.stdin.close()
        err = p.stderr.read().decode("utf-8", "replace")
        code = p.wait()
        p.stderr.close()
        if code != 0:
            raise SystemExit("ffmpeg-Fehler:\n" + err[-800:])
    except BrokenPipeError:
        err = p.stderr.read().decode("utf-8", "replace")
        p.stderr.close()
        raise SystemExit("ffmpeg-Fehler:\n" + err[-800:])
    except BaseException:  # Abbruch/Fehler im Fortschritts-Callback oder in der Bilderzeugung: ffmpeg nicht haengen lassen
        p.kill()
        p.wait()
        p.stderr.close()
        raise


def render(path, out, bpm, beats_per_loop=None, total_beats=None, anchor=None, fps=None,
           max_width=640, audio=None, audio_offset=0.0, snap=True, analysis=None,
           aspect="orig", fit="cover", pingpong=False, fade=0.0, reverse=False, shift=0.0,
           progress=None, clock=None):
    """clock: optional BassClock - dann liegen die Treffer auf den Bass-Hits statt auf dem BPM-Raster
    (`bpm` bestimmt dann nur die Laenge ohne Lied)."""
    ana = analysis or analyze(path)
    L, s = ana["loop"]["length"], ana["loop"]["start"]
    bpl = beats_per_loop or ana["suggested_beats_per_loop"]
    is_gif = out.lower().endswith(".gif")
    if fps is None:
        fps = 25 if is_gif else 30
    w, h, vf = _target(ana["width"], ana["height"], max_width, aspect, fit)
    frames = read_frames(path, ana["fps"], w, h, max_frames=s + L, vf_scale=vf)[s:s + L]
    L = len(frames)
    plan = ClipPlan(L, ana["hits"], bpl, anchor, snap, pingpong, reverse, shift)
    blobs = [f.tobytes() for f in frames]

    if total_beats is None:
        if audio:
            total_beats = max(bpl, math.ceil((audio_duration(audio) - audio_offset) * bpm / 60.0))
        else:
            total_beats = 16
    if not audio:
        total_beats = int(math.ceil(total_beats / bpl) * bpl)
    n_out = int(round(total_beats * 60.0 / bpm * fps))

    dur = n_out / fps

    def gen():
        for k in range(n_out):
            blob = blobs[plan.frame_at(clock.u(k / fps) if clock else (k / fps) * bpm / 60.0)]
            if fade:  # Ein-/Ausblenden nur an den Raendern rechnen
                f = min(1.0, (k / fps) / fade, (dur - k / fps) / fade)
                if f < 1.0:
                    blob = (np.frombuffer(blob, np.uint8) * max(f, 0.0)).astype(np.uint8).tobytes()
            yield blob
    encode_frames(gen(), n_out, w, h, fps, out, audio, audio_offset, fade, progress)
    return {"out": out, "bpm": bpm, "beats_per_loop": bpl, "total_beats": total_beats,
            "hit_beats": plan.hit_beats(),
            "aspect": aspect, "pingpong": bool(pingpong), "fade": fade, "frames": n_out, "fps": fps, "duration": round(n_out / fps, 3), "size": [w, h]}


SUGGEST_MODES = {"balanced": "Ausgewogen", "bar": "Takt", "hits": "Treffer", "tempo": "Tempo"}
_WEIGHTS = {"balanced": (1.0, 1.0, 0.25), "bar": (0.3, 0.3, 3.0), "hits": (0.3, 3.0, 0.0), "tempo": (3.0, 0.0, 0.0)}


def fit_info(ana, bpm, bar, c, mode="balanced"):
    """Bewertung von `c` Beats pro Loop fuer einen Clip (auch fuer frei gewaehlte Werte).

      natural   so viele Beats dauert der Loop von sich aus (Loopdauer x BPM)
      speed     Tempo-Faktor, mit dem der Clip laeuft (1.0 = natuerlich; 0.7 = deutlich langsamer)
      hits_ok   die erkannten Treffer landen auf Beats (nur relevant bei gleichmaessig verteilten Treffern)
      bar_ok    der Loop passt in den Takt (Teiler oder Vielfaches der Taktlaenge)
      bars_cycle  nach wie vielen Takten der Loop wieder auf der '1' beginnt
    """
    if mode not in _WEIGHTS:
        raise ValueError("Unbekannter Modus: %s" % mode)
    w_speed, w_hits, w_bar = _WEIGHTS[mode]
    nat = max(ana["loop"]["seconds"] * bpm / 60.0, 1e-6)
    k = len(ana["hits"])
    even = k >= 2 and ana["suggested_beats_per_loop"] == k          # gleichmaessig verteilte Treffer
    speed = nat / c
    if even:
        hits_pen = 0.0 if c == k else (0.15 * math.log2(c // k) if c % k == 0 and c // k in (2, 4) else 1.0)
    else:
        hits_pen = 0.0
    bar_ok = bar % c == 0 or c % bar == 0
    cost = w_speed * abs(math.log2(speed)) + w_hits * hits_pen + w_bar * (0.0 if bar_ok else 1.0)
    return {"bpl": c, "natural": round(nat, 2), "speed": round(speed, 2), "hits_ok": hits_pen < 0.5,
            "hits_relevant": even, "bar_ok": bar_ok, "bars_cycle": (c * bar // math.gcd(c, bar)) // bar,
            "cost": round(cost, 3)}


def suggest_bpl(ana, bpm, bar=4, mode="balanced", limit=6):
    """Rangliste sinnvoller Werte fuer 'Beats pro Loop' (bei Bass-Bezug: Bass-Hits pro Loop).

    Bewertet je Kandidat Tempo (|log2 speed|), Treffer-Ausrichtung und Takt-Passung (siehe fit_info);
    `mode` waehlt die Gewichtung: balanced / bar / hits / tempo.
    """
    if mode not in _WEIGHTS:
        raise ValueError("Unbekannter Modus: %s" % mode)
    k = len(ana["hits"])
    even = k >= 2 and ana["suggested_beats_per_loop"] == k
    cands = {1, 2, 3, 4, 5, 6, 8, 12, 16, 24, 32, bar, 2 * bar, max(1, bar // 2)}
    if even:
        cands |= {c for c in (k, 2 * k, 4 * k) if c <= 32}
    out = [fit_info(ana, bpm, bar, c, mode) for c in sorted(x for x in cands if 1 <= x <= 32)]
    out.sort(key=lambda d: (d["cost"], d["bpl"]))
    return out[:limit]


def fit_bpl(bpl, bar):
    """Beats pro Loop an den Takt anpassen: Teiler oder Vielfaches der Taktlaenge,
    damit der Loop nicht gegen die '1' wegdriftet."""
    cands = [d for d in range(1, bar + 1) if bar % d == 0] + [bar * k for k in (2, 3, 4)]
    return min(cands, key=lambda c: (abs(c - bpl), -c))


def auto(audio, inputs, outdir, fmt="mp4", max_width=640, fps=None, **opts):
    """Lied analysieren und jeden Clip passend zu BPM, Takt und Songlaenge rendern."""
    import os
    est = estimate_bpm(audio)
    os.makedirs(outdir, exist_ok=True)
    results = []
    for i, path in enumerate(inputs):
        ana = analyze(path)
        bpl = fit_bpl(ana["suggested_beats_per_loop"], est["beats_per_bar"])
        name = "%02d_%s.%s" % (i + 1, os.path.splitext(os.path.basename(path))[0], fmt)
        r = render(path, os.path.join(outdir, name), est["bpm"], beats_per_loop=bpl,
                   fps=fps, max_width=max_width, audio=audio if fmt == "mp4" else None,
                   audio_offset=est["downbeat_offset"], analysis=ana, **opts)
        r["loop"] = ana["loop"]
        results.append(r)
    return {"song": est, "clips": results}


# --------------------------------------------------------------------------- CLI

def _print_analysis(a):
    lp = a["loop"]
    print("Datei:        %s (%dx%d, %.2f fps)" % (a["file"], a["width"], a["height"], a["fps"]))
    print("Loop:         %d Frames = %.3f s  [%s, Konfidenz %.0f%%, Start Frame %d]"
          % (lp["length"], lp["seconds"], lp["mode"], lp["confidence"] * 100, lp["start"]))
    print("Treffer:      %d" % len(a["hits"]))
    for h in a["hits"]:
        print("   Frame %4d  (%.3f s)  Staerke %.2f" % (h["frame"], h["time"], h["strength"]))
    print("Abstaende:    %s s" % a["hit_gap_seconds"])
    print("Empfehlung:   --beats-per-loop %d" % a["suggested_beats_per_loop"])


def _style_args(p):
    p.add_argument("--aspect", choices=list(ASPECTS), default="orig", help="Seitenverhaeltnis (9:16 = Reels/TikTok)")
    p.add_argument("--fit", choices=["cover", "contain"], default="cover", help="cover = zuschneiden, contain = Balken")
    p.add_argument("--pingpong", action="store_true", help="vor und zurueck (Boomerang)")
    p.add_argument("--reverse", action="store_true", help="rueckwaerts")
    p.add_argument("--shift", type=float, default=0.0, help="Versatz des Clips gegen das Raster in Beats")
    p.add_argument("--fade", type=float, default=0.0, help="Ein-/Ausblenden in Sekunden (Bild und Ton)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("analyze", help="Loop und Treffer erkennen")
    p.add_argument("input")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("bpm", help="BPM + Beat-Versatz einer Audiodatei schaetzen")
    p.add_argument("audio")

    p = sub.add_parser("auto", help="Lied + Clips: BPM/Takt erkennen und alle Clips passend rendern")
    p.add_argument("audio")
    p.add_argument("inputs", nargs="+")
    p.add_argument("-o", "--outdir", required=True)
    p.add_argument("--format", choices=["mp4", "gif"], default="mp4")
    p.add_argument("--max-width", type=int, default=640)
    _style_args(p)

    p = sub.add_parser("render", help="Rhythmus-Video/GIF erzeugen")
    p.add_argument("input")
    p.add_argument("-o", "--out", required=True, help="Ziel (.mp4 oder .gif)")
    p.add_argument("--bpm", default="120", help="Zahl oder 'auto' (benoetigt --audio)")
    p.add_argument("--beats-per-loop", type=int, help="Beats, die ein Loop dauert (Standard: Empfehlung der Analyse)")
    p.add_argument("--beats", type=int, help="Gesamtlaenge in Beats (Standard 16, mit Audio: Audiolaenge)")
    p.add_argument("--anchor", type=int, help="Loop-Frame, der auf Beat 1 liegen soll (Standard: staerkster Treffer)")
    p.add_argument("--no-snap", action="store_true", help="Mehrere Treffer nicht einzeln auf Beats ziehen")
    p.add_argument("--fps", type=float)
    p.add_argument("--max-width", type=int, default=640)
    p.add_argument("--audio", help="Audio untermischen (nur mp4)")
    _style_args(p)
    p.add_argument("--audio-offset", type=float, help="Sekunden bis zum ersten Beat im Audio (Standard: bei --bpm auto geschaetzt, sonst 0)")

    a = ap.parse_args(argv)
    if a.cmd == "analyze":
        r = analyze(a.input)
        if a.json:
            print(json.dumps(r, indent=2))
        else:
            _print_analysis(r)
    elif a.cmd == "auto":
        print(json.dumps(auto(a.audio, a.inputs, a.outdir, a.format, a.max_width, aspect=a.aspect,
                              fit=a.fit, pingpong=a.pingpong, fade=a.fade), indent=2))
    elif a.cmd == "bpm":
        print(json.dumps(estimate_bpm(a.audio)))
    else:
        off = a.audio_offset
        if a.bpm == "auto":
            if not a.audio:
                raise SystemExit("--bpm auto braucht --audio")
            est = estimate_bpm(a.audio)
            bpm, off = est["bpm"], (est["downbeat_offset"] if off is None else off)
            print("BPM %s, %d/4-Takt, Schlag 1 bei %.3f s" % (bpm, est["beats_per_bar"], off))
        else:
            bpm = float(a.bpm)
        res = render(a.input, a.out, bpm, a.beats_per_loop, a.beats, a.anchor, a.fps,
                     a.max_width, a.audio, off or 0.0, not a.no_snap,
                     aspect=a.aspect, fit=a.fit, pingpong=a.pingpong, fade=a.fade,
                     reverse=a.reverse, shift=a.shift)
        print(json.dumps(res))


if __name__ == "__main__":
    main()
