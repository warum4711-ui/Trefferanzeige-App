# Trefferanzeige – Mehrstand-Anlage mit Zentrale

Es laufen bis zu 6 Stände gleichzeitig (oder mehr). Ein **Kampfrichter** sieht und bedient alle Stände von einem Tablet oder Touch-Display.

```
                    ┌──────────────── WLAN-Router / Access Point ────────────────┐
                    │   (ein gemeinsames Netz, z. B. „Trefferanzeige“)          │
                    └──┬────────┬────────┬────────┬────────┬────────┬────────┬──┘
                       │LAN     │LAN     │LAN     │LAN     │LAN     │LAN     │ LAN/WLAN
                   Stand-Pi 1  Pi 2     Pi 3     Pi 4     Pi 5     Pi 6    ZENTRALE (Pi 4/5 oder PC)
                   Kamera      Kamera   Kamera   Kamera   Kamera   Kamera  Datenbank, Ablauf
                                                                              ▲
                                     Kampfrichter-Tablet (WLAN) ──────────────┘
                                     optional: Standanzeige je Stand (Tablet/Monitor)
```

## Bestandteile

| Gerät | Programm | Aufgabe |
|---|---|---|
| **Stand-Pi** (je Stand 1×) | `stand_dienst.py` | Kamera, Scheibe erkennen, Löcher finden, werten. Keine Bedienung. |
| **Zentrale** (1×) | `zentrale.py` | steuert alle Stände, eine Datenbank für alle Ergebnisse, Touch-Oberfläche |
| **Kampfrichter-Tablet** | Browser | Übersicht aller 6 Scheiben, Stand wählen, START, Korrektur, Ergebnisse |
| **Standanzeige** (optional) | Browser | zeigt einem Schützen nur seinen Stand, ohne Bedienknöpfe |

Die Zentrale kann ein eigener Pi 4/5 sein, ein Vereins-PC (Python unter Windows oder Linux) oder einer der Stand-Pis. Im letzten Fall startest du dort `zentrale.py --lokal 1` und lässt `stand_dienst.py` weg.

## Netzwerk

- **Ein gemeinsames Netz für alle Geräte.** Es reicht ein einfacher WLAN-Router (z. B. ein älterer Router aus dem Verein), Internet ist nicht nötig.
- **Stand-Pis möglichst per LAN-Kabel** anschließen. Das ist am zuverlässigsten, und im Keller ist WLAN oft schwach. Dazu kommt ein Switch, falls der Router zu wenige LAN-Anschlüsse hat.
- Tablets und Standanzeigen gehen per WLAN.
- **Namen statt IP-Adressen:** Jeder Stand-Pi bekommt mit `sudo raspi-config` → *System Options → Hostname* den Namen `stand1` … `stand6`. Die Zentrale erreicht ihn dann unter `http://stand1.local:8081`. Diese Adressen sind schon voreingestellt.
  Funktioniert `.local` im Netz nicht, im Router feste IP-Adressen vergeben und unter **Einstellungen → Stände im Netzwerk** eintragen.

## Installation

Auf **jedem Pi** (Raspberry Pi OS Bookworm 64 bit):
```bash
sudo apt update
sudo apt install -y python3-opencv python3-picamera2 python3-numpy python3-flask \
                    python3-openpyxl python3-xlrd
unzip trefferanzeige.zip -d ~/
```

**Stand-Pi:**
```bash
cd ~/trefferanzeige
python3 stand_dienst.py                  # Test; Kamera hochkant: --drehen 90
sudo cp stand.service /etc/systemd/system/ && sudo systemctl enable --now stand    # Autostart
```

**Zentrale:**
```bash
cd ~/trefferanzeige
python3 zentrale.py                      # Test
sudo cp zentrale.service /etc/systemd/system/ && sudo systemctl enable --now zentrale   # Autostart
```
Hat die Zentrale ein eigenes Touch-Display, startest du sie stattdessen mit `./start.sh`. Das öffnet den Browser im Vollbild.
Weicht der Benutzer von `pi` ab, in den `.service`-Dateien Benutzer und Pfad anpassen.

**Tablet / Browser:** `http://<Adresse der Zentrale>:8080`, z. B. `http://zentrale.local:8080`
**Standanzeige für Stand 3:** `http://zentrale.local:8080/?anzeige=3`

## Ablauf im Match (Kampfrichter)

1. **Schützen → Compsign-Import:** Abgemeldete werden übersprungen, die Squads werden übernommen.
2. **Übersicht → „Stände belegen“:**
   - Bewerb, Disziplin (z. B. *Vollprogramm*) und Squad wählen.
   - Die Schützen des Squads werden den Ständen 1–6 vorgeschlagen. Jeder Stand lässt sich einzeln ändern oder freilassen.
   - „Belegen“ drücken.
3. **„▶ START alle bereiten“** startet die nächste Serie auf allen Ständen gleichzeitig. Ein einzelner Stand startet mit START in seiner Ansicht.
   Beim START wird die Scheibe neu erkannt. Abgeklebte oder alte Löcher zählen nicht.
