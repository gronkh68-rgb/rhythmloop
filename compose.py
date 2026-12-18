#!/usr/bin/env python3
"""Schnitt-Engine: Segmente (Clips, Text) auf einer Zeitleiste -> Bild fuer jeden Zeitpunkt.

Vorschau (Fenster) und Export benutzen dieselbe Funktion `Composer.render`; nur die Bildquelle (`provider`)
unterscheidet sich (kleine Vorschau-Frames im Speicher, hochaufgeloeste Frames auf der Festplatte).

Zeiteinheit der Segmente sind BEATS (Start, Laenge, Ein-/Ausblenden, Uebergangsdauer). Dadurch bleiben Schnitte
auf dem Raster, auch wenn sich die BPM aendert. Sekunden = Beats * 60 / BPM.

Modell:
  Video-Spur   Clip-Segmente nacheinander. Schliesst ein Segment direkt an das vorige an, kann es einen
               Uebergang haben (Ueberblenden, Wischen, ...). Der Uebergang liegt mittig auf dem Schnitt; weil die
               Clips endlos loopen, hat das vordere Segment "ueber sein Ende hinaus" noch Bild, das hintere schon davor.
  Text         Text-Segmente (eigene Segmente, duerfen sich ueberlagern) mit Ein-/Ausblend-Animation.
"""
import math
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, asdict, fields, field

import numpy as np

import credits as crd
import effects as fxm
import rhythmloop as rl

TRANSITIONS = {"none": "Hartschnitt", "fade": "Überblenden", "black": "Über Schwarz", "white": "Blitz (weiß)",
               "wipe": "Wischen", "slide": "Schieben", "zoom": "Zoom"}
TEXT_IN = {"none": "keine", "fade": "Einblenden", "rise": "Hochschieben", "type": "Schreibmaschine"}
TEXT_OUT = {"none": "keine", "fade": "Ausblenden"}
TEXT_POS = {"top": "Oben", "middle": "Mitte", "bottom": "Unten"}
TEXT_FONT = {"bold": "Fett", "regular": "Normal", "mono": "Monospace", "impact": "Impact"}
BLENDS = {"normal": "Normal", "add": "Addieren (Glühen)", "screen": "Aufhellen", "multiply": "Abdunkeln"}
TRACKS = 8
FITS = {"cover": "Füllen (zuschneiden)", "contain": "Einpassen (schwarze Balken)", "blur": "Einpassen + unscharfer Hintergrund",
        "mirror": "Einpassen + gespiegelt nebeneinander", "tile": "Einpassen + Kacheln (wiederholt)", "color": "Einpassen + Hintergrundfarbe"}
FIT_BG = ("blur", "mirror", "tile", "color")      # Einpassen, der Rest der Flaeche wird gefuellt (statt schwarzer Balken)
CANVAS_ASPECTS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5)}
RESOLUTIONS = {"480p": 480, "720p": 720, "1080p": 1080, "1440p": 1440}   # kurze Bildseite, wie bei YouTube ("1080p" = 1920x1080)


def canvas_size(aspect, base):
    """Bildgroesse fuer ein Seitenverhaeltnis und eine Aufloesung (kurze Seite). 16:9 @ 1080 -> 1920x1080."""
    a, b = CANVAS_ASPECTS[aspect]
    r = a / b
    w, h = (int(round(base * r)), base) if r >= 1 else (base, int(round(base / r)))
    return w - w % 2, h - h % 2


# ----------------------------------------------------------------------------------------------- Segmente
@dataclass
class Seg:
    kind: str = "clip"              # "clip" | "text"
    start: float = 0.0              # Beats
    length: float = 8.0             # Beats
    clip: int = -1                  # Index in der Clip-Bibliothek (nur kind == "clip")
    fit: str = "cover"              # cover | contain | blur | mirror | tile | color
    bg_blur: float = 0.5            # Weichzeichnen des Hintergrunds (0..1) bei blur/mirror/tile
    bg_dim: float = 0.35            # Abdunkeln des Hintergrunds (0..1) bei blur/mirror/tile
    bg_color: str = "#000000"       # Hintergrundfarbe bei fit == color
    fade_in: float = 0.0            # Beats, aus Schwarz
    fade_out: float = 0.0           # Beats, nach Schwarz
    trans: str = "none"             # Uebergang zum direkt davor anschliessenden Segment
    trans_beats: float = 1.0
    restart: bool = True            # Loop beginnt am Segmentanfang (Treffer auf Beat 1 des Segments)
    text: str = ""
    size: float = 8.0               # Texthoehe in % der Bildhoehe
    color: str = "#ffffff"
    box: bool = False               # dunkle Box hinter dem Text
    pos: str = "bottom"             # top | middle | bottom
    font: str = "bold"
    anim_in: str = "fade"
    anim_out: str = "fade"
    anim_beats: float = 0.5
    audio: bool = False             # Ton des Videos mitspielen (Originalgeschwindigkeit, wiederholt sich im Segment)
    volume: float = 1.0             # Lautstaerke des Video-Tons (0 .. 2)
    fx: list = field(default_factory=list)   # Beat-Effekte: [{type, amount, trigger, color}] (siehe effects.py)
    track: int = 0                  # Videospur 0..3 (0 = Hintergrund, hoehere liegen darueber)
    opacity: float = 1.0            # Deckkraft (nur Spuren > 0)
    blend: str = "normal"           # normal | add | screen | multiply (nur Spuren > 0)
    scale: float = 1.0              # Groesse des Bildes (Bild-in-Bild, nur Spuren > 0)
    px: float = 0.5                 # Mitte des verkleinerten Bildes, 0..1 der Bildbreite
    py: float = 0.5
    tx: float = -1.0                # Textmitte (0..1 der Bildbreite/-hoehe); -1 = Voreinstellung `pos`
    ty: float = -1.0

    @property
    def end(self):
        return self.start + self.length

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        """Tolerant: unbekannte Felder werden ignoriert, ungueltige Werte durch Standardwerte ersetzt."""
        out, dflt = cls(), cls()
        if not isinstance(d, dict):
            return out
        num = lambda v, lo, hi, df: min(hi, max(lo, float(v))) if isinstance(v, (int, float)) and not isinstance(v, bool) else df  # noqa: E731
        for f in fields(cls):
            if f.name not in d:
                continue
            v, df = d[f.name], getattr(dflt, f.name)
            if f.name == "kind":
                v = v if v in ("clip", "text") else df
            elif f.name == "fit":
                v = v if v in FITS else df
            elif f.name == "trans":
                v = v if v in TRANSITIONS else df
            elif f.name == "pos":
                v = v if v in TEXT_POS else df
            elif f.name == "font":
                v = v if v in TEXT_FONT else df
            elif f.name == "anim_in":
                v = v if v in TEXT_IN else df
            elif f.name == "anim_out":
                v = v if v in TEXT_OUT else df
            elif f.name in ("start",):
                v = num(v, 0.0, 100000.0, df)
            elif f.name in ("length",):
                v = num(v, 0.125, 100000.0, df)
            elif f.name in ("fade_in", "fade_out", "trans_beats", "anim_beats"):
                v = num(v, 0.0, 64.0, df)
            elif f.name == "size":
                v = num(v, 1.0, 50.0, df)
            elif f.name == "volume":
                v = num(v, 0.0, 2.0, df)
            elif f.name in ("bg_blur", "bg_dim"):
                v = num(v, 0.0, 1.0, df)
            elif f.name == "bg_color":
                v = v if isinstance(v, str) and len(v) == 7 and v.startswith("#") else df
            elif f.name == "fx":
                v = fxm.clean_fx(v)
            elif f.name == "track":
                v = int(min(TRACKS - 1, max(0, v))) if isinstance(v, (int, float)) and not isinstance(v, bool) else df
            elif f.name == "blend":
                v = v if v in BLENDS else df
            elif f.name == "opacity":
                v = num(v, 0.0, 1.0, df)
            elif f.name == "scale":
                v = num(v, 0.1, 1.0, df)
            elif f.name in ("px", "py"):
                v = num(v, 0.0, 1.0, df)
            elif f.name in ("tx", "ty"):
                v = num(v, -1.0, 1.0, df)
                v = -1.0 if v < 0 else v
            elif f.name == "clip":
                v = int(v) if isinstance(v, int) and not isinstance(v, bool) else df
            elif f.name in ("restart", "box", "audio"):
                v = bool(v)
            elif f.name == "color":
                v = v if isinstance(v, str) and len(v) == 7 and v.startswith("#") else df
            elif f.name == "text":
                v = str(v)[:500]
            setattr(out, f.name, v)
        return out


