# Trefferanzeige – Schützenverein Kellerberg

Optische Trefferanzeige für Papierscheiben (Raspberry Pi 5 + HQ-Kamera) und die App für das Fire-Tablet.

| Ordner | Inhalt |
|---|---|
| `pi/trefferanzeige/` | Programm für den Raspberry Pi (Erkennung, Zentrale, Weboberfläche) |
| `app/` | Android-App (APK) für das Fire-Tablet |

## Downloads (immer die neueste Version)

- App fürs Fire-Tablet: <https://github.com/warum4711-ui/Trefferanzeige-App/releases/latest/download/Trefferanzeige.apk>
- Programm für den Pi: <https://github.com/warum4711-ui/Trefferanzeige-App/releases/latest/download/trefferanzeige.zip>

Jeder Push auf `main` baut beides automatisch (GitHub Actions) und legt es unter **Releases** ab.

## Pi-Programm aktualisieren

- Am Tablet: **Einstellungen → Programm → 🌐 Neueste Version laden** (der Pi braucht Internet), oder
  **⬆ Aus Datei aktualisieren** mit der heruntergeladenen `trefferanzeige.zip`.
- Per SSH: `wget -O ~/trefferanzeige.zip https://github.com/warum4711-ui/Trefferanzeige-App/releases/latest/download/trefferanzeige.zip && cd ~ && unzip -o trefferanzeige.zip && sudo systemctl restart trefferanzeige`

## App

- eigenes Icon, Vollbild ohne Android-Leiste, Bildschirm bleibt an
- merkt sich die Adresse des Pi (Zurück-Taste → „Adresse des Pi ändern“)
- neue Versionen lassen sich über die alte installieren (fester Signaturschlüssel)
