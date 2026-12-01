# RhythmLoop

Braindance-Editor für Rhythmus-Videos: GIFs/Videos einlegen, ein Lied laden – BPM, Takt, Schlag 1 und die Bass-Hits (Kicks) werden erkannt, jeder Clip wird auf Takt **oder Bass** gelegt. **Eigenes Programm-Fenster** (kein Browser), **jede Änderung wirkt sofort in der Vorschau**. Erst „Exportieren“ schreibt Videos; mit **Projekten** (`.rlp`) arbeitest du später weiter.

## Download (Windows)

Unter **[Releases](../../releases)** die `RhythmLoop-win64.zip` laden, entpacken, im Ordner `RhythmLoop` die `RhythmLoop.exe` starten (den Ordner nicht aufteilen). Nichts zu installieren (Python und ffmpeg sind enthalten), alles läuft lokal.

Der Ordner-Build entpackt beim Start nichts nach `%TEMP%` und startet deshalb schnell (die frühere Einzeldatei-Version entpackte bei jedem Start ~100 MB, unter Windows mit Virenscan sehr langsam).

Windows meldet beim ersten Start evtl. „Unbekannter Herausgeber“ (SmartScreen), weil die Datei nicht signiert ist: „Weitere Informationen“ → „Trotzdem ausführen“. Prüfsumme: `RhythmLoop-win64.zip.sha256`.

## Bedienung

1. **Clips hinzufügen** (GIF/Video, mehrere) und **Lied laden**. BPM, Takt, Schlag 1 und die Zahl der Bass-Hits erscheinen links; die Timeline zeigt Waveform, Takte und die Bass-Hits (grüne Striche).
2. Clip wählen (Liste, Vorschau oder Timeline-Spur) und **einzeln bearbeiten**, alles live:
   - **Ausrichten auf:** *Raster (BPM)* – Treffer liegen auf den Beats; oder *Bass-Hits* – Treffer liegen auf den echten Kicks des Liedes (auch bei unregelmäßigem/synkopiertem Bass).
   - **Beats pro Loop** (bzw. Bass-Hits pro Loop): frei wählbar, mit **Vorschlagsliste** – für jeden Wert siehst du, ob die Treffer auf Beats liegen, ob der Loop in den Takt passt (oder nach wie vielen Takten er wieder auf der „1“ beginnt) und mit welchem Tempo der Clip läuft (x1.00 = natürlich, x0.7 = deutlich langsamer).
   - **Auto-Ziel:** *Ausgewogen*, *Takt* (nur taktpassende Werte), *Treffer* (jeder Treffer auf einen Beat) oder *Tempo* (kleinste Dehnung). Die Automatik folgt BPM-Änderungen. Schnellwahl: ½ Takt, 1 Takt, 2 Takte, = Treffer.
   - Anker-Frame, Versatz in Beats, Treffer einzeln auf Beats ziehen, Ping-Pong, Rückwärts.
3. Global: BPM (Tap, ½×, 2×, Versatz ±10 ms), **Takt/BPM aus** *Auto* / *Alle* / *Bass*, Bass-Empfindlichkeit, Seitenverhältnis (Original, 16:9, 9:16, 1:1, 4:5; zuschneiden oder mit Balken), Ein-/Ausblenden, Scan-Modus (nur Vorschau).
4. **Timeline:** Klick/Ziehen = scrubben, Mausrad = zoomen, Shift+Rad = verschieben, Raster (Takt/Beat/halber Beat) mit Magnet. Leertaste = Play, Pfeiltasten = Beat, Shift+Pfeil = Takt, Pos1 = Anfang.
5. **Projekt:** *Speichern* (Strg+S, „Speichern unter“ mit Strg+Umschalt+S) und *Projekt öffnen* (Strg+O). Gespeichert wird alles: Lied, Clips, alle Einstellungen pro Clip, BPM/Versatz, Format. Pfade werden absolut **und** relativ gespeichert – ein verschobener Ordner wird wiedergefunden; fehlende Dateien werden gemeldet, der Rest lädt trotzdem. Der Titel zeigt `*` bei ungespeicherten Änderungen; beim Schließen wird nachgefragt. Die Projektdatei enthält nur Pfade und Einstellungen, keine Mediendaten.
6. **Exportieren …** schreibt MP4 (mit Lied ab Schlag 1) oder GIF pro Clip in einen Ordner.

