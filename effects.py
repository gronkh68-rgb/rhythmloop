#!/usr/bin/env python3
"""Beat-Effekte: reine numpy-Bildfilter, gesteuert von einem Puls (0..1), der auf Beat, Takt oder Bass-Hit sitzt.

Ein Effekt am Segment ist ein Dict {"type", "amount" (0..1), "trigger", "color"}. Wirkung = amount * puls(Zeit).
Bei Wirkung < 0.002 wird das Bild unveraendert zurueckgegeben (kein Rechenaufwand, keine Rundungsfehler).
Alle Effekte sind deterministisch (kein Zufall ohne festen Startwert), damit vorher = nachher = Export.
"""
import bisect
import math

import numpy as np

EFFECTS = {
    "zoom": "Zoom-Puls", "flash": "Blitz", "shake": "Wackeln", "rgb": "RGB-Split", "glitch": "Glitch",
    "wave": "Welle", "scan": "Scanlines", "neon": "Neon-Glow", "edges": "Neon-Kanten", "grade": "Cyber-Farben",
    "hue": "Farbwechsel", "pixel": "Pixel", "strobe": "Strobe", "vignette": "Vignette", "holo": "Hologramm",
    "invert": "Invertieren", "mirror": "Spiegeln",
}
TRIGGERS = {"always": "Dauerhaft", "beat": "Jeder Beat", "bar": "Jeder Takt", "bass": "Bass-Hit",
            "hit": "Treffer des Clips", "anchor": "Anker-Frame (1x je Loop)"}
CLIP_TRIGGERS = ("hit", "anchor")        # haengen am gespielten Clip (Rhythmus-Einstellungen), nicht am Lied
GEOMETRIC = {"zoom", "shake", "wave", "glitch", "mirror", "pixel"}     # bewegen auch die Deckkraft einer Spur-Ebene
COLORS = {"cyan": (0, 240, 255), "gelb": (252, 238, 9), "magenta": (255, 42, 160), "rot": (255, 42, 85),
          "gruen": (45, 255, 179), "weiss": (255, 255, 255)}
GRADES = {   # (Schatten, Lichter) fuer "Cyber-Farben"
    "cyan": ((20, 10, 70), (0, 240, 255)), "magenta": ((10, 10, 60), (255, 42, 160)),
    "gelb": ((40, 20, 0), (252, 238, 9)), "rot": ((40, 0, 20), (255, 60, 90)),
    "gruen": ((0, 20, 30), (45, 255, 179)), "weiss": ((0, 0, 0), (255, 255, 255)),
}
MAX_FX = 6

# Effekt-Pakete: Name -> Liste von Effekten
PACKS = {
    "Cyberpunk": [("grade", .8, "always", "cyan"), ("rgb", .7, "bass", "cyan"), ("scan", .5, "always", "cyan"), ("neon", .5, "beat", "cyan")],
    "Beat-Puls": [("zoom", .6, "beat", "cyan"), ("flash", .35, "bar", "weiss")],
    "Glitch-Drop": [("glitch", .8, "bass", "cyan"), ("shake", .5, "bass", "cyan"), ("rgb", .6, "bass", "cyan")],
    "Neon-Nacht": [("grade", .9, "always", "magenta"), ("neon", .8, "beat", "magenta"), ("vignette", .7, "always", "cyan")],
    "VHS / CRT": [("scan", .8, "always", "cyan"), ("wave", .35, "beat", "cyan"), ("rgb", .35, "always", "cyan"), ("vignette", .6, "always", "cyan")],
    "Gelb-Alarm": [("grade", .85, "always", "gelb"), ("strobe", .5, "beat", "gelb"), ("shake", .4, "bass", "gelb")],
    "Hologramm": [("holo", .8, "always", "cyan"), ("edges", .5, "beat", "cyan")],
    "Strobe": [("strobe", .8, "beat", "weiss"), ("flash", .5, "bar", "weiss")],
}


def make_fx(type_, amount=0.6, trigger="beat", color="cyan", offset=0.0, decay=1.0):
    """offset: Verschiebung des Pulses in Beats (+ = spaeter); decay: Pulslaenge (1 = normal, 2 = doppelt so lang, 0.5 = kurz)."""
    return {"type": type_, "amount": float(amount), "trigger": trigger, "color": color, "offset": float(offset), "decay": float(decay)}


clamp_ = lambda v, lo, hi: min(hi, max(lo, float(v)))   # noqa: E731


