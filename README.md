# RhythmLoop

Braindance-Editor für Rhythmus-Videos: GIFs/Videos auf einer **Schnitt-Zeitleiste** aneinanderreihen, mit **Übergängen, Ein-/Ausblendungen und Text** versehen, ein Lied laden – BPM, Takt, Schlag 1 und die Bass-Hits (Kicks) werden erkannt, jeder Clip läuft im Takt **oder** auf dem Bass. **Eigenes Programm-Fenster** (kein Browser), **jede Änderung wirkt sofort in der Vorschau**. Exportiert wird **ein fertiges Video**; mit **Projekten** (`.rlp`) arbeitest du später weiter.

## Download (Windows)

Unter **[Releases](../../releases)** die `RhythmLoop-win64.zip` laden, entpacken, im Ordner `RhythmLoop` die `RhythmLoop.exe` starten (den Ordner nicht aufteilen). Nichts zu installieren (Python und ffmpeg sind enthalten), alles läuft lokal. Der Ordner-Build entpackt beim Start nichts nach `%TEMP%` und startet deshalb schnell.

Windows meldet beim ersten Start evtl. „Unbekannter Herausgeber“ (SmartScreen), weil die Datei nicht signiert ist: „Weitere Informationen“ → „Trotzdem ausführen“. Prüfsumme: `RhythmLoop-win64.zip.sha256`.

## So arbeitest du

**Die Zeitleiste** hat: *Lied* (Waveform, Takte, Bass-Hits), bis zu **8 Video-Spuren** (Clip-Segmente; V1 = Hintergrund, höhere liegen darüber) und *Text* (Text-Segmente). Zeit wird in **Beats** gemessen, deshalb bleiben Schnitte auf dem Raster, auch wenn du die BPM änderst.

1. **Clips hinzufügen** – jeder Clip liegt danach als Segment **fest** hinten auf der Video-Spur, in der Reihenfolge, in der du ihn hinzufügst (Standardlänge 8 Beats). Die **Clip-Liste links ist die Bibliothek** aller geladenen Quellen; **×N** zeigt, wie oft ein Clip in der Zeitleiste liegt. Mit **Nochmal einsetzen** legst du denselben Clip ein weiteres Mal in die Zeitleiste (dieselbe Datei erneut hinzufügen tut das auch, es gibt keinen doppelten Listeneintrag). **Entf** löscht nur das angeklickte **Segment**; **Clip entfernen** (Liste) löscht den Clip samt allen seinen Segmenten – und fragt nach, wenn er in der Zeitleiste liegt (alles / nur das gewählte Segment / abbrechen). **Lied laden** analysiert BPM, Takt, Schlag 1 und Bass-Hits.
2. **Segmente bearbeiten** – direkt in der Zeitleiste:
   - Segment **ziehen** = verschieben; rastet auf das Raster und per **Magnet** an die Kanten anderer Segmente (und den Abspielkopf). **Über die Mitte eines Nachbarn ziehen = die Plätze tauschen**, auch an mehreren Segmenten vorbei; die übrigen rutschen auf die frei werdenden Plätze, Lücken zwischen den Plätzen bleiben erhalten. Zieht man zurück, ist alles wie vorher; das Umsortieren ist **ein** Rückgängig-Schritt. Ohne die Mitte zu überschreiten stößt das Segment am Nachbarn an (keine Überlappung).
   - **Kanten** ziehen = Länge ändern
   - **Aneinanderreihen** schließt Lücken; **Teilen** (Taste `S`, an der Abspielposition), **Duplizieren** (`Strg+D`), **Löschen** (`Entf`; `Umschalt+Entf` oder „Löschen + Lücke schließen“ lässt die folgenden Segmente nach vorn rutschen), **◀ ▶ Reihenfolge** tauscht mit dem Nachbarn
