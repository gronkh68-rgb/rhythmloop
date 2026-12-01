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
    return {"width": w, "height": h, "fps": fps, "duration": _duration(info)}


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
        "file": path, "fps": info["fps"], "width": info["width"], "height": info["height"],
        "frames_analyzed": len(g), "loop": {**loop, "seconds": round(L / info["fps"], 3)},
        "hits": hits, "hit_gap_frames": gaps,
        "hit_gap_seconds": [round(x / info["fps"], 3) for x in gaps],
        "suggested_beats_per_loop": beats,
        "motion": [round(float(x), 3) for x in motion],
    }


# ---------------------------------------------------------------------- Audio/BPM

def estimate_bpm(path, lo=80.0, hi=160.0, seconds=90):
    """BPM + Beat-Versatz (Sekunden bis zum ersten Beat) per Spektralfluss + Kamm-Suche."""
    sr, hop, win = 22050, 512, 1024
    raw = _run(["ffmpeg", "-v", "error", "-i", path, "-t", str(seconds), "-ac", "1",
                "-ar", str(sr), "-f", "s16le", "-"]).stdout
    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    if len(x) < win * 8:
        raise SystemExit("Audio zu kurz fuer BPM-Schaetzung.")
    nfr = (len(x) - win) // hop
    w = np.hanning(win).astype(np.float32)
    idx = np.arange(win)[None, :] + hop * np.arange(nfr)[:, None]
    mag = np.log1p(10.0 * np.abs(np.fft.rfft(x[idx] * w, axis=1)))
    flux = np.maximum(0, np.diff(mag, axis=0)).sum(1)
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
    _, bpm, ph = best
    p = 60.0 / bpm * sr / hop
    pos = np.rint(ph + np.arange(int((len(flux) - ph) / p)) * p).astype(int)
    st = flux[pos[pos < len(flux)]]
    bar, down = _find_bar(st)
    beat = 60.0 / bpm
    # Fluss-Index i = Uebergang Frame i -> i+1; Zeitpunkt = Fenstermitte von Frame i+1
    off = (ph + 1) * hop / sr + (win / 2) / sr
    return {"bpm": round(bpm, 2), "offset": round(off, 3), "beats_per_bar": bar,
            "downbeat_offset": round(off + down * beat, 3), "bar_seconds": round(bar * beat, 3)}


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


ASPECTS = {"orig": None, "16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5)}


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
    if fit == "contain":
        vf = ("scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:black" % (w, h, w, h))
    else:
        vf = "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d" % (w, h, w, h)
    return w, h, vf


def render(path, out, bpm, beats_per_loop=None, total_beats=None, anchor=None, fps=None,
           max_width=640, audio=None, audio_offset=0.0, snap=True, analysis=None,
           aspect="orig", fit="cover", pingpong=False, fade=0.0, reverse=False, shift=0.0,
           progress=None):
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

    cmd = [_ffmpeg(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", "%dx%d" % (w, h), "-r", str(fps), "-i", "-"]
    dur = n_out / fps
    if audio and not is_gif:
        cmd += ["-ss", "%.3f" % audio_offset, "-i", audio, "-map", "0:v", "-map", "1:a",
                "-c:a", "aac", "-b:a", "192k", "-t", "%.3f" % dur]
        if fade:
            cmd += ["-af", "afade=t=in:st=0:d=%.3f,afade=t=out:st=%.3f:d=%.3f" % (fade, max(0.0, dur - fade), fade)]
    if is_gif:
        cmd += ["-vf", "split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse", "-loop", "0"]
    else:
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart"]
    cmd.append(out)
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, **_NOWIN)
    try:
        for k in range(n_out):
            blob = blobs[plan.frame_at((k / fps) * bpm / 60.0)]
            if progress and k % 15 == 0:
                progress(k, n_out)
            if fade:  # Ein-/Ausblenden nur an den Raendern rechnen
                f = min(1.0, (k / fps) / fade, (dur - k / fps) / fade)
                if f < 1.0:
                    blob = (np.frombuffer(blob, np.uint8) * max(f, 0.0)).astype(np.uint8).tobytes()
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
    except BaseException:  # z. B. Abbruch/Fehler im Fortschritts-Callback: ffmpeg nicht haengen lassen
        p.kill()
        p.wait()
        p.stderr.close()
        raise
    return {"out": out, "bpm": bpm, "beats_per_loop": bpl, "total_beats": total_beats,
            "hit_beats": plan.hit_beats(),
            "aspect": aspect, "pingpong": bool(pingpong), "fade": fade, "frames": n_out, "fps": fps, "duration": round(n_out / fps, 3), "size": [w, h]}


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
