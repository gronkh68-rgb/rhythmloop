#!/usr/bin/env python3
"""Quellenverzeichnis am Ende des Videos: Seiten mit Vorschaubild, Clip-Titel und darunter dem Namen des Kuenstlers/Autors.

Reine Bildberechnung (numpy + Pillow), keine Oberflaeche. Die Seiten werden bei Bedarf gerendert und gemerkt; dieselbe Klasse
liefert die Vorschau im Fenster und das Export-Video (gleiche Bilder).
"""
import math
import os

import numpy as np

DEFAULTS = {"on": False, "title": "Quellen", "per_page": 6, "page_seconds": 5.0, "thumbs": True, "links": False, "unknown": False,
            "start": None, "order": []}       # Beginn in Beats; None = automatisch am Ende des Liedes (bzw. hinter dem letzten Segment)
BG = (10, 14, 20)
TITLE_COLOR = (230, 237, 243)
ARTIST_COLOR = (150, 175, 200)
LINK_COLOR = (110, 130, 150)
ACCENT = (0, 207, 255)


def clean_settings(d):
    """Einstellungen pruefen und auf gueltige Werte bringen (fehlende = Standard)."""
    out = dict(DEFAULTS)
    if isinstance(d, dict):
        out["on"] = bool(d.get("on", out["on"]))
        out["title"] = " ".join(str(d.get("title", out["title"])).split())[:60]
        for key, lo, hi, conv in (("per_page", 1, 12, int), ("page_seconds", 1.0, 30.0, float)):
            v = d.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[key] = conv(min(hi, max(lo, v)))
        od = d.get("order")
        out["order"] = [str(k) for k in od[:500]] if isinstance(od, (list, tuple)) else []
        st = d.get("start")
        out["start"] = float(st) if isinstance(st, (int, float)) and not isinstance(st, bool) and st >= 0 else None
        for key in ("thumbs", "links", "unknown"):
            out[key] = bool(d.get(key, out[key]))
    return out


def entry_key(c):
    """Stabile Kennung eines Clips fuer die von Hand gesetzte Reihenfolge (Pfad, sonst Dateiname)."""
    return str(getattr(c, "path", None) or c.name)


def collect_entries(clips, segs, unknown=False, order=None):
    """Eintraege fuer das Verzeichnis: die in der Zeitleiste benutzten Clips (jeder einmal) in der Reihenfolge ihres ersten Auftritts.

    clips: Objekte mit name/title/artist/source/credit; Clips mit credit=False fehlen; ohne Kuenstler nur mit unknown=True.
    order: Liste von entry_key() - von Hand gesetzte Reihenfolge; Clips darin zuerst (in dieser Reihenfolge), alle anderen danach.
    Rueckgabe: [{clip, key, title, artist, source}]
    """
    first = {}
    for s in segs:
        if getattr(s, "kind", "") == "clip" and 0 <= s.clip < len(clips):
            first[s.clip] = min(first.get(s.clip, float("inf")), s.start)
    out = []
    pos = {k: n for n, k in enumerate(order or [])}
    for ci in sorted(first, key=lambda i: (pos.get(entry_key(clips[i]), len(pos)), first[i], i)):
        c = clips[ci]
        if not getattr(c, "credit", True):
            continue
        artist = (getattr(c, "artist", "") or "").strip()
        if not artist and not unknown:
            continue
        title = (getattr(c, "title", "") or "").strip() or os.path.splitext(c.name)[0]
        out.append({"clip": ci, "key": entry_key(c), "title": title, "artist": artist, "source": (getattr(c, "source", "") or "").strip(),
                    "view": clamp_view((getattr(c, "cfx", 0.5), getattr(c, "cfy", 0.5), getattr(c, "czoom", 1.0)))})
    return out


def paginate(entries, per_page):
    per = max(1, int(per_page))
    return [entries[i:i + per] for i in range(0, len(entries), per)]


def grid_for(n, W, H):
    """(Spalten, Zeilen) fuer n Eintraege auf einer W x H grossen Seite (Querformat: mehr Spalten, Hochkant: mehr Zeilen)."""
    n = max(1, n)
    cols = min(n, max(1, int(round(math.sqrt(n * (W / float(H)) * 0.9)))))
    return cols, int(math.ceil(n / cols))


def clamp_view(view):
    """(fx, fy, zoom): Bildmitte 0..1 und Vergroesserung 1..4 (Standard: Mitte, 1x)."""
    try:
        fx, fy, z = (float(v) for v in view)
    except (TypeError, ValueError):
        return (0.5, 0.5, 1.0)
    return (min(1.0, max(0.0, fx)), min(1.0, max(0.0, fy)), min(4.0, max(1.0, z)))