4. **Übersicht:**
   - Jede Karte zeigt die Scheibe, Name, Abschnitt (z. B. *„2. Serie – 20 Sekunden“*), die Schusswerte, die Serie und die Gesamtsumme.
   - Grüner Rahmen: Serie läuft. Gelber Rahmen: Korrektur fällig.
5. **Stand antippen** öffnet die große Ansicht. Mit den Knöpfen **1 2 3 4 5 6** oben wechselst du direkt zwischen den Ständen.
6. **Korrektur:**
   - Treffer antippen, dann einen Wert wählen oder löschen.
   - Tippst du bei gewähltem Treffer auf eine andere Stelle im Bild, wird der Treffer verschoben.
   - Ein Tipp ins Leere setzt einen fehlenden Treffer, z. B. bei Loch in Loch.
   - Dann **„Serie bestätigen“**.
   - Die Serie wechselt automatisch in die Korrektur, sobald alle 5 Schüsse erkannt sind. Fehlt ein Schuss, z. B. bei Loch in Loch, drückst du „Serie beenden“.
7. Nach dem letzten Abschnitt steht das Ergebnis da. Dann **„Nächster Schütze“** oder **„Stand freigeben“**.
8. **Ergebnisse:**
   - Rangliste nach Bewerb, Disziplin und Klasse. Laufende Durchgänge sind als *vorläufig* markiert.
   - Zu jeder Serie gibt es ein Bild, die Liste lässt sich als CSV exportieren.

**Zeit:** Das Programm stoppt keine Zeit. Es zeigt nur an, welcher Abschnitt dran ist, z. B. *„2. Serie – 20 Sekunden“*. Das Kommando gibt die Standaufsicht.

### Vorbelegte Disziplinen (25 m Präzision)
- **Halbprogramm:** Probe 5 Schuss (150 s) · 1.–3. Serie je 5 Schuss in 150 s · Probe 5 Schuss (20 s) · 1.–3. Serie je 5 Schuss in 20 s
- **Vollprogramm:** Probe 5 Schuss (150 s) · 1.–6. Serie je 5 Schuss in 150 s · Probe 5 Schuss (20 s) · 1.–6. Serie je 5 Schuss in 20 s
- **PPC 1500 / PP1:** nur ein Beispiel. Die echten Matches unter **Disziplinen** anlegen (Abschnitt, Schuss, Zeit-Anzeige, Info).

## Training
Einen freien Stand in der Übersicht antippen, dann Bewerb und **Training** wählen. Die Scheibe wird mit allen Treffern angezeigt.
„Neue Scheibe“ speichert die Scheibe, wenn ein Schütze gewählt ist.

## Einstellungen
- **Kaliber** und **Empfindlichkeit** gelten für alle Stände und werden automatisch an jeden Stand geschickt.
- **Bildschirmtastatur** gilt nur für das jeweilige Gerät. Am Tablet „aus“ wählen, dann erscheint die Tablet-Tastatur.
- **Stände im Netzwerk:** Nummer und Adresse jedes Stand-Pi, mit Anzeige „erreichbar“ oder „nicht erreichbar“.
- **Fokus-Hilfe** für einen gewählten Stand.
- **Zonen einlernen PPC/PP1:**
  - Auf einem Stand eine frische Scheibe aufhängen, Werte von außen nach innen antippen und speichern.
  - Dann **„An alle Stände verteilen“**. Die Zonen gelten für alle Stände, weil das Bild auf ein festes mm-Raster entzerrt wird.
  - **Vorher** in `trefferanzeige.py` die Größe der Silhouette (Breite × Höhe in mm) bei `"ppc"`/`"pp1"` eintragen. Die eingetragenen Werte sind Platzhalter.

## Ausfallsicherheit
- Fällt ein Stand-Pi aus oder hat er kein Netz, zeigt die Übersicht *„nicht erreichbar“*. Die anderen Stände laufen weiter. Kommt er zurück, verbindet sich die Zentrale von selbst.
- Alle Ergebnisse liegen nur in der Zentrale: `daten/ergebnisse.db`, dazu `daten/bilder/` mit einem Bild je Serie.
  Den Ordner `daten/` regelmäßig auf einen USB-Stick sichern.

## Dateien
| Datei | Inhalt |
|---|---|
| `zentrale.py` | Zentrale: Ablauf je Stand, Datenbank, Compsign-Import, Oberfläche |
| `stand_dienst.py` | Stand-Pi: Kamera + Auswertung als Netzwerkdienst (Port 8081) |
| `stand.py`, `trefferanzeige.py` | Bildverarbeitung (Scheibe, Löcher, Wertung) |
| `static/index.html` | Touch-Oberfläche |
| `start.sh`, `zentrale.service`, `stand.service` | Start und Autostart |

## Getestet und Grenzen
- Getestet mit **6 simulierten Ständen** und deiner Compsign-Liste: Squad auf 6 Stände belegt, START für alle, 3 Serien auf allen Ständen. Alle 90 Schüsse wurden erkannt. Dazu Korrektur, Standanzeige und Rangliste.
- Ein Test mit echten Kameras im Keller steht noch aus.
- Loch in Loch ist optisch nicht erkennbar. Solche Treffer in der Korrektur von Hand setzen.
- Das System ist eine Wertungshilfe für den Verein, keine zugelassene Wettkampfanlage.
