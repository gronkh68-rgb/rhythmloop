# -*- mode: python ; coding: utf-8 -*-
# Build:  RHYTHMLOOP_FFMPEG_SRC=<pfad zu ffmpeg(.exe)> pyinstaller --noconfirm --clean rhythmloop.spec
# ffmpeg kommt als Datei (datas), nicht als analysierte Binary: PyInstaller kopiert sie nur mit.
import os

ffmpeg_src = os.environ.get("RHYTHMLOOP_FFMPEG_SRC")
if not ffmpeg_src or not os.path.exists(ffmpeg_src):
    raise SystemExit("RHYTHMLOOP_FFMPEG_SRC muss auf eine ffmpeg-Datei zeigen.")

a = Analysis(
    ["app.py"],
    pathex=["."],
    datas=[("index.html", "."), (ffmpeg_src, ".")],
    excludes=["tkinter", "matplotlib", "scipy", "pandas", "PIL", "IPython", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="RhythmLoop",
    console=True,   # Konsolenfenster zeigt die Adresse und beendet das Programm beim Schliessen
    upx=False,      # UPX loest haeufiger Virenscanner-Fehlalarme aus
)
