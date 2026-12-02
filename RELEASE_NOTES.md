Windows-EXE (64 Bit): ZIP entpacken, `RhythmLoop.exe` starten. SHA256 siehe `.sha256`-Datei.

**3.6.1 - Fehlerbehebung Update-Funktion**
- In 3.6.0 öffnete das Update viele Konsolenfenster (`find "…"`) und lief in eine Endlosschleife. Ursache: das Update-Skript wurde mit sich widersprechenden Windows-Optionen gestartet (jedes Hilfsprogramm bekam ein eigenes sichtbares Fenster) und wartete per `tasklist`/`find` auf das Ende des Programms.
- Jetzt läuft das Skript unsichtbar, wartet nicht mehr auf eine Prozess-Nummer, sondern kopiert mit Wiederholungen, sobald die Dateien frei sind, und das Programm beendet sich beim Update hart (keine hängenden Hintergrund-Threads).
- **Wer 3.6.0 hat, muss einmal von Hand umsteigen** (ZIP laden, entpacken). Ab 3.6.1 funktioniert „Updates“ im Programm.

**Neu in 3.6** (unverändert): Effekte am Clip ausrichten (Treffer des Clips, Anker-Frame, Versatz, Länge), Spur-Effekte und Gesamtbild-Effekte, bis zu 8 Videospuren.
