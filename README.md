# RhythmLoop

Braindance-Editor für Rhythmus-Videos: GIFs/Videos auf einer **Schnitt-Zeitleiste** aneinanderreihen, mit **Übergängen, Ein-/Ausblendungen und Text** versehen, ein Lied laden – BPM, Takt, Schlag 1 und die Bass-Hits (Kicks) werden erkannt, jeder Clip läuft im Takt **oder** auf dem Bass. **Eigenes Programm-Fenster** (kein Browser), **jede Änderung wirkt sofort in der Vorschau**. Exportiert wird **ein fertiges Video**; mit **Projekten** (`.rlp`) arbeitest du später weiter.

## Download (Windows)

Unter **[Releases](../../releases)** die `RhythmLoop-win64.zip` laden, entpacken, im Ordner `RhythmLoop` die `RhythmLoop.exe` starten (den Ordner nicht aufteilen). Nichts zu installieren (Python und ffmpeg sind enthalten), alles läuft lokal. Der Ordner-Build entpackt beim Start nichts nach `%TEMP%` und startet deshalb schnell.

Windows meldet beim ersten Start evtl. „Unbekannter Herausgeber“ (SmartScreen), weil die Datei nicht signiert ist: „Weitere Informationen“ → „Trotzdem ausführen“. Prüfsumme: `RhythmLoop-win64.zip.sha256`.

## So arbeitest du

**Die Zeitleiste** hat drei Spuren: *Lied* (Waveform, Takte, Bass-Hits), *Video* (Clip-Segmente) und *Text* (Text-Segmente). Zeit wird in **Beats** gemessen, deshalb bleiben Schnitte auf dem Raster, auch wenn du die BPM änderst.

1. **Clips hinzufügen** – jeder Clip liegt danach als Segment **fest** hinten auf der Video-Spur, in der Reihenfolge, in der du ihn hinzufügst (Standardlänge 8 Beats). Mit **In Zeitleiste** legst du denselben Clip noch einmal an. **Lied laden** analysiert BPM, Takt, Schlag 1 und Bass-Hits.
2. **Segmente bearbeiten** – direkt in der Zeitleiste:
   - Segment **ziehen** = verschieben (rastet auf das Raster, stößt an den Nachbarn, ohne ihn zu überlappen)
   - **Kanten** ziehen = Länge ändern
   - **Aneinanderreihen** schließt Lücken; **Teilen** (Taste `S`, an der Abspielposition), **Duplizieren** (`Strg+D`), **Löschen** (`Entf`), **◀ ▶ Reihenfolge** tauscht mit dem Nachbarn
3. **Segment-Bereich** (rechts) für das gewählte Segment:
   - *Clip-Segment:* Start/Länge, Anpassung (*Füllen* = zuschneiden, *Einpassen* = mit Balken), **Einblenden/Ausblenden** (aus/nach Schwarz, in Beats), **Übergang** zum davor anschließenden Segment – *Überblenden, Über Schwarz, Blitz (weiß), Wischen, Schieben, Zoom* – mit Dauer in Beats, „Loop startet am Segmentanfang“
   - *Text-Segment* (eigenes Segment, darf andere überlagern): Text (mehrzeilig), Größe, Farbe, Schrift, Position (oben/Mitte/unten), dunkle Box, Einblenden (*Einblenden, Hochschieben, Schreibmaschine*), Ausblenden
4. **Clip-Rhythmus** (rechts, pro Clip aus der Bibliothek – gilt für alle seine Segmente):
   - *Ausrichten auf*: **Raster (BPM)** oder **Bass-Hits** (Treffer exakt auf den Kicks, auch bei unregelmäßigem Bass)
   - **Beats pro Loop** frei wählbar, mit **Vorschlagsliste** (zeigt je Wert: Treffer auf Beats? passt in den Takt? Tempo x…) und **Auto-Ziel** *Ausgewogen / Takt / Treffer / Tempo*; Schnellwahl ½ Takt, 1 Takt, 2 Takte, = Treffer
   - Anker-Frame, Versatz in Beats, Treffer einzeln auf Beats ziehen, Ping-Pong, Rückwärts