3. **Segment-Bereich** (rechts) für das gewählte Segment:
   - *Clip-Segment:* Start/Länge, Anpassung (*Füllen* = zuschneiden, *Einpassen* = mit Balken), **Einblenden/Ausblenden** (aus/nach Schwarz, in Beats), **Übergang** zum davor anschließenden Segment – *Überblenden, Über Schwarz, Blitz (weiß), Wischen, Schieben, Zoom* – mit Dauer in Beats, „Loop startet am Segmentanfang“, **Ton des Videos mitspielen** (an/aus, Lautstärke 0–200 %)
   - *Text-Segment* (eigenes Segment, darf andere überlagern): Text (mehrzeilig), Größe, Farbe, Schrift, Position (oben/Mitte/unten), dunkle Box, Einblenden (*Einblenden, Hochschieben, Schreibmaschine*), Ausblenden
4. **Clip-Rhythmus** (rechts, pro Clip aus der Bibliothek – gilt für alle seine Segmente):
   - *Ausrichten auf*: **Raster (BPM)** oder **Bass-Hits** (Treffer exakt auf den Kicks, auch bei unregelmäßigem Bass)
   - **Beats pro Loop** frei wählbar, mit **Vorschlagsliste** (zeigt je Wert: Treffer auf Beats? passt in den Takt? Tempo x…) und **Auto-Ziel** *Ausgewogen / Takt / Treffer / Tempo*; Schnellwahl ½ Takt, 1 Takt, 2 Takte, = Treffer
   - Anker-Frame, Versatz in Beats, Treffer einzeln auf Beats ziehen, Ping-Pong, Rückwärts
5. **Ton:** *Lautstärke* des Liedes (0–200 %, im Bereich *Lied*) gilt für Vorschau **und** Export. Videos mit Tonspur können pro Segment ihren Ton mitspielen (Standard: aus; GIFs haben nie Ton, der Schalter ist dann gesperrt). Vorschau und Export benutzen **dieselbe** Mischung (`compose.build_mix`), es klingt also wie exportiert. Wird die Summe zu laut, senkt ein Begrenzer nur an diesen Stellen ab (kein Verzerren, das Lied wird nicht überall leiser).
6. **Projekt & Ausgabe:** *Bildformat* (16:9, 9:16, 1:1, 4:5), *Auflösung*, *Bilder pro Sekunde*, Ein-/Ausblenden des **ganzen** Videos, Scan-Modus (nur Vorschau). **Takt/BPM aus** *Auto / Alle / Bass*, BPM (Tap, ½×, 2×, ±10 ms), Bass-Empfindlichkeit.
7. **Rückgängig / Wiederholen:** `Strg+Z` / `Strg+Y` (oder `Strg+Umschalt+Z`) und die Knöpfe oben. Jede Änderung wird **automatisch** erkannt (Segmente, Clips, Rhythmus-Einstellungen, BPM, Lautstärke, Format); eine Serie – Ziehen, Tippen, Reglerbewegen – zählt als **ein** Schritt (bis zu 200 Schritte). Nicht rückgängig zu machen: Lied laden und die Lied-Analyse; „Projekt öffnen“ beginnt einen neuen Verlauf.
8. **Vorschau:** *Programm* = das fertige Bild an der Abspielposition (genau das, was exportiert wird); *Clips* = jeder Bibliotheks-Clip einzeln, wie er in seinem Rhythmus läuft. Leertaste = Play, ←/→ = Beat, Shift+←/→ = Takt, Pos1 = Anfang; Mausrad = zoomen, Shift+Rad = verschieben; Raster (Takt/Beat/halber Beat) mit Magnet.
9. **Projekt speichern/öffnen** (`Strg+S` / `Strg+O`, `Strg+Umschalt+S` = „Speichern unter“): speichert Lied, Clips, alle Einstellungen, **alle Segmente** (Position, Übergänge, Texte), BPM/Versatz, Format. Pfade absolut **und** relativ (verschobener Ordner wird gefunden); fehlende Dateien werden gemeldet, der Rest lädt. Titel zeigt `*` bei ungespeicherten Änderungen; beim Schließen wird gefragt. Projekte aus Version 2.x werden übernommen (Clips der Reihe nach auf der Zeitleiste).

## Neu in 3.4: Effekte, Spuren, Auswahl, Schleife

