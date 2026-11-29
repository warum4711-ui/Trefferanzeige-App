#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Zentrale – Kampfrichter-Station für mehrere Stände
====================================================
Verbindet sich mit den Stand-Pis (stand_dienst.py), steuert für jeden Stand
Training oder Match, speichert alle Ergebnisse in EINER Datenbank und stellt
die Touch-Oberfläche bereit (Tablet/Browser im gleichen Netzwerk).

    python3 zentrale.py                      # nur entfernte Stände (daten/staende.json)
    python3 zentrale.py --lokal 1            # zusätzlich Kamera an diesem Pi als Stand 1
    Browser / Tablet:  http://<Adresse der Zentrale>:8080
    Standanzeige für den Schützen:  http://<Adresse>:8080/?anzeige=3
"""
import argparse
import logging
logging.getLogger("werkzeug").setLevel(logging.WARNING)  # keine Zeile pro Abfrage im Protokoll
import copy
import csv
import datetime as dt
import io
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid

import cv2
import numpy as np
from flask import Flask, Response, jsonify, request, send_from_directory

import trefferanzeige as ta
import analyse as an
import updater

HIER = os.path.dirname(os.path.abspath(__file__))
DATEN = os.path.join(HIER, "daten")

BEWERBE = {
    "praezision": {"name": "25 m Präzision", "scheiben": ["praezision", "schnellfeuer"]},
    "ppc": {"name": "PPC 1500", "scheiben": ["ppc"]},
    "pp1": {"name": "PP1", "scheiben": ["pp1"]},
}


def _praez(name, serien150, serien20):
    a = [{"name": "Probe", "schuss": 5, "zeit_s": 150, "probe": True, "scheibe": "praezision"}]
    a += [{"name": "%d. Serie" % (i + 1), "schuss": 5, "zeit_s": 150, "probe": False, "scheibe": "praezision"}
          for i in range(serien150)]
    a += [{"name": "Probe", "schuss": 5, "zeit_s": 20, "probe": True, "scheibe": "praezision"}]
    a += [{"name": "%d. Serie" % (i + 1), "schuss": 5, "zeit_s": 20, "probe": False, "scheibe": "praezision"}
          for i in range(serien20)]
    return a


STANDARD_DISZIPLINEN = [
    {"id": "praez-halb", "bewerb": "praezision",
     "name": "Halbprogramm (5 Probe, 3×5 / 150 s, 5 Probe, 3×5 / 20 s)", "abschnitte": _praez("", 3, 3)},
    {"id": "praez-voll", "bewerb": "praezision",
     "name": "Vollprogramm (5 Probe, 6×5 / 150 s, 5 Probe, 6×5 / 20 s)", "abschnitte": _praez("", 6, 6)},
    {"id": "ppc-beispiel", "bewerb": "ppc", "name": "Beispiel – bitte anpassen",
     "abschnitte": [
         {"name": "Stufe 1", "schuss": 6, "zeit_s": 0, "probe": False, "scheibe": "ppc", "info": "Entfernung/Anschlag eintragen"},
         {"name": "Stufe 2", "schuss": 6, "zeit_s": 0, "probe": False, "scheibe": "ppc", "info": ""}]},
    {"id": "pp1-beispiel", "bewerb": "pp1", "name": "Beispiel – bitte anpassen",
     "abschnitte": [
         {"name": "Stufe 1", "schuss": 6, "zeit_s": 0, "probe": False, "scheibe": "pp1", "info": "Entfernung/Anschlag eintragen"},
         {"name": "Stufe 2", "schuss": 6, "zeit_s": 0, "probe": False, "scheibe": "pp1", "info": ""}]},
]

STANDARD_EINSTELLUNGEN = {"kaliber": 9.0, "schwelle": 28, "tastatur": True,
                          "stammschuetze": "Roland", "hand": "rechts"}
# Kaliber zur Auswahl beim Start (Name, Geschoßdurchmesser in mm)
KALIBER = [[".22 lfB", 5.6], [".32 S&W", 7.8], ["9 mm / .38 / .357", 9.0], [".40 S&W / 10 mm", 10.2],
           [".45 ACP", 11.5]]
STANDARD_STAENDE = [{"nr": str(i), "adresse": "http://stand%d.local:8081" % i} for i in range(1, 7)]


def abschnitt_text(a):
    """z. B. '2. Serie – 20 Sekunden' (die Zeit wird nur angezeigt, nicht gestoppt)."""
    if not a:
        return ""
    t = a["name"]
    if a.get("zeit_s"):
        t += " – %d Sekunden" % a["zeit_s"]
    return t




# ============================================================ Speicher
def json_laden(pfad, standard):
    try:
        with open(pfad, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        json_speichern(pfad, standard)
        return copy.deepcopy(standard)


def json_speichern(pfad, daten):
    tmp = pfad + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(daten, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, pfad)


class DB:
    def __init__(self, pfad):
        self.pfad = pfad
        self.lock = threading.Lock()
        with self.verb() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS schuetzen(
                id INTEGER PRIMARY KEY, startnr TEXT, nachname TEXT, vorname TEXT,
                verein TEXT, klasse TEXT, stand TEXT, disziplin TEXT, quelle TEXT);
            CREATE TABLE IF NOT EXISTS durchgaenge(
                id INTEGER PRIMARY KEY, schuetze_id INTEGER, name TEXT, verein TEXT, klasse TEXT,
                stand TEXT, bewerb TEXT, disziplin_id TEXT, disziplin_name TEXT, modus TEXT,
                beginn TEXT, ende TEXT, status TEXT);
            CREATE TABLE IF NOT EXISTS serien(
                id INTEGER PRIMARY KEY, durchgang_id INTEGER, idx INTEGER, name TEXT,
                probe INTEGER, soll INTEGER, zeit_s INTEGER, summe INTEGER, x INTEGER, bild TEXT);
            CREATE TABLE IF NOT EXISTS treffer(
                id INTEGER PRIMARY KEY, serie_id INTEGER, nr INTEGER, x_mm REAL, y_mm REAL,
                wert INTEGER, hand INTEGER, korrigiert INTEGER, nach_zeit INTEGER, knapp INTEGER);
            """)
            spalten = [r[1] for r in c.execute("PRAGMA table_info(schuetzen)")]
            if "squad" not in spalten:
                c.execute("ALTER TABLE schuetzen ADD COLUMN squad TEXT")
            spalten = [r[1] for r in c.execute("PRAGMA table_info(durchgaenge)")]
            for neu in ("sitzung", "scheibe", "kaliber"):
                if neu not in spalten:
                    c.execute("ALTER TABLE durchgaenge ADD COLUMN %s TEXT" % neu)

    def verb(self):
        c = sqlite3.connect(self.pfad, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def alle(self, sql, args=()):
        with self.lock, self.verb() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def eins(self, sql, args=()):
        r = self.alle(sql, args)
        return r[0] if r else None

    def tu(self, sql, args=()):
        with self.lock, self.verb() as c:
            cur = c.execute(sql, args)
            c.commit()
            return cur.lastrowid


def anzeigename(s):
    if not s:
        return ""
    return " ".join(x for x in [s.get("vorname") or "", s.get("nachname") or ""] if x).strip()


# ============================================================ Compsign-Import
FELDER = {
    "startnr": ["startnr", "startnummer", "startno", "startnumber", "nr", "nummer", "id"],
    "nachname": ["nachname", "familienname", "zuname", "lastname", "surname", "name"],
    "vorname": ["vorname", "firstname", "givenname"],
    "verein": ["verein", "ausgewählterverein", "club", "team", "gilde"],
    "klasse": ["klasse", "kategorie", "altersklasse", "class", "division", "gruppe", "wertungsklasse"],
    "stand": ["stand", "standnr", "standnummer", "bahn", "lane", "scheibe", "platz"],
    "disziplin": ["disziplin", "bewerb", "wettbewerb", "match", "discipline"],
}
# Zusatzspalten aus dem Compsign-Export (Anmeldungen)
ZUSATZ = {"squaddatum": "squaddatum", "squadstart": "squadstartzeit", "squadende": "squadendzeit",
          "squadnr": "squadnr", "status": "anmeldestatus"}
ABGEMELDET = ("abgemeldet", "storniert", "abgesagt", "gelöscht")


def _norm(s):
    return re.sub(r"[^a-zäöüß0-9]", "", str(s or "").strip().lower())


def lese_tabelle(dateiname, daten):
    endung = os.path.splitext(dateiname)[1].lower()
    if endung == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(daten), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        return [["" if v is None else v for v in r] for r in ws.iter_rows(values_only=True)]
    if endung == ".xls":
        import xlrd
        wb = xlrd.open_workbook(file_contents=daten)
        ws = wb.sheet_by_index(0)
        return [ws.row_values(i) for i in range(ws.nrows)]
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = daten.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    trenner = ";" if text.count(";") >= text.count(",") else ","
    if text.count("\t") > text.count(trenner):
        trenner = "\t"
    return list(csv.reader(io.StringIO(text), delimiter=trenner))


def zuordnen(zeilen):
    """Kopfzeile suchen und Spalten den Feldern zuordnen."""
    for zi, zeile in enumerate(zeilen[:15]):
        kopf = [_norm(c) for c in zeile]
        zuord = {}
        for feld, namen in FELDER.items():
            for n in namen:  # Reihenfolge = Priorität
                treffer = [i for i, k in enumerate(kopf) if k == n and i not in zuord.values()]
                if not treffer:
                    treffer = [i for i, k in enumerate(kopf) if k.startswith(n) and len(n) > 3
                               and i not in zuord.values()]
                if treffer:
                    zuord[feld] = treffer[0]
                    break
        if "nachname" in zuord:
            return zi, zuord
    raise ValueError("Keine Kopfzeile mit 'Name'/'Nachname' gefunden")


def importiere(db, dateiname, daten):
    zeilen = lese_tabelle(dateiname, daten)
    kz, zuord = zuordnen(zeilen)
    kopf = [_norm(c) for c in zeilen[kz]]
    zus = {k: kopf.index(v) for k, v in ZUSATZ.items() if v in kopf}
    neu = akt = uebersprungen = 0
    for zeile in zeilen[kz + 1:]:
        def roh(i):
            if i is None or i >= len(zeile) or zeile[i] is None:
                return ""
            v = zeile[i]
            if isinstance(v, float) and v.is_integer():
                v = int(v)
            if isinstance(v, (dt.datetime, dt.date)):
                v = v.strftime("%d.%m.%Y")
            if isinstance(v, dt.time):
                v = v.strftime("%H:%M")
            return str(v).strip()

        if any(a in roh(zus.get("status")).lower() for a in ABGEMELDET):
            uebersprungen += 1
            continue

        def f(feld):
            i = zuord.get(feld)
            if i is None or i >= len(zeile):
                return ""
            v = zeile[i]
            if isinstance(v, float) and v.is_integer():
                v = int(v)
            return str(v).strip()
        nach, vor = f("nachname"), f("vorname")
        if not nach and not vor:
            continue
        d = {k: f(k) for k in FELDER}
        if "squaddatum" in zus or "squadstart" in zus:
            zeit = roh(zus.get("squadstart"))
            if roh(zus.get("squadende")):
                zeit += "–" + roh(zus.get("squadende"))
            d["squad"] = (roh(zus.get("squaddatum")) + " " + zeit).strip()
        else:
            d["squad"] = roh(zus.get("squadnr"))
        alt = None
        if d["startnr"]:
            alt = db.eins("SELECT id FROM schuetzen WHERE startnr=?", (d["startnr"],))
        if alt is None:
            alt = db.eins("SELECT id FROM schuetzen WHERE nachname=? AND vorname=?", (nach, vor))
        if alt:
            db.tu("UPDATE schuetzen SET startnr=?,nachname=?,vorname=?,verein=?,klasse=?,"
                  "stand=COALESCE(NULLIF(?,''),stand),disziplin=?,squad=?,quelle='Compsign' WHERE id=?",
                  (d["startnr"], nach, vor, d["verein"], d["klasse"], d["stand"], d["disziplin"],
                   d["squad"], alt["id"]))
            akt += 1
        else:
            db.tu("INSERT INTO schuetzen(startnr,nachname,vorname,verein,klasse,stand,disziplin,squad,quelle)"
                  " VALUES(?,?,?,?,?,?,?,?,'Compsign')",
                  (d["startnr"], nach, vor, d["verein"], d["klasse"], d["stand"], d["disziplin"], d["squad"]))
            neu += 1
    erkannt = {k: str(zeilen[kz][i]) for k, i in zuord.items()}
    if "squaddatum" in zus or "squadnr" in zus:
        erkannt["squad"] = "Squad-Datum/-Zeit"
    return {"neu": neu, "aktualisiert": akt, "uebersprungen": uebersprungen, "spalten": erkannt}




# ============================================================ Stand im Netzwerk
def _platzhalter_jpeg(text, breite=1100):
    img = np.full((int(breite * 0.75), breite, 3), 35, np.uint8)
    cv2.putText(img, text, (40, img.shape[0] // 2), cv2.FONT_HERSHEY_SIMPLEX, breite / 700.0,
                (0, 0, 255), max(2, breite // 400), cv2.LINE_AA)
    return cv2.imencode(".jpg", img)[1].tobytes()


class StandFern:
    """Verbindung zu einem Stand-Pi. Bietet dieselben Eigenschaften wie stand.Stand."""

    def __init__(self, nr, adresse, bei_online=None):
        self.nr = nr
        self.url = adresse.rstrip("/")
        self.bei_online = bei_online
        self.lock = threading.RLock()
        self.online = False
        self._z = None
        self._t_aenderung = 0.0
        self._laeuft = True
        threading.Thread(target=self._abfrage, daemon=True).start()

    # ---------------------------------------------------- Netzwerk
    def _get(self, pfad, timeout=3):
        with urllib.request.urlopen(self.url + pfad, timeout=timeout) as r:
            return r.read()

    def _post(self, pfad, daten=None, roh=None, timeout=4):
        body = roh if roh is not None else json.dumps(daten or {}).encode()
        req = urllib.request.Request(self.url + pfad, data=body, method="POST",
                                     headers={"Content-Type": "application/octet-stream" if roh is not None
                                              else "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                antwort = json.loads(r.read() or b"{}")
        except (urllib.error.URLError, OSError, ValueError) as e:
            self.online = False
            return {"ok": False, "fehler": "Stand %s nicht erreichbar (%s)" % (self.nr, e)}
        if isinstance(antwort, dict) and antwort.get("zustand"):
            with self.lock:
                self._z = antwort["zustand"]
                self._t_aenderung = time.time()
        return antwort

    def _abfrage(self):
        while self._laeuft:
            t0 = time.time()
            try:
                z = json.loads(self._get("/s/zustand", timeout=2))
                with self.lock:
                    if t0 >= self._t_aenderung:  # keine veraltete Antwort übernehmen
                        self._z = z
                war = self.online
                self.online = True
                if not war and self.bei_online:
                    self.bei_online(self)
            except (urllib.error.URLError, OSError, ValueError):
                self.online = False
            time.sleep(max(0.05, 0.4 - (time.time() - t0)))

    def stop(self):
        self._laeuft = False

    # ---------------------------------------------------- Zustand
    def _feld(self, k, standard=None):
        z = self._z
        return z.get(k, standard) if z else standard

    @property
    def key(self):
        return self._feld("key", "praezision")

    @property
    def sch(self):
        return ta.SCHEIBEN[self.key]

    @property
    def bereit(self):
        return bool(self.online and self._feld("bereit"))

    @property
    def status(self):
        return self._feld("status", "") if self.online else "Stand nicht erreichbar"

    @property
    def version(self):
        return self._feld("version", 0)

    @property
    def treffer(self):
        return self._feld("treffer", []) or []

    @property
    def zonen_fehlen(self):
        return bool(self._feld("zonen_fehlen"))

    @property
    def fokus_wert(self):
        return self._feld("fokus", 0)

    def kanon_groesse(self):
        k = self._feld("kanon")
        return tuple(k) if k else ta.kanon_groesse(self.sch)

    def treffer_mm(self, t):
        W, H = self.kanon_groesse()
        return (t["x"] - W / 2.0) / ta.SKALA, (H / 2.0 - t["y"]) / ta.SKALA

    # ---------------------------------------------------- Steuerung
    def modus(self, erfassen=None, auto_neu=None):
        d = {}
        if erfassen is not None:
            d["erfassen"] = erfassen
        if auto_neu is not None:
            d["auto_neu"] = auto_neu
        return self._post("/s/modus", d)

    def set_scheibe(self, key):
        return self._post("/s/scheibe", {"key": key})

    def neue_scheibe(self):
        return self._post("/s/neue_scheibe")

    def nullstellen(self):
        return self._post("/s/nullstellen")

    def laser(self, an):
        return self._post("/s/laser", {"an": bool(an)})

    def einstellungen(self, kaliber, schwelle):
        return self._post("/s/einstellungen", {"kaliber": kaliber, "schwelle": schwelle})

    def treffer_aktion(self, aktion, d):
        return self._post("/s/treffer/" + aktion, d)

    def jpeg(self, breite=1100, markiert=None, qualitaet=85):
        try:
            return self._get("/s/bild.jpg?b=%d&q=%d&markiert=%s" % (breite, qualitaet,
                                                                   "" if markiert is None else markiert))
        except (urllib.error.URLError, OSError):
            return _platzhalter_jpeg("Stand %s nicht erreichbar" % self.nr, breite)

    def roh_get(self, pfad, timeout=3):
        try:
            return self._get(pfad, timeout=timeout)
        except (urllib.error.URLError, OSError):
            return None


# ============================================================ Ablauf je Stand
class Ablauf:
    """Steuert Training und Match für EINEN Stand."""

    def __init__(self, stand, db):
        self.stand = stand
        self.db = db
        self.lock = threading.RLock()
        self.zuruecksetzen(modus_senden=False)
        self._fertig_seit = None
        threading.Thread(target=self._takt, daemon=True).start()

    @property
    def stand_nr(self):
        return self.stand.nr

    def zuruecksetzen(self, modus_senden=True):
        self.aktiv = False
        self.modus = None
        self.bewerb = None
        self.disziplin = None
        self.schuetze = None
        self.durchgang_id = None
        self.abschnitt = 0
        self.phase = "aus"
        self.serien = []
        self.sitzung = None
        self.kaliber = None
        self._sperre_bis = 0.0
        self._cache = []          # letzte Treffer im Training (für automatischen Scheibenwechsel)
        if modus_senden:
            self.stand.modus(erfassen=True, auto_neu=True)

    def starten(self, modus, bewerb, disziplin, schuetze, kaliber=None):
        with self.lock:
            if self.aktiv and self.durchgang_id and self.phase != "fertig":
                self.abbrechen()
            self.zuruecksetzen(modus_senden=False)
            self.aktiv = True
            self.modus = modus
            self.bewerb = bewerb
            self.disziplin = disziplin
            self.schuetze = schuetze
            self.kaliber = kaliber
            if modus == "training":
                self.phase = "training"
                self.sitzung = dt.datetime.now().isoformat(timespec="seconds")
                self.stand.set_scheibe(BEWERBE[bewerb]["scheiben"][0])
                self.stand.modus(erfassen=True, auto_neu=True)
            else:
                self.durchgang_id = self.db.tu(
                    "INSERT INTO durchgaenge(schuetze_id,name,verein,klasse,stand,bewerb,disziplin_id,"
                    "disziplin_name,modus,beginn,status,kaliber) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (schuetze.get("id") if schuetze else None, anzeigename(schuetze),
                     (schuetze or {}).get("verein", ""), (schuetze or {}).get("klasse", ""),
                     self.stand_nr, bewerb, disziplin["id"], disziplin["name"], "match",
                     dt.datetime.now().isoformat(timespec="seconds"), "laeuft", kaliber))
                self._abschnitt_vorbereiten()

    def _akt(self):
        if self.disziplin and self.abschnitt < len(self.disziplin["abschnitte"]):
            return self.disziplin["abschnitte"][self.abschnitt]
        return None

    def _abschnitt_vorbereiten(self):
        a = self._akt()
        self.phase = "bereit"
        self.stand.modus(erfassen=False, auto_neu=False)
        if a:
            key = a.get("scheibe") or BEWERBE[self.bewerb]["scheiben"][0]
            if key != self.stand.key:
                self.stand.set_scheibe(key)

    def serie_starten(self):
        with self.lock:
            if self.phase != "bereit":
                return False
            self.stand.neue_scheibe()  # Scheibe neu erkennen, vorhandene/abgeklebte Löcher ignorieren
            self.stand.modus(erfassen=True)
            self.phase = "vorbereitung"
            return True

    def serie_beenden(self):
        with self.lock:
            if self.phase in ("laeuft", "vorbereitung"):
                self.phase = "korrektur"

    def _takt(self):
        while True:
            time.sleep(0.25)
            with self.lock:
                if self.phase == "vorbereitung" and self.stand.bereit:
                    self.phase = "laeuft"
                elif self.phase == "training" and self.schuetze:
                    self._training_beobachten()
                elif self.phase == "laeuft":
                    a = self._akt()
                    if a and a["schuss"] and len(self.stand.treffer) >= a["schuss"]:
                        # kurz warten, falls noch letzte Löcher bestätigt werden
                        self._fertig_seit = self._fertig_seit or time.time()
                        if time.time() - self._fertig_seit > 1.5:
                            self.phase = "korrektur"
                            self._fertig_seit = None
                    else:
                        self._fertig_seit = None

    def _serie_speichern(self, did, idx, name, probe, soll, zeit_s, treffer, bildname):
        werte = [t["wert"] for t in treffer]
        summe = sum(ta.wert_punkte(w) for w in werte if w >= 0)
        xs = sum(1 for w in werte if w == ta.X_WERT)
        sid = self.db.tu(
            "INSERT INTO serien(durchgang_id,idx,name,probe,soll,zeit_s,summe,x,bild) VALUES(?,?,?,?,?,?,?,?,?)",
            (did, idx, name, 1 if probe else 0, soll, zeit_s, summe, xs, bildname))
        for i, t in enumerate(treffer):
            xm, ym = self.stand.treffer_mm(t)
            self.db.tu("INSERT INTO treffer(serie_id,nr,x_mm,y_mm,wert,hand,korrigiert,nach_zeit,knapp)"
                       " VALUES(?,?,?,?,?,?,?,?,?)",
                       (sid, i + 1, round(xm, 1), round(ym, 1), t["wert"], int(bool(t.get("hand"))),
                        int(bool(t.get("wert_fix"))), 0, int(bool(t.get("knapp")))))
        return summe, xs, werte

    def _bild_speichern(self, zusatz):
        name = "%s_stand%s_%s.jpg" % (dt.datetime.now().strftime("%Y%m%d_%H%M%S"), self.stand_nr, zusatz)
        with open(os.path.join(DATEN, "bilder", name), "wb") as fh:
            fh.write(self.stand.jpeg(1400))
        return name

    def serie_bestaetigen(self):
        with self.lock:
            if self.phase != "korrektur":
                return
            a = self._akt()
            treffer = list(self.stand.treffer)
            bild = self._bild_speichern("d%s_s%d" % (self.durchgang_id, self.abschnitt + 1))
            summe, xs, werte = self._serie_speichern(self.durchgang_id, self.abschnitt, a["name"], a.get("probe"),
                                                     a["schuss"], a.get("zeit_s", 0), treffer, bild)
            self.serien.append({"name": abschnitt_text(a), "probe": bool(a.get("probe")),
                                "werte": [ta.wert_text(w) for w in werte], "summe": summe, "x": xs})
            self.abschnitt += 1
            if self._akt() is None:
                self.phase = "fertig"
                self.stand.modus(erfassen=False)
                self.db.tu("UPDATE durchgaenge SET status='fertig', ende=? WHERE id=?",
                           (dt.datetime.now().isoformat(timespec="seconds"), self.durchgang_id))
            else:
                self._abschnitt_vorbereiten()
                self.stand.neue_scheibe()  # Markierungen der bestätigten Serie entfernen

    def _training_beobachten(self):
        """Scheibe automatisch gewechselt (Treffer weg, Scheibe wird gesucht)? -> alte Treffer speichern."""
        if time.time() < self._sperre_bis:
            return
        tr = list(self.stand.treffer)
        if tr and self.stand.bereit:
            self._cache = tr
        elif not tr and not self.stand.bereit and self._cache and self.stand.online:
            self.training_speichern(self._cache, bild=False)
            self._cache = []

    def training_speichern(self, treffer=None, bild=True):
        with self.lock:
            treffer = list(self.stand.treffer) if treffer is None else treffer
            self._cache = []
            self._sperre_bis = time.time() + 3.0   # Abfrage-Verzug: alte Treffer nicht erneut speichern
            if self.modus != "training" or not treffer or not self.schuetze:
                return False
            s = self.schuetze or {}
            jetzt = dt.datetime.now().isoformat(timespec="seconds")
            did = self.db.tu(
                "INSERT INTO durchgaenge(schuetze_id,name,verein,klasse,stand,bewerb,disziplin_id,"
                "disziplin_name,modus,beginn,ende,status,sitzung,scheibe,kaliber) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (s.get("id"), anzeigename(s) or "(ohne Name)", s.get("verein", ""), s.get("klasse", ""),
                 self.stand_nr, self.bewerb, "training", "Training", "training", jetzt, jetzt, "fertig",
                 self.sitzung, self.stand.key, self.kaliber))
            self._serie_speichern(did, 0, "Training", False, len(treffer), 0, treffer,
                                  self._bild_speichern("training_d%s" % did) if bild else None)
            return True

    def live_treffer(self):
        """Treffer der laufenden Trainingsscheibe in mm (für die Analyse)."""
        out = []
        for t in list(self.stand.treffer):
            xm, ym = self.stand.treffer_mm(t)
            out.append({"x": round(xm, 1), "y": round(ym, 1), "wert": t["wert"]})
        return out

    def abbrechen(self):
        with self.lock:
            if self.durchgang_id and self.phase != "fertig":
                self.db.tu("UPDATE durchgaenge SET status='abgebrochen', ende=? WHERE id=?",
                           (dt.datetime.now().isoformat(timespec="seconds"), self.durchgang_id))
            self.zuruecksetzen()

    def zustand(self):
        with self.lock:
            st = self.stand
            a = self._akt()
            W, H = st.kanon_groesse()
            treffer = [{"x": t["x"], "y": t["y"], "wert": ta.wert_text(t["wert"]) if t["wert"] >= 0 else "?",
                        "hand": bool(t.get("hand")), "knapp": bool(t.get("knapp")), "fix": bool(t.get("wert_fix"))}
                       for t in st.treffer]
            return {
                "stand_nr": self.stand_nr, "online": st.online,
                "aktiv": self.aktiv, "modus": self.modus, "bewerb": self.bewerb,
                "bewerb_name": BEWERBE.get(self.bewerb, {}).get("name", ""),
                "disziplin": self.disziplin["name"] if self.disziplin else "",
                "schuetze": anzeigename(self.schuetze), "stamm": bool((self.schuetze or {}).get("stamm")),
                "sitzung": self.sitzung, "kaliber": self.kaliber, "verein": (self.schuetze or {}).get("verein", ""),
                "klasse": (self.schuetze or {}).get("klasse", ""), "phase": self.phase,
                "abschnitt": self.abschnitt, "abschnitte": len(self.disziplin["abschnitte"]) if self.disziplin else 0,
                "abschnitt_name": a["name"] if a else "", "abschnitt_text": abschnitt_text(a),
                "abschnitt_info": (a or {}).get("info", ""),
                "soll": a["schuss"] if a else None, "zeit_s": (a or {}).get("zeit_s", 0),
                "probe": bool((a or {}).get("probe")),
                "treffer": treffer, "summe_serie": sum(ta.wert_punkte(t["wert"]) for t in st.treffer if t["wert"] >= 0),
                "serien": self.serien, "gesamt": sum(s["summe"] for s in self.serien if not s["probe"]),
                "x_gesamt": sum(s["x"] for s in self.serien if not s["probe"]),
                "scheibe": st.sch["name"], "scheibe_key": st.key, "kanon": [W, H],
                "status": st.status, "bereit": st.bereit, "version": st.version,
                "zonen_fehlen": st.zonen_fehlen, "fokus": st.fokus_wert,
                "kaliber_hinweis": st._feld("kaliber_hinweis", ""),
                "laser": bool(st._feld("laser", False)), "laser_verfuegbar": bool(st._feld("laser_verfuegbar", False)),
                "laser_rest": st._feld("laser_rest", 0),
            }


# ============================================================ Ergebnisse
def ergebnisse(db, bewerb=None, disziplin=None, modus="match", klasse=None):
    sql = "SELECT * FROM durchgaenge WHERE status!='abgebrochen'"
    args = []
    if modus:
        sql += " AND modus=?"; args.append(modus)
    if bewerb:
        sql += " AND bewerb=?"; args.append(bewerb)
    if disziplin:
        sql += " AND disziplin_name=?"; args.append(disziplin)
    if klasse:
        sql += " AND klasse=?"; args.append(klasse)
    zeilen = []
    for d in db.alle(sql + " ORDER BY beginn DESC", args):
        serien = db.alle("SELECT * FROM serien WHERE durchgang_id=? ORDER BY idx", (d["id"],))
        wert = [s for s in serien if not s["probe"]]
        zehner = 0
        for s in wert:
            zehner += db.eins("SELECT COUNT(*) n FROM treffer WHERE serie_id=? AND wert IN (10,11)", (s["id"],))["n"]
        d["serien"] = [{"name": s["name"], "summe": s["summe"], "x": s["x"]} for s in wert]
        d["gesamt"] = sum(s["summe"] for s in wert)
        d["x"] = sum(s["x"] for s in wert)
        d["zehner"] = zehner
        zeilen.append(d)
    zeilen.sort(key=lambda d: (-d["gesamt"], -d["x"], -d["zehner"]))
    rang = 0
    for i, d in enumerate(zeilen):  # laufende Durchgänge werden vorläufig mitgereiht
        if i == 0 or (d["gesamt"], d["x"], d["zehner"]) != (zeilen[i - 1]["gesamt"], zeilen[i - 1]["x"],
                                                             zeilen[i - 1]["zehner"]):
            rang = i + 1
        d["rang"] = rang
    return zeilen




# ============================================================ Zentrale / Web-App
class Zentrale:
    def __init__(self, db, cfg):
        self.db = db
        self.cfg = cfg
        self.staende = {}  # nr -> Ablauf
        self.lock = threading.RLock()

    def _bei_online(self, st):
        # Einstellungen an einen (wieder) erreichbaren Stand schicken
        ab = self.staende.get(st.nr)
        k = ab.kaliber if ab is not None and ab.aktiv and ab.kaliber else self.cfg["kaliber"]
        threading.Thread(target=lambda: st.einstellungen(k, self.cfg["schwelle"]), daemon=True).start()

    def konfigurieren(self, liste):
        with self.lock:
            neu = {}
            for e in liste:
                nr, adr = str(e["nr"]).strip(), e["adresse"].strip()
                alt = self.staende.get(nr)
                if alt and alt.stand.url == adr.rstrip("/"):
                    neu[nr] = alt
                else:
                    if alt:
                        alt.stand.stop()
                    neu[nr] = Ablauf(StandFern(nr, adr, self._bei_online), self.db)
            for nr, alt in self.staende.items():
                if nr not in neu:
                    alt.stand.stop()
            self.staende = dict(sorted(neu.items(), key=lambda kv: (len(kv[0]), kv[0])))

    def get(self, nr):
        return self.staende.get(str(nr))


def oeffentlich(cfg):
    """Einstellungen für die Oberfläche – ohne die Update-PIN."""
    d = {k: v for k, v in cfg.items() if k != "update_pin"}
    d["update_pin_gesetzt"] = bool(cfg.get("update_pin"))
    return d


def baue_app(daten_dir=DATEN, staende=None):
    global DATEN
    DATEN = daten_dir
    os.makedirs(os.path.join(DATEN, "bilder"), exist_ok=True)
    cfg = json_laden(os.path.join(DATEN, "einstellungen.json"), STANDARD_EINSTELLUNGEN)
    disz_pfad = os.path.join(DATEN, "disziplinen.json")
    disziplinen = json_laden(disz_pfad, STANDARD_DISZIPLINEN)
    # neue Standard-Disziplinen (z. B. Vollprogramm) in bestehende Liste übernehmen
    ids = {d["id"] for d in disziplinen}
    if any(d["id"] not in ids for d in STANDARD_DISZIPLINEN):
        disziplinen += [copy.deepcopy(d) for d in STANDARD_DISZIPLINEN if d["id"] not in ids]
        json_speichern(disz_pfad, disziplinen)
    staende_pfad = os.path.join(DATEN, "staende.json")
    if staende is not None:
        json_speichern(staende_pfad, staende)
    db = DB(os.path.join(DATEN, "ergebnisse.db"))
    zen = Zentrale(db, cfg)
    zen.konfigurieren(json_laden(staende_pfad, STANDARD_STAENDE))
    app = Flask(__name__, static_folder=os.path.join(HIER, "static"))
    app.json.sort_keys = False
    app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024

    def ok(**kw):
        kw.setdefault("ok", True)
        return jsonify(kw)

    def jpg(daten):
        return Response(daten, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})

    def kaliber_setzen(ab, k):
        """Kaliber für diesen Durchgang an den Stand schicken (Erkennung und Wertung an der Linie)."""
        try:
            k = float(str(k).replace(",", ".")) if k else float(cfg["kaliber"])
        except ValueError:
            k = float(cfg["kaliber"])
        ab.stand.einstellungen(k, cfg["schwelle"])
        return k

    def ablauf_oder_404(nr):
        ab = zen.get(nr)
        if ab is None:
            from flask import abort
            abort(404)
        return ab

    @app.route("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    # ---- Grunddaten / Einstellungen
    @app.route("/api/grunddaten")
    def grunddaten():
        return jsonify({"bewerbe": BEWERBE, "einstellungen": oeffentlich(cfg), "kaliber_liste": KALIBER, "staende": list(zen.staende),
                        "scheiben": {k: v["name"] for k, v in ta.SCHEIBEN.items()}})

    @app.route("/api/einstellungen", methods=["POST"])
    def einstellungen():
        d = request.get_json(force=True)
        for k in ("kaliber", "schwelle", "tastatur", "stammschuetze", "hand"):
            if k in d:
                cfg[k] = d[k]
        cfg["kaliber"] = float(cfg["kaliber"])
        cfg["schwelle"] = int(cfg["schwelle"])
        if d.get("update_pin_neu") is not None:
            if cfg.get("update_pin") and str(d.get("update_pin_alt", "")) != str(cfg["update_pin"]):
                return jsonify({"ok": False, "fehler": "Alte Update-PIN stimmt nicht."}), 403
            cfg["update_pin"] = str(d["update_pin_neu"]).strip()
        json_speichern(os.path.join(DATEN, "einstellungen.json"), cfg)
        for ab in zen.staende.values():
            threading.Thread(target=ab.stand.einstellungen, args=(ab.kaliber if ab.aktiv and ab.kaliber else cfg["kaliber"], cfg["schwelle"]),
                             daemon=True).start()
        return ok(einstellungen=oeffentlich(cfg))

    # ---- Programm-Update vom Tablet
    def update_sperre(pin):
        if cfg.get("update_pin") and str(pin or "") != str(cfg["update_pin"]):
            return "Update-PIN stimmt nicht."
        belegt = [nr for nr, ab in zen.staende.items() if ab.aktiv]
        if belegt:
            return "Zuerst alle Stände freigeben (belegt: %s)." % ", ".join(belegt)
        return None

    def neu_starten():
        if updater.unter_systemd():   # systemd startet das Programm sofort neu (Restart=always)
            threading.Timer(1.5, lambda: os._exit(0)).start()
            return True
        return False

    @app.route("/api/update/info")
    def update_info():
        return jsonify({"version": updater.version(), "autostart": updater.unter_systemd(),
                        "sicherungen": updater.sicherungen(), "pin": bool(cfg.get("update_pin"))})

    @app.route("/api/update", methods=["POST"])
    def update_hochladen():
        f = request.files.get("datei")
        sperre = update_sperre(request.form.get("pin"))
        if sperre:
            return jsonify({"ok": False, "fehler": sperre}), 409
        if f is None:
            return jsonify({"ok": False, "fehler": "Keine Datei gewählt."}), 400
        try:
            alt, neu = updater.installieren(f.read())
        except updater.UpdateFehler as e:
            return jsonify({"ok": False, "fehler": str(e)}), 400
        except Exception as e:  # pragma: no cover
            return jsonify({"ok": False, "fehler": "Update fehlgeschlagen: %s" % e}), 500
        print("Update eingespielt: %s -> %s" % (alt, neu))
        return ok(alt=alt, neu=neu, neustart=neu_starten())

    @app.route("/api/update/online", methods=["POST"])
    def update_online():
        d = request.get_json(silent=True, force=True) or {}
        sperre = update_sperre(d.get("pin"))
        if sperre:
            return jsonify({"ok": False, "fehler": sperre}), 409
        try:
            daten = updater.herunterladen()
            neu = updater.version_in_zip(daten)
            if neu and neu == updater.version():
                return ok(alt=neu, neu=neu, neustart=False, gleich=True)
            alt, neu = updater.installieren(daten)
        except updater.UpdateFehler as e:
            return jsonify({"ok": False, "fehler": str(e)}), 400
        print("Update aus dem Internet: %s -> %s" % (alt, neu))
        return ok(alt=alt, neu=neu, neustart=neu_starten())

    @app.route("/api/sicherung.zip")
    def sicherung_zip():
        import tempfile
        tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        tmp.close()
        updater.daten_zip(DATEN, tmp.name)
        name = "Trefferanzeige-Daten-%s.zip" % dt.datetime.now().strftime("%Y-%m-%d_%H-%M")
        antwort = send_from_directory(os.path.dirname(tmp.name), os.path.basename(tmp.name),
                                      as_attachment=True, download_name=name)
        threading.Timer(120, lambda: os.path.exists(tmp.name) and os.remove(tmp.name)).start()
        return antwort

    @app.route("/api/update/zurueck", methods=["POST"])
    def update_zurueck():
        d = request.get_json(silent=True, force=True) or {}
        sperre = update_sperre(d.get("pin"))
        if sperre:
            return jsonify({"ok": False, "fehler": sperre}), 409
        try:
            alt, neu = updater.zuruecksetzen()
        except updater.UpdateFehler as e:
            return jsonify({"ok": False, "fehler": str(e)}), 400
        print("Vorherige Version eingespielt: %s -> %s" % (alt, neu))
        return ok(alt=alt, neu=neu, neustart=neu_starten())

    @app.route("/api/staende", methods=["GET", "POST"])
    def staende_konfig():
        if request.method == "POST":
            liste = [e for e in request.get_json(force=True) if str(e.get("nr", "")).strip() and e.get("adresse")]
            json_speichern(staende_pfad, liste)
            zen.konfigurieren(liste)
            return ok()
        return jsonify([{"nr": nr, "adresse": ab.stand.url, "online": ab.stand.online}
                        for nr, ab in zen.staende.items()])

    # ---- Übersicht aller Stände
    @app.route("/api/uebersicht")
    def uebersicht():
        return jsonify([ab.zustand() for ab in zen.staende.values()])

    @app.route("/api/alle/serie_start", methods=["POST"])
    def alle_start():
        n = 0
        for ab in zen.staende.values():
            if ab.aktiv and ab.phase == "bereit":
                n += 1 if ab.serie_starten() else 0
        return ok(gestartet=n)

    @app.route("/api/belegen", methods=["POST"])
    def belegen():
        """Mehrere Stände auf einmal mit Schützen belegen (z. B. ein Squad)."""
        d = request.get_json(force=True)
        disz = next((x for x in disziplinen if x["id"] == d.get("disziplin_id")), None)
        if d.get("modus", "match") == "match" and not disz:
            return ok(ok=False, fehler="Disziplin fehlt")
        n = 0
        for nr, sid in d.get("zuordnung", {}).items():
            ab = zen.get(nr)
            if ab is None or not sid:
                continue
            s = db.eins("SELECT * FROM schuetzen WHERE id=?", (sid,))
            k = kaliber_setzen(ab, (d.get("kaliber_je") or {}).get(nr) or d.get("kaliber"))
            ab.starten(d.get("modus", "match"), d["bewerb"], disz, s, k)
            n += 1
        return ok(belegt=n)

    # ---- je Stand
    @app.route("/api/s/<nr>/zustand")
    def zustand(nr):
        return jsonify(ablauf_oder_404(nr).zustand())

    @app.route("/api/s/<nr>/bild.jpg")
    def bild(nr):
        m = request.args.get("markiert")
        return jpg(ablauf_oder_404(nr).stand.jpeg(int(request.args.get("b", 1100)),
                                                  int(m) if m not in (None, "") else None,
                                                  int(request.args.get("q", 85))))

    @app.route("/api/s/<nr>/live.jpg")
    def live(nr):
        d = ablauf_oder_404(nr).stand.roh_get("/s/live.jpg?b=%d" % int(request.args.get("b", 1100)))
        return jpg(d or _platzhalter_jpeg("Stand %s nicht erreichbar" % nr))

    @app.route("/api/s/<nr>/laser", methods=["POST"])
    def laser(nr):
        d = request.get_json(silent=True, force=True) or {}
        r = ablauf_oder_404(nr).stand.laser(d.get("an"))
        return jsonify(r or {"ok": False})

    @app.route("/api/s/<nr>/kamerabild.jpg")
    def kamerabild(nr):
        """Kamerabild in voller Auflösung zum Herunterladen (Schärfe prüfen, zur Auswertung einschicken)."""
        d = ablauf_oder_404(nr).stand.roh_get("/s/roh.jpg", timeout=20)
        if not d:
            return Response("Kein Kamerabild", status=503)
        name = "Kamerabild-Stand%s-%s.jpg" % (nr, dt.datetime.now().strftime("%Y-%m-%d_%H-%M"))
        return Response(d, mimetype="image/jpeg",
                        headers={"Content-Disposition": "attachment; filename=" + name, "Cache-Control": "no-store"})

    @app.route("/api/s/<nr>/fokus.jpg")
    def fokus(nr):
        d = ablauf_oder_404(nr).stand.roh_get("/s/fokus.jpg")
        return jpg(d or _platzhalter_jpeg("Stand %s nicht erreichbar" % nr))

    @app.route("/api/s/<nr>/lauf/start", methods=["POST"])
    def lauf_start(nr):
        ab = ablauf_oder_404(nr)
        d = request.get_json(force=True)
        disz = next((x for x in disziplinen if x["id"] == d.get("disziplin_id")), None)
        if d["modus"] == "match" and not disz:
            return ok(ok=False, fehler="Disziplin fehlt")
        s = db.eins("SELECT * FROM schuetzen WHERE id=?", (d["schuetze_id"],)) if d.get("schuetze_id") else None
        if d.get("stamm") and d["modus"] == "training":
            s = {"id": None, "vorname": cfg.get("stammschuetze") or "Roland", "nachname": "",
                 "verein": "", "klasse": "", "stamm": True}
        k = kaliber_setzen(ab, d.get("kaliber"))
        ab.starten(d["modus"], d["bewerb"], disz, s, k)
        return ok()

    @app.route("/api/s/<nr>/lauf/<aktion>", methods=["POST"])
    def lauf_aktion(nr, aktion):
        ab = ablauf_oder_404(nr)
        d = request.get_json(silent=True, force=True) or {}
        if aktion == "serie_start":
            ab.serie_starten()
        elif aktion == "serie_ende":
            ab.serie_beenden()
        elif aktion == "bestaetigen":
            ab.serie_bestaetigen()
        elif aktion == "abbrechen":
            ab.abbrechen()
        elif aktion == "neue_scheibe":
            if d.get("speichern"):
                ab.training_speichern()
            ab.stand.neue_scheibe()
        elif aktion == "nullstellen":
            # vorhandene Löcher/Fehlerkennungen verwerfen, nur neue Löcher werten (nichts speichern)
            with ab.lock:
                ab._cache = []
                ab._sperre_bis = time.time() + 3.0
            ab.stand.nullstellen()
        elif aktion == "training_ende":
            info = {"sitzung": ab.sitzung, "bewerb": ab.bewerb, "name": anzeigename(ab.schuetze),
                    "stamm": bool((ab.schuetze or {}).get("stamm"))}
            if d.get("speichern"):
                ab.training_speichern()
            ab.abbrechen()
            return ok(**info)
        else:
            return ok(ok=False, fehler="unbekannt")
        return ok()

    @app.route("/api/s/<nr>/treffer/<aktion>", methods=["POST"])
    def treffer(nr, aktion):
        ab = ablauf_oder_404(nr)
        d = request.get_json(force=True)
        if aktion == "wert":
            d["wert"] = ta.X_WERT if str(d["wert"]).upper() == "X" else int(d["wert"])
        r = ab.stand.treffer_aktion(aktion, d)
        return ok(ok=r.get("ok", False), fehler=r.get("fehler"))

    # ---- Zonen (PPC/PP1) – eingelernt auf einem Stand, dann an alle verteilt
    @app.route("/api/s/<nr>/zonen/<aktion>", methods=["POST"])
    def zonen(nr, aktion):
        ab = ablauf_oder_404(nr)
        d = request.get_json(silent=True, force=True) or {}
        if aktion == "klick":
            d["wert"] = ta.X_WERT if str(d["wert"]).upper() == "X" else int(d["wert"])
        r = ab.stand._post("/s/zonen/" + aktion, d)
        return ok(ok=r.get("ok", False), fehler=r.get("fehler"))

    @app.route("/api/s/<nr>/zonen/bild.jpg")
    def zonen_bild(nr):
        d = ablauf_oder_404(nr).stand.roh_get("/s/zonen/bild.jpg")
        return jpg(d or _platzhalter_jpeg("Stand %s nicht erreichbar" % nr))

    @app.route("/api/zonen/verteilen", methods=["POST"])
    def zonen_verteilen():
        d = request.get_json(force=True)
        quelle = zen.get(d["von"])
        daten = quelle.stand.roh_get("/s/zonen/datei/" + d["scheibe"]) if quelle else None
        if not daten or not daten.startswith(b"\x89PNG"):
            return ok(ok=False, fehler="Auf Stand %s sind noch keine Zonen gespeichert" % d["von"])
        with open(os.path.join(DATEN, "zonen_%s.png" % d["scheibe"]), "wb") as fh:
            fh.write(daten)  # Sicherung in der Zentrale
        ok_n, fehler = 0, []
        for nr, ab in zen.staende.items():
            if nr == str(d["von"]):
                continue
            r = ab.stand._post("/s/zonen/datei/" + d["scheibe"], roh=daten)
            if r.get("ok"):
                ok_n += 1
            else:
                fehler.append(nr)
        return ok(verteilt=ok_n, fehler_staende=fehler)

    # ---- Schützen
    @app.route("/api/schuetzen", methods=["GET", "POST"])
    def schuetzen():
        if request.method == "POST":
            d = request.get_json(force=True)
            werte = [d.get(k, "") for k in ("startnr", "nachname", "vorname", "verein", "klasse", "stand",
                                            "disziplin", "squad")]
            if d.get("id"):
                db.tu("UPDATE schuetzen SET startnr=?,nachname=?,vorname=?,verein=?,klasse=?,stand=?,disziplin=?,"
                      "squad=? WHERE id=?", werte + [d["id"]])
            else:
                d["id"] = db.tu("INSERT INTO schuetzen(startnr,nachname,vorname,verein,klasse,stand,disziplin,squad,"
                                "quelle) VALUES(?,?,?,?,?,?,?,?,'Hand')", werte)
            return ok(id=d["id"])
        return jsonify(db.alle("SELECT * FROM schuetzen ORDER BY nachname COLLATE NOCASE, vorname"))

    @app.route("/api/schuetzen/<int:sid>", methods=["DELETE"])
    def schuetze_loeschen(sid):
        db.tu("DELETE FROM schuetzen WHERE id=?", (sid,))
        return ok()

    @app.route("/api/import", methods=["POST"])
    def import_():
        f = request.files.get("datei")
        if not f:
            return ok(ok=False, fehler="keine Datei")
        try:
            return ok(**importiere(db, f.filename, f.read()))
        except Exception as e:
            return ok(ok=False, fehler=str(e))

    # ---- Disziplinen
    @app.route("/api/disziplinen", methods=["GET", "POST"])
    def disz():
        if request.method == "POST":
            d = request.get_json(force=True)
            if not d.get("id"):
                d["id"] = uuid.uuid4().hex[:8]
            for a in d["abschnitte"]:
                a["schuss"] = int(a.get("schuss") or 0)
                a["zeit_s"] = int(a.get("zeit_s") or 0)
                a["probe"] = bool(a.get("probe"))
            i = next((k for k, x in enumerate(disziplinen) if x["id"] == d["id"]), None)
            if i is None:
                disziplinen.append(d)
            else:
                disziplinen[i] = d
            json_speichern(disz_pfad, disziplinen)
            return ok(id=d["id"])
        return jsonify(disziplinen)

    @app.route("/api/disziplinen/<did>", methods=["DELETE"])
    def disz_loeschen(did):
        disziplinen[:] = [x for x in disziplinen if x["id"] != did]
        json_speichern(disz_pfad, disziplinen)
        return ok()

    # ---- Ergebnisse
    @app.route("/api/ergebnisse")
    def erg():
        a = request.args
        return jsonify(ergebnisse(db, a.get("bewerb") or None, a.get("disziplin") or None,
                                  a.get("modus", "match") or None, a.get("klasse") or None))

    # ---- Trainingsanalyse
    @app.route("/api/analyse")
    def api_analyse():
        a = request.args
        name = a.get("name") or cfg.get("stammschuetze") or "Roland"
        bewerb = a.get("bewerb") or "praezision"
        live, sitzung, live_k = None, a.get("sitzung") or None, None
        if a.get("stand"):
            ab = zen.get(a["stand"])
            if ab and ab.modus == "training" and anzeigename(ab.schuetze) == name and ab.bewerb == bewerb:
                sitzung = sitzung or ab.sitzung
                if sitzung == ab.sitzung:
                    live, live_k = ab.live_treffer(), ab.kaliber
        kf = a.get("kaliber") or None
        erg = an.analyse(db, name, bewerb, sitzung, live, cfg.get("hand", "rechts"), cfg.get("kaliber", 9.0),
                         float(kf) if kf else None, live_k)
        sch = ta.SCHEIBEN[BEWERBE[bewerb]["scheiben"][0]]
        erg["scheibe"] = {"typ": sch["typ"], "ringe_mm": sch.get("ringe_mm"), "innenzehner_mm": sch.get("innenzehner_mm"),
                          "spiegel_mm": sch.get("spiegel_mm"), "silhouette_mm": sch.get("silhouette_mm"),
                          "name": sch["name"]}
        erg.setdefault("kaliber", cfg.get("kaliber", 9.0))
        return jsonify(erg)

    @app.route("/api/analyse/namen")
    def api_analyse_namen():
        z = db.alle("SELECT name, COUNT(*) n FROM durchgaenge WHERE modus='training' AND status='fertig' "
                    "AND name!='(ohne Name)' GROUP BY name ORDER BY n DESC")
        namen = [x["name"] for x in z]
        st = cfg.get("stammschuetze") or "Roland"
        return jsonify([st] + [n for n in namen if n != st])

    @app.route("/api/klassen")
    def klassen():
        return jsonify([r["klasse"] for r in db.alle(
            "SELECT DISTINCT klasse FROM durchgaenge WHERE klasse!='' ORDER BY klasse")])

    @app.route("/api/ergebnisse.csv")
    def erg_csv():
        a = request.args
        zeilen = ergebnisse(db, a.get("bewerb") or None, a.get("disziplin") or None,
                            a.get("modus", "match") or None, a.get("klasse") or None)
        n = max([len(z["serien"]) for z in zeilen] + [0])
        out = io.StringIO()
        w = csv.writer(out, delimiter=";")
        w.writerow(["Rang", "Name", "Verein", "Klasse", "Stand", "Bewerb", "Disziplin", "Datum"] +
                   ["S%d" % (i + 1) for i in range(n)] + ["Gesamt", "X", "Zehner", "Status"])
        for z in zeilen:
            w.writerow([z["rang"], z["name"], z["verein"], z["klasse"], z["stand"],
                        BEWERBE.get(z["bewerb"], {}).get("name", z["bewerb"]), z["disziplin_name"],
                        (z["beginn"] or "")[:16].replace("T", " ")] +
                       [s["summe"] for s in z["serien"]] + [""] * (n - len(z["serien"])) +
                       [z["gesamt"], z["x"], z["zehner"], z["status"]])
        daten = out.getvalue().encode("utf-8-sig")
        name = dt.datetime.now().strftime("ergebnisse_%Y%m%d_%H%M.csv")
        with open(os.path.join(DATEN, name), "wb") as fh:
            fh.write(daten)
        return Response(daten, mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=" + name})

    @app.route("/api/durchgang/<int:did>", methods=["GET", "DELETE"])
    def durchgang(did):
        if request.method == "DELETE":
            for s in db.alle("SELECT id FROM serien WHERE durchgang_id=?", (did,)):
                db.tu("DELETE FROM treffer WHERE serie_id=?", (s["id"],))
            db.tu("DELETE FROM serien WHERE durchgang_id=?", (did,))
            db.tu("DELETE FROM durchgaenge WHERE id=?", (did,))
            return ok()
        d = db.eins("SELECT * FROM durchgaenge WHERE id=?", (did,))
        d["serien"] = db.alle("SELECT * FROM serien WHERE durchgang_id=? ORDER BY idx", (did,))
        for s in d["serien"]:
            s["treffer"] = [ta.wert_text(t["wert"]) for t in
                            db.alle("SELECT wert FROM treffer WHERE serie_id=? ORDER BY nr", (s["id"],))]
        return jsonify(d)

    @app.route("/bilder/<path:name>")
    def bilder(name):
        return send_from_directory(os.path.join(DATEN, "bilder"), name)

    app.zentrale = zen
    app.db = db
    return app


class KeineKamera:
    """Ersatz-Bildquelle, wenn die Kamera fehlt: liefert keine Bilder, nur den Fehlertext."""
    def __init__(self, fehler):
        self.fehler = fehler

    def bild(self):
        time.sleep(0.5)
        return None


def main():
    p = argparse.ArgumentParser(description="Zentrale / Kampfrichter-Station")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--daten", default=DATEN)
    p.add_argument("--lokal", metavar="STANDNR",
                   help="Kamera an diesem Pi zusätzlich als Stand STANDNR betreiben")
    p.add_argument("--drehen", type=int, default=0, choices=[0, 90, 180, 270])
    p.add_argument("--quelle", default="pi")
    p.add_argument("--breite", type=int, default=4056, help="Kamera-Auflösung (Standard: volle Auflösung für das 100-mm-Objektiv)")
    p.add_argument("--hoehe", type=int, default=3040, help="Kamera-Auflösung (Standard: volle Auflösung)")
    p.add_argument("--mittelung", type=int, default=3)
    p.add_argument("--laser-pin", type=int, default=0, help="GPIO eines Ziel-Lasers, z. B. 17 (Standard 0 = kein Laser)")
    a = p.parse_args()
    if a.lokal:
        from stand import Stand
        from stand_dienst import baue_stand_app
        try:
            quelle = ta.Bildquelle(a.quelle, a.breite, a.hoehe, a.mittelung, drehen=a.drehen)
        except (Exception, SystemExit) as e:
            # Ohne Kamera trotzdem starten: die Oberfläche zeigt den Fehler, statt gar nicht erreichbar zu sein
            print("FEHLER Kamera:", e)
            quelle = KeineKamera("Kamera nicht gefunden – Strom ab, Kamerakabel an beiden Enden prüfen, "
                                 "dann neu starten (%s)" % str(e)[:80])
        from stand import Laser
        st = Stand(quelle, laser=Laser(a.laser_pin))
        threading.Thread(target=lambda: baue_stand_app(st).run(host="127.0.0.1", port=8081, threaded=True),
                         daemon=True).start()
        pfad = os.path.join(a.daten, "staende.json")
        os.makedirs(a.daten, exist_ok=True)
        liste = json_laden(pfad, [])
        liste = [e for e in liste if str(e["nr"]) != str(a.lokal)] + [{"nr": str(a.lokal), "adresse": "http://127.0.0.1:8081"}]
        json_speichern(pfad, liste)
    app = baue_app(a.daten)
    print("Zentrale: http://<Adresse dieses Geräts>:%d" % a.port)
    app.run(host="0.0.0.0", port=a.port, threaded=True)


if __name__ == "__main__":
    main()
