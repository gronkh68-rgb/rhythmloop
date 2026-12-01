# -*- mode: python ; coding: utf-8 -*-
# Build:  RHYTHMLOOP_FFMPEG_SRC=<pfad zu ffmpeg(.exe)> pyinstaller --noconfirm --clean rhythmloop.spec
# ffmpeg kommt als Datei (datas), nicht als analysierte Binary: PyInstaller kopiert sie nur mit.
import os

ffmpeg_src = os.environ.get("RHYTHMLOOP_FFMPEG_SRC")
if not ffmpeg_src or not os.path.exists(ffmpeg_src):
    raise SystemExit("RHYTHMLOOP_FFMPEG_SRC muss auf eine ffmpeg-Datei zeigen.")

a = Analysis(
    ["app.py"],
    hiddenimports=["compose"],
    pathex=["."],
    datas=[(ffmpeg_src, ".")],
    excludes=["matplotlib", "scipy", "pandas", "IPython", "pytest"],   # Pillow bleibt: Textrendering (compose.py)
)
pyz = PYZ(a.pure)
# ORDNER-Build (onedir): nichts wird bei jedem Start entpackt -> schneller Start.
# (Die Einzeldatei-Variante entpackt ~100 MB bei JEDEM Start nach %TEMP%, unter Windows mit Virenscan sehr langsam.)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="RhythmLoop",
    console=False,  # Fenster-Programm ohne Konsole (Fehler: %TEMP%\\rhythmloop.log und Statusleiste)
    upx=False,      # UPX loest haeufiger Virenscanner-Fehlalarme aus
)
coll = COLLECT(exe, a.binaries, a.datas, name="RhythmLoop", upx=False)