- **Beat-Effekte pro Clip-Segment** (Segment-Bereich → *Beat-Effekte*, bis zu 6 je Segment): Zoom-Puls, Blitz, Wackeln, RGB-Split, Glitch, Welle, Scanlines, Neon-Glow, Neon-Kanten, **Cyber-Farben** (Schatten Navy → Lichter Cyan/Magenta/Gelb/Rot/Grün), Farbwechsel, Pixel, Strobe, Vignette, Hologramm, Invertieren, Spiegeln. Jeder Effekt hat **Stärke**, **Farbe** und einen **Auslöser**: *Dauerhaft*, *Jeder Beat*, *Jeder Takt* oder *Bass-Hit* (nach der Lied-Analyse). Wirkung = Stärke × Puls; der Puls ist am Beat/Hit am größten und klingt dann ab. Fertige **Pakete**: *Cyberpunk, Beat-Puls, Glitch-Drop, Neon-Nacht, VHS / CRT, Gelb-Alarm, Hologramm, Strobe*. Vorschau und Export rechnen dieselben Effekte.
- **Mehrere Videospuren / Bild-in-Bild:** *+ Spur* / *− Spur* (bis 8). Neue Clips landen in der **aktiven Spur** (Klick in die Spur oder auf ein Segment); Segmente lassen sich mit der Maus **zwischen Spuren ziehen**. Spuren ab V2 haben **Deckkraft, Mischmodus** (Normal, Addieren, Aufhellen, Abdunkeln), **Größe** und Position – das verkleinerte Bild lässt sich im Programmfenster **mit der Maus verschieben**. Übergänge in Spuren ab V2 sind immer Überblenden.
- **Mehrfachauswahl:** `Strg+Klick`, `Strg+Rahmen ziehen` oder `Strg+A`; die Gruppe lässt sich gemeinsam **verschieben, duplizieren** (`Strg+D`), **löschen**; im Segment-Bereich setzt du Effekt-Paket oder Übergang für alle auf einmal.
- **Auto-Schnitt** (*Auto-Schnitt …*): verteilt die gewählten Clips automatisch auf **Takte, Beats oder Bass-Hits** (jeden n-ten), der Reihe nach oder **zufällig ohne direkte Wiederholung**, optional mit Übergang und Effekt-Paket, in einem Beat-Bereich und einer Spur. Zu kurze Schnitte (< ½ Beat) werden zusammengelegt. Ein Rückgängig-Schritt.
- **Bass-Magnet** (Kästchen unter der Zeitleiste, standardmäßig aus): Segmentkanten rasten zusätzlich an Bass-Hits ein. Bewusst optional, weil Hits nie exakt auf dem Raster liegen.
- **Schleife A–B:** `Umschalt+Ziehen` in der Zeitleiste, oder Abspielposition + `I` (A) / `O` (B), `L` schaltet an/aus, *A-B = Auswahl* übernimmt die gewählten Segmente. Die Wiedergabe springt bei B zurück nach A (inkl. Ton). Wird im Projekt gespeichert.
- **Text mit der Maus** im Programmfenster verschieben (Magnet auf die Bildmitte); *Position zurücksetzen* stellt oben/Mitte/unten wieder her.
- **Dateien ins Fenster ziehen** (Windows): Videos/GIFs → Clips, Audio → Lied, `.rlp` → Projekt öffnen.
- **Automatische Sicherung:** alle 30 s (nur bei ungespeicherten Änderungen) nach `%APPDATA%\RhythmLoop\autosave.rlp`. Nach einem Absturz fragt das Programm beim nächsten Start, ob es wiederherstellen soll; Speichern und normales Beenden löschen die Sicherung.

## Neu in 3.9.4: Skalierung und Bildausschnitt im Quellen-Editor
Die Vorschau im Quellen-Editor passt sich der Fenstergröße an. Im Modus „Bild im Kasten verschieben“ lässt sich der Bildausschnitt jedes Clips ziehen, per Mausrad zoomen und zurücksetzen; er wird im Projekt gespeichert und im Video verwendet.

## Neu in 3.9.2: Bearbeitungsfenster für das Quellenverzeichnis

