#!/usr/bin/env python3
"""RhythmLoop - Einstiegspunkt (Desktop-Programm, auch fuer die Windows-EXE).

  RhythmLoop.exe                     Programm starten
  RhythmLoop.exe --selftest out.txt  automatischer Test des echten Fensters (schreibt Ergebnis nach out.txt)
"""
import argparse
import glob
import os
import sys


def _fix_std():
    # Fenster-EXE (PyInstaller, console=False) hat kein stdout/stderr
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")


def _bundled_ffmpeg():
    """In der EXE liegt ffmpeg neben den Ressourcen (sys._MEIPASS)."""
    base = getattr(sys, "_MEIPASS", None)
    if base and not os.environ.get("RHYTHMLOOP_FFMPEG"):
        hits = sorted(glob.glob(os.path.join(base, "ffmpeg*")))
        if hits:
            os.environ["RHYTHMLOOP_FFMPEG"] = hits[0]


def _fatal(msg):
    try:
        import tkinter
        from tkinter import messagebox
        r = tkinter.Tk()
        r.withdraw()
        messagebox.showerror("RhythmLoop", msg)
        r.destroy()
    except Exception:  # noqa: BLE001
        print(msg, file=sys.stderr)
    sys.exit(1)


def main():
    _fix_std()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", metavar="DATEI", help="Selbsttest ausfuehren, Ergebnis in DATEI schreiben")
    ap.add_argument("--shot", metavar="PNG", help="(nur Entwicklung) Screenshot nach dem Selbsttest")
    ap.add_argument("--quit-after-start", action="store_true", help="Fenster aufbauen und sofort beenden (Startzeit messen)")
    a = ap.parse_args()
    _bundled_ffmpeg()
    import rhythmloop as rl
    import shutil
    ff = rl._ffmpeg()
    if not (os.path.exists(ff) or shutil.which(ff)):
        _fatal("ffmpeg wurde nicht gefunden. Bitte die vollständige RhythmLoop-Version verwenden.")
    import gui
    sys.exit(gui.run(a.selftest, a.shot, a.quit_after_start))


if __name__ == "__main__":
    main()
