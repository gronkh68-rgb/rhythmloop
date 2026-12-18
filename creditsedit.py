#!/usr/bin/env python3
"""Bearbeitungsfenster fuer das Quellenverzeichnis: Seite waehlen, Clips per Maus auf andere Plaetze oder Seiten ziehen."""
import time
import tkinter as tk

import numpy as np

import compose as cp
import credits as crd

PREVIEW_W = 620


class CreditsEditor:
    """Zeigt die Seiten des Verzeichnisses so, wie sie im Video aussehen (Vorschaubilder laufen). Ziehen: auf einen anderen Platz = tauschen,
    auf einen Seiten-Knopf = ans Ende dieser Seite. Die Reihenfolge steht in app.credits["order"] (Projekt, Rueckgaengig)."""

    def __init__(self, app, C):
        self.app, self.C = app, C
        self.page, self.sel, self.drag, self.cr, self.key, self.photo = 0, None, None, None, None, None
        self.t0 = time.perf_counter()
        w = self.win = tk.Toplevel(app.root)
        w.title("Quellenverzeichnis bearbeiten")
        w.configure(bg=C["bg"])
        w.minsize(700, 520)
        w.protocol("WM_DELETE_WINDOW", self.close)
        a, b = cp.CANVAS_ASPECTS[app.aspect_var.get()]
        self.W = PREVIEW_W
        self.H = max(200, int(round(PREVIEW_W * b / float(a))))
        top = tk.Frame(w, bg=C["bg"])
        top.pack(fill="x", padx=14, pady=(12, 6))
        self.lbl_page = tk.Label(top, text="", fg=C["text"], bg=C["bg"], font=app.f_head)
        self.btn_prev = app._btn(top, "<", lambda: self.goto(self.page - 1), bg=C["bg"], w=36)
        self.btn_next = app._btn(top, ">", lambda: self.goto(self.page + 1), bg=C["bg"], w=36)
        self.btn_prev.pack(side="left")
        self.lbl_page.pack(side="left", padx=10)
        self.btn_next.pack(side="left")
        self.chips = tk.Frame(top, bg=C["bg"])
        self.chips.pack(side="left", padx=14)
        self.chip_btns = {}
        mid = tk.Frame(w, bg=C["bg"])
        mid.pack(fill="both", expand=True, padx=14)
        self.cv = tk.Canvas(mid, width=self.W, height=self.H, bg="#000000", highlightthickness=1, highlightbackground=C["line2"], cursor="hand2")
        self.cv.pack(side="left")
        self.img = self.cv.create_image(0, 0, anchor="nw")
        self.cv.bind("<ButtonPress-1>", self._press)
        self.cv.bind("<B1-Motion>", self._motion)
        self.cv.bind("<ButtonRelease-1>", self._release)
        self.cv.bind("<Double-Button-1>", lambda e: self.edit_info())
        side = tk.Frame(mid, bg=C["bg"])
        side.pack(side="left", fill="y", padx=(14, 0))
        self.lbl_sel = tk.Label(side, text="", fg=C["text"], bg=C["bg"], font=app.f_small, justify="left", anchor="w", wraplength=210)
        self.lbl_sel.pack(fill="x", pady=(0, 8))
        for text, cmd in (("« Früher", lambda: self.shift(-1)), ("Später »", lambda: self.shift(1)),
                          ("Eine Seite zurück", lambda: self.page_move(-1)), ("Eine Seite weiter", lambda: self.page_move(1)),
                          ("Name / Künstler …", self.edit_info), ("Nicht nennen", self.hide_sel)):
            app._btn(side, text, cmd, bg=C["bg"], w=170).pack(anchor="w", pady=2)
        self.lbl_hint = tk.Label(side, text="Clip anklicken und auf einen anderen Platz ziehen (tauscht), oder auf eine Seitenzahl oben (ans Ende dieser Seite).",
                                 fg=C["dim"], bg=C["bg"], font=app.f_small, justify="left", wraplength=210, anchor="w")
        self.lbl_hint.pack(fill="x", pady=(10, 0))
        bot = tk.Frame(w, bg=C["bg"])
        bot.pack(fill="x", padx=14, pady=(8, 12))
        tk.Label(bot, text="Clips pro Seite", fg=C["dim"], bg=C["bg"], font=app.f_small).pack(side="left")
        app._spin(bot, app.cr_per, 1, 12, 1, width=5, cmd=self._per_changed, fmt="%.0f").pack(side="left", padx=8)
        app._btn(bot, "Automatische Reihenfolge", self.reset_order, bg=C["bg"], w=190).pack(side="left", padx=8)
        app._btn(bot, "Schließen", self.close, primary=True, bg=C["bg"], w=90).pack(side="right")
        self.refresh()
        self._tick()

    # ------------------------------------------------------------------ Daten
    def entries(self):
        return self.app._cr_entries()

    def _build(self):
        """Credits-Objekt in Vorschaugroesse (neu bei geaenderten Eintraegen/Einstellungen)."""
        ents = self.entries()
        app = self.app
        key = (tuple((e["clip"], e["key"], e["title"], e["artist"], e["source"]) for e in ents), tuple(sorted((k, str(v)) for k, v in app.credits.items())),
               tuple((c.gen, c.ready) for c in app.clips), (self.W, self.H))
        if key != self.key:
            self.key = key
            self.cr = crd.Credits(ents, (self.W, self.H), app.credits, app._cr_thumb) if ents else None
        return ents

    def set_order(self, ents):
        self.app.credits["order"] = [e["key"] for e in ents]
        self.app._cr_cache = None
        self.app._cr_info()
        self.app._redraw_tl()
        self.app._refresh_preview(force=True)

    def per(self):
        return self.app.credits["per_page"]

    def gidx(self, slot, page=None):
        return (self.page if page is None else page) * self.per() + slot

    # ------------------------------------------------------------------ Aenderungen
    def swap(self, i, j):
        ents = self.entries()
        if 0 <= i < len(ents) and 0 <= j < len(ents) and i != j:
            ents[i], ents[j] = ents[j], ents[i]
            self.set_order(ents)
            self.sel = j - self.page * self.per() if self.page * self.per() <= j < (self.page + 1) * self.per() else None
        self.refresh()

    def move_to_page_end(self, i, page):
        """Eintrag i ans Ende der Seite `page` setzen."""
        ents = self.entries()
        if not 0 <= i < len(ents):
            return
        e = ents.pop(i)
        j = min(len(ents), (page + 1) * self.per() - 1)
        ents.insert(j, e)
        self.set_order(ents)
        self.page = min(page, max(0, -(-len(ents) // self.per()) - 1))
        self.sel = j - self.page * self.per() if self.page * self.per() <= j < (self.page + 1) * self.per() else None
        self.refresh()

    def shift(self, d):
        if self.sel is not None:
            i = self.gidx(self.sel)
            if 0 <= i + d < len(self.entries()):
                self.swap(i, i + d)
                self.goto_entry(i + d)

    def page_move(self, d):
        if self.sel is not None:
            self.move_to_page_end(self.gidx(self.sel), max(0, self.page + d))

    def goto_entry(self, i):
        self.page = i // self.per()
        self.sel = i % self.per()
        self.refresh()

    def edit_info(self):
        ents = self.entries()
        if self.sel is None or self.gidx(self.sel) >= len(ents):
            return None
        c = self.app.clips[ents[self.gidx(self.sel)]["clip"]]
        res = self.app.clip_info_fn(c, 1, 1, allow_skip=False)
        self.app._cr_info()
        self.refresh()
        return res

    def hide_sel(self):
        ents = self.entries()
        if self.sel is None or self.gidx(self.sel) >= len(ents):
            return
        self.app.clips[ents[self.gidx(self.sel)]["clip"]].credit = False
        self.sel = None
        self.app._cr_cache = None
        self.app._cr_info()
        self.app._redraw_tl()
        self.app._refresh_preview(force=True)
        self.refresh()

    def reset_order(self):
        self.app.credits["order"] = []
        self.app._cr_cache = None
        self.app._cr_info()
        self.app._redraw_tl()
        self.app._refresh_preview(force=True)
        self.sel = None
        self.refresh()

    def _per_changed(self):
        self.app._cr_apply()
        self.refresh()

    def goto(self, k):
        n = self.cr.n_pages if self.cr else 1
        self.page = max(0, min(n - 1, k))
        self.sel = None
        self.refresh()

    # ------------------------------------------------------------------ Maus
    def slot_at(self, x, y):
        if self.cr is None or not 0 <= self.page < self.cr.n_pages:
            return None
        for i, (x0, y0, cw, ch) in enumerate(self.cr.cells(len(self.cr.pages[self.page]))):
            if x0 <= x <= x0 + cw and y0 <= y <= y0 + ch:
                return i
        return None

    def _press(self, e):
        s = self.slot_at(e.x, e.y)
        self.sel = s
        self.drag = dict(slot=s, x=e.x, y=e.y, moved=False) if s is not None else None
        self.refresh()

    def _motion(self, e):
        d = self.drag
        if d and (abs(e.x - d["x"]) > 4 or abs(e.y - d["y"]) > 4):
            d["moved"], d["cx"], d["cy"] = True, e.x, e.y
            self.draw()

    def _release(self, e):
        d, self.drag = self.drag, None
        if not d or not d["moved"]:
            self.draw()
            return
        w = self.win.winfo_containing(e.x_root, e.y_root) if hasattr(e, "x_root") else None
        for pg, btn in self.chip_btns.items():
            if w is btn or (w is not None and str(w).startswith(str(btn))):
                self.move_to_page_end(self.gidx(d["slot"]), pg)
                return
        t = self.slot_at(e.x, e.y)
        if t is not None and t != d["slot"]:
            self.swap(self.gidx(d["slot"]), self.gidx(t))
        else:
            self.draw()

    # ------------------------------------------------------------------ Anzeige
    def refresh(self):
        ents = self._build()
        n = self.cr.n_pages if self.cr else 0
        self.page = max(0, min(self.page, max(0, n - 1)))
        self.lbl_page.configure(text="Seite %d von %d" % (self.page + 1, n) if n else "Keine Einträge")
        self.btn_prev.set_enabled(self.page > 0)
        self.btn_next.set_enabled(self.page < n - 1)
        for b in self.chip_btns.values():
            b.destroy()
        self.chip_btns = {}
        for pg in range(n):
            b = self.app._btn(self.chips, str(pg + 1), lambda p=pg: self.goto(p), bg=self.C["bg"], w=32, primary=(pg == self.page))
            b.pack(side="left", padx=2)
            self.chip_btns[pg] = b
        if self.sel is not None and self.gidx(self.sel) < len(ents):
            e = ents[self.gidx(self.sel)]
            self.lbl_sel.configure(text="%s\nvon %s\nPlatz %d auf Seite %d" % (e["title"], e["artist"] or "(unbekannt)", self.sel + 1, self.page + 1))
        else:
            self.sel = None
            self.lbl_sel.configure(text="Clip anklicken …" if ents else "Noch kein Clip mit Künstler im Video.")
        self.draw()

    def draw(self):
        if not self.win.winfo_exists():
            return
        if self.cr is None:
            frame = np.zeros((self.H, self.W, 3), np.uint8)
        else:
            frame = self.cr.page_at(self.page, time.perf_counter() - self.t0, 1.0)
        self.photo = tk.PhotoImage(data=b"P6 %d %d 255\n" % (self.W, self.H) + np.ascontiguousarray(frame).tobytes(), format="PPM")
        self.cv.itemconfigure(self.img, image=self.photo)
        self.cv.delete("ov")
        if self.cr is not None and self.page < self.cr.n_pages:
            cells = self.cr.cells(len(self.cr.pages[self.page]))
            for i, (x0, y0, cw, ch) in enumerate(cells):
                sel = i == self.sel
                self.cv.create_rectangle(x0, y0, x0 + cw, y0 + ch, outline=self.C["accent"] if sel else self.C["line2"], width=3 if sel else 1,
                                         dash=() if sel else (2, 4), tags="ov")
            d = self.drag
            if d and d["moved"] and d["slot"] is not None and d["slot"] < len(cells):
                x0, y0, cw, ch = cells[d["slot"]]
                dx, dy = d["cx"] - d["x"], d["cy"] - d["y"]
                self.cv.create_rectangle(x0 + dx, y0 + dy, x0 + cw + dx, y0 + ch + dy, outline=self.C["green"], width=3, tags="ov")

    def _tick(self):
        if not self.win.winfo_exists():
            return
        if not self.drag:
            self.draw()
        self.win.after(90, self._tick)

    def close(self):
        self.win.destroy()