- *Ausgabe → Quellenverzeichnis → Seiten bearbeiten …* öffnet ein Fenster mit **Seitenauswahl** (z. B. Seite 1 mit 6 Bildern), das genau so aussieht wie im Video (die Clips laufen). Einen Clip anklicken und auf einen anderen **Platz ziehen** tauscht die beiden; auf eine **Seitenzahl** gezogen landet er am Ende dieser Seite. Dazu: *Früher/Später*, *Eine Seite zurück/weiter*, *Name / Künstler …*, *Nicht nennen*, *Clips pro Seite*, *Automatische Reihenfolge*. Die Reihenfolge wird im Projekt gespeichert und lässt sich rückgängig machen. Auch in der Web-Version.

## Neu in 3.9.1: Quellen am Liedende (verschiebbar, bewegte Bilder), übersichtlichere rechte Spalte

- **Quellenverzeichnis** beginnt jetzt automatisch am **Ende des Liedes** (nie vor dem Videoende). In der Zeitleiste ist der grüne „QUELLEN“-Block mit der Maus **verschiebbar** (rastet am Raster ein, nie vor das Videoende); *Ans Liedende setzen* stellt die Automatik wieder her. Die Vorschaubilder im Verzeichnis **laufen im Takt** weiter (Vorschau und Export).
- **Rechte Spalte:** fünf Reiter *Segment · Effekte · Spuren · Clip · Ausgabe*. Die Segment-Effekte stehen jetzt im Reiter *Effekte*, die Spur-Effekte in *Spuren*; keine lange Scroll-Liste mehr.

## Neu in 3.9: Aufgeräumtes Design, Clip-Infos, Quellenverzeichnis, e621-Suche

- **Design:** ruhigere, flache Oberfläche; die Deko-Funktionen (Farbfilter „Scan-Modus“, Eckklammern, HUD) sind weg. Rechte Spalte als Reiter *Segment · Effekte · Clip · Ausgabe*.
- **Clip-Infos:** beim Hinzufügen fragt ein Fenster nach *Name* und *Künstler/Autor* (optional Quelle/Link). *Überspringen* / *Alle überspringen* möglich, abschaltbar; später über *Name / Künstler …* änderbar. Wird im Projekt gespeichert.
- **Quellenverzeichnis:** *Ausgabe → Quellenverzeichnis* hängt am Ende des Videos Seiten an: Vorschaubild, Clip-Name und darunter „von Künstler“, standardmäßig 6 pro Seite (1–12), Sekunden pro Seite, Überschrift, optional Link und Clips ohne Künstler. Jeder Clip erscheint einmal (Reihenfolge des ersten Auftritts); pro Clip abschaltbar. Vorschau, Zeitleiste („QUELLEN“-Block) und Export zeigen dasselbe.
- **e621-Suche (Kopfzeile):** Tags, Freigabe (Standard *Nur Safe*), Dateityp, max. Dauer, Sortierung; Vorschaubilder anklicken, *Auswahl laden und einfügen* lädt in den Speicherordner und legt die Clips mit Künstler und Beitrags-Link an. Es gilt das Limit von 1 Anfrage pro Sekunde, der User-Agent ist `RhythmLoop/<Version>` (optional mit deinem e621-Benutzernamen). Login/API-Key (optional) bleiben nur im Speicher der Sitzung. Die Funktion ist nur mit Ersatz-Server getestet, nicht gegen das echte e621; beachte dessen Nutzungsregeln. Die Web-Version kann das nicht (kein Netzzugriff).

## Neu in 3.8: Hochkant/schmale Clips auf breiter Fläche (Hintergrund statt schwarzer Balken)

Bei *Anpassung* (Segment-Bereich) gibt es neben *Füllen (zuschneiden)* und *Einpassen (schwarze Balken)* vier Möglichkeiten, die freie Fläche zu füllen:

- **Einpassen + unscharfer Hintergrund:** das Bild noch einmal bildfüllend, stark weichgezeichnet und abgedunkelt dahinter (der bekannte „Blur-Hintergrund“).
- **Einpassen + gespiegelt nebeneinander:** Kopien des Bildes links und rechts (bzw. oben und unten), jede zweite gespiegelt, so dass die Ränder nahtlos aneinander anschließen.
- **Einpassen + Kacheln (wiederholt):** dieselben Kopien ohne Spiegelung.
- **Einpassen + Hintergrundfarbe:** einfarbig, mit Farbwähler.

