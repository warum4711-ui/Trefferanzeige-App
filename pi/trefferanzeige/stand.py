# -*- coding: utf-8 -*-
"""
Stand-Engine: läuft im Hintergrund, holt laufend Kamerabilder, erkennt die
Scheibe und neue Treffer. Die Oberfläche (stand_dienst.py / zentrale.py) fragt den Zustand ab und
steuert Serien, Korrekturen usw.
"""
import math
import threading
import time

import cv2
import numpy as np

import trefferanzeige as ta


class Laser:
    """Ziel-Laser am Kamerastativ, geschaltet über einen GPIO-Pin (über Transistor, siehe Anleitung).
    pin=0 oder kein GPIO vorhanden (z. B. am PC): Laser nicht verfügbar, alle Aufrufe tun nichts."""

    def __init__(self, pin=17):
        self.pin = pin
        self.dev = None
        self.fehler = None
        if not pin:
            self.fehler = "abgeschaltet"
            return
        try:
            from gpiozero import OutputDevice
            self.dev = OutputDevice(pin, active_high=True, initial_value=False)
        except Exception as e:
            self.fehler = str(e)[:120]

    @property
    def verfuegbar(self):
        return self.dev is not None

    def setzen(self, an):
        if self.dev is not None:
            try:
                self.dev.on() if an else self.dev.off()
            except Exception as e:  # pragma: no cover
                self.fehler = str(e)[:120]