def view_fracs(sw, sh, w, h, zoom=1.0):
    """Anteil des Quellbildes (Breite, Hoehe), der in einen w x h grossen Kasten passt (cover, mit Zoom)."""
    zoom = max(1.0, zoom)
    if sw * h > sh * w:         # Quelle breiter als der Kasten: Hoehe voll
        fh = 1.0 / zoom
        return min(1.0, fh * sh * w / (h * sw)), fh
    fw = 1.0 / zoom
    return fw, min(1.0, fw * sw * h / (w * sh))


def crop_view(src, w, h, view=None):
    """Ausschnitt des Bildes src fuer einen Kasten w x h: Fuellen (cover), verschoben und vergroessert nach view = (fx, fy, zoom)."""
    import compose as cp
    fx, fy, z = clamp_view(view or (0.5, 0.5, 1.0))
    sh, sw = src.shape[:2]
    fw, fh = view_fracs(sw, sh, w, h, z)
    vw, vh = max(2, int(round(fw * sw))), max(2, int(round(fh * sh)))
    x0 = int(round(min(max(fx * sw - vw / 2.0, 0), sw - vw)))
    y0 = int(round(min(max(fy * sh - vh / 2.0, 0), sh - vh)))
    return cp.fit_frame(np.ascontiguousarray(src[y0:y0 + vh, x0:x0 + vw]), w, h, "cover")


def _short_link(url, limit=44):
    u = url.split("://", 1)[-1].rstrip("/")
    u = u[4:] if u.startswith("www.") else u
    return u if len(u) <= limit else u[:limit - 1] + "…"