def clean_fx(lst):
    """Liste von Effekt-Dicts bereinigen (unbekannte Typen raus, Werte begrenzen, maximal MAX_FX)."""
    out = []
    if not isinstance(lst, (list, tuple)):
        return out
    for d in lst:
        if not isinstance(d, dict) or d.get("type") not in EFFECTS:
            continue
        a = d.get("amount", 0.6)
        a = min(1.0, max(0.0, float(a))) if isinstance(a, (int, float)) and not isinstance(a, bool) else 0.6
        trg = d.get("trigger") if d.get("trigger") in TRIGGERS else "beat"
        col = d.get("color") if d.get("color") in COLORS else "cyan"
        num = lambda v, lo, hi, df: clamp_(v, lo, hi) if isinstance(v, (int, float)) and not isinstance(v, bool) else df  # noqa: E731
        out.append({"type": d["type"], "amount": a, "trigger": trg, "color": col, "offset": num(d.get("offset"), -4.0, 4.0, 0.0),
                    "decay": num(d.get("decay"), 0.25, 4.0, 1.0)})
        if len(out) >= MAX_FX:
            break
    return out


def pack_fx(name):
    return [make_fx(*e) for e in PACKS[name]]


# ----------------------------------------------------------------------------------------------- Puls
def pulse(trigger, b, bar_beats=4.0, onsets=None, events=None, offset=0.0, decay=1.0):
    """Staerke 0..1 zum Zeitpunkt b (Beats). Beat/Takt: Spitze am Anfang, danach abklingend. Bass/Treffer/Anker: am jeweiligen
    Zeitpunkt (Listen `onsets` bzw. `events[trigger]`, in Beats). offset verschiebt den Puls, decay streckt/staucht ihn."""
    b = b - offset
    d = max(decay, 0.05)
    if trigger == "always":
        return 1.0
    if trigger == "beat":
        return (1.0 - (b % 1.0)) ** (3.0 / d)
    if trigger == "bar":
        bb = max(1e-6, bar_beats)
        return (1.0 - (b % bb) / bb) ** (3.0 / d)
    lst = onsets if trigger == "bass" else (events or {}).get(trigger) if trigger in CLIP_TRIGGERS else None
    if not lst:
        return 0.0
    i = bisect.bisect_right(lst, b + 1e-9) - 1
    if i < 0:
        return 0.0
    return math.exp(-(b - lst[i]) / (0.3 * d))


# ----------------------------------------------------------------------------------------------- Helfer
_mask_cache = {}


def _f(img):
    return img.astype(np.float32)


def _u8(x):
    return np.clip(x + 0.5, 0, 255).astype(np.uint8)


def _mixc(img, target, k):
    """k * target + (1-k) * img  (target: Bild oder Farbe)."""
    return _u8(_f(img) * (1.0 - k) + np.asarray(target, np.float32) * k)


def _rows(H):
    return np.arange(H)[:, None]


def _rng(t):
    return np.random.RandomState(int(t * 24) % 100000)