# ----------------------------------------------------------------------------------------------- Bildhelfer
def resize_nn(img, w, h):
    ys = (np.arange(h) * img.shape[0] / h).astype(int)
    xs = (np.arange(w) * img.shape[1] / w).astype(int)
    return img[ys][:, xs]


def resize_smooth(img, w, h, box=None):
    """Glatte Skalierung (bilinear, beim Verkleinern mit Vorab-Mittelung) statt Punktabtastung; box = Ausschnitt (x0, y0, x1, y1) der Quelle."""
    from PIL import Image
    if box is None and img.shape[1] == w and img.shape[0] == h:
        return img
    return np.asarray(Image.fromarray(np.ascontiguousarray(img)).resize((int(w), int(h)), Image.BILINEAR, box=box, reducing_gap=2.0))


def fit_size(sw, sh, W, H):
    """Groesse (w, h), in der ein sw x sh grosses Bild ganz in W x H passt (Einpassen)."""
    sc = min(W / sw, H / sh)
    return min(W, max(1, int(round(sw * sc)))), min(H, max(1, int(round(sh * sc))))


def _blur_small(img, radius_frac):
    """Weichzeichnen ueber eine kleine Zwischengroesse (schnell, fuer Hintergruende): radius_frac = Radius als Anteil der Bildbreite."""
    from PIL import Image, ImageFilter
    h, w = img.shape[:2]
    f = 4 if w >= 256 else 1
    small = Image.fromarray(img).resize((max(2, w // f), max(2, h // f)), Image.BILINEAR)
    r = max(0.0, radius_frac * small.width)
    if r > 0.2:
        small = small.filter(ImageFilter.GaussianBlur(r))
    return np.asarray(small.resize((w, h), Image.BICUBIC))


def _background(img, fg, W, H, fit, blur, dim, color):
    """Hintergrund (H, W, 3) fuer ein eingepasstes Bild: unscharf vergroessert, gespiegelt/gekachelt nebeneinander oder einfarbig."""
    if fit == "color":
        return np.full((H, W, 3), _rgb(color), np.uint8)
    h, w = fg.shape[:2]
    if fit == "blur":                                       # dasselbe Bild bildfuellend, stark weichgezeichnet
        bg = _blur_small(fit_frame(img, W, H, "cover"), blur * 0.08)
    else:                                                   # mirror / tile: Kopien des Bildes neben (oder ueber/unter) das Bild setzen
        mirror = fit == "mirror"
        if w < W:
            n = int(math.ceil((W - w) / 2.0 / w)) + 1
            left = [fg[:, ::-1] if (k % 2 == 1 and mirror) else fg for k in range(1, n + 1)][::-1]
            right = [fg[:, ::-1] if (k % 2 == 1 and mirror) else fg for k in range(1, n + 1)]
            row = np.concatenate(left + [fg] + right, axis=1)
            x0 = n * w - (W - w) // 2              # das Original sitzt genau dort, wo spaeter das scharfe Bild eingesetzt wird
            bg = row[:, x0:x0 + W]
            if h < H:
                bg = fit_frame(bg, W, H, "cover")
        else:
            n = int(math.ceil((H - h) / 2.0 / h)) + 1
            up = [fg[::-1] if (k % 2 == 1 and mirror) else fg for k in range(1, n + 1)][::-1]
            down = [fg[::-1] if (k % 2 == 1 and mirror) else fg for k in range(1, n + 1)]
            col = np.concatenate(up + [fg] + down, axis=0)
            y0 = n * h - (H - h) // 2
            bg = col[y0:y0 + H]
        if blur > 0.02:
            bg = _blur_small(np.ascontiguousarray(bg), blur * 0.04)
    if dim > 0:
        bg = (bg.astype(np.float32) * (1.0 - min(1.0, dim)) + 0.5).astype(np.uint8)
    return np.ascontiguousarray(bg)


def fit_frame(img, W, H, fit="cover", bg_blur=0.5, bg_dim=0.35, bg_color="#000000"):
    """Frame auf W x H bringen. cover = mittig zuschneiden, contain = mit schwarzen Balken (nearest, schnell).
    blur / mirror / tile / color: eingepasst wie contain, die freie Flaeche wird mit einem unscharfen, gespiegelten bzw. gekachelten
    Hintergrund oder einer Farbe gefuellt (bg_blur / bg_dim: Weichzeichnen und Abdunkeln des Hintergrunds, 0..1)."""
    sh, sw = img.shape[:2]
    if (sw, sh) == (W, H):
        return img
    if fit in FIT_BG:
        w, h = fit_size(sw, sh, W, H)
        fg = img if (sw, sh) == (w, h) else resize_smooth(img, w, h)
        if (w, h) == (W, H):
            return fg
        out = _background(img, fg, W, H, fit, float(bg_blur), float(bg_dim), bg_color).copy()
        y0, x0 = (H - h) // 2, (W - w) // 2
        out[y0:y0 + h, x0:x0 + w] = fg
        return out
    if fit == "contain":
        w, h = fit_size(sw, sh, W, H)
        out = np.zeros((H, W, 3), np.uint8)
        y0, x0 = (H - h) // 2, (W - w) // 2
        out[y0:y0 + h, x0:x0 + w] = resize_smooth(img, w, h)
        return out
    sc = max(W / sw, H / sh)
    cw, ch = W / sc, H / sc                                   # sichtbarer Ausschnitt in Quellpixeln
    x0, y0 = (sw - cw) / 2, (sh - ch) / 2
    return resize_smooth(img, W, H, (max(0.0, x0), max(0.0, y0), min(float(sw), x0 + cw), min(float(sh), y0 + ch)))


def _mix(a, b, p):
    if p <= 0.0:
        return a
    if p >= 1.0:
        return b
    return (a.astype(np.float32) * (1.0 - p) + b.astype(np.float32) * p + 0.5).astype(np.uint8)   # gerundet, nicht abgeschnitten


def blend(kind, a, b, p):
    """Uebergang von Bild a nach Bild b; p = 0 -> a, p = 1 -> b."""
    p = min(1.0, max(0.0, p))
    H, W = a.shape[:2]
    if kind == "none":
        return b if p >= 0.5 else a
    if kind == "fade":
        return _mix(a, b, p)
    if kind in ("black", "white"):
        solid = np.full_like(a, 0 if kind == "black" else 255)
        return _mix(a, solid, p * 2.0) if p < 0.5 else _mix(solid, b, p * 2.0 - 1.0)
    if kind == "wipe":                                         # b wird von links nach rechts aufgezogen
        out = a.copy()
        w = int(round(p * W))
        out[:, :w] = b[:, :w]
        return out
    if kind == "slide":                                        # a schiebt nach links raus, b kommt von rechts
        off = int(round(p * W))
        out = np.empty_like(a)
        out[:, :W - off] = a[:, off:]
        out[:, W - off:] = b[:, :off]
        return out
    if kind == "zoom":                                         # a wird groesser und blendet in b
        f = 1.0 + 0.6 * p
        cw, ch = W / f, H / f
        ys = np.clip(((H - ch) / 2 + (np.arange(H) + 0.5) * ch / H).astype(int), 0, H - 1)
        xs = np.clip(((W - cw) / 2 + (np.arange(W) + 0.5) * cw / W).astype(int), 0, W - 1)
        return _mix(a[ys][:, xs], b, p)
    raise ValueError("Unbekannter Uebergang: %s" % kind)


# ----------------------------------------------------------------------------------------------- Text
_FONT_FILES = {
    "bold": ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "Arial Bold.ttf"],
    "regular": ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf", "Arial.ttf"],
    "mono": ["consola.ttf", "cour.ttf", "DejaVuSansMono.ttf", "LiberationMono-Regular.ttf", "Courier New.ttf"],
    "impact": ["impact.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"],
}
_FONT_DIRS = [os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts"), "/usr/share/fonts/truetype/dejavu",
              "/usr/share/fonts/truetype/liberation", "/usr/share/fonts/TTF", "/usr/share/fonts/dejavu",
              "/Library/Fonts", "/System/Library/Fonts/Supplemental"]
_font_cache = {}


def load_font(style, px):
    from PIL import ImageFont
    key = (style, int(px))
    if key in _font_cache:
        return _font_cache[key]
    font = None
    for name in _FONT_FILES.get(style, _FONT_FILES["bold"]):
        for d in _FONT_DIRS:
            p = os.path.join(d, name)
            if os.path.exists(p):
                try:
                    font = ImageFont.truetype(p, int(px))
                    break
                except OSError:
                    pass
        if font:
            break
    if font is None:
        try:
            font = ImageFont.load_default(int(px))     # Pillow >= 10.1: skalierbare Standardschrift
        except TypeError:
            font = ImageFont.load_default()
    _font_cache[key] = font
    return font


def _rgb(color):
    try:
        return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
    except (ValueError, TypeError, IndexError):
        return (255, 255, 255)


def render_text_layer(text, px, color, box, style):
    """Text als RGBA-Bild (h, w, 4). Ohne Box mit dunkler Kontur, damit er auf jedem Bild lesbar bleibt."""
    from PIL import Image, ImageDraw
    font = load_font(style, px)
    text = text if text.strip() else " "
    spacing = int(px * 0.2)
    stroke = 0 if box else max(1, int(px / 14))
    dummy = ImageDraw.Draw(Image.new("L", (1, 1)))
    bb = dummy.multiline_textbbox((0, 0), text, font=font, align="center", spacing=spacing, stroke_width=stroke)
    pad = int(px * 0.45) if box else int(px * 0.15) + stroke
    w, h = int(math.ceil(bb[2] - bb[0])) + 2 * pad, int(math.ceil(bb[3] - bb[1])) + 2 * pad   # bbox kann gebrochen sein (mehrzeilig)
    img = Image.new("RGBA", (max(1, w), max(1, h)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if box:
        d.rectangle([0, 0, w - 1, h - 1], fill=(0, 0, 0, 170))
    d.multiline_text((pad - bb[0], pad - bb[1]), text, font=font, fill=_rgb(color) + (255,), align="center",
                     spacing=spacing, stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
    return np.asarray(img)


def overlay(frame, layer, x, y, alpha=1.0):
    """RGBA-Ebene mit zusaetzlicher Gesamt-Transparenz `alpha` auf den Frame legen (an den Raendern abgeschnitten)."""
    H, W = frame.shape[:2]
    lh, lw = layer.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + lw), min(H, y + lh)
    if x1 <= x0 or y1 <= y0 or alpha <= 0:
        return frame
    sub = layer[y0 - y:y1 - y, x0 - x:x1 - x]
    a = (sub[..., 3:4].astype(np.float32) / 255.0) * min(1.0, alpha)
    region = frame[y0:y1, x0:x1].astype(np.float32)
    frame = frame.copy()
    frame[y0:y1, x0:x1] = (region * (1.0 - a) + sub[..., :3].astype(np.float32) * a + 0.5).astype(np.uint8)
    return frame


# ----------------------------------------------------------------------------------------------- Position
def clip_position(t, t0, spb, restart, clock=None):
    """Position u fuer ClipPlan.frame_at: Beats (Raster) bzw. Bass-Hits (BassClock).

    restart: der Loop beginnt am Segmentanfang (t0), sonst haengt er am globalen Raster.
    """
    if clock is not None:
        return clock.u(t) - (clock.u(t0) if restart else 0.0)
    return (t - (t0 if restart else 0.0)) / spb


# ----------------------------------------------------------------------------------------------- Clip-Ereignisse
def clip_event_beats(seg, plan, clock, spb, kind, lo, hi):
    """Zeitpunkte (Beats, global) der Clip-Ereignisse im Fenster [lo, hi]: kind 'hit' = Treffer-Frames des Clips, 'anchor' = Anker-Frame
    (Loop-Anfang). Genau so, wie der Clip abgespielt wird (Beats pro Loop, Versatz, Treffer-Ziehen, Ping-Pong, Rueckwaerts, Loop-Start am
    Segmentanfang, Bass-Bezug). Ereignisse vor dem Segmentanfang zaehlen nicht."""
    phases = plan.hit_phases() if kind == "hit" else [0.0]
    bpl, shift, t0 = plan.bpl, plan.shift, seg.start * spb
    if clock is not None:
        ub = clock.u(t0) if seg.restart else 0.0
        ulo, uhi = clock.u(lo * spb), clock.u(hi * spb)
        to_beats = lambda u: clock.t(u) / spb       # noqa: E731
    else:
        ub = (t0 / spb) if seg.restart else 0.0
        ulo, uhi = lo, hi
        to_beats = lambda u: u                      # noqa: E731
    k0 = int(math.floor((ulo - ub - shift) / bpl)) - 1
    k1 = int(math.ceil((uhi - ub - shift) / bpl)) + 1
    out = []
    for k in range(k0, min(k1, k0 + 400) + 1):
        for p in phases:
            b = to_beats(ub + shift + (k + p) * bpl)
            if seg.start - 1e-9 <= b < seg.end - 1e-9 and lo - 1e-9 <= b <= hi + 1e-9:
                out.append(b)
    return sorted(out)


def blend_layer(frame, layer, alpha, mode="normal"):
    """Ebene `layer` (uint8) mit Deckkraft-Bild `alpha` (float 0..1, h x w) in einem Mischmodus auf `frame` legen."""
    a = np.clip(alpha, 0.0, 1.0)[..., None]
    f, q = frame.astype(np.float32), layer.astype(np.float32)
    if mode == "add":
        m = np.minimum(255.0, f + q)
    elif mode == "screen":
        m = 255.0 - (255.0 - f) * (255.0 - q) / 255.0
    elif mode == "multiply":
        m = f * q / 255.0
    else:
        m = q
    return np.clip(f * (1.0 - a) + m * a + 0.5, 0, 255).astype(np.uint8)


# ----------------------------------------------------------------------------------------------- Composer
def blit(frame, sub, x, y, alpha=1.0, mode="normal"):
    """Bild `sub` an (x, y) mit Deckkraft `alpha` und Mischmodus auf `frame` legen (an den Raendern abgeschnitten)."""
    H, W = frame.shape[:2]
    sh, sw = sub.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + sw), min(H, y + sh)
    if x1 <= x0 or y1 <= y0 or alpha <= 0:
        return frame
    a = min(1.0, alpha)
    r = frame[y0:y1, x0:x1].astype(np.float32)
    q = sub[y0 - y:y1 - y, x0 - x:x1 - x].astype(np.float32)
    if mode == "add":
        m = np.minimum(255.0, r + q)
    elif mode == "screen":
        m = 255.0 - (255.0 - r) * (255.0 - q) / 255.0
    elif mode == "multiply":
        m = r * q / 255.0
    else:
        m = q
    out = frame.copy()
    out[y0:y1, x0:x1] = np.clip(r * (1.0 - a) + m * a + 0.5, 0, 255).astype(np.uint8)
    return out


class Composer:
    """Bild des Projekts zu jedem Zeitpunkt.

    provider.frame(seg, t, t0) -> (H, W, 3) uint8: Bild des Clips von `seg` zur Zeit t (Sekunden), t0 = Segmentstart
    in Sekunden; schon auf die Bildgroesse (W, H) gebracht (Anpassung `seg.fit` beruecksichtigt).

    Spuren: Spur 0 ist der Hintergrund (volles Bild, mit Uebergaengen); Spuren 1..3 liegen darueber (Bild-in-Bild,
    Deckkraft, Mischmodus; Uebergaenge dort sind immer Ueberblenden). onsets = Bass-Hits in Beats (Ausloeser "Bass-Hit"
    der Effekte), bar_beats = Beats pro Takt (Ausloeser "Jeder Takt").
    """

    def __init__(self, segs, bpm, size, provider, fade=0.0, onsets=None, bar_beats=4.0, track_fx=None, credits=None):
        self.spb = 60.0 / bpm
        self.W, self.H = size
        self.provider = provider
        self.fade = float(fade)                 # Ein-/Ausblenden des ganzen Videos in Sekunden
        self.onsets = sorted(onsets or [])
        self.bar_beats = max(1e-6, float(bar_beats))
        self.credits = credits if credits is not None and credits.n_pages else None      # Quellenverzeichnis nach dem letzten Segment
        self.track_fx = {k: fxm.clean_fx(v) for k, v in (track_fx or {}).items() if v}      # {Spur (0..): Effekte, "master": Effekte}
        self.vsegs = sorted((s for s in segs if s.kind == "clip" and s.length > 0 and s.clip >= 0), key=lambda s: (s.track, s.start))
        self.tsegs = [s for s in segs if s.kind == "text" and s.text.strip() and s.length > 0]
        self._text_cache = {}
        self.tracks, self._ttrans, self.trans = {}, {}, []
        for s in self.vsegs:
            self.tracks.setdefault(s.track, []).append(s)
        # Uebergaenge: nur zwischen direkt anschliessenden Segmenten derselben Spur
        for tr, lst in self.tracks.items():
            for a, b in zip(lst, lst[1:]):
                if b.trans != "none" and b.trans_beats > 0 and abs(b.start - a.end) < 1e-6:
                    half = min(b.trans_beats, a.length, b.length) / 2.0
                    item = (b.start - half, b.start + half, a, b)
                    self._ttrans.setdefault(tr, []).append(item)
                    self.trans.append(item)

    def end_beats(self):
        return max([s.end for s in self.vsegs] + [s.end for s in self.tsegs] + [0.0])

    def video_duration(self):
        """Dauer bis zum letzten Segment (ohne Quellenverzeichnis)."""
        return self.end_beats() * self.spb

    def credits_start(self):
        """Beginn des Quellenverzeichnisses in Sekunden: nie vor dem Videoende."""
        return max(self.video_duration(), self.credits.start_t if self.credits else 0.0)

    def duration(self):
        return self.credits_start() + (self.credits.duration if self.credits else 0.0)

    def black(self):
        return np.zeros((self.H, self.W, 3), np.uint8)

    @staticmethod
    def _fade_factor(seg, b):
        f = 1.0
        if seg.fade_in > 0 and seg.start <= b < seg.start + seg.fade_in:
            f = min(f, (b - seg.start) / seg.fade_in)
        if seg.fade_out > 0 and seg.end - seg.fade_out <= b < seg.end:
            f = min(f, (seg.end - b) / seg.fade_out)
        return max(0.0, f)

    def _events(self, seg, fxs, b):
        """Zeitpunkte der Clip-Ereignisse (Treffer/Anker) fuer Effekte, die sie als Ausloeser nutzen; sonst None."""
        need = {e["trigger"] for e in fxs} & set(fxm.CLIP_TRIGGERS)
        src = getattr(self.provider, "source", None)
        if not need or seg is None or src is None:
            return None
        pc = src(seg)
        if pc is None:
            return None
        return {k: clip_event_beats(seg, pc[0], pc[1], self.spb, k, b - 8.0, b + 8.0) for k in need}

    def _active(self, tr, b):
        """Das in Spur `tr` bei Beat b laufende Clip-Segment (bei Ueberlappung das spaeter beginnende) oder None."""
        cur = None
        for s in self.tracks.get(tr, []):
            if s.start <= b < s.end:
                cur = s
        return cur

    def _seg_frame(self, seg, t, b, fade=True):
        img = self.provider.frame(seg, t, seg.start * self.spb)
        if seg.fx:
            img = fxm.apply_fx(img, seg.fx, b, t, self.bar_beats, self.onsets, self._events(seg, seg.fx, b))
        f = self._fade_factor(seg, b) if fade else 1.0
        return img if f >= 1.0 else _mix(self.black(), img, f)

    def _video(self, t, b):
        """Hintergrundspur (Spur 0)."""
        for w0, w1, a, bb in self._ttrans.get(0, []):
            if w0 <= b < w1:
                return blend(bb.trans, self._seg_frame(a, t, b), self._seg_frame(bb, t, b), (b - w0) / (w1 - w0))
        cur = self._active(0, b)                # bei Ueberlappung gewinnt das spaeter beginnende Segment
        return self.black() if cur is None else self._seg_frame(cur, t, b)

    def _track_events_seg(self, tr, b):
        if tr == "master":                      # Gesamtbild: der oberste gerade laufende Clip
            for k in sorted(self.tracks, reverse=True):
                cur = self._active(k, b)
                if cur is not None:
                    return cur
            return None
        return self._active(tr, b)

    def _apply_track_fx(self, frame, key, t, b):
        fxs = self.track_fx.get(key)
        if not fxs:
            return frame
        return fxm.apply_fx(frame, fxs, b, t, self.bar_beats, self.onsets, self._events(self._track_events_seg(key, b), fxs, b))

    def _overlay_layers(self, tr, b):
        """[(Segment, Gewicht)] der Ebene `tr` bei Beat b (bei Ueberblendung zwei, so dass die Summe (1-p)*A + p*B ergibt)."""
        for w0, w1, a, bb in self._ttrans.get(tr, []):
            if w0 <= b < w1:
                p = (b - w0) / (w1 - w0)
                ob = bb.opacity * self._fade_factor(bb, b)
                oa = a.opacity * self._fade_factor(a, b)
                wb = ob * p
                return [(a, oa * (1.0 - p) / max(1e-9, 1.0 - wb)), (bb, wb)]
        cur = self._active(tr, b)
        return [(cur, cur.opacity * self._fade_factor(cur, b))] if cur is not None else []

    def _place(self, s, img):
        """Bild an die Stelle der Ebene setzen: (Teilbild, x, y); Vollbild bei scale 1."""
        if s.scale < 0.999:
            sw, sh = max(2, int(self.W * s.scale)), max(2, int(self.H * s.scale))
            return resize_smooth(img, sw, sh), int(round(s.px * self.W - sw / 2)), int(round(s.py * self.H - sh / 2))
        return img, 0, 0

    def _overlay_fx(self, frame, tr, t, b):
        """Ebene mit Spur-Effekten: erst die ganze Spur zu einem Bild mit Deckkraft zusammensetzen, dann die Effekte darauf, dann auflegen."""
        layers = [(s, min(1.0, w)) for s, w in self._overlay_layers(tr, b) if w > 0]
        if not layers:
            return frame
        P = np.zeros((self.H, self.W, 3), np.float32)
        A = np.zeros((self.H, self.W), np.float32)
        for s, w in layers:
            sub, x, y = self._place(s, self._seg_frame(s, t, b, fade=False))
            sh, sw = sub.shape[:2]
            x0, y0, x1, y1 = max(0, x), max(0, y), min(self.W, x + sw), min(self.H, y + sh)
            if x1 <= x0 or y1 <= y0:
                continue
            q = sub[y0 - y:y1 - y, x0 - x:x1 - x].astype(np.float32)
            P[y0:y1, x0:x1] = q * w + P[y0:y1, x0:x1] * (1.0 - w)
            A[y0:y1, x0:x1] = w + A[y0:y1, x0:x1] * (1.0 - w)
        C = np.where(A[..., None] > 1e-6, P / np.maximum(A[..., None], 1e-6), 0.0)
        C = np.clip(C + 0.5, 0, 255).astype(np.uint8)
        fxs = self.track_fx[tr]
        C, A = fxm.apply_fx_layer(C, A, fxs, b, t, self.bar_beats, self.onsets, self._events(layers[-1][0], fxs, b))
        return blend_layer(frame, C, A, layers[-1][0].blend)

    def _overlay(self, frame, tr, t, b):
        if self.track_fx.get(tr):
            return self._overlay_fx(frame, tr, t, b)
        layers = self._overlay_layers(tr, b)
        for s, w in layers:
            if w <= 0:
                continue
            img = self._seg_frame(s, t, b, fade=False)
            if s.scale < 0.999:
                sw, sh = max(2, int(self.W * s.scale)), max(2, int(self.H * s.scale))
                img = resize_smooth(img, sw, sh)
                x, y = int(round(s.px * self.W - sw / 2)), int(round(s.py * self.H - sh / 2))
            else:
                x = y = 0
            frame = blit(frame, img, x, y, w, s.blend)
        return frame

    def _text_layout(self, s, b):
        """(Ebene, x, y, Deckkraft) des Textes zum Zeitpunkt b (Beats)."""
        px = max(8, int(round(s.size / 100.0 * self.H)))
        text, alpha = s.text, 1.0
        ab = max(s.anim_beats, 1e-6)
        pin = min(1.0, (b - s.start) / ab) if s.anim_in != "none" else 1.0
        pout = min(1.0, (s.end - b) / ab) if s.anim_out == "fade" else 1.0
        if s.anim_in == "type":
            text = s.text[:max(1, int(math.ceil(len(s.text) * pin)))] if pin < 1.0 else s.text
        elif s.anim_in in ("fade", "rise"):
            alpha = pin
        alpha = max(0.0, min(alpha, pout))
        key = (text, px, s.color, s.box, s.font)
        layer = self._text_cache.get(key)
        if layer is None:
            if len(self._text_cache) > 256:
                self._text_cache.clear()
            layer = self._text_cache[key] = render_text_layer(text, px, s.color, s.box, s.font)
        lh, lw = layer.shape[:2]
        if s.tx >= 0 and s.ty >= 0:
            x, y = int(round(s.tx * self.W - lw / 2)), int(round(s.ty * self.H - lh / 2))
        else:
            margin = int(0.06 * self.H)
            y = {"top": margin, "middle": (self.H - lh) // 2, "bottom": self.H - margin - lh}.get(s.pos, margin)
            x = (self.W - lw) // 2
        if s.anim_in == "rise":
            y += int((1.0 - pin) * lh * 0.6)
        return layer, x, y, alpha

    def _text(self, frame, s, t, b):
        layer, x, y, alpha = self._text_layout(s, b)
        return overlay(frame, layer, x, y, alpha)

    def text_rects(self, t):
        """[(Segment, (x, y, w, h))] aller Texte, die bei t sichtbar sind - fuer das Verschieben mit der Maus.
        Das Rechteck gilt fuer den fertig eingeblendeten Text (ohne Einblend-Bewegung)."""
        b = t / self.spb
        out = []
        for s in self.tsegs:
            if s.start <= b < s.end:
                ab = s.anim_beats
                bb = min(max(b, s.start + ab), s.end - ab) if s.length > 2 * ab else b
                layer, x, y, _ = self._text_layout(s, bb if s.anim_in != "rise" else s.start + ab)
                out.append((s, (x, y, layer.shape[1], layer.shape[0])))
        return out

    def render(self, t):
        """Bild bei Zeit t (Sekunden), (H, W, 3) uint8."""
        b = t / self.spb
        vend = self.credits_start()
        cf = self.credits.frame(t - vend) if self.credits is not None and t >= vend else None
        if cf is not None:                      # Quellenverzeichnis: eigene Seiten statt Video
            frame = cf
        else:
            frame = self._apply_track_fx(self._video(t, b), 0, t, b)
            for tr in sorted(k for k in set(self.tracks) | {k for k in self.track_fx if isinstance(k, int)} if k > 0):
                frame = self._overlay(frame, tr, t, b)
            for s in self.tsegs:
                if s.start <= b < s.end:
                    frame = self._text(frame, s, t, b)
            frame = self._apply_track_fx(frame, "master", t, b)
        if self.fade > 0:
            total = self.duration()
            f = min(1.0, t / self.fade, max(0.0, (total - t) / self.fade))
            if f < 1.0:
                frame = _mix(self.black(), frame, max(0.0, f))
        return frame


# ----------------------------------------------------------------------------------------------- Ton
RATE = 44100


def _is_mono(path):
    m = re.search(r"Audio:[^\n]*", rl._ffmpeg_info(path))
    return bool(m and re.search(r"\bmono\b|\b1 channels\b", m.group(0)))


def decode_pcm(path, start=0.0, dur=None):
    """Audio einer Datei als float32 (n, 2), 44,1 kHz Stereo. start/dur in Sekunden.

    Mono wird ohne Pegelverlust auf beide Kanaele gelegt (ffmpegs Standard-Umrechnung senkt um 3 dB - dann klaenge
    ein Mono-Lied bei 99 % leiser als bei 100 %, weil dort die Datei unveraendert durchgereicht wird).
    """
    cmd = ["ffmpeg", "-v", "error"]
    if start:
        cmd += ["-ss", "%.3f" % max(0.0, start)]
    if dur:
        cmd += ["-t", "%.3f" % dur]
    cmd += ["-i", path, "-vn"]
    if _is_mono(path):
        cmd += ["-af", "pan=stereo|c0=c0|c1=c0"]
    raw = rl._run(cmd + ["-ac", "2", "-ar", str(RATE), "-f", "s16le", "-"]).stdout
    raw = raw[:len(raw) // 4 * 4]
    return np.frombuffer(raw, np.int16).reshape(-1, 2).astype(np.float32) / 32768.0


def clip_has_audio(clip):
    return bool(getattr(clip, "ana", None) and clip.ana.get("has_audio"))


def clip_audio_loop(clip, cache=None):
    """Ton des Loop-Bereichs eines Clips (float32 (n, 2)) oder None, wenn die Quelle keinen Ton hat."""
    if not clip_has_audio(clip):
        return None
    a = clip.ana
    fps = a["fps"]
    start, dur = a["loop"]["start"] / fps, a["loop"]["length"] / fps
    key = (clip.path, round(start, 3), round(dur, 3))
    if cache is not None and key in cache:
        return cache[key]
    pcm = decode_pcm(clip.path, start, dur)
    if cache is not None:
        cache[key] = pcm
    return pcm


def limit(mix, block=441, reach=3):
    """Begrenzer gegen Uebersteuerung: senkt NUR dort ab, wo es zu laut wird (je 10-ms-Block, +-30 ms Umgebung,
    weich ueberblendet). Alles andere bleibt unveraendert - das Lied wird also nicht ueberall leiser, nur weil
    irgendwo ein Video-Ton dazukommt. Garantie: Ergebnis <= 1.0.
    """
    if not len(mix) or float(np.abs(mix).max()) <= 1.0:
        return mix
    n = len(mix)
    nb = (n + block - 1) // block
    pad = np.zeros((nb * block, 2), np.float32)
    pad[:n] = mix
    g = np.minimum(1.0, 1.0 / np.maximum(np.abs(pad).reshape(nb, block, 2).max(axis=(1, 2)), 1e-9))
    gs = g.copy()
    for k in range(1, reach + 1):                         # Absenkung auf die Nachbarbloecke ausdehnen
        gs[k:] = np.minimum(gs[k:], g[:-k])
        gs[:-k] = np.minimum(gs[:-k], g[k:])
    gain = np.interp(np.arange(n), (np.arange(nb) + 0.5) * block, gs).astype(np.float32)
    return mix * gain[:, None]


def build_mix(duration, song, song_vol, spb, segs, clips, cache=None):
    """Gesamte Tonspur des Projekts (float32 (n, 2), 44,1 kHz) fuer `duration` Sekunden.

    song:     float32 (n, 2) ab Schlag 1 (Zeitleisten-Null) oder None
    song_vol: Lautstaerke des Liedes (1.0 = unveraendert)
    Video-Ton: je Segment mit audio=True, ab Segmentanfang in Originalgeschwindigkeit; ist das Segment laenger als
    der Loop-Bereich des Clips, wiederholt er sich. Ein-/Ausblenden des Segments wirkt auch auf seinen Ton.
    Die Vorschau und der Export benutzen diese eine Funktion - sie klingen identisch.
    Uebersteuerung: Ueberschreitet die Summe 1.0, senkt `limit` nur an diesen Stellen ab (kein Clipping).
    """
    n = max(0, int(round(duration * RATE)))
    mix = np.zeros((n, 2), np.float32)
    if song is not None and song_vol > 0 and n:
        m = min(n, len(song))
        mix[:m] += song[:m] * float(song_vol)
    for s in segs:
        if s.kind != "clip" or not s.audio or s.volume <= 0 or not 0 <= s.clip < len(clips):
            continue
        src = clip_audio_loop(clips[s.clip], cache)
        if src is None or len(src) == 0:
            continue
        i0, i1 = int(round(s.start * spb * RATE)), min(n, int(round(s.end * spb * RATE)))
        if i0 >= n or i1 <= i0:
            continue
        need = i1 - i0
        a = np.tile(src, (int(math.ceil(need / len(src))), 1))[:need] * float(s.volume)
        env = np.ones(need, np.float32)
        ramp_in = min(need, max(int(s.fade_in * spb * RATE), int(0.005 * RATE)))       # mind. 5 ms gegen Knacken
        ramp_out = min(need, max(int(s.fade_out * spb * RATE), int(0.005 * RATE)))
        env[:ramp_in] = np.linspace(0.0, 1.0, ramp_in, dtype=np.float32)
        env[need - ramp_out:] *= np.linspace(1.0, 0.0, ramp_out, dtype=np.float32)
        mix[i0:i1] += a * env[:, None]
    return limit(mix)


def write_wav(path, mix):
    """float32 (n, 2) als 16-Bit-Stereo-WAV schreiben."""
    import wave
    with wave.open(path, "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes((np.clip(mix, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes())


# ----------------------------------------------------------------------------------------------- Export
class ExportProvider:
    """Clip-Bilder in Exportaufloesung von der Festplatte (einzeln gelesen) - kein RAM-Limit bei 1080p und mehr."""

    def __init__(self, clips, size, spb, clocks, tmpdir):
        self.clips, self.size, self.spb, self.clocks, self.tmp = clips, size, spb, clocks or {}, tmpdir
        self._mm = {}

    def _frames(self, ci, seg_or_fit):
        seg = seg_or_fit if isinstance(seg_or_fit, Seg) else None
        fit = seg.fit if seg else seg_or_fit
        bg = (round(seg.bg_blur, 3), round(seg.bg_dim, 3), seg.bg_color) if seg and fit in FIT_BG else ()
        key = (ci, fit) + bg
        if key not in self._mm:
            c = self.clips[ci]
            a = c.ana
            s, L = a["loop"]["start"], a["loop"]["length"]
            W, H = self.size
            if fit in FIT_BG:                    # Einpassen + Hintergrund: Frames in Fuellgroesse lesen, auf der Festplatte zusammensetzen
                w, h = fit_size(a["width"], a["height"], W, H)
                src = rl.read_frames_file(c.path, a["fps"], w, h, self.tmp, "scale=%d:%d:flags=area" % (w, h), max_frames=s + L, start=s, count=L)
                n = len(src)
                out_path = os.path.join(self.tmp, "b%d.raw" % abs(hash(key)))
                try:
                    with open(out_path, "wb") as fh:
                        for i in range(n):
                            fh.write(np.ascontiguousarray(fit_frame(src[i], W, H, fit, *(bg or (0.5, 0.35, "#000000")))).tobytes())
                finally:
                    src.close()
                self._mm[key] = rl.RawFrames(out_path, n, H, W)
            else:
                self._mm[key] = rl.read_frames_file(c.path, a["fps"], W, H, self.tmp, rl.scale_filter(W, H, fit),
                                                    max_frames=s + L, start=s, count=L)
        return self._mm[key]

    def frame(self, seg, t, t0):
        c = self.clips[seg.clip]
        fr = self._frames(seg.clip, seg)
        u = clip_position(t, t0, self.spb, seg.restart, self.clocks.get(seg.clip))
        return fr[min(c.plan.frame_at(u), len(fr) - 1)]

    def thumb(self, ci, t=0.0):
        """Bewegtes Vorschaubild fuer das Quellenverzeichnis: Bild des Clips t Sekunden nach Beginn (laeuft im Takt, wie im Video)."""
        return self.frame(Seg(kind="clip", clip=ci, fit="cover"), t, 0.0)

    def source(self, seg):
        """(ClipPlan, BassClock oder None) des Clips - fuer Effekte, die an Treffer/Anker-Frame haengen."""
        c = self.clips[seg.clip] if 0 <= seg.clip < len(self.clips) else None
        return (c.plan, self.clocks.get(seg.clip)) if c is not None and getattr(c, "plan", None) is not None else None

    def close(self):
        """Alle Dateien schliessen - Voraussetzung dafuer, dass der Ordner unter Windows geloescht werden kann."""
        for fr in self._mm.values():
            fr.close()
        self._mm.clear()


def export_project(segs, clips, bpm, size, fps, out, audio=None, audio_offset=0.0, clocks=None, fade=0.0,
                   until_song=False, progress=None, song_volume=1.0, onsets=None, bar_beats=4.0, track_fx=None, credits=None):
    """Gesamtes Projekt als EIN Video (MP4 oder GIF) schreiben.

    clips: Objekte mit .path, .ana, .plan (ClipPlan); clocks: {clip_index: BassClock} fuer Bass-Bezug.
    Dauer: Ende des letzten Segments (until_song: mindestens bis zum Liedende).
    Ton: Lied (mit song_volume) + Video-Ton der Segmente mit audio=True, gemischt mit build_mix (wie in der Vorschau).
    GIF hat keinen Ton. Rueckgabe: Infos zum Ergebnis.
    """
    spb = 60.0 / bpm
    with tempfile.TemporaryDirectory(prefix="rl_export_", ignore_cleanup_errors=True) as tmp:
        provider = ExportProvider(clips, size, spb, clocks, tmp)
        try:
            cr = crd.Credits(credits["entries"], size, credits.get("settings"), provider.thumb, credits.get("start", 0.0)) if credits and credits.get("entries") else None
            comp = Composer(segs, bpm, size, provider, fade, onsets, bar_beats, track_fx, cr)
            dur = comp.duration()
            if until_song and audio:
                dur = max(dur, rl.audio_duration(audio) - audio_offset)
            if dur <= 0:
                raise SystemExit("Die Zeitleiste ist leer - zuerst Segmente anlegen.")
            n_out = max(1, int(round(dur * fps)))
            if out.lower().endswith(".gif"):
                audio = None
            else:
                clip_audio = any(s.audio and s.volume > 0 and 0 <= s.clip < len(clips) and clip_has_audio(clips[s.clip])
                                 for s in comp.vsegs)
                if audio and song_volume <= 0 and not clip_audio:
                    audio = None                                                         # stumm: gar keine Tonspur
                elif clip_audio or (audio and abs(song_volume - 1.0) > 1e-6):
                    song = decode_pcm(audio, audio_offset, dur) if audio else None        # ab Schlag 1
                    wav = os.path.join(tmp, "mix.wav")
                    write_wav(wav, build_mix(dur, song, song_volume, spb, segs, clips))
                    audio, audio_offset = wav, 0.0

            def gen():
                for k in range(n_out):
                    yield np.ascontiguousarray(comp.render(k / fps)).tobytes()
            rl.encode_frames(gen(), n_out, size[0], size[1], fps, out, audio, audio_offset, fade, progress)
        finally:
            provider.close()                    # vor dem Loeschen des Ordners (Windows: offene Datei = WinError 32)
    return {"out": out, "size": list(size), "fps": fps, "duration": round(n_out / fps, 3), "frames": n_out}