Ton-Wiedergabe in der Vorschau gibt es unter Windows (`winsound`); ohne Audiogerät läuft die Vorschau still weiter.

## Funktionsweise

- **Loop-Erkennung:** Frames werden mit wachsendem Versatz verglichen; das kleinste Minimum ist die Loop-Länge. Ein einzelner Durchlauf zählt als ganzer Clip, die Konfidenz zeigt, wie nahtlos Ende → Anfang ist.
- **Treffer:** Maxima der Bildänderung im zyklischen Loop. Gleichmäßig verteilte Treffer ⇒ „n Beats pro Loop“.
- **Beats pro Loop (Rangliste):** je Kandidat werden *Tempo* (|log2| der Dehnung gegenüber der natürlichen Loop-Dauer), *Treffer* (landen sie auf Beats?) und *Takt* (Teiler/Vielfaches der Taktlänge) bewertet; das Auto-Ziel bestimmt die Gewichtung. Bei einem Clip mit 6 gleichmäßigen Treffern ergibt „Ausgewogen“ daher 6 Beats (nicht auf 8 gerundet).
- **Lied:** Spektralfluss + Kamm-Suche (80–160 BPM) → BPM und Raster; Takt (4/4, 3/4 nur bei klarem Akzent) und Schlag 1 aus den Beat-Stärken. *Auto* berechnet das Raster aus dem ganzen Spektrum **und** aus dem Bassbereich und nimmt das, dessen Schläge besser auf den Bass-Hits liegen – so rastet das Raster nicht auf laute Hi-Hats auf den Zwischenschlägen ein.
- **Bass-Hits:** Spektralfluss im Bereich 20–160 Hz, Spitzen über einer Schwelle (Empfindlichkeit einstellbar), mindestens 0,12 s Abstand. Zeitgenauigkeit ca. ±6 ms an synthetischen Kicks. Im Bass-Bezug laufen die Clips auf einer *Bass-Zeitachse*: aus „Beats“ werden „Bass-Hits“, und jeder Treffer des Clips landet exakt auf einem Hit.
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
python app.py --quit-after-start            # Startzeit messen (Fenster aufbauen und beenden)
```

Windows-Programm bauen: `pip install pyinstaller`, `RHYTHMLOOP_FFMPEG_SRC=<ffmpeg.exe> pyinstaller rhythmloop.spec` (Ordner `dist/RhythmLoop`). GitHub Actions (`.github/workflows/rhythmloop-exe.yml`) macht das automatisch: Tests → Programm bauen → Selbsttest der fertigen EXE → ZIP + SHA256. Release: Tag `v1.x.y` pushen oder den Workflow manuell mit `release_tag` starten.

## Grenzen

- „Treffer“ = stärkste Bewegung. Liegt der Takt woanders (z. B. Stillstand statt Schlag), Anker-Frame manuell setzen.
- BPM/Takt/Bass-Erkennung ist für klar rhythmische Musik gedacht (erste 90 s für BPM/Takt, konstantes Tempo). Halbe/doppelte BPM: ½×/2×. Bass-Hits wurden an synthetischen Kicks geprüft; bei echter Musik (Sub-Bass-Linien, Sidechain, 808-Glides) hilft die Empfindlichkeit.
- Im Bass-Bezug werden Clips zwischen unregelmäßigen Hits gedehnt/gestaucht; sehr große Abstände wirken wie Zeitlupe. „Bass-Hits pro Loop“ erhöhen, um das zu glätten.
- Transparenz in GIFs bleibt nicht erhalten; Eingabe-FPS 1–60; Analyse der ersten 1500 Frames; Vorschau-Frames werden bei langen Clips verkleinert (150-MB-Grenze pro Clip).
- Lizenz: für den eigenen Code noch nicht festgelegt. Das Programm enthält FFmpeg (GPL, https://ffmpeg.org).