5. **Projekt & Ausgabe:** *Bildformat* (16:9, 9:16, 1:1, 4:5), *Auflösung*, *Bilder pro Sekunde*, Ein-/Ausblenden des **ganzen** Videos, Scan-Modus (nur Vorschau). **Takt/BPM aus** *Auto / Alle / Bass*, BPM (Tap, ½×, 2×, ±10 ms), Bass-Empfindlichkeit.
6. **Vorschau:** *Programm* = das fertige Bild an der Abspielposition (genau das, was exportiert wird); *Clips* = jeder Bibliotheks-Clip einzeln, wie er in seinem Rhythmus läuft. Leertaste = Play, ←/→ = Beat, Shift+←/→ = Takt, Pos1 = Anfang; Mausrad = zoomen, Shift+Rad = verschieben; Raster (Takt/Beat/halber Beat) mit Magnet.
7. **Projekt speichern/öffnen** (`Strg+S` / `Strg+O`, `Strg+Umschalt+S` = „Speichern unter“): speichert Lied, Clips, alle Einstellungen, **alle Segmente** (Position, Übergänge, Texte), BPM/Versatz, Format. Pfade absolut **und** relativ (verschobener Ordner wird gefunden); fehlende Dateien werden gemeldet, der Rest lädt. Titel zeigt `*` bei ungespeicherten Änderungen; beim Schließen wird gefragt. Projekte aus Version 2.x werden übernommen (Clips der Reihe nach auf der Zeitleiste).

## Was wird exportiert – und in welcher Auflösung?

**Exportiert wird die ganze Zeitleiste als EIN Video**: alle Clip-Segmente nacheinander mit ihren Übergängen und Ein-/Ausblendungen, darüber die Texte, dazu das Lied ab Schlag 1. Ohne Lied entsteht ein Video ohne Ton. Das Video endet mit dem letzten Segment (oder mit dem Liedende, wenn du „Bis Liedende“ wählst). Es wird nie eine vorhandene Datei überschrieben (`name_2.mp4`).

**Auflösung** wählst du beim Export (und vorher im Bereich *Projekt & Ausgabe*): 480p, 720p, 1080p oder 1440p, gemessen an der **kurzen Bildseite** wie bei YouTube. Zusammen mit dem Bildformat ergibt das z. B. 16:9 @ 1080p = **1920×1080**, 9:16 @ 1080p = **1080×1920**, 1:1 @ 720p = 720×720, 4:5 @ 1080p = 1080×1350. Die Größe steht im Programm-Kopf und im Export-Dialog. Quellen werden nie „schärfer“: ist ein GIF nur 160 px breit, wird es bei 1080p hochskaliert und wirkt weich – der Export-Dialog warnt dann. Bilder pro Sekunde: 24–60 (Standard 30), Format MP4 (H.264, AAC) oder GIF.

## Funktionsweise

