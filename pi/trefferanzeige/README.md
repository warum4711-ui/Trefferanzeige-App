# Trefferanzeige – Systemübersicht und Ausbau auf mehrere Stände

Stand 27.11.2026. Die ausführliche Anleitung für den Aufbau mit **einem Stand** (Pi = Stand + Zentrale), die Bedienung und die Fire-Tablet-App steht in „Trefferanzeige – Aufbau, Installation und Bedienung“. Dieses Dokument beschreibt den Ausbau auf bis zu 6 Stände.

Es laufen bis zu 6 Stände gleichzeitig (oder mehr). Ein **Kampfrichter** sieht und bedient alle Stände von einem Fire-Tablet (App **Trefferanzeige**) oder einem Browser.

```
                    ┌──────────────── WLAN-Router / Access Point ────────────────┐
                    │   (ein gemeinsames Netz für alle Geräte)                  │
                    └──┬────────┬────────┬────────┬────────┬────────┬────────┬──┘
                       │LAN     │LAN     │LAN     │LAN     │LAN     │LAN     │ LAN/WLAN
                   Stand-Pi 1  Pi 2     Pi 3     Pi 4     Pi 5     Pi 6    ZENTRALE
                   Kamera      Kamera   Kamera   Kamera   Kamera   Kamera  Datenbank, Ablauf
                                                                              ▲
                                     Kampfrichter-Tablet (WLAN) ──────────────┘
                                     optional: Standanzeige je Stand (Tablet/Monitor)
```

## Bestandteile

| Gerät | Programm | Aufgabe |
|---|---|---|
| **Stand-Pi** (je Stand 1×, Pi 5 + HQ-Kamera + 100-mm-Objektiv) | `stand_dienst.py` | Kamera, Scheibe erkennen, Löcher finden, werten. Keine Bedienung. |
| **Zentrale** (1×) | `zentrale.py` | steuert alle Stände, eine Datenbank für alle Ergebnisse, Oberfläche, Programm-Update |
| **Kampfrichter-Tablet** | App „Trefferanzeige“ oder Browser | Übersicht aller Scheiben, Stand wählen, START, Korrektur, Ergebnisse |
| **Standanzeige** (optional) | Browser | zeigt einem Schützen nur seinen Stand, ohne Bedienknöpfe |

Die Zentrale kann ein eigener Pi 5 sein, ein Vereins-PC (Python unter Windows oder Linux) oder einer der Stand-Pis. Im letzten Fall startest du dort `zentrale.py --lokal 1` und lässt `stand_dienst.py` weg – so läuft der heutige Aufbau mit einem Stand.

## Netzwerk

- **Ein gemeinsames Netz für alle Geräte**, ohne Client-Isolation (kein Gäste-WLAN). Internet ist für den Betrieb nicht nötig, nur für Installation und Updates aus dem Internet.
- **Stand-Pis möglichst per LAN-Kabel** anschließen. Das ist am zuverlässigsten, und im Keller ist WLAN oft schwach. Dazu kommt ein Switch, falls der Router zu wenige LAN-Anschlüsse hat.
- Tablets und Standanzeigen gehen per WLAN.
- **Namen:** Jeder Stand-Pi bekommt beim Beschreiben der Speicherkarte im Raspberry Pi Imager den Hostnamen `stand1` … `stand6`. Die Zentrale erreicht ihn dann unter `http://stand1.local:8081`; diese Adressen sind voreingestellt.
  Funktioniert `.local` im Netz nicht, im Router feste IP-Adressen vergeben und unter **Einstellungen → Stände im Netzwerk** eintragen.
- Netzwerk eines Pi ändern: siehe Anleitung, Anhang B.

## Installation

Jede Speicherkarte wie in der Anleitung (Teil 1, Schritt 2) mit dem Raspberry Pi Imager vorbereiten: Raspberry Pi OS (64-bit), eigener Hostname, SSH an. Dann per SSH (Laptop oder ConnectBot am Tablet) auf **jedem Pi**:

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y python3-opencv python3-picamera2 python3-numpy python3-flask \
                    python3-openpyxl python3-xlrd python3-gpiozero python3-lgpio unzip
