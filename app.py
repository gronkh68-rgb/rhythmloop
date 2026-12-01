#!/usr/bin/env python3
"""Einstiegspunkt fuer die Windows-.exe (PyInstaller): startet den lokalen Server und oeffnet den Browser.

Nutzung: RhythmLoop.exe [--port 8080] [--no-browser]
Beenden: Konsolenfenster schliessen oder Strg+C.
"""
import argparse
import glob
import os
import socket
import sys
import threading
import time
import webbrowser


def _bundled_ffmpeg():
    """In der .exe liegt ffmpeg neben den Ressourcen (sys._MEIPASS)."""
    base = getattr(sys, "_MEIPASS", None)
    if base and not os.environ.get("RHYTHMLOOP_FFMPEG"):
        hits = sorted(glob.glob(os.path.join(base, "ffmpeg*")))
        if hits:
            os.environ["RHYTHMLOOP_FFMPEG"] = hits[0]


def _free_port(start):
    for port in range(start, start + 30):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit("Kein freier Port ab %d gefunden." % start)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    _bundled_ffmpeg()
    import rhythmloop as rl
    import server
    ff = rl._ffmpeg()
    if not os.path.exists(ff) and not __import__("shutil").which(ff):
        print("FEHLER: ffmpeg nicht gefunden.")
        input("Enter zum Beenden ...")
        sys.exit(1)
    port = _free_port(a.port)
    srv = server.make_server("127.0.0.1", port)  # nur lokal erreichbar
    url = "http://127.0.0.1:%d/" % port
    print("=" * 52)
    print("  RHYTHMLOOP  -  Braindance-Editor")
    print("  Oeffne im Browser:  " + url)
    print("  Beenden: dieses Fenster schliessen (oder Strg+C)")
    print("=" * 52)
    if not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
