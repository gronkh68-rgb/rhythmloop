# RhythmLoop

Braindance-Editor für Rhythmus-Videos: GIFs/Videos einlegen, ein Lied laden – BPM, Takt und Schlag 1 werden erkannt, jeder Clip wird auf den Beat gelegt. **Eigenes Programm-Fenster** (kein Browser), **jede Änderung wirkt sofort in der Vorschau**. Erst „Exportieren“ schreibt Dateien.

## Download (Windows)

Unter **[Releases](../../releases)** die `RhythmLoop-win64.zip` laden, entpacken, `RhythmLoop.exe` starten. Nichts zu installieren (Python und ffmpeg sind enthalten), alles läuft lokal.

Windows meldet beim ersten Start evtl. „Unbekannter Herausgeber“ (SmartScreen), weil die Datei nicht signiert ist: „Weitere Informationen“ → „Trotzdem ausführen“. Selten schlagen Virenscanner bei PyInstaller-Programmen falsch an. Prüfsumme: `RhythmLoop-win64.zip.sha256`.

## Bedienung

1. **Clips hinzufügen** (GIF/Video, mehrere möglich) und **Lied laden**. BPM, Takt und Schlag 1 erscheinen links; die Timeline zeigt Waveform und Takte.
2. Clip in der Liste (oder per Klick auf Vorschau/Timeline-Spur) wählen und **einzeln bearbeiten**, alles live:
   - Beats pro Loop, Anker-Frame (Frame, der auf die „1“ fällt), Versatz in Beats
   - Treffer einzeln auf Beats ziehen, Ping-Pong, Rückwärts
3. Global: BPM (Tap, ½×, 2×, Versatz ±10 ms), Seitenverhältnis (Original, 16:9, 9:16, 1:1, 4:5; zuschneiden oder mit Balken), Ein-/Ausblenden, Scan-Modus (Visuell/Thermal/Audio, nur Vorschau).
4. **Timeline:** Klick/Ziehen = scrubben, Mausrad = zoomen, Shift+Rad = verschieben, Raster (Takt/Beat/halber Beat) mit Magnet. Leertaste = Play, Pfeiltasten = Beat, Shift+Pfeil = Takt, Pos1 = Anfang.
5. **Exportieren …** schreibt MP4 (mit Lied ab Schlag 1) oder GIF pro Clip in einen Ordner.

Ton-Wiedergabe in der Vorschau gibt es unter Windows (`winsound`); ohne Audiogerät läuft die Vorschau still weiter.

## Funktionsweise

- **Loop-Erkennung:** Frames werden mit wachsendem Versatz verglichen; das kleinste Minimum ist die Loop-Länge. Ein einzelner Durchlauf zählt als ganzer Clip, die Konfidenz zeigt, wie nahtlos Ende → Anfang ist.
- **Treffer:** Maxima der Bildänderung im zyklischen Loop. Gleichmäßig verteilte Treffer ⇒ „n Beats pro Loop“.
- **Lied:** Spektralfluss + Kammsuche (80–160 BPM) → BPM und Beat-Raster; Takt (4/4, 3/4 nur bei klarem Akzent) und Schlag 1 aus den Beat-Stärken. Zeitgenauigkeit ca. ±30 ms.
- **Eine Logik für Vorschau und Export** (`ClipPlan`): Was das Fenster zeigt, ist mathematisch das, was exportiert wird.

## Kommandozeile

```bash
python rhythmloop.py analyze clip.gif
python rhythmloop.py render clip.gif -o out.mp4 --bpm 128 --beats 32 --aspect 9:16 --pingpong --fade 0.5
python rhythmloop.py bpm song.mp3
python rhythmloop.py auto song.mp3 a.gif b.mp4 -o ausgabe/
```

## Entwicklung

```bash
pip install numpy pillow imageio-ffmpeg     # ffmpeg im PATH oder RHYTHMLOOP_FFMPEG=<pfad>
python app.py                               # Programm starten
python -m unittest test_rhythmloop          # Tests (inkl. echtem Fenster-Selbsttest, braucht Display)
python app.py --selftest ergebnis.txt       # Selbsttest des Fensters
```

Windows-EXE bauen: `pip install pyinstaller`, `RHYTHMLOOP_FFMPEG_SRC=<ffmpeg.exe> pyinstaller rhythmloop.spec`. GitHub Actions (`.github/workflows/rhythmloop-exe.yml`) macht das automatisch: Tests → EXE bauen → Selbsttest der fertigen EXE → ZIP + SHA256. Release: Tag `v1.x.y` pushen oder den Workflow manuell mit `release_tag` starten.

## Grenzen

- „Treffer“ = stärkste Bewegung. Liegt der Takt woanders (z. B. Stillstand statt Schlag), Anker-Frame manuell setzen.
- BPM/Takt-Erkennung ist für klar rhythmische Musik gedacht (erste 90 s, konstantes Tempo). Halbe/doppelte BPM: ½×/2×.
- Transparenz in GIFs bleibt nicht erhalten; Eingabe-FPS 1–60; Analyse der ersten 1500 Frames.
- Die Vorschau nutzt 480 px breite Frames; der Export liest in voller gewählter Breite neu.
- Lizenz: für den eigenen Code noch nicht festgelegt. Die EXE enthält FFmpeg (GPL, https://ffmpeg.org).