wget -O ~/trefferanzeige.zip https://github.com/warum4711-ui/Trefferanzeige-App/releases/latest/download/trefferanzeige.zip
cd ~ && unzip -o trefferanzeige.zip
```

**Stand-Pi:**
```bash
cd ~/trefferanzeige
python3 stand_dienst.py                  # Test (volle Auflösung); Kamera hochkant: --drehen 90
sudo cp stand.service /etc/systemd/system/ && sudo systemctl enable --now stand    # Autostart
```

**Zentrale (eigenes Gerät):**
```bash
cd ~/trefferanzeige
python3 zentrale.py                      # Test
sudo cp zentrale.service /etc/systemd/system/ && sudo systemctl enable --now zentrale   # Autostart
```

**Zentrale auf Stand-Pi 1 (wie heute):** `trefferanzeige.service` (startet `zentrale.py --lokal 1`), siehe Anleitung Teil 1, Schritt 5.

Hat die Zentrale ein eigenes Touch-Display, startest du sie stattdessen mit `./start.sh`. Das öffnet den Browser im Vollbild.
Weicht der Benutzer von `pi` ab, in den `.service`-Dateien Benutzer und Pfad anpassen.

**Tablet:** App „Trefferanzeige“ mit der Adresse der Zentrale, oder im Browser `http://<Adresse der Zentrale>:8080`.
**Standanzeige für Stand 3:** `http://<Adresse der Zentrale>:8080/?anzeige=3`

## Updates

- **Zentrale:** in der App unter **Einstellungen → Programm** (🌐 Neueste Version laden oder ⬆ Aus Datei). Voraussetzung: Autostart als Dienst.
- **Stand-Pis** werden davon nicht erfasst. Auf jedem Stand-Pi per SSH:
  ```bash
  wget -O ~/trefferanzeige.zip https://github.com/warum4711-ui/Trefferanzeige-App/releases/latest/download/trefferanzeige.zip
  cd ~ && unzip -o trefferanzeige.zip && sudo systemctl restart stand
  ```
- **App:** neue `Trefferanzeige.apk` von der Release-Seite über die alte installieren.

Die Downloads werden bei jeder Programmänderung automatisch auf GitHub gebaut: `github.com/warum4711-ui/Trefferanzeige-App/releases`.

## Ablauf im Match (Kampfrichter)

1. **Schützen → Compsign-Import:** Abgemeldete werden übersprungen, die Squads werden übernommen.
2. **Übersicht → „Stände belegen“:**
   - Bewerb, Disziplin (z. B. *Vollprogramm*) und Squad wählen, darunter das Kaliber (Vorgabe für alle und pro Stand).
   - Die Schützen des Squads werden den Ständen 1–6 vorgeschlagen. Jeder Stand lässt sich einzeln ändern oder freilassen.
   - „Belegen“ drücken.
3. **„▶ START alle bereiten“** startet die nächste Serie auf allen Ständen gleichzeitig. Ein einzelner Stand startet mit START in seiner Ansicht.
   Beim START wird die Scheibe neu erkannt. Abgeklebte oder alte Löcher zählen nicht.
4. **Übersicht:**
   - Jede Karte zeigt die Scheibe, Name, Abschnitt (z. B. *„2. Serie – 20 Sekunden“*), die Schusswerte, die Serie und die Gesamtsumme.
   - Grüner Rahmen: Serie läuft. Gelber Rahmen: Korrektur fällig. „Kamera-Fehler“: Kamera dieses Stands prüfen.
5. **Stand antippen** öffnet die große Ansicht. Mit den Knöpfen **1 2 3 4 5 6** oben wechselst du direkt zwischen den Ständen.
6. **Korrektur:**
   - Treffer antippen, dann einen Wert wählen oder löschen.
   - Tippst du bei gewähltem Treffer auf eine andere Stelle im Bild, wird der Treffer verschoben.
   - Ein Tipp ins Leere setzt einen fehlenden Treffer, z. B. bei Loch in Loch.
   - Dann **„Serie bestätigen“**.
   - Die Serie wechselt automatisch in die Korrektur, sobald alle Schüsse erkannt sind. Fehlt ein Schuss, z. B. bei Loch in Loch, drückst du „Serie beenden“.
7. Nach dem letzten Abschnitt steht das Ergebnis da. Dann **„Nächster Schütze“** oder **„Stand freigeben“**.
8. **Ergebnisse:**
   - Rangliste nach Bewerb, Disziplin und Klasse. Laufende Durchgänge sind als *vorläufig* markiert.
   - Zu jeder Serie gibt es ein Bild, die Liste lässt sich als CSV exportieren, **💾 Alle Daten sichern** lädt den ganzen Datenordner als Zip.

**Zeit:** Das Programm stoppt keine Zeit. Es zeigt nur an, welcher Abschnitt dran ist, z. B. *„2. Serie – 20 Sekunden“*. Das Kommando gibt die Standaufsicht.

