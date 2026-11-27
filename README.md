# Trefferanzeige – App für das Fire-Tablet

Android-App (APK) für die optische Trefferanzeige des Schützenvereins Kellerberg.
Sie zeigt die Oberfläche des Stand-Pi im Vollbild:

- eigenes Icon am Startbildschirm
- Vollbild ohne Browser- und Android-Leiste
- Bildschirm bleibt an, solange die App offen ist
- merkt sich die Adresse des Pi (beim ersten Start abgefragt; später: Zurück-Taste → „Adresse des Pi ändern“)
- Datei-Auswahl für Compsign-Import und Programm-Update, CSV-Export über den Browser

## APK bauen

Jeder Push auf `main` baut die APK automatisch (GitHub Actions) und legt sie unter
**Releases** ab. Am Fire-Tablet die neueste `Trefferanzeige.apk` herunterladen und installieren.
Die App ist mit einem festen Schlüssel signiert, neue Versionen lassen sich über die alte installieren.