class Stand:
    LASER_MAX_S = 120          # Laser schaltet spätestens nach 2 Minuten selbst ab
    LASER_NACHLAUF_S = 1.5     # so lange nach dem Ausschalten noch keine Auswertung (letztes Bild mit Punkt)

    def __init__(self, quelle, kaliber=9.0, schwelle=28, pause_s=0.3, neu_nach=8, laser=None):
        self.quelle = quelle  # Objekt mit .bild() -> BGR-Bild oder None
        self.laser = laser if laser is not None else Laser(0)
        self._laser_bis = 0.0      # >0: Laser an bis zu diesem Zeitpunkt
        self._laser_aus = 0.0      # Zeitpunkt des letzten Ausschaltens
        self.lock = threading.RLock()
        self.kaliber = kaliber
        self.erk = ta.Treffererkennung(kaliber, schwelle, max(6, schwelle // 3))
        self.pause_s = pause_s
        self.neu_nach = neu_nach
        self.auto_neue_scheibe = True   # im Training: Scheibenwechsel selbst erkennen
        self.erfassen = True            # neue Treffer erkennen?
        self.on_treffer = None          # Rückruf bei neuem Treffer
        self.letztes_bild = None
        self.fokus_wert = 0.0
        self.version = 0
        self._laeuft = True
        self._belichtung_neu = False
        self._belichtung_zeit = 0.0
        self._ohne_bild = 0
        self.set_scheibe("praezision")
        self._thread = threading.Thread(target=self._schleife, daemon=True)
        self._thread.start()

    # ------------------------------------------------------------ Zustand
    def set_scheibe(self, key):
        with self.lock:
            self.key = key
            self.sch = ta.SCHEIBEN[key]
            self.zonen = ta.erzeuge_zonen(key, self.sch)
            self.neue_scheibe()
            self._belichtung_neu = True   # bei jedem Start eines Trainings/Matches Belichtung neu messen

    # ------------------------------------------------------------ Ziel-Laser
    @property
    def laser_an(self):
        return self._laser_bis > 0

    def laser_setzen(self, an):
        """Laser zum Ausrichten ein/aus. Solange er leuchtet, ruht die Treffererkennung
        (der rote Punkt auf der Scheibe würde sonst als Treffer gezählt)."""
        with self.lock:
            if an and self.laser.verfuegbar:
                self.laser.setzen(True)
                self._laser_bis = time.time() + self.LASER_MAX_S
            elif self._laser_bis:
                self.laser.setzen(False)
                self._laser_bis = 0.0
                self._laser_aus = time.time()
                self.status = "bereit" if self.M is not None else "Suche Scheibe ..."
            self.version += 1

    def neue_scheibe(self):
        """Scheibe neu suchen und Referenz neu aufnehmen; Trefferliste leeren."""
        self.laser_setzen(False)
        with self.lock:
            self.M = None
            self.ref = None
            self.ref_bgr = None
            self.treffer = []
            self.kandidat = None
            self.stoerung = 0
            self.status = "Suche Scheibe ..."
            self._reset_zeit = time.time()
            self.version += 1

    def nullstellen(self):
        """Scheibe bleibt erkannt, das aktuelle Bild wird neue Referenz: alle bisher sichtbaren Löcher
        (alte Einschüsse, Fehlerkennungen) zählen nicht mehr, nur neue Löcher werden gewertet.
        Die bisherige Trefferliste wird verworfen (nicht gespeichert)."""
        if self.laser_an:
            self.laser_setzen(False)
            time.sleep(self.LASER_NACHLAUF_S)   # Referenz nicht mit Laserpunkt aufnehmen
        with self.lock:
            if self.M is None or self.letztes_bild is None:
                self.neue_scheibe()
                return False
            self.ref_bgr = self._kanon(self.letztes_bild)
            self.ref = cv2.cvtColor(self.ref_bgr, cv2.COLOR_BGR2GRAY)
            self.treffer = []
            self.kandidat = None
            self.stoerung = 0
            self.status = "bereit"
            self.version += 1
            return True

    def belichtung_pruefen(self):
        """Beim nächsten Durchlauf Belichtung neu messen (z. B. Licht wurde nach dem Einschalten aufgedreht)."""
        self._belichtung_neu = True

    @property
    def bereit(self):
        return self.ref is not None

    def set_kaliber(self, k):
        with self.lock:
            self.kaliber = float(k)
            self.erk = ta.Treffererkennung(self.kaliber, self.erk.schwelle, self.erk.schwelle_schwarz)
            self._neu_bewerten()

    def set_schwelle(self, s):
        with self.lock:
            self.erk.schwelle = int(s)
            self.erk.schwelle_schwarz = max(5, int(s) // 3)

    def _neu_bewerten(self):
        for t in self.treffer:
            if not t.get("wert_fix"):
                t["wert"] = ta.bewerte(self.zonen, t["x"], t["y"], self.kaliber, self.sch)
            t["knapp"] = ta.knapp(t["x"], t["y"], self.kaliber, self.sch)
        self.version += 1

    def zonen_neu_laden(self):
        with self.lock:
            self.zonen = ta.erzeuge_zonen(self.key, self.sch)
            self._neu_bewerten()

    # ---------------------------------------------------------- Treffer
    def _treffer_neu(self, x, y, hand=False):
        t = {"x": float(x), "y": float(y), "hand": hand, "zeit": time.time(),
             "wert": ta.bewerte(self.zonen, x, y, self.kaliber, self.sch),
             "knapp": ta.knapp(x, y, self.kaliber, self.sch), "wert_fix": False}
        self.treffer.append(t)
        self.version += 1
        if self.on_treffer:
            try:
                self.on_treffer(t)
            except Exception as e:  # pragma: no cover
                print("on_treffer:", e)
        return t

    def hand_treffer(self, x, y):
        with self.lock:
            return self._treffer_neu(x, y, hand=True)

    def treffer_loeschen(self, i):
        with self.lock:
            if 0 <= i < len(self.treffer):
                self.treffer.pop(i)
                self.version += 1

    def treffer_wert(self, i, wert):
        with self.lock:
            if 0 <= i < len(self.treffer):
                self.treffer[i]["wert"] = int(wert)
                self.treffer[i]["wert_fix"] = True
                self.treffer[i]["knapp"] = False
                self.version += 1

    def treffer_verschieben(self, i, x, y):
        with self.lock:
            if 0 <= i < len(self.treffer):
                t = self.treffer[i]
                t["x"], t["y"] = float(x), float(y)
                t["wert"] = ta.bewerte(self.zonen, x, y, self.kaliber, self.sch)
                t["knapp"] = ta.knapp(x, y, self.kaliber, self.sch)
                t["wert_fix"] = False
                self.version += 1

    def treffer_mm(self, t):
        W, H = ta.kanon_groesse(self.sch)
        return (t["x"] - W / 2.0) / ta.SKALA, (H / 2.0 - t["y"]) / ta.SKALA

    # ---------------------------------------------------------- Schleife
    def stop(self):
        self._laeuft = False

    def _belichtung(self, bild):
        """Belichtung neu einstellen, wenn verlangt oder wenn beim Suchen das Bild über-/unterbelichtet ist."""
        neu_messen = getattr(self.quelle, "belichtung_neu", None)
        if neu_messen is None or self.M is not None:
            return False
        jetzt = time.time()
        if not self._belichtung_neu:
            if jetzt - self._belichtung_zeit < 15:
                return False
            p95 = float(np.percentile(bild[::16, ::16], 95))
            if 60 <= p95 <= 250:
                return False
        self._belichtung_neu = False
        self._belichtung_zeit = jetzt
        self.status = "Belichtung wird eingestellt ..."
        neu_messen()
        with self.lock:
            self._reset_zeit = time.time()
        return True

    def _schleife(self):
        while self._laeuft:
            t_aufnahme = time.time()
            try:
                bild = self.quelle.bild()
            except Exception as e:  # pragma: no cover
                print("Kamerafehler:", e)
                bild = None
            if bild is None:
                self._ohne_bild += 1
                if self._ohne_bild >= 10:
                    self.status = getattr(self.quelle, "fehler", None) or \
                        "Kein Kamerabild – Kamera und Kabel prüfen"
                time.sleep(0.5)
                continue
            self._ohne_bild = 0
            try:
                if self._belichtung(bild):
                    continue
            except Exception as e:  # pragma: no cover
                print("Belichtung:", e)
            with self.lock:
                self.letztes_bild = bild
                if self._laser_bis and time.time() > self._laser_bis:
                    self.laser_setzen(False)       # Sicherheitsabschaltung
                if self._laser_bis or t_aufnahme < self._laser_aus + self.LASER_NACHLAUF_S:
                    self.status = "Laser an – Erkennung pausiert" if self._laser_bis else self.status
                    time.sleep(self.pause_s)
                    continue                       # Laserpunkt nicht als Treffer werten
                if self.M is None and t_aufnahme < self._reset_zeit + 0.3:
                    continue  # Bild stammt noch von vor dem Scheibenwechsel
                try:
                    self._schritt(bild)
                except Exception as e:  # pragma: no cover
                    print("Auswertefehler:", e)
            time.sleep(self.pause_s)

    def _kanon(self, bild):
        W, H = ta.kanon_groesse(self.sch)
        return cv2.warpAffine(bild, self.M, (W, H), flags=cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=(60, 60, 60))

    def _schritt(self, bild):
        if self.M is None:
            self.M = ta.erkenne_scheibe(bild, self.sch)
            if self.M is None:
                self.status = "Suche Scheibe ... (%s)" % self.sch["name"]
                return
            self.ref_bgr = self._kanon(bild)
            self.ref = cv2.cvtColor(self.ref_bgr, cv2.COLOR_BGR2GRAY)
            self.status = "bereit"
            self.version += 1
            return
        cur_bgr = self._kanon(bild)
        cur = ta.Treffererkennung.ausrichten(self.ref, cv2.cvtColor(cur_bgr, cv2.COLOR_BGR2GRAY))
        loecher, anteil = self.erk.vergleiche(self.ref, cur)
        if anteil > 0.03:
            self.stoerung += 1
            self.kandidat = None
            self.status = "Störung im Bild"
            if self.auto_neue_scheibe and self.stoerung >= self.neu_nach:
                self.neue_scheibe()
            return
        self.stoerung = 0
        if not loecher:
            self.kandidat = None
            self.status = "bereit"
            return
        if self.kandidat is not None and len(self.kandidat) == len(loecher) and all(
                min(math.hypot(x - kx, y - ky) for kx, ky in self.kandidat) < 4 * ta.SKALA
                for x, y in loecher):
            if self.erfassen:
                for x, y in loecher:
                    self._treffer_neu(x, y)
            self.ref = cur
            self.ref_bgr = cur_bgr
            self.kandidat = None
            self.status = "bereit"
            self.version += 1
        else:
            self.kandidat = loecher
            self.status = "prüfe ..."

    # ------------------------------------------------------------ Bilder
    def jpeg(self, breite=1100, markiert=None, qualitaet=85):
        with self.lock:
            if self.ref_bgr is not None:
                img = self.ref_bgr.copy()
                r = int(round(self.kaliber / 2.0 * ta.SKALA))
                n = len(self.treffer)
                for i, t in enumerate(self.treffer):
                    p = (int(t["x"]), int(t["y"]))
                    farbe = (0, 0, 255) if i == n - 1 else (0, 200, 0)
                    if markiert == i:
                        farbe = (255, 160, 0)
                        cv2.circle(img, p, r + 14, farbe, 4)
                    cv2.circle(img, p, r, farbe, 3)
                    cv2.putText(img, str(i + 1), (p[0] + r + 4, p[1] - r), cv2.FONT_HERSHEY_SIMPLEX,
                                1.2, farbe, 3, cv2.LINE_AA)
            elif self.letztes_bild is not None:
                return self.live_jpeg(breite, qualitaet)
            else:
                img = np.full((600, 800, 3), 40, np.uint8)
                cv2.putText(img, "keine Kamera", (200, 300), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 255), 3)
        f = breite / float(img.shape[1])
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, qualitaet])[1].tobytes()

    def live_jpeg(self, breite=1100, qualitaet=80):
        """Live-Kamerabild zum Ausrichten: Fadenkreuz in der Bildmitte, erkannte Scheibe grün umrandet."""
        with self.lock:
            bild = self.letztes_bild
            M, sch, status = self.M, self.sch, self.status
        if bild is None:
            img = np.full((600, 800, 3), 40, np.uint8)
            cv2.putText(img, "kein Kamerabild", (170, 300), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 255), 3)
            return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, qualitaet])[1].tobytes()
        f = breite / float(bild.shape[1])
        img = cv2.resize(bild, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]
        if M is not None:  # Umriss der erkannten Scheibe ins Kamerabild zurückrechnen
            W, H = ta.kanon_groesse(sch)
            inv = cv2.invertAffineTransform(M)
            ecken = np.array([[0, 0], [W, 0], [W, H], [0, H]], np.float32).reshape(-1, 1, 2)
            pts = cv2.transform(ecken, inv).reshape(-1, 2) * f
            cv2.polylines(img, [pts.astype(np.int32)], True, (0, 220, 0), 3, cv2.LINE_AA)
        gelb = (0, 220, 255)
        cv2.line(img, (w // 2 - 40, h // 2), (w // 2 + 40, h // 2), gelb, 2, cv2.LINE_AA)
        cv2.line(img, (w // 2, h // 2 - 40), (w // 2, h // 2 + 40), gelb, 2, cv2.LINE_AA)
        cv2.circle(img, (w // 2, h // 2), 60, gelb, 1, cv2.LINE_AA)
        farbe = (0, 200, 0) if M is not None else (0, 0, 255)
        text = status.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss").replace("–", "-")
        cv2.rectangle(img, (0, 0), (w, 44), (0, 0, 0), -1)
        cv2.putText(img, text, (14, 31), cv2.FONT_HERSHEY_SIMPLEX, 0.9, farbe, 2, cv2.LINE_AA)
        return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, qualitaet])[1].tobytes()

    def fokus_jpeg(self):
        with self.lock:
            bild = self.letztes_bild
        if bild is None:
            return self.jpeg()
        h, w = bild.shape[:2]
        cw, ch = min(w, 1000), min(h, 750)
        x0, y0 = (w - cw) // 2, (h - ch) // 2
        crop = bild[y0:y0 + ch, x0:x0 + cw].copy()
        self.fokus_wert = ta.schaerfe(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY))
        return cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()

    def roh_jpeg(self):
        """Unverändertes Kamerabild in voller Auflösung (zum Einschicken / Prüfen der Schärfe)."""
        with self.lock:
            bild = self.letztes_bild
        if bild is None:
            return None
        return cv2.imencode(".jpg", bild, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()

    def zonen_jpeg(self, zonen, breite=1100):
        with self.lock:
            if self.ref_bgr is None:
                return self.jpeg(breite)
            vis = self.ref_bgr.copy()
        farben = cv2.applyColorMap((np.arange(256) * 20 % 256).astype(np.uint8),
                                   cv2.COLORMAP_JET).reshape(256, 3)
        sel = zonen > 0
        vis[sel] = (0.5 * vis[sel] + 0.5 * farben[zonen][sel]).astype(np.uint8)
        f = breite / float(vis.shape[1])
        vis = cv2.resize(vis, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()

    def kanon_groesse(self):
        return ta.kanon_groesse(self.sch)
