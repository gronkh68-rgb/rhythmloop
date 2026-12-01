#!/usr/bin/env python3
"""Auto-Schnitt: Clips automatisch auf Takte, Beats oder Bass-Hits verteilen (reine Planung, keine Oberflaeche)."""
import random

import compose as cp
import effects as fxm

GRIDS = {"bar": "Takte", "beat": "Beats", "bass": "Bass-Hits"}
ORDERS = {"seq": "der Reihe nach", "random": "zufaellig (ohne direkte Wiederholung)"}
MIN_LEN = 0.5          # kuerzere Schnitte (Beats) werden mit dem Nachbarn verschmolzen


def cut_points(start, end, grid="bar", step=1, bar_beats=4.0, onsets=None):
    """Schnittpositionen in Beats von start bis end (beide enthalten). step = jeder n-te Takt/Beat/Bass-Hit."""
    step = max(1, int(step))
    if end <= start:
        return [start]
    if grid == "bass":
        hits = [o for o in sorted(onsets or []) if start < o < end - 1e-9]
        pts = [start] + hits[step - 1::step]
    else:
        size = (bar_beats if grid == "bar" else 1.0) * step
        pts, k = [start], 1
        while start + k * size < end - 1e-9:
            pts.append(start + k * size)
            k += 1
    pts.append(end)
    out = [pts[0]]                                  # zu kurze Stuecke verschmelzen
    for p in pts[1:-1]:
        if p - out[-1] >= MIN_LEN and end - p >= MIN_LEN:
            out.append(p)
    out.append(end)
    return out


def order_clips(clips, n, mode="seq", seed=1):
    """Clip-Index fuer n Schnitte. random: nie zweimal derselbe direkt hintereinander (bei >= 2 Clips)."""
    clips = list(clips)
    if not clips or n <= 0:
        return []
    if mode != "random" or len(clips) == 1:
        return [clips[i % len(clips)] for i in range(n)]
    rng, out, bag = random.Random(seed), [], []
    while len(out) < n:
        if not bag:
            bag = clips[:]
            rng.shuffle(bag)
            if out and bag[0] == out[-1]:
                bag.append(bag.pop(0))
        out.append(bag.pop(0))
    return out


def plan(clips, start, end, grid="bar", step=1, order="seq", track=0, trans="none", trans_beats=1.0,
         pack=None, fit="cover", bar_beats=4.0, onsets=None, seed=1):
    """Liste von Seg: die Clips (Indizes) nacheinander zwischen start und end, geschnitten auf das Raster."""
    pts = cut_points(start, end, grid, step, bar_beats, onsets)
    n = len(pts) - 1
    idx = order_clips(clips, n, order, seed)
    segs = []
    for i, ci in enumerate(idx):
        s = cp.Seg(kind="clip", start=pts[i], length=pts[i + 1] - pts[i], clip=ci, fit=fit, track=track,
                   trans=trans if i > 0 else "none", trans_beats=min(trans_beats, pts[i + 1] - pts[i]))
        if pack in fxm.PACKS:
            s.fx = fxm.pack_fx(pack)
        segs.append(s)
    return segs
