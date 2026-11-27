# -*- coding: utf-8 -*-
"""Programm-Update über die Weboberfläche (Zip vom Tablet hochladen).

Ablauf: Zip prüfen -> in Probeordner entpacken -> Python-Dateien testweise laden ->
aktuelles Programm sichern -> neue Dateien einspielen. Der Ordner "daten" wird nie angefasst.
Danach beendet sich das Programm; systemd (Autostart) startet es mit der neuen Version neu.
"""
import datetime as dt
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

HIER = os.path.dirname(os.path.abspath(__file__))
SICHERUNG = os.path.join(os.path.dirname(HIER), "trefferanzeige-sicherung")
MAX_BYTES = 30 * 1024 * 1024
MODULE = ["trefferanzeige", "stand", "stand_dienst", "analyse", "zentrale"]
BEHALTEN = 3   # so viele Sicherungen bleiben liegen
# Neueste Programmversion (wird bei jeder Änderung von GitHub automatisch gebaut)
ONLINE_URL = "https://github.com/warum4711-ui/Trefferanzeige-App/releases/latest/download/trefferanzeige.zip"


class UpdateFehler(Exception):
    pass


def version(ordner=HIER):
    try:
        with open(os.path.join(ordner, "VERSION"), encoding="utf-8") as f:
            return f.read().strip() or "unbekannt"
    except OSError:
        return "unbekannt"


def unter_systemd():
    """Läuft das Programm als Autostart-Dienst? Nur dann startet es nach dem Beenden von selbst neu."""
    return bool(os.environ.get("INVOCATION_ID"))


def _entpacken(zip_pfad, ziel):
    """Nur Dateien unter 'trefferanzeige/' übernehmen; nichts außerhalb, nichts aus 'daten/'."""
    try:
        z = zipfile.ZipFile(zip_pfad)
    except zipfile.BadZipFile:
        raise UpdateFehler("Die Datei ist keine gültige Zip-Datei.")
    with z:
        namen = [n for n in z.namelist() if not n.endswith("/")]
        if "trefferanzeige/zentrale.py" not in namen:
            raise UpdateFehler("Das ist nicht die Trefferanzeige-Zip (zentrale.py fehlt).")
        if sum(i.file_size for i in z.infolist()) > 5 * MAX_BYTES:
            raise UpdateFehler("Zip-Inhalt ist zu groß.")
        anzahl = 0
        for n in namen:
            if not n.startswith("trefferanzeige/"):
                continue
            rel = n[len("trefferanzeige/"):]
            teile = rel.split("/")
            if rel.startswith("/") or ".." in teile or teile[0] in ("daten", "__pycache__"):
                continue
            pfad = os.path.join(ziel, *teile)
            os.makedirs(os.path.dirname(pfad), exist_ok=True)
            with z.open(n) as quelle, open(pfad, "wb") as aus:
                shutil.copyfileobj(quelle, aus)
            anzahl += 1
        return anzahl


def _probelauf(ordner):
    """Neue Version testweise laden (Syntax, Importe), ohne sie zu starten."""
    code = ("import sys; sys.path.insert(0, %r); import %s; print('ok')"
            % (ordner, ", ".join(MODULE)))
    try:
        r = subprocess.run([sys.executable, "-c", code], cwd=ordner, capture_output=True,
                           text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise UpdateFehler("Probelauf der neuen Version dauert zu lange.")
    if r.returncode != 0 or "ok" not in r.stdout:
        letzte = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["?"]
        raise UpdateFehler("Neue Version lässt sich nicht laden: " + letzte[0][:200])


def _sichern():
    os.makedirs(SICHERUNG, exist_ok=True)
    ziel = os.path.join(SICHERUNG, dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S"))
    shutil.copytree(HIER, ziel, ignore=shutil.ignore_patterns("daten", "__pycache__"))
    alte = sorted(d for d in os.listdir(SICHERUNG) if os.path.isdir(os.path.join(SICHERUNG, d)))
    for d in alte[:-BEHALTEN]:
        shutil.rmtree(os.path.join(SICHERUNG, d), ignore_errors=True)
    return ziel


def _einspielen(quelle):
    for wurzel, _, dateien in os.walk(quelle):
        rel = os.path.relpath(wurzel, quelle)
        zielordner = os.path.join(HIER, rel) if rel != "." else HIER
        os.makedirs(zielordner, exist_ok=True)
        for f in dateien:
            tmp = os.path.join(zielordner, "." + f + ".neu")
            shutil.copy2(os.path.join(wurzel, f), tmp)
            os.replace(tmp, os.path.join(zielordner, f))   # Datei für Datei atomar ersetzen


def installieren(zip_daten):
    """zip_daten: Bytes der hochgeladenen Datei. Gibt (alte_version, neue_version) zurück."""
    if len(zip_daten) > MAX_BYTES:
        raise UpdateFehler("Datei ist zu groß.")
    with tempfile.TemporaryDirectory(prefix="ta-update-") as tmp:
        zp = os.path.join(tmp, "upload.zip")
        with open(zp, "wb") as f:
            f.write(zip_daten)
        neu = os.path.join(tmp, "neu")
        os.makedirs(neu)
        if not _entpacken(zp, neu):
            raise UpdateFehler("Die Zip-Datei enthält keine Programmdateien.")
        _probelauf(neu)
        alt = version()
        _sichern()
        _einspielen(neu)
        return alt, version()


def herunterladen(url=ONLINE_URL):
    """Neueste Version aus dem Internet holen (der Pi braucht dafür Internet)."""
    import urllib.request
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            daten = r.read(MAX_BYTES + 1)
    except Exception as e:
        raise UpdateFehler("Download nicht möglich – hat der Pi Internet? (%s)" % str(e)[:120])
    return daten


def version_in_zip(zip_daten):
    import io
    try:
        with zipfile.ZipFile(io.BytesIO(zip_daten)) as z:
            return z.read("trefferanzeige/VERSION").decode("utf-8").strip()
    except Exception:
        return None


def daten_zip(daten_ordner, ziel):
    """Alle Ergebnisse, Schützen, Einstellungen und Bilder als eine Zip-Datei."""
    with zipfile.ZipFile(ziel, "w", zipfile.ZIP_DEFLATED) as z:
        for wurzel, _, dateien in os.walk(daten_ordner):
            for f in dateien:
                voll = os.path.join(wurzel, f)
                z.write(voll, os.path.join("daten", os.path.relpath(voll, daten_ordner)))


def sicherungen():
    if not os.path.isdir(SICHERUNG):
        return []
    return sorted((d for d in os.listdir(SICHERUNG) if os.path.isdir(os.path.join(SICHERUNG, d))),
                  reverse=True)


def zuruecksetzen():
    """Letzte Sicherung wieder einspielen (die aktuelle Version wird vorher selbst gesichert)."""
    liste = sicherungen()
    if not liste:
        raise UpdateFehler("Es gibt noch keine Sicherung.")
    quelle = os.path.join(SICHERUNG, liste[0])
    with tempfile.TemporaryDirectory(prefix="ta-zurueck-") as tmp:
        kopie = os.path.join(tmp, "alt")
        shutil.copytree(quelle, kopie)
        aktuell = version()
        _sichern()
        _einspielen(kopie)
        shutil.rmtree(quelle, ignore_errors=True)   # die eingespielte Sicherung verbrauchen
        return aktuell, version()