def _blur(img, f=4):
    """Billiger Weichzeichner: verkleinern (Mittelwert) und wieder vergroessern."""
    H, W = img.shape[:2]
    h, w = max(1, H // f), max(1, W // f)
    small = _f(img)[:h * f, :w * f].reshape(h, f, w, f, 3).mean((1, 3))
    big = np.repeat(np.repeat(small, f, 0), f, 1)
    out = np.empty((H, W, 3), np.float32)
    out[:] = big[-1:, -1:] if big.size else 0
    out[:big.shape[0], :big.shape[1]] = big
    return out


def _vignette_mask(H, W):
    key = ("vig", H, W)
    m = _mask_cache.get(key)
    if m is None:
        if len(_mask_cache) > 8:
            _mask_cache.clear()
        y = (np.arange(H)[:, None] / max(1, H - 1)) * 2 - 1
        x = (np.arange(W)[None, :] / max(1, W - 1)) * 2 - 1
        r = np.clip(np.sqrt(x * x + y * y) / 1.41, 0, 1)
        m = _mask_cache[key] = (r ** 2.2)[..., None].astype(np.float32)
    return m


def _shift(img, dx, dy=0):
    out = np.roll(img, (int(dy), int(dx)), (0, 1))
    return out


# ----------------------------------------------------------------------------------------------- Effekte
def _fx_zoom(img, e, t, col):
    H, W = img.shape[:2]
    f = 1.0 + 0.28 * e
    cw, ch = W / f, H / f
    ys = np.clip(((H - ch) / 2 + (np.arange(H) + 0.5) * ch / H).astype(int), 0, H - 1)
    xs = np.clip(((W - cw) / 2 + (np.arange(W) + 0.5) * cw / W).astype(int), 0, W - 1)
    return img[ys][:, xs]


def _fx_flash(img, e, t, col):
    return _mixc(img, col, min(1.0, 0.85 * e))


def _fx_shake(img, e, t, col):
    H, W = img.shape[:2]
    r = _rng(t)
    return _shift(img, (r.rand() * 2 - 1) * 0.05 * W * e, (r.rand() * 2 - 1) * 0.05 * H * e)


def _fx_rgb(img, e, t, col):
    W = img.shape[1]
    d = max(1, int(round(0.03 * W * e)))
    out = img.copy()
    out[..., 0] = np.roll(img[..., 0], -d, 1)
    out[..., 2] = np.roll(img[..., 2], d, 1)
    return out


def _fx_glitch(img, e, t, col):
    H, W = img.shape[:2]
    r = _rng(t)
    out = img.copy()
    n = 2 + int(8 * e)
    for _ in range(n):
        h = max(1, int(H * (0.01 + 0.08 * r.rand())))
        y = r.randint(0, max(1, H - h))
        dx = int((r.rand() * 2 - 1) * 0.25 * W * e)
        out[y:y + h] = np.roll(out[y:y + h], dx, 1)
    return _fx_rgb(out, e * 0.8, t, col)


def _fx_wave(img, e, t, col):
    H, W = img.shape[:2]
    amp = 0.035 * W * e
    ph = (t * 6.0)
    dx = (np.sin(np.arange(H) / max(1.0, H) * 14.0 + ph) * amp).astype(int)
    xs = (np.arange(W)[None, :] + dx[:, None]) % W
    return img[np.arange(H)[:, None], xs]


def _fx_scan(img, e, t, col):
    H, W = img.shape[:2]
    step = max(2, H // 180)
    dark = ((_rows(H) // step) % 2 == 1).astype(np.float32)
    out = _f(img) * (1.0 - 0.45 * e * dark[..., None])
    y = int((t * 0.35 % 1.0) * H)                                   # laufender heller Balken
    band = max(2, H // 14)
    y0, y1 = y, min(H, y + band)
    out[y0:y1] = out[y0:y1] * (1 - 0.18 * e) + np.asarray(col, np.float32) * 0.18 * e
    return _u8(out)


def _fx_neon(img, e, t, col):
    bl = _blur(img, max(2, img.shape[1] // 96))
    lum = bl.mean(2, keepdims=True) / 255.0
    glow = bl * np.clip(lum * 1.6 - 0.25, 0, 1) * 1.4 * e
    tint = np.asarray(col, np.float32) / 255.0
    return _u8(_f(img) * (1.0 - 0.15 * e) + glow * (0.4 + 0.6 * tint))


def _fx_edges(img, e, t, col):
    g = _f(img).mean(2)
    gx = np.abs(np.diff(g, axis=1, append=g[:, -1:]))
    gy = np.abs(np.diff(g, axis=0, append=g[-1:]))
    m = np.clip((gx + gy) / 40.0, 0, 1)[..., None]
    base = _f(img) * (1.0 - 0.55 * e)
    return _u8(base + m * np.asarray(col, np.float32) * (0.4 + 0.6 * e))


def _fx_grade(img, e, t, col):
    sh, hi = GRADES.get(_color_name(col), GRADES["cyan"])
    sh, hi = np.asarray(sh, np.float32), np.asarray(hi, np.float32)
    x = _f(img)
    lum = (x @ np.array([0.299, 0.587, 0.114], np.float32))[..., None] / 255.0
    lum = np.clip((lum - 0.05) * 1.15, 0, 1)
    tone = sh + (hi - sh) * lum
    graded = 0.35 * x + 0.75 * tone
    return _u8(x * (1.0 - e) + graded * e)


def _fx_hue(img, e, t, col):
    a = math.radians(200.0 * e)
    c, s = math.cos(a), math.sin(a)
    m = np.array([[.299 + .701 * c + .168 * s, .587 - .587 * c + .330 * s, .114 - .114 * c - .497 * s],
                  [.299 - .299 * c - .328 * s, .587 + .413 * c + .035 * s, .114 - .114 * c + .292 * s],
                  [.299 - .300 * c + 1.25 * s, .587 - .588 * c - 1.05 * s, .114 + .886 * c - .203 * s]], np.float32)
    return _u8(_f(img) @ m.T)


def _fx_pixel(img, e, t, col):
    H, W = img.shape[:2]
    blk = 1 + int(e * W / 24)
    if blk <= 1:
        return img
    ys = (np.arange(H) // blk) * blk
    xs = (np.arange(W) // blk) * blk
    return img[np.minimum(ys, H - 1)][:, np.minimum(xs, W - 1)]


def _fx_strobe(img, e, t, col):
    return _mixc(img, (0, 0, 0), 0.9 * e)


def _fx_vignette(img, e, t, col):
    H, W = img.shape[:2]
    m = _vignette_mask(H, W)
    return _u8(_f(img) * (1.0 - 0.95 * e * m) + np.asarray(col, np.float32) * 0.10 * e * m)


def _fx_holo(img, e, t, col):
    H, W = img.shape[:2]
    x = _f(img)
    lum = x.mean(2, keepdims=True)
    tinted = lum * (np.asarray(col, np.float32) / 255.0) * 1.3 + 20
    x = x * (1 - 0.65 * e) + tinted * 0.65 * e
    step = max(2, H // 140)
    x = x * (1.0 - 0.3 * e * (((_rows(H) // step) % 2) == 0)[..., None])
    dx = (np.sin(np.arange(H) * 0.15 + t * 20) * 0.006 * W * e).astype(int)
    xs = (np.arange(W)[None, :] + dx[:, None]) % W
    return _u8(x)[np.arange(H)[:, None], xs]


def _fx_invert(img, e, t, col):
    return _mixc(img, 255 - img, min(1.0, e))


def _fx_mirror(img, e, t, col):
    W = img.shape[1]
    mir = img.copy()
    half = W // 2
    mir[:, W - half:] = img[:, :half][:, ::-1]
    return _mixc(img, mir, min(1.0, e * 1.2))


_FUNCS = {"zoom": _fx_zoom, "flash": _fx_flash, "shake": _fx_shake, "rgb": _fx_rgb, "glitch": _fx_glitch,
          "wave": _fx_wave, "scan": _fx_scan, "neon": _fx_neon, "edges": _fx_edges, "grade": _fx_grade,
          "hue": _fx_hue, "pixel": _fx_pixel, "strobe": _fx_strobe, "vignette": _fx_vignette, "holo": _fx_holo,
          "invert": _fx_invert, "mirror": _fx_mirror}


def _color_name(col):
    for k, v in COLORS.items():
        if tuple(col) == v:
            return k
    return "cyan"


def apply_effect(img, type_, strength, t, color="cyan"):
    """Einen Effekt mit Wirkung `strength` (0..1) auf den Frame anwenden."""
    if strength < 0.002 or type_ not in _FUNCS:
        return img
    return _FUNCS[type_](img, min(1.0, strength), t, COLORS.get(color, COLORS["cyan"]))


def apply_fx(img, fx_list, b, t, bar_beats=4.0, onsets=None, events=None):
    """Alle Effekte der Liste nacheinander anwenden; b = Zeit in Beats, t = Sekunden; events = {"hit": [...], "anchor": [...]} in Beats."""
    for e in fx_list:
        p = pulse(e.get("trigger", "beat"), b, bar_beats, onsets, events, float(e.get("offset", 0.0)), float(e.get("decay", 1.0)))
        img = apply_effect(img, e.get("type"), float(e.get("amount", 0.6)) * p, t, e.get("color", "cyan"))
    return img


def apply_fx_layer(rgb, alpha, fx_list, b, t, bar_beats=4.0, onsets=None, events=None):
    """Effekte auf eine Ebene mit Deckkraft (rgb uint8 (h, w, 3), alpha float 0..1 (h, w)). Bewegende Effekte (Zoom, Wackeln, Welle,
    Glitch, Spiegeln, Pixel) bewegen die Deckkraft mit, Farbeffekte wirken nur auf die Farbe. Rueckgabe: (rgb, alpha)."""
    a3 = np.repeat((np.clip(alpha, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)[..., None], 3, axis=2)
    for e in fx_list:
        p = pulse(e.get("trigger", "beat"), b, bar_beats, onsets, events, float(e.get("offset", 0.0)), float(e.get("decay", 1.0)))
        k = float(e.get("amount", 0.6)) * p
        if k < 0.002 or e.get("type") not in _FUNCS:
            continue
        rgb = apply_effect(rgb, e["type"], k, t, e.get("color", "cyan"))
        if e["type"] in GEOMETRIC:
            a3 = apply_effect(a3, e["type"], k, t, e.get("color", "cyan"))
    return rgb, a3[..., 0].astype(np.float32) / 255.0
