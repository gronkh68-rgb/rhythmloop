# rhythmloop

GIF oder Video rein → Loop (Abstand) und Treffer (Punkt mit maximaler Bewegung, z. B. Aufprall) erkennen → auf eine BPM legen und als Rhythmus-Video/GIF ausgeben.

## Download (Windows-EXE)

`RhythmLoop.exe` enthält alles (Python, ffmpeg) – nichts installieren. Doppelklick startet einen lokalen Server und öffnet den Browser; alles läuft auf dem eigenen Rechner, nichts wird hochgeladen. Beenden: Konsolenfenster schließen.

Gebaut wird sie von GitHub Actions (`.github/workflows/rhythmloop-exe.yml`) auf einem Windows-Runner: Unit-Tests → PyInstaller → Rauchtest der fertigen EXE → ZIP + SHA256.
- Jeder Push: Download unter **Actions → Lauf → Artifacts → RhythmLoop-win64**.
- Für ein öffentliches Release: Tag `v1.0.0` pushen → Release mit ZIP und Prüfsumme.

Hinweise: Die EXE ist nicht signiert, Windows SmartScreen warnt beim ersten Start („Weitere Informationen → Trotzdem ausführen“); selten schlagen Virenscanner bei PyInstaller-Programmen falsch an. ffmpeg steht unter GPL (Quellen: ffmpeg.org).

Lokal bauen (Windows): `pip install numpy pyinstaller imageio-ffmpeg`, `RHYTHMLOOP_FFMPEG_SRC=<ffmpeg.exe> pyinstaller rhythmloop.spec`.

## Funktionsweise

1. **Loop-Erkennung** – vergleicht Frames mit Versatz `lag` (32×32 Graustufen). Das kleinste `lag` mit deutlichem Minimum ist die Loop-Länge. Findet sich keins (typisches GIF, das nur einen Durchlauf enthält), gilt der ganze Clip als Loop; die Konfidenz zeigt, wie nahtlos Ende → Anfang ist.
2. **Treffer** – Maxima der Bildänderung im zyklischen Loop. Gleichmäßig verteilte Treffer ⇒ Empfehlung „n Beats pro Loop“.
3. **Rendern** – Loop wird so gedreht, dass der stärkste Treffer auf Beat 1 liegt, und auf `beats_per_loop × 60/BPM` Sekunden gestreckt. Bei mehreren Treffern wird jeder einzeln exakt auf seinen Beat gezogen (stückweise lineare Zeitverzerrung; mit `--no-snap` abschaltbar). Frames werden nächstgelegen gewählt, kein Überblenden.
4. **Lied → BPM + Takt** – Spektralfluss + Kammsuche (80–160 BPM) liefert BPM und Beat-Raster. Aus den Beat-Stärken wird der Takt (4/4 Standard, 3/4 nur bei klarem Akzent) und die Position von Schlag 1 bestimmt. Das Lied startet im Video ab Schlag 1.
5. **Auto** – `auto` passt jeden Clip an: Beats pro Loop werden auf den Takt gerundet (Teiler oder Vielfaches), damit der Loop nicht gegen die „1“ wegdriftet; Länge = Liedlänge.

## CLI

```bash
python3 rhythmloop.py analyze clip.gif
python3 rhythmloop.py render clip.gif -o out.mp4 --bpm 128 --beats 32
python3 rhythmloop.py render clip.gif -o out.gif --bpm 100 --beats-per-loop 2
python3 rhythmloop.py render clip.gif -o out.mp4 --bpm auto --audio song.mp3
python3 rhythmloop.py render clip.gif -o reel.mp4 --bpm 128 --aspect 9:16 --pingpong --fade 0.5
python3 rhythmloop.py bpm song.mp3          # BPM, Takt, Schlag-1-Position
python3 rhythmloop.py auto song.mp3 a.gif b.mp4 -o ausgabe/   # alles passend zum Lied
```

Wichtige Optionen: `--beats-per-loop`, `--anchor FRAME` (Frame, der auf Beat 1 liegen soll), `--fps`, `--max-width`.

