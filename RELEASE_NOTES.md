Windows-EXE (64 Bit): ZIP entpacken, `RhythmLoop.exe` starten. SHA256 siehe `.sha256`-Datei. Wer 3.6.1 oder neuer hat: *Updates* im Kopf des Fensters.

**3.9.6 - Quellen-Editor: Rückgängig und Wiederaufnehmen**
- Im Bearbeitungsfenster gibt es „Rückgängig“ / „Wiederholen“ (auch Strg+Z / Strg+Y) und „Entfernte wieder aufnehmen“ für Clips, die mit „Nicht nennen“ aus dem Abspann genommen wurden. Auch in der Web-Version.

**3.9.5 - Schärfere Vorschau**
- Clips wirkten in der Vorschau teils verpixelt, weil Bilder beim Anpassen ohne Glättung (Punktabtastung) skaliert wurden. Skalierung jetzt glatt (Zuschneiden, Einpassen, Bild-in-Bild, Quellenverzeichnis). Der Export war bereits in Ausgabegröße von ffmpeg skaliert; nur Overlays profitieren dort ebenfalls.

**Neu in 3.9.4 - Bearbeitungsfenster skaliert richtig, Bild im Kasten verschieben**
- Das Fenster „Quellenverzeichnis bearbeiten“ richtet die Vorschau oben aus und passt sie beim Vergrößern/Maximieren an den freien Platz an (vorher saß sie bei großen Fenstern unten links).
- Neuer Modus „Ziehen: Bild im Kasten verschieben“; Mausrad vergrößert das Bild im Kasten, „Bildausschnitt zurücksetzen“ stellt die Mitte wieder her. Der Ausschnitt wirkt auch im fertigen Video und wird im Projekt gespeichert (Web-Version ebenso).

**3.9.3 - Fehlerbehebung e621-Suche**
- Die Suche stürzt bei unerwartet geformten Antworten der Schnittstelle (z. B. eine Liste statt eines Objekts) nicht mehr mit „list object has no attribute get“ ab; einzelne kaputte Treffer werden übersprungen. Fehlermeldungen nennen jetzt die Stelle im Programm.

**Neu in 3.9.2 - Bearbeitungsfenster für das Quellenverzeichnis**
- Neues Fenster mit Seitenauswahl: Clips per Maus auf andere Plätze oder andere Seiten ziehen, Namen ändern, Clips ausnehmen, Clips pro Seite einstellen. Reihenfolge wird im Projekt gespeichert.

**Neu in 3.9.1 - Quellen am Liedende, verschiebbar, bewegte Bilder; rechte Spalte aufgeteilt**
- Das Quellenverzeichnis beginnt automatisch am Ende des Liedes und lässt sich in der Zeitleiste verschieben; die Vorschaubilder laufen im Takt.
- Rechte Spalte in fünf Reiter geteilt (Segment, Effekte, Spuren, Clip, Ausgabe) statt einer langen Liste.

**Neu in 3.9 - Design, Clip-Infos, Quellenverzeichnis, e621-Suche**
- Aufgeräumte, flache Oberfläche ohne Deko-Funktionen (Farbfilter/Scan-Modus entfernt); rechte Spalte mit Reitern.
- Beim Hinzufügen eines Clips fragt ein Fenster nach Name und Künstler (abschaltbar, überspringbar).
- Optionales **Quellenverzeichnis** am Videoende: Vorschaubild, Name, „von Künstler“, ca. 6 pro Seite.
- **e621-Suche** im Programm (Standard: nur Safe): Treffer anklicken, laden, direkt mit Künstler und Link einfügen.

**Neu in 3.8 - Hochkant/schmale Clips ohne schwarze Balken**
- Bei *Anpassung* neu: **Einpassen + unscharfer Hintergrund**, **gespiegelt nebeneinander**, **Kacheln (wiederholt)** und **Hintergrundfarbe**.
- *Hintergrund weich %* und *Hintergrund dunkler %* regeln den Look; das scharfe Bild in der Mitte bleibt unverändert.
- Vorschau und Export sehen gleich aus; Projekt und Rückgängig schließen es ein.