*Hintergrund weich %* und *Hintergrund dunkler %* (0–100) regeln, wie stark der Hintergrund weichgezeichnet bzw. abgedunkelt wird (Standard 50 % / 35 %; bei 0 % sind gespiegelte Kopien scharf und hell). Das scharfe Bild in der Mitte bleibt immer unverändert. Gilt für Vorschau und Export identisch und ist in Projekt und Rückgängig enthalten. Bei gleichem Seitenverhältnis von Clip und Bild passiert nichts.

Grenzen: Der Hintergrund wird pro Frame berechnet (beim Export einmal je Loop-Frame auf der Festplatte); bei sehr hohen Auflösungen und vielen verschiedenen Segmenten mit Hintergrund dauert der Start des Exports etwas länger. Der Blur nutzt eine schnelle Näherung (verkleinern, weichzeichnen, vergrößern), kein echter Gauß-Filter über das Vollbild.

## Neu in 3.7: Clip-Editor (Frame für Frame, zuschneiden, Ankerframe finden)

*Clip bearbeiten …* (Knopf unter der Clip-Liste, Doppelklick auf einen Clip, Taste `E`, oder *Frame für Frame …* im Bereich Clip-Rhythmus) öffnet ein eigenes Fenster für **einen Clip**:

- **Frame für Frame:** Bild groß, mit ◀/▶-Schritten (±1, ±10), Schieberegler, `←`/`→` (Umschalt = 10), Springen zum **vorherigen/nächsten Treffer** (`↑`/`↓`) und **Abspielen** (nur den Loop oder den ganzen Clip, ¼×/½×/1×). Darunter eine **Balkenreihe: Änderung jedes Frames** gegenüber dem Vor-Frame, mit den erkannten **Treffern** (gelb), **Anfang/Ende** (grün), **Anker** (gelb, gestrichelt = automatisch) und der aktuellen Position. Mausrad zoomt, Klick/Ziehen wählt das Frame.
- **Ansichten:** *Normal*, *Zwiebelhaut* (Vor-Frame rötlich, Nach-Frame bläulich über dem aktuellen), *Differenz* (wo sich gegenüber dem Vor-Frame etwas bewegt) und *Vor | Jetzt | Nach* nebeneinander.
- **Zuschneiden:** Anfang und Ende des Loops frei wählen (Zahlenfelder, `I` = Anfang auf das aktuelle Frame, `O` = Ende). Treffer, Bewegung und Beats-pro-Loop-Vorschläge werden für den gewählten Bereich neu berechnet; Vorschau, Export, Clip-Ton und Projekt benutzen den Zuschnitt. *Loop automatisch* stellt die erkannte Schleife wieder her.
- **Naht:** Der Übergang vom letzten zum ersten Frame wird gezeigt (links letztes, rechts erstes) und bewertet: *nahtlos*, *leichter/deutlicher Sprung* oder *Doppelbild* (der Clip steht an der Naht kurz still). *Naht optimieren* sucht ±12 Frames um Anfang und Ende nach dem glattesten Übergang.
- **Ankerframe:** Das Anker-Frame fällt auf Beat 1 des Loops. Du setzt es mit `A` auf das aktuelle Frame, per Zahl oder per Doppelklick auf einen **Vorschlag** (die Treffer, stärkste zuerst, plus das Frame mit der größten Änderung). *Automatisch* = stärkster Treffer. Die Effekt-Auslöser „Anker-Frame“ und „Treffer des Clips“ folgen dem Anker sofort.
- Das Fenster ändert den Clip erst bei **Übernehmen** (ein Rückgängig-Schritt).

Grenzen: Der Editor liest bis zu 1500 Frames; die Bilder im Editor sind verkleinert (höchstens 640 px breit, bei langen Clips kleiner), damit der Speicher reicht. Der Export benutzt weiterhin die Originalauflösung.