## Web-UI

```bash
python3 server.py --host 127.0.0.1 --port 8080
```

Für den Betrieb in der Cloud: `docker build -t rhythmloop . && docker run -p 8080:8080 -e RHYTHMLOOP_TOKEN=geheim rhythmloop`
und die Seite mit `?token=geheim` öffnen. **Ohne Token kann jeder, der die URL kennt, Dateien hochladen und rendern.**

## Funktionen aus anderen Editoren (übernommen)

Quellen/Vorbilder: Beat-Marker mit Dichte und Magnet-Snap (CapCut, Adobe Premiere-App), Zuschnitt auf 9:16 (DaVinci Resolve, Premiere Auto Reframe). Tap-Tempo ist aus eigener Kenntnis ergänzt.

- **Raster-Dichte** (Takt / Beat / halber Beat) und **Magnet**: Scrubben rastet auf das gewählte Raster ein.
- **Waveform** des Liedes in der Timeline (ab Schlag 1).
- **BPM-Korrektur:** Tap-Tempo, ½×/2× (halbe/doppelte BPM), Raster-Versatz ±10 ms.
- **Format-Presets:** Original, 16:9, 9:16 (Reels/TikTok), 1:1, 4:5; zuschneiden oder mit Balken einpassen.
- **Ping-Pong** (vor und zurück), **Ein-/Ausblenden** für Bild und Ton.
- **Tastenkürzel:** Leertaste, ←/→ (Beat), Shift+←/→ (Takt), Pos1.
- **Alle als ZIP** laden.
- Hochkant-Handyvideos (Drehung per Metadaten) werden jetzt korrekt erkannt.

## Design und Bedienung (Braindance-Editor)

Die Web-UI nutzt das Designsystem „DEUKRO Cyber“ (Farb-Tokens, Orbitron/Rajdhani/Share Tech Mono, abgeschnittene Ecken, Scanlines) mit Braindance-Elementen:

- **Layout:** links die Werte (Quelle, Lied-BPM/Takt, Analyse), in der Mitte die Bühne (BD-Timeline und Videos), rechts die Optionen.
- **BD-Timeline:** Lied als Takt-Blöcke, pro Clip die Loop-Blöcke mit den Treffern als gelbe Marker. Klicken/Ziehen scrubbt alle Clips synchron; `Play`, `− Takt`, `+ Takt` springen taktgenau.
- **HUD** im Video: Timecode und Takt (`T+00:21.79 · TAKT 12.3`), Eckmarken, Scanlines. Nur das erste Video hat Ton, damit das Lied nicht mehrfach überlagert läuft.
- **Scan-Modi** (Visuell/Thermal/Audio): reine Vorschau per CSS-Filter, der Export bleibt unverändert.
- **Alarm-Modus:** Bei Fehlern wird die Seite rot. „Weniger Effekte“ und `prefers-reduced-motion` schalten Animationen ab.

Die Tokens stehen als CSS-Variablen am Anfang von `index.html`; ändert sich das Designsystem, dort nachziehen.

## Grenzen

- „Treffer“ = stärkste Bewegung. Bei Inhalten, bei denen der Takt woanders liegt (z. B. Stillstand statt Schlag), den Anker per `--anchor`/Anker-Feld setzen.
- Die BPM-/Takt-Schätzung ist für klar rhythmische Musik gedacht (nur die ersten 90 s werden analysiert, konstantes Tempo vorausgesetzt). Halbe/doppelte BPM und 6/8 vs. 3/4 sind typische Fehlerquellen – im UI lässt sich die BPM korrigieren. Zeitgenauigkeit des Beat-Rasters: ca. ±30 ms.
- Transparenz in GIFs wird nicht erhalten. Eingabe-FPS werden auf 1–60 begrenzt, Analyse auf die ersten 1500 Frames.
- Variable GIF-Frame-Dauern werden auf ein festes Raster umgerechnet.

## Tests

```bash
python3 -m unittest test_rhythmloop
```