### Vorbelegte Disziplinen (25 m Präzision)
- **Halbprogramm:** Probe 5 Schuss (150 s) · 1.–3. Serie je 5 Schuss in 150 s · Probe 5 Schuss (20 s) · 1.–3. Serie je 5 Schuss in 20 s
- **Vollprogramm:** Probe 5 Schuss (150 s) · 1.–6. Serie je 5 Schuss in 150 s · Probe 5 Schuss (20 s) · 1.–6. Serie je 5 Schuss in 20 s
- **PPC 1500 / PP1:** nur ein Beispiel. Die echten Matches unter **Disziplinen** anlegen (Abschnitt, Schuss, Zeit-Anzeige, Info).

## Training
Einen freien Stand antippen, Bewerb und **Training** wählen, Kaliber wählen, dann **Roland** (Stammschütze: jede Scheibe wird gespeichert, mit Trainingsanalyse, Vergleich und Trend) oder **Gast** (nur anzeigen). Details in der Anleitung, Teil 2.

## Einstellungen
- **Kaliber** wird bei jedem Start gewählt (pro Stand); in den Einstellungen steht nur die Vorgabe. **Empfindlichkeit** gilt für alle Stände und wird automatisch an jeden Stand geschickt.
- **Stammschütze** und **Schießhand** für die Trainingsanalyse.
- **Bildschirmtastatur** gilt nur für das jeweilige Gerät. Am Tablet „aus“ wählen, dann erscheint die Tablet-Tastatur.
- **📷 Kamerabild** und **🔍 Fokus-Hilfe** für einen gewählten Stand.
- **Zonen einlernen PPC/PP1:**
  - Auf einem Stand eine frische Scheibe aufhängen, Werte von außen nach innen antippen und speichern.
  - Dann **„An alle Stände verteilen“**. Die Zonen gelten für alle Stände, weil das Bild auf ein festes mm-Raster entzerrt wird.
  - **Vorher** in `trefferanzeige.py` die Größe der Silhouette (Breite × Höhe in mm) bei `"ppc"`/`"pp1"` eintragen – auf **jedem** Stand-Pi. Die eingetragenen Werte sind Platzhalter.
- **Programm:** Version, Update, Update-PIN.
- **Stände im Netzwerk:** Nummer und Adresse jedes Stand-Pi, mit Anzeige „erreichbar“ oder „nicht erreichbar“.

## Ausfallsicherheit
- Fällt ein Stand-Pi aus oder hat er kein Netz, zeigt die Übersicht *„nicht erreichbar“*. Die anderen Stände laufen weiter. Kommt er zurück, verbindet sich die Zentrale von selbst.
- Fehlt an einem Stand die Kamera, startet der Dienst trotzdem und die Karte zeigt „Kamera-Fehler“.
- Alle Ergebnisse liegen nur in der Zentrale: `daten/ergebnisse.db`, dazu `daten/bilder/` mit einem Bild je Serie. Regelmäßig mit **💾 Alle Daten sichern** sichern.

## Dateien
| Datei | Inhalt |
|---|---|
| `zentrale.py` | Zentrale: Ablauf je Stand, Datenbank, Compsign-Import, Oberfläche |
| `stand_dienst.py` | Stand-Pi: Kamera + Auswertung als Netzwerkdienst (Port 8081) |
| `stand.py`, `trefferanzeige.py` | Bildverarbeitung (Scheibe, Löcher, Belichtung, Wertung) |
| `analyse.py` | Trainingsanalyse, Vergleich, Trend |
| `updater.py` | Programm-Update aus Datei oder Internet, Sicherung, Datensicherung |
| `static/` | Touch-Oberfläche, Icon |
| `start.sh`, `trefferanzeige.service`, `zentrale.service`, `stand.service` | Start und Autostart |
| `VERSION` | Versionsstand |

Die Fire-App (Android) liegt im GitHub-Repository `warum4711-ui/Trefferanzeige-App` im Ordner `app/`.

## Getestet und Grenzen
- Getestet mit **6 simulierten Ständen** und der Compsign-Liste: Squad auf 6 Stände belegt, START für alle, 3 Serien auf allen Ständen. Alle 90 Schüsse wurden erkannt. Dazu Korrektur, Standanzeige, Rangliste, Trainingsanalyse, Kaliber und Updates.
- Kamera und Programm laufen auf dem echten Stand-Pi (HQ-Kamera erkannt, volle Auflösung). Der Test mit echten Treffern im Keller steht noch aus.
- Loch in Loch ist optisch nicht erkennbar. Solche Treffer in der Korrektur von Hand setzen.
- Das System ist eine Wertungshilfe für den Verein, keine zugelassene Wettkampfanlage.