- **Schnitt-Engine** (`compose.py`): rendert zu jedem Zeitpunkt das Bild aus Segmenten, Übergängen, Fades und Text; Vorschau und Export benutzen **dieselbe** Funktion (nur die Bildquelle unterscheidet sich: kleine Frames im Speicher bzw. Frames in Exportgröße auf der Festplatte, kein RAM-Limit bei 1080p). Übergänge liegen mittig auf dem Schnitt; weil Clips endlos loopen, hat das vordere Segment über sein Ende hinaus noch Bild und das hintere schon davor.
- **Loop-Erkennung:** Frames werden mit wachsendem Versatz verglichen; das kleinste Minimum ist die Loop-Länge. **Treffer:** Maxima der Bildänderung im zyklischen Loop.
- **Beats pro Loop (Rangliste):** je Kandidat werden *Tempo* (Dehnung gegenüber der natürlichen Loop-Dauer), *Treffer* (landen sie auf Beats?) und *Takt* (Teiler/Vielfaches der Taktlänge) bewertet; das Auto-Ziel bestimmt die Gewichtung.
- **Lied:** Spektralfluss + Kamm-Suche (80–160 BPM) → BPM/Raster; Takt (4/4, 3/4 nur bei klarem Akzent) und Schlag 1 aus den Beat-Stärken. *Auto* berechnet das Raster aus dem ganzen Spektrum **und** aus dem Bass und nimmt das, dessen Schläge besser auf den Bass-Hits liegen (verhindert, dass laute Hi-Hats das Raster um einen halben Beat verschieben).
- **Bass-Hits:** Spektralfluss 20–160 Hz, Spitzen über einer Schwelle, ≥ 0,12 s Abstand; ca. ±6 ms an synthetischen Kicks. Im Bass-Bezug laufen Clips auf einer *Bass-Zeitachse*: „Beats“ werden „Bass-Hits“.

## Kommandozeile

```bash
python rhythmloop.py analyze clip.gif
python rhythmloop.py render clip.gif -o out.mp4 --bpm 128 --beats 32 --aspect 9:16 --pingpong --fade 0.5
python rhythmloop.py bpm song.mp3
python rhythmloop.py auto song.mp3 a.gif b.mp4 -o ausgabe/
```
(Die Kommandozeile rendert weiterhin **einzelne** Clips; die Schnitt-Zeitleiste gibt es im Fenster.)

## Entwicklung

```bash
pip install numpy pillow imageio-ffmpeg     # ffmpeg im PATH oder RHYTHMLOOP_FFMPEG=<pfad>
python app.py                               # Programm starten
python -m unittest discover -p "test_*.py"  # Tests (inkl. echtem Fenster-Selbsttest, braucht Display)
python app.py --selftest ergebnis.txt       # Selbsttest des Fensters
python app.py --quit-after-start            # Startzeit messen
```

Windows-Programm bauen: `pip install pyinstaller`, `RHYTHMLOOP_FFMPEG_SRC=<ffmpeg.exe> pyinstaller rhythmloop.spec` (Ordner `dist/RhythmLoop`). GitHub Actions (`.github/workflows/rhythmloop-exe.yml`) macht das automatisch: Tests → Programm bauen → Selbsttest der fertigen EXE → ZIP + SHA256. Release: Workflow manuell mit `release_tag` starten (oder Tag `v1.x.y` pushen).

## Grenzen

- Eine Video-Spur: Segmente überlappen sich nicht (beim Ziehen werden sie am Nachbarn gestoppt). Übergänge gibt es nur zwischen **direkt aneinander anschließenden** Segmenten. Text-Segmente dürfen überlappen; die Zeitleiste zeigt bis zu drei Textzeilen.
- Es gibt kein Rückgängig (Strg+Z). Speichere öfter.
- Schriften: Fett/Normal/Monospace/Impact aus den Windows-Schriften (Segoe UI, Arial, Consolas, Impact); fehlt eine, nimmt das Programm eine Ersatzschrift.
- „Treffer“ = stärkste Bewegung. Liegt der Takt woanders, Anker-Frame manuell setzen. BPM/Takt/Bass sind für klar rhythmische Musik gedacht (erste 90 s für BPM/Takt, konstantes Tempo); halbe/doppelte BPM mit ½×/2×.
- Im Bass-Bezug werden Clips zwischen weit auseinanderliegenden Hits stark gedehnt (wirkt wie Zeitlupe); „Bass-Hits pro Loop“ erhöhen glättet das.
- Transparenz in GIFs bleibt nicht erhalten; Eingabe-FPS 1–60; Analyse der ersten 1500 Frames; Vorschau-Frames werden bei langen Clips verkleinert (150-MB-Grenze pro Clip).
- Lizenz: für den eigenen Code noch nicht festgelegt. Das Programm enthält FFmpeg (GPL, https://ffmpeg.org).