## Neu in 3.6: Effekte am Clip ausrichten, Spur-Effekte, 8 Spuren

- **Auslöser am Clip:** Zusätzlich zu *Dauerhaft / Jeder Beat / Jeder Takt / Bass-Hit* gibt es **Treffer des Clips** (jeder erkannte Treffer-Frame, genau dort, wo der Clip ihn abspielt) und **Anker-Frame (1× je Loop)**. Beide folgen den Rhythmus-Einstellungen des Clips: Beats pro Loop, Anker-Frame, Versatz, „Treffer einzeln auf Beats ziehen“, Ping-Pong, Rückwärts, Loop-Start am Segmentanfang und der Bass-Bezug (dann liegen Treffer/Anker auf den Bass-Hits). Ändert man den Anker oder die Beats pro Loop, wandern die Effekte mit.
- **Versatz (Beats)** verschiebt den Puls eines Effekts (z. B. +0,25 = erst kurz nach dem Treffer), **Länge ×** streckt oder staucht ihn (0,25 … 4). Beides gilt für alle Auslöser.
- **Spur-Effekte** (Bereich *05 Spur-Effekte*): Effekte für eine **ganze Spur** oder das **Gesamtbild**. Spur 1 wirkt auf alles, was auf V1 läuft. Spuren ab V2 werden erst zu einer Ebene mit Deckkraft zusammengesetzt (mit Größe, Position und Überblendungen) und dann bearbeitet. Bewegende Effekte (Zoom, Wackeln, Welle, Glitch, Spiegeln, Pixel) bewegen dabei die Fläche mit. *Gesamtbild* liegt über allem, auch über dem Text. Treffer/Anker gelten bei Spur-Effekten für den gerade laufenden Clip der Spur (beim Gesamtbild: der oberste laufende Clip). Die Zeitleiste zeigt `FX n` an der Spur bzw. `GESAMTBILD FXn`. Rückgängig, Projekt und Export schließen sie ein.
- **Bis zu 8 Videospuren** (vorher 4).

## Updates (Windows-EXE)

*Updates* im Kopf des Fensters fragt GitHub nach dem neuesten Release; beim Start passiert das leise (höchstens alle 12 Stunden, im Update-Dialog abschaltbar). Gibt es eine neuere Version, zeigt der Dialog die Versionshinweise. *Installieren + neu starten* lädt das ZIP, **prüft die SHA256-Prüfsumme** aus dem Release (ohne passende Prüfsumme wird nichts installiert), entpackt es sicher, beendet RhythmLoop und kopiert die neuen Dateien über den Programmordner (ein unsichtbares Skript, das auf freigegebene Dateien wartet, bis zu 60 s je Datei); danach startet das Programm neu. Dateien, die du selbst in den Programmordner gelegt hast, bleiben liegen; Projekte und Einstellungen (`%APPDATA%\RhythmLoop`) liegen ohnehin außerhalb. Bei ungespeicherten Änderungen fragt das Programm vorher. Nur Verbindungen zu `github.com` / `*.githubusercontent.com` per HTTPS werden benutzt, es werden keine persönlichen Daten gesendet.

Grenzen: Der Programmordner muss beschreibbar sein (z. B. nicht unter `C:\Programme`), sonst bietet der Dialog nur die Release-Seite an. Läuft ein Virenscanner dazwischen, versucht das Skript das Kopieren bis zu zehnmal. Das Protokoll steht in `%TEMP%\rhythmloop_update.log`. Wer Version 3.4 oder älter hat, muss einmal von Hand auf 3.5 umsteigen. **Version 3.6.0 hat einen Fehler im Update-Skript** (viele Konsolenfenster mit `find`, Endlosschleife) – wer 3.6.0 hat, muss einmal von Hand auf 3.6.1 umsteigen; ab 3.6.1 funktioniert das Update im Programm. Entwickler: die Version steht in `version.py`; der Workflow bricht ein Release ab, wenn der Tag nicht zu ihr passt.

## Was wird exportiert – und in welcher Auflösung?

