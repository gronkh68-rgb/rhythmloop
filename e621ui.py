#!/usr/bin/env python3
"""Suchfenster fuer e621: Tags, Filter, Vorschaubilder zum Anklicken, Auswahl laden und direkt in den Editor einfuegen."""
import io
import os
import traceback
import tkinter as tk
from tkinter import ttk

import numpy as np

import e621

THUMB = (150, 112)
COLS = 5
RATING_CHOICES = {"Nur Safe": "s", "Safe + Questionable": ["s", "q"], "Alle (inkl. Explicit)": ["s", "q", "e"]}


def default_dir():
    return os.path.join(os.path.expanduser("~"), "RhythmLoop", "e621")


class E621Dialog:
    """client_fn(): erzeugt e621.Client (in Tests ersetzbar). Alle Netzzugriffe laufen ueber app._run_async (Fenster bleibt bedienbar)."""

    def __init__(self, app, C, client_fn=None):
        self.app, self.C = app, C
        self.client = None
        self.client_fn = client_fn or self._make_client
        self.posts, self.sel, self.page, self.query, self.busy = [], set(), 0, "", False
        self.photos, self.cells, self.gen = {}, {}, 0
        st = app._settings
        w = self.win = tk.Toplevel(app.root)
        w.title("Clips suchen (e621)")
        w.configure(bg=C["bg"])
        w.geometry("860x640")
        w.minsize(700, 460)
        self.v_tags = tk.StringVar()
        self.v_rating = tk.StringVar(value="Nur Safe")
        self.v_gif, self.v_webm, self.v_mp4 = tk.BooleanVar(value=True), tk.BooleanVar(value=True), tk.BooleanVar(value=False)
        self.v_dur = tk.StringVar(value="15")
        self.v_order = tk.StringVar(value="Neueste")
        self.v_user = tk.StringVar(value=st.get("e621_user", ""))
        self.v_login, self.v_key = tk.StringVar(), tk.StringVar()
        self.v_dir = tk.StringVar(value=st.get("e621_dir") or default_dir())
        lab = lambda p, t: tk.Label(p, text=t, fg=C["dim"], bg=C["bg"], font=app.f_small)                       # noqa: E731
        entry = lambda p, var, wd: tk.Entry(p, textvariable=var, width=wd, bg=C["field"], fg=C["text"], insertbackground=C["accent"],   # noqa: E731
                                            relief="flat", highlightthickness=1, highlightbackground=C["line2"],
                                            highlightcolor=C["accent"], font=app.f_mono)
        chk = lambda p, t, var: tk.Checkbutton(p, text=t, variable=var, bg=C["bg"], fg=C["text"], selectcolor=C["field"],    # noqa: E731
                                               activebackground=C["bg"], activeforeground=C["accent"], font=app.f_small,
                                               highlightthickness=0, bd=0)
        top = tk.Frame(w, bg=C["bg"])
        top.pack(fill="x", padx=14, pady=(12, 4))
        lab(top, "Tags").grid(row=0, column=0, sticky="w")
        self.e_tags = entry(top, self.v_tags, 46)
        self.e_tags.grid(row=0, column=1, columnspan=5, sticky="we", padx=6, pady=2)
        self.e_tags.bind("<Return>", lambda e: self.search())
        self.btn_search = app._btn(top, "Suchen", self.search, primary=True, bg=C["bg"])
        self.btn_search.grid(row=0, column=6, padx=(6, 0))
        top.columnconfigure(5, weight=1)
        lab(top, "Freigabe").grid(row=1, column=0, sticky="w")
        ttk.Combobox(top, textvariable=self.v_rating, values=list(RATING_CHOICES), state="readonly", width=20, font=app.f_small).grid(row=1, column=1, padx=6, pady=2, sticky="w")
        lab(top, "Sortierung").grid(row=1, column=2, sticky="e")
        ttk.Combobox(top, textvariable=self.v_order, values=list(e621.ORDERS), state="readonly", width=15, font=app.f_small).grid(row=1, column=3, padx=6, sticky="w")
        lab(top, "max. Dauer s").grid(row=1, column=4, sticky="e")
        tk.Spinbox(top, textvariable=self.v_dur, from_=0, to=600, increment=5, width=5, font=app.f_mono, bg=C["field"], fg=C["text"],
                   relief="flat", highlightthickness=1, highlightbackground=C["line2"]).grid(row=1, column=5, padx=6, sticky="w")
        ft = tk.Frame(top, bg=C["bg"])
        ft.grid(row=2, column=1, columnspan=5, sticky="w")
        for t, v in (("GIF", self.v_gif), ("WebM", self.v_webm), ("MP4", self.v_mp4)):
            chk(ft, t, v).pack(side="left", padx=(0, 10))
        lab(top, "Dateitypen").grid(row=2, column=0, sticky="w")
        more = tk.Frame(w, bg=C["bg"])
        more.pack(fill="x", padx=14)
        lab(more, "Speicherordner").grid(row=0, column=0, sticky="w")
        entry(more, self.v_dir, 52).grid(row=0, column=1, columnspan=3, padx=6, pady=2, sticky="we")
        lab(more, "e621-Benutzername (optional, für den User-Agent)").grid(row=1, column=0, sticky="w")
        entry(more, self.v_user, 18).grid(row=1, column=1, padx=6, pady=2, sticky="w")
        lab(more, "Login / API-Key (optional, nur für diese Sitzung)").grid(row=2, column=0, sticky="w")
        entry(more, self.v_login, 18).grid(row=2, column=1, padx=6, pady=2, sticky="w")
        tk.Entry(more, textvariable=self.v_key, width=26, show="•", bg=C["field"], fg=C["text"], insertbackground=C["accent"], relief="flat",
                 highlightthickness=1, highlightbackground=C["line2"], font=app.f_mono).grid(row=2, column=2, padx=6, sticky="w")
        more.columnconfigure(3, weight=1)
        mid = tk.Frame(w, bg=C["bg"])
        mid.pack(fill="both", expand=True, padx=14, pady=8)
        self.cv = tk.Canvas(mid, bg=C["panel"], highlightthickness=1, highlightbackground=C["line"])
        sb = tk.Scrollbar(mid, command=self.cv.yview)
        self.cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.grid = tk.Frame(self.cv, bg=C["panel"])
        self.cv.create_window(0, 0, window=self.grid, anchor="nw")
        self.grid.bind("<Configure>", lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.cv.bind("<MouseWheel>", lambda e: self.cv.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.cv.bind("<Button-4>", lambda e: self.cv.yview_scroll(-1, "units"))
        self.cv.bind("<Button-5>", lambda e: self.cv.yview_scroll(1, "units"))
        bot = tk.Frame(w, bg=C["bg"])
        bot.pack(fill="x", padx=14, pady=(0, 12))
        self.lbl = tk.Label(bot, text="Tags eingeben und suchen. Standard: nur „Safe“.", fg=C["text"], bg=C["bg"], font=app.f_small, anchor="w")
        self.lbl.pack(side="left", fill="x", expand=True)
        self.btn_more = app._btn(bot, "Mehr laden", self.more, bg=C["bg"])
        self.btn_more.pack(side="left", padx=4)
        self.btn_add = app._btn(bot, "Auswahl laden und einfügen", self.add_selected, primary=True, bg=C["bg"])
        self.btn_add.pack(side="left")
        w.protocol("WM_DELETE_WINDOW", self.close)
        self.e_tags.focus_set()

    # ------------------------------------------------------------------ Hilfen
    def _make_client(self):
        return e621.Client(self.v_user.get(), self.v_login.get().strip(), self.v_key.get().strip())

    def _status(self, text):
        self.lbl.configure(text=text)

    def _set_busy(self, b):
        self.busy = b
        for btn in (self.btn_search, self.btn_more, self.btn_add):
            btn.set_enabled(not b)

    def query_text(self):
        types = tuple(t for t, v in (("gif", self.v_gif), ("webm", self.v_webm), ("mp4", self.v_mp4)) if v.get())
        try:
            dur = float(self.v_dur.get().replace(",", "."))
        except ValueError:
            dur = 0.0
        return e621.build_query(self.v_tags.get(), RATING_CHOICES.get(self.v_rating.get(), "s"), types, dur, e621.ORDERS.get(self.v_order.get(), ""))

    def close(self):
        self.gen += 1
        self.win.destroy()

    # ------------------------------------------------------------------ Suche
    def search(self):
        if self.busy:
            return
        self.query, self.page, self.posts, self.sel = self.query_text(), 0, [], set()
        self.photos, self.cells = {}, {}
        for ch in self.grid.winfo_children():
            ch.destroy()
        self.app._settings["e621_user"] = self.v_user.get().strip()[:40]
        self.app._settings["e621_dir"] = self.v_dir.get().strip()
        self.app.save_settings()
        self.client = self.client_fn()
        self.more()

    def more(self):
        if self.busy:
            return
        if self.client is None:
            self.client = self.client_fn()
        page, gen, client, q = self.page + 1, self.gen, self.client, self.query
        self._set_busy(True)
        self._status("Suche läuft ...")

        def work():
            try:
                posts = client.search(q, page)
                return posts, {p["id"]: client.preview(p) for p in posts}
            except SystemExit:
                raise
            except Exception as ex:     # noqa: BLE001 - Fehlerstelle mitmelden, damit sich Probleme der echten Schnittstelle finden lassen
                fr = traceback.extract_tb(ex.__traceback__)[-1]
                raise RuntimeError("%s: %s (%s Zeile %d)" % (type(ex).__name__, ex, os.path.basename(fr.filename), fr.lineno))

        def done(res):
            if gen != self.gen or not self.win.winfo_exists():
                return
            self._set_busy(False)
            if res[0] == "err":
                self._status("Fehler: %s" % res[1])
                return
            posts, previews = res[1]
            known = {p["id"] for p in self.posts}
            new = [p for p in posts if p["id"] not in known]
            self.page = page
            for p in new:
                self.posts.append(p)
                self._add_cell(len(self.posts) - 1, previews.get(p["id"]))
            self._status("%d Treffer (Seite %d)%s" % (len(self.posts), page, "" if posts else " - keine weiteren Ergebnisse"))
        self.app._run_async(work, done)

    def _photo(self, data):
        if not data:
            return None
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(data)).convert("RGB")
            im.thumbnail(THUMB)
            a = np.ascontiguousarray(np.asarray(im))
            return tk.PhotoImage(data=b"P6 %d %d 255\n" % (a.shape[1], a.shape[0]) + a.tobytes(), format="PPM")
        except Exception:       # noqa: BLE001 - kaputtes Vorschaubild: Platzhalter
            return None

    def _add_cell(self, i, data):
        C, p = self.C, self.posts[i]
        r, c = divmod(i, COLS)
        cell = tk.Frame(self.grid, bg=C["raised"], highlightthickness=2, highlightbackground=C["line"], cursor="hand2")
        cell.grid(row=r, column=c, padx=4, pady=4)
        ph = self._photo(data)
        self.photos[i] = ph
        img = tk.Label(cell, image=ph, bg=C["field"], width=THUMB[0], height=THUMB[1]) if ph else \
            tk.Label(cell, text="(kein Bild)", fg=C["dim"], bg=C["field"], font=self.app.f_small, width=20, height=6)
        img.pack()
        meta = "#%d · %s · %s%s" % (p["id"], p["ext"], p["rating"].upper(), ("  %.0fs" % p["duration"]) if p["duration"] else "")
        tk.Label(cell, text=meta, fg=C["text"], bg=C["raised"], font=self.app.f_small).pack()
        tk.Label(cell, text=p["artist"] or "Künstler unbekannt", fg=C["dim"], bg=C["raised"], font=self.app.f_small, width=22).pack()
        self.cells[i] = cell
        for wdg in (cell, *cell.winfo_children()):
            wdg.bind("<Button-1>", lambda e, k=i: self.toggle(k))

    def toggle(self, i):
        if i in self.sel:
            self.sel.discard(i)
        else:
            self.sel.add(i)
        self.cells[i].configure(highlightbackground=self.C["accent"] if i in self.sel else self.C["line"])
        self._status("%d ausgewählt" % len(self.sel) if self.sel else "%d Treffer" % len(self.posts))

    # ------------------------------------------------------------------ Laden und einfuegen
    def add_selected(self):
        if self.busy or not self.sel:
            self._status("Zuerst Vorschaubilder anklicken (mehrere möglich).")
            return
        posts = [self.posts[i] for i in sorted(self.sel)]
        folder, gen, client = self.v_dir.get().strip() or default_dir(), self.gen, self.client or self.client_fn()
        self._set_busy(True)

        def work():
            got, errs = [], []
            for k, p in enumerate(posts, 1):
                self.app._post(lambda k=k: self._status("Lade %d von %d ..." % (k, len(posts))))
                try:
                    got.append((client.download(p, folder), p))
                except Exception as e:      # noqa: BLE001
                    errs.append("#%d: %s" % (p["id"], e))
            return got, errs

        def done(res):
            if gen != self.gen or not self.win.winfo_exists():
                return
            self._set_busy(False)
            if res[0] == "err":
                self._status("Fehler: %s" % res[1])
                return
            got, errs = res[1]
            if got:
                self.app.add_clips([p for p, _ in got], info={p: e621.clip_info(post) for p, post in got})
            self.sel.clear()
            for i, cell in self.cells.items():
                cell.configure(highlightbackground=self.C["line"])
            self._status("%d Clip(s) eingefügt%s" % (len(got), ("; Fehler: " + "; ".join(errs[:2])) if errs else ""))
        self.app._run_async(work, done)