class Credits:
    """Seiten des Quellenverzeichnisses. entries: Liste wie collect_entries; thumb_fn(clip_index) -> uint8-Bild oder None."""

    def __init__(self, entries, size, settings=None, thumb_fn=None, start=0.0):
        self.entries = list(entries)
        self.size = (int(size[0]), int(size[1]))
        self.s = clean_settings(settings)
        self.thumb_fn = thumb_fn
        self.start_t = max(0.0, float(start))       # Beginn in Sekunden (der Composer setzt es nie vor das Videoende)
        self.pages = paginate(self.entries, self.s["per_page"])
        self.page_seconds = float(self.s["page_seconds"])
        self._cache, self._boxes = {}, {}

    @property
    def n_pages(self):
        return len(self.pages)

    @property
    def duration(self):
        return self.n_pages * self.page_seconds

    # ------------------------------------------------------------------ Zeichnen
    def _thumb(self, ci, t=0.0):
        """Bild des Clips zur Zeit t (Sekunden seit Beginn des Verzeichnisses) oder None."""
        if self.thumb_fn is None:
            return None
        try:
            return self.thumb_fn(ci, t)
        except Exception:       # noqa: BLE001 - fehlendes Vorschaubild darf das Video nicht verhindern
            return None

    @staticmethod
    def _fit_text(draw, text, max_w, px, minimum=9):
        """Schrift verkleinern, bis der Text in max_w passt; sonst mit '…' kuerzen. Rueckgabe (Text, Schrift)."""
        import compose as cp
        px = int(px)
        minimum = max(minimum, int(px * 0.72))
        while True:
            font = cp.load_font("bold", max(minimum, px))
            if draw.textlength(text, font=font) <= max_w or px <= minimum:
                break
            px -= 1
        if draw.textlength(text, font=font) > max_w:
            while len(text) > 1 and draw.textlength(text + "…", font=font) > max_w:
                text = text[:-1]
            text += "…"
        return text, font

    def cells(self, n):
        """Platz fuer n Eintraege einer Seite: Liste (x0, y0, Breite, Hoehe) in Bildpunkten. Das Raster richtet sich nach der vollen Seite."""
        W, H = self.size
        per = self.s["per_page"]
        if self.s["thumbs"]:
            cols, rows_full = grid_for(per, W, H)
        else:
            cols = 1 if W < H else min(2, per)
            rows_full = int(math.ceil(per / cols))
        top, bottom = int(H * 0.20), int(H * 0.93)
        mx, gap = int(W * 0.06), max(6, int(min(W, H) * 0.035))
        cw = (W - 2 * mx - (cols - 1) * gap) / cols
        ch = (bottom - top - (rows_full - 1) * gap) / rows_full
        out = []
        for idx in range(n):
            r, c = divmod(idx, cols)
            in_row = min(cols, n - r * cols)
            out.append((mx + (cols - in_row) * (cw + gap) / 2.0 + c * (cw + gap), top + r * (ch + gap), cw, ch))     # unvollstaendige Zeile mittig
        return out

    def page_frame(self, k):
        """Seite k (0-basiert) als (H, W, 3) uint8."""
        if k in self._cache:
            return self._cache[k]
        from PIL import Image, ImageDraw
        import compose as cp
        W, H = self.size
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        entries = self.pages[k] if 0 <= k < len(self.pages) else []
        boxes = self._boxes[k] = []                 # (Rahmen, Clip) der bewegten Vorschaubilder
        tpx = max(14, int(H * 0.062))
        title = self.s["title"] or ""
        if title:
            font = cp.load_font("bold", tpx)
            tw = d.textlength(title, font=font)
            d.text(((W - tw) / 2, H * 0.055), title, font=font, fill=TITLE_COLOR)
            bw = max(24, int(W * 0.06))
            d.rectangle([(W - bw) // 2, int(H * 0.055 + tpx * 1.45), (W + bw) // 2, int(H * 0.055 + tpx * 1.45) + max(2, H // 180)], fill=ACCENT)
        n = len(entries)
        if n:
            thumbs = self.s["thumbs"]
            for e, (x0, y0, cw, ch) in zip(entries, self.cells(n)):
                th = 0
                if thumbs:
                    th = min(ch * 0.62, cw * 9.0 / 16.0)
                    tw_ = th * 16.0 / 9.0
                    tx = x0 + (cw - tw_) / 2.0
                    box = [int(tx), int(y0), int(tx + tw_) - 1, int(y0 + th) - 1]
                    d.rectangle(box, fill=(22, 30, 42), outline=(43, 58, 77))
                    boxes.append((box, e["clip"], e.get("view")))
                ty = y0 + (th + ch * 0.05 if thumbs else 0)
                base_px = ch * (0.11 if thumbs else 0.30)
                text, font = self._fit_text(d, e["title"], cw, base_px)
                d.text((x0 + (cw - d.textlength(text, font=font)) / 2.0, ty), text, font=font, fill=TITLE_COLOR)
                ty += font.size * 1.25
                if e["artist"]:
                    text, font2 = self._fit_text(d, "von " + e["artist"], cw, font.size * 0.88)
                    d.text((x0 + (cw - d.textlength(text, font=font2)) / 2.0, ty), text, font=font2, fill=ARTIST_COLOR)
                    ty += font2.size * 1.3
                if self.s["links"] and e["source"]:
                    text, font3 = self._fit_text(d, _short_link(e["source"]), cw, font.size * 0.7)
                    d.text((x0 + (cw - d.textlength(text, font=font3)) / 2.0, ty), text, font=font3, fill=LINK_COLOR)
        if self.n_pages > 1:
            text = "%d / %d" % (k + 1, self.n_pages)
            font = cp.load_font("regular", max(10, int(H * 0.028)))
            d.text((W - int(W * 0.04) - d.textlength(text, font=font), H - int(H * 0.06)), text, font=font, fill=LINK_COLOR)
        out = np.asarray(img).copy()
        if len(self._cache) > 8:
            self._cache.clear()
        self._cache[k] = out
        return out

    def frame(self, t):
        """Bild t Sekunden nach Beginn des Verzeichnisses (None ausserhalb); Seiten blenden kurz aus Schwarz ein und nach Schwarz aus."""
        if self.n_pages == 0 or t < 0 or t >= self.duration:
            return None
        k = min(self.n_pages - 1, int(t // self.page_seconds))
        tin = t - k * self.page_seconds
        f = min(0.5, self.page_seconds / 4.0)
        a = min(1.0, tin / f, (self.page_seconds - tin) / f)
        return self.page_at(k, t, a)

    def page_at(self, k, t=0.0, a=1.0):
        """Seite k mit den zur Zeit t laufenden Vorschaubildern, Helligkeit a (0..1)."""
        page = self.page_frame(k)
        boxes = self._boxes.get(k) or []
        if boxes:                               # Vorschaubilder bewegen sich: jedes Bild frisch einsetzen
            from PIL import Image
            import compose as cp
            page = page.copy()
            for (x0, y0, x1, y1), ci, view in boxes:
                src = self._thumb(ci, t)
                if src is not None and getattr(src, "size", 0):
                    w, h = max(2, x1 - x0 - 1), max(2, y1 - y0 - 1)
                    page[y0 + 1:y0 + 1 + h, x0 + 1:x0 + 1 + w] = crop_view(src, w, h, view)
        if a >= 1.0:
            return page
        return (page.astype(np.float32) * max(0.0, a) + 0.5).astype(np.uint8)
