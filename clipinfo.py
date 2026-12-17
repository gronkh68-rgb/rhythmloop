#!/usr/bin/env python3
"""Dialog "Clip-Infos": Titel, Kuenstler/Autor und Quelle eines Clips (fuer die Anzeige und das Quellenverzeichnis am Videoende)."""
import os
import tkinter as tk
from tkinter import ttk


def default_title(path_or_name):
    return os.path.splitext(os.path.basename(path_or_name))[0]


def apply_info(clip, title, artist, source, credit):
    """Eingaben auf den Clip uebernehmen (bereinigt)."""
    clip.title = " ".join(str(title or "").split())[:120]
    clip.artist = " ".join(str(artist or "").split())[:120]
    clip.source = str(source or "").strip()[:500]
    clip.credit = bool(credit)


class ClipInfoDialog:
    """Fenster zum Benennen eines Clips. `result`: "ok" (uebernommen), "skip" (nur dieser Clip) oder "skipall" (alle weiteren auch).

    modal=True (Standard): `run()` blockiert, bis das Fenster zu ist. modal=False: nur aufbauen (fuer Tests), ok()/skip() von aussen aufrufen.
    """

    def __init__(self, app, clip, C, pos=None, total=None, allow_skip=True, modal=True, ask_var=None):
        self.app, self.clip, self.C, self.result, self.modal = app, clip, C, None, modal
        w = self.win = tk.Toplevel(app.root)
        w.title("Clip-Infos")
        w.configure(bg=C["raised"])
        w.transient(app.root)
        w.resizable(False, False)
        self.v_title = tk.StringVar(value=clip.title or default_title(clip.name))
        self.v_artist = tk.StringVar(value=clip.artist)
        self.v_source = tk.StringVar(value=clip.source)
        self.v_credit = tk.BooleanVar(value=clip.credit)
        pad = dict(padx=16, pady=5)
        head = "Clip-Infos" if not total or total < 2 else "Clip-Infos  (%d von %d)" % (pos, total)
        tk.Label(w, text=head, fg=C["text"], bg=C["raised"], font=app.f_logo).grid(row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(14, 2))
        tk.Label(w, text="Datei: %s" % clip.name, fg=C["dim"], bg=C["raised"], font=app.f_small).grid(row=1, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 8))
        entry = lambda var, wd=44: tk.Entry(w, textvariable=var, width=wd, bg=C["field"], fg=C["text"], insertbackground=C["accent"], relief="flat",   # noqa: E731
                                            highlightthickness=1, highlightbackground=C["line2"], highlightcolor=C["accent"], font=app.f_mono)
        rows = (("Name des Clips", entry(self.v_title)), ("Künstler / Autor", None), ("Quelle (Link, optional)", entry(self.v_source)))
        artists = sorted({c.artist for c in app.clips if c.artist and c is not clip}, key=str.lower)
        for r, (lab, wd) in enumerate(rows, start=2):
            tk.Label(w, text=lab, fg=C["dim"], bg=C["raised"], font=app.f_small).grid(row=r, column=0, sticky="w", **pad)
            if wd is None:                      # Kuenstler: bearbeitbare Liste der schon benutzten Namen
                wd = ttk.Combobox(w, textvariable=self.v_artist, values=artists, width=42, font=app.f_mono)
            wd.grid(row=r, column=1, sticky="w", **pad)
            if lab.startswith("Name"):
                self.e_title = wd
            elif lab.startswith("Künstler"):
                self.e_artist = wd
        ck = tk.Checkbutton(w, text="Im Quellenverzeichnis am Videoende nennen", variable=self.v_credit, bg=C["raised"], fg=C["text"],
                            selectcolor=C["field"], activebackground=C["raised"], activeforeground=C["accent"], font=app.f_small, highlightthickness=0, bd=0)
        ck.grid(row=5, column=0, columnspan=2, sticky="w", padx=16, pady=(6, 0))
        self.v_ask = ask_var if ask_var is not None else tk.BooleanVar(value=True)
        if ask_var is not None:
            ck2 = tk.Checkbutton(w, text="Beim Hinzufügen künftig nach Name und Künstler fragen", variable=self.v_ask, bg=C["raised"], fg=C["text"],
                                 selectcolor=C["field"], activebackground=C["raised"], activeforeground=C["accent"], font=app.f_small, highlightthickness=0, bd=0)
            ck2.grid(row=6, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 0))
        bar = tk.Frame(w, bg=C["raised"])
        bar.grid(row=7, column=0, columnspan=2, sticky="e", padx=16, pady=(12, 14))
        if allow_skip and total and total > 1:
            app._btn(bar, "Alle überspringen", self.skip_all, w=140, bg=C["raised"]).pack(side="left", padx=(0, 6))
        if allow_skip:
            app._btn(bar, "Überspringen", self.skip, w=110, bg=C["raised"]).pack(side="left", padx=(0, 6))
        app._btn(bar, "Übernehmen", self.ok, primary=True, w=120, bg=C["raised"]).pack(side="left")
        w.bind("<Return>", lambda e: self.ok())
        w.bind("<Escape>", lambda e: self.skip())
        w.protocol("WM_DELETE_WINDOW", self.skip)
        if modal:
            w.grab_set()
        w.update_idletasks()
        try:                                        # mittig ueber dem Hauptfenster
            x = app.root.winfo_rootx() + (app.root.winfo_width() - w.winfo_reqwidth()) // 2
            y = app.root.winfo_rooty() + (app.root.winfo_height() - w.winfo_reqheight()) // 3
            w.geometry("+%d+%d" % (max(0, x), max(0, y)))
        except tk.TclError:
            pass
        self.e_artist.focus_set()

    def _finish(self, result):
        if self.result is None:
            self.result = result
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    def ok(self):
        apply_info(self.clip, self.v_title.get(), self.v_artist.get(), self.v_source.get(), self.v_credit.get())
        self._finish("ok")

    def skip(self):
        self._finish("skip")

    def skip_all(self):
        self._finish("skipall")

    def run(self):
        self.app.root.wait_window(self.win)
        return self.result or "skip"