**Exportiert wird die ganze Zeitleiste als EIN Video**: alle Clip-Segmente nacheinander mit ihren Übergängen und Ein-/Ausblendungen, darüber die Texte, dazu das Lied ab Schlag 1 (in der eingestellten Lautstärke) und der Video-Ton der Segmente, bei denen du ihn eingeschaltet hast. Ohne Lied und ohne Video-Ton entsteht ein Video ohne Tonspur (ebenso bei GIF). Das Video endet mit dem letzten Segment (oder mit dem Liedende, wenn du „Bis Liedende“ wählst). Es wird nie eine vorhandene Datei überschrieben (`name_2.mp4`).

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

- Segmente derselben Spur überlappen sich nicht (beim Ziehen werden sie am Nachbarn gestoppt). Übergänge gibt es nur zwischen **direkt aneinander anschließenden** Segmenten derselben Spur. Text-Segmente dürfen überlappen; die Zeitleiste zeigt bis zu drei Textzeilen.
- Rückgängig deckt das Lied selbst (Datei, Analyse) nicht ab, und der Verlauf beginnt beim Öffnen eines Projekts neu. Speichere trotzdem öfter.
- **Video-Ton** läuft in **Originalgeschwindigkeit** ab Segmentanfang und wiederholt sich, wenn das Segment länger ist als der Clip. Er folgt **nicht** dem Rhythmus-Tempo des Bildes (das Bild wird gedehnt/gestaucht, der Ton nicht) und wird bei Übergängen nicht überblendet; Ein-/Ausblenden des Segments wirkt auch auf seinen Ton. Er startet immer am Anfang des Loop-Bereichs der Quelle.
- Die Ton-Vorschau (Windows, `winsound`) kann die Lautstärke im laufenden Ton nicht ändern. Ändert sich während der Wiedergabe etwas an der Mischung (Lautstärke, Video-Ton, Segmente, BPM), baut das Programm sie nach 0,15 s ohne weitere Änderung neu und setzt den Ton an der aktuellen Stelle neu an – ohne Pause/Play, aber mit einem **kurzen Aussetzer**. Das Neuansetzen wird so kurz wie möglich gehalten (neue Datei wird geschrieben, während der alte Ton noch läuft) und die Vorbereitungszeit ausgeglichen, damit Bild und Ton nicht auseinanderlaufen. Die Länge des Aussetzers hängt vom Rechner und von der Liedlänge ab; ich konnte sie unter Windows nicht messen.
- **Effekte kosten Rechenzeit:** besonders *Neon-Glow*, *Hologramm* und *Neon-Kanten* bei 1080p und mehr (grob 0,1–0,15 s pro Bild auf einem normalen Rechner, im Export entsprechend länger). Die Vorschau rechnet in kleiner Auflösung und bleibt flüssig; bei vielen gleichzeitigen Effekten kann sie ruckeln – der Export ist davon unabhängig exakt.
- Drag & Drop funktioniert über die Windows-Nachricht `WM_DROPFILES`; läuft das Programm als Administrator, blockiert Windows das Ablegen aus dem normalen Explorer (bekannte Windows-Einschränkung).
- Schriften: Fett/Normal/Monospace/Impact aus den Windows-Schriften (Segoe UI, Arial, Consolas, Impact); fehlt eine, nimmt das Programm eine Ersatzschrift.
- „Treffer“ = stärkste Bewegung. Liegt der Takt woanders, Anker-Frame manuell setzen. BPM/Takt/Bass sind für klar rhythmische Musik gedacht (erste 90 s für BPM/Takt, konstantes Tempo); halbe/doppelte BPM mit ½×/2×.
- Im Bass-Bezug werden Clips zwischen weit auseinanderliegenden Hits stark gedehnt (wirkt wie Zeitlupe); „Bass-Hits pro Loop“ erhöhen glättet das.
- Transparenz in GIFs bleibt nicht erhalten; Eingabe-FPS 1–60; Analyse der ersten 1500 Frames; Vorschau-Frames werden bei langen Clips verkleinert (150-MB-Grenze pro Clip).
- Lizenz: für den eigenen Code noch nicht festgelegt. Das Programm enthält FFmpeg (GPL, https://ffmpeg.org).
