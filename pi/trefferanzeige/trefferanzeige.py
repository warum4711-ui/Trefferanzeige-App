#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Optische Trefferanzeige für Papierscheiben (Raspberry Pi 4 + HQ Camera)
=======================================================================

Kamera steht an der Feuerlinie (ca. 25 m vor der Scheibe) mit Teleobjektiv.
Die Software
  * erkennt die Scheibe selbstständig (schwarzer Spiegel bzw. Silhouette),
  * entzerrt das Bild auf einen festen Maßstab (mm),
  * erkennt neue Einschusslöcher durch Vorher/Nachher-Vergleich,
  * wertet nach ISSF-Regel (Berührung der Ringlinie zählt den höheren Wert),
  * zeigt alles auf dem Bildschirm beim Schützen an und protokolliert als CSV.

Scheiben:  1 = 25 m Präzision   2 = 25 m Schnellfeuer/Duell
           3 = PPC 1500         4 = PP1   (Zonen einmalig mit Taste Z einlernen)

Tasten:    N neue Scheibe   F Fokus-Hilfe   Z Zonen einlernen   U letzten Treffer löschen
           S Bild+Liste speichern   1-4 Scheibentyp   + / - Empfindlichkeit   Q Ende
Maus:      links = Treffer von Hand setzen (z. B. Loch in Loch)
           rechts = nächstgelegenen Treffer löschen

Start:     python3 trefferanzeige.py --scheibe praezision --kaliber 9
Test:      python3 trefferanzeige.py --quelle ordner_mit_bildern --ohne-anzeige
"""

import argparse
import csv
import datetime as dt
import glob
import collections
import math
import os
import sys
import time

import cv2
import numpy as np

HIER = os.path.dirname(os.path.abspath(__file__))
SKALA = 2.0  # Pixel pro mm im entzerrten Scheibenbild (0,5 mm pro Pixel)

# ---------------------------------------------------------------------------
# Scheibendefinitionen (Durchmesser in mm, laut ÖSB/ISSF-Scheibenmaßen)
# ---------------------------------------------------------------------------
SCHEIBEN = {
    "praezision": {
        "name": "25m Praezision",
        "typ": "ringe",
        "spiegel_mm": 200,  # schwarz = Ring 7 bis 10
        "ringe_mm": {10: 50, 9: 100, 8: 150, 7: 200, 6: 250, 5: 300,
                     4: 350, 3: 400, 2: 450, 1: 500},
        "innenzehner_mm": 25,
        "karte_mm": (560, 560),
    },
    "schnellfeuer": {
        "name": "25m Schnellfeuer/Duell",
        "typ": "ringe",
        "spiegel_mm": 500,  # schwarz = Ring 5 bis 10
        "ringe_mm": {10: 100, 9: 180, 8: 260, 7: 340, 6: 420, 5: 500},
        "innenzehner_mm": 50,
        "karte_mm": (560, 560),
    },
    # PPC-Scheiben: Größe der schwarzen Silhouette bitte an einer echten
    # Scheibe nachmessen und hier eintragen (Breite, Höhe in mm)!
    "ppc": {
        "name": "PPC 1500",
        "typ": "zonen",
        "silhouette_mm": (450, 750),  # PLATZHALTER - nachmessen!
        "rand_mm": 40,
    },
    "pp1": {
        "name": "PP1",
        "typ": "zonen",
        "silhouette_mm": (450, 750),  # PLATZHALTER - nachmessen!
        "rand_mm": 40,
    },
}
TASTE_SCHEIBE = {ord("1"): "praezision", ord("2"): "schnellfeuer",
                 ord("3"): "ppc", ord("4"): "pp1"}
X_WERT = 11  # Innenzehner (zählt 10, wird als X angezeigt)


def wert_text(w):
    if w == X_WERT:
        return "X"
    if w <= 0:
        return "0"
    return str(w)


def wert_punkte(w):
    return 10 if w == X_WERT else max(0, w)


# ---------------------------------------------------------------------------
# Kamera / Bildquelle
# ---------------------------------------------------------------------------
class Bildquelle:
    """Pi-Kamera (picamera2), USB-Kamera (Nummer) oder Ordner mit Testbildern."""

    def __init__(self, quelle, breite, hoehe, mittelung=3, wiederholen=4, drehen=0):
        self.mittelung = max(1, mittelung)
        self.drehen = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180,
                       270: cv2.ROTATE_90_COUNTERCLOCKWISE}.get(drehen)
        self.ordner = None
        self.cam = None
        self.cap = None
        if quelle == "pi":
            from picamera2 import Picamera2  # nur auf dem Pi vorhanden
            self.cam = Picamera2()
            # Bildrate egal (Scheibe steht still): 2-10 Bilder/s erlauben, damit die Belichtungs-
            # automatik bei wenig Licht genug Zeit hat. "RGB888" liefert BGR wie OpenCV.
            ctrl = {"FrameDurationLimits": (100000, 500000)}
            try:  # volle Auflösung: 2 Puffer reichen und sparen Speicher (je ca. 37 MB)
                self.cam.configure(self.cam.create_video_configuration(
                    main={"size": (breite, hoehe), "format": "RGB888"}, buffer_count=2, controls=ctrl))
            except Exception as e:  # pragma: no cover
                print("Hinweis: %dx%d nicht möglich (%s) - verwende 2028x1520" % (breite, hoehe, e))
                self.cam.configure(self.cam.create_video_configuration(
                    main={"size": (2028, 1520), "format": "RGB888"}, buffer_count=3, controls=ctrl))
            self.cam.start()
            time.sleep(2.0)
            self._belichtung_festhalten()
        elif os.path.isdir(quelle):
            self.ordner = sorted(glob.glob(os.path.join(quelle, "*.png")) +
                                 glob.glob(os.path.join(quelle, "*.jpg")))
            if not self.ordner:
                sys.exit("Keine Bilder im Ordner " + quelle)
            self.idx = 0
            self.zaehler = 0
            self.wiederholen = wiederholen
        else:
            self.cap = cv2.VideoCapture(int(quelle) if quelle.isdigit() else quelle)
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, breite)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, hoehe)
            if not self.cap.isOpened():
                sys.exit("Kamera/Video nicht verfügbar: " + quelle)

    def belichtung_neu(self):
        """Automatik kurz einschalten, neu messen lassen und wieder festhalten."""
        if self.cam is None:
            return
        try:
            self.cam.set_controls({"AeEnable": True, "AwbEnable": True})
            time.sleep(2.5)
        except Exception as e:  # pragma: no cover
            print("Hinweis: Belichtungsautomatik:", e)
        self._belichtung_festhalten()

    def _belichtung_festhalten(self):
        """Belichtung fixieren, damit Neonlicht-Flackern und Automatik nicht
        als 'Veränderung' erkannt werden. Belichtungszeit auf 10-ms-Raster
        (50 Hz Netz -> 100 Hz Flackern)."""
        try:
            md = self.cam.capture_metadata()
            t = md.get("ExposureTime", 20000)
            g = md.get("AnalogueGain", 1.0)
            t_neu = max(10000, int(round(t / 10000.0)) * 10000)
            g_neu = max(1.0, min(16.0, g * t / float(t_neu)))
            self.cam.set_controls({"AeEnable": False, "AwbEnable": False,
                                   "ExposureTime": t_neu, "AnalogueGain": g_neu})
            time.sleep(0.5)
        except Exception as e:  # pragma: no cover
            print("Hinweis: Belichtung konnte nicht fixiert werden:", e)

    def _einzelbild(self):
        if self.cam is not None:
            return self.cam.capture_array()
        if self.ordner is not None:
            img = cv2.imread(self.ordner[self.idx])
            self.zaehler += 1
            if self.zaehler >= self.wiederholen:
                self.zaehler = 0
                self.idx += 1
            return img
        ok, img = self.cap.read()
        return img if ok else None

    def fertig(self):
        return self.ordner is not None and self.idx >= len(self.ordner)

    def bild(self):
        img = self._gemittelt()
        if img is not None and self.drehen is not None:
            img = cv2.rotate(img, self.drehen)
        return img

    def _gemittelt(self):
        """Mittelt mehrere Bilder -> weniger Rauschen."""
        if self.ordner is not None:
            return self._einzelbild()
        acc = None
        n = 0
        for _ in range(self.mittelung):
            img = self._einzelbild()
            if img is None:
                continue
            if img.ndim == 3 and img.shape[2] == 4:
                img = img[:, :, :3]
            acc = img.astype(np.float32) if acc is None else acc + img
            n += 1
        return None if acc is None else (acc / n).astype(np.uint8)

    def ende(self):
        if self.cam is not None:
            self.cam.stop()
        if self.cap is not None:
            self.cap.release()


# ---------------------------------------------------------------------------
# Scheibenerkennung -> affine Abbildung Kamerabild -> entzerrtes mm-Bild
# ---------------------------------------------------------------------------
def kanon_groesse(sch):
    if sch["typ"] == "ringe":
        w, h = sch["karte_mm"]
    else:
        w = sch["silhouette_mm"][0] + 2 * sch["rand_mm"]
        h = sch["silhouette_mm"][1] + 2 * sch["rand_mm"]
    return int(w * SKALA), int(h * SKALA)


def dunkle_maske(grau):
    blur = cv2.GaussianBlur(grau, (0, 0), 3)
    _, m = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    k = max(5, int(min(grau.shape) * 0.01)) | 1
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE,
                         cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    return m


def finde_spiegel(grau):
    """Sucht die am besten ellipsenförmige dunkle Fläche (schwarzer Spiegel).
    Rückgabe: (cx, cy, a, b, winkel_grad) mit Halbachsen a, b oder None."""
    m = dunkle_maske(grau)
    h, w = m.shape
    cnts, hier = cv2.findContours(m, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    kandidaten = []
    for i, c in enumerate(cnts):
        if hier[0][i][3] != -1:
            continue  # nur Außenränder dunkler Flächen (keine Löcher/Kartenrand)
        flaeche = cv2.contourArea(c)
        if flaeche < 0.002 * h * w or len(c) < 20:
            continue
        x, y, bw, bh = cv2.boundingRect(c)
        if x <= 1 or y <= 1 or x + bw >= w - 1 or y + bh >= h - 1:
            continue  # berührt den Bildrand -> Hintergrund
        (cx, cy), (d1, d2), ang = cv2.fitEllipse(c)
        if d1 <= 0 or d2 <= 0:
            continue
        ell_fl = math.pi * d1 * d2 / 4.0
        rund = min(flaeche, ell_fl) / max(flaeche, ell_fl)
        hull = cv2.convexHull(c)
        solid = flaeche / max(1.0, cv2.contourArea(hull))
        verh = min(d1, d2) / max(d1, d2)
        q = rund * solid * (1.0 if verh > 0.6 else 0.0)
        if q > 0.85:
            kandidaten.append((q, flaeche, (cx, cy, d1 / 2.0, d2 / 2.0, ang)))
    return _mittigste(kandidaten, w, h)


def ellipsen_punkt(cx, cy, a, b, ang_grad, t_grad):
    th, t = math.radians(ang_grad), math.radians(t_grad)
    x = cx + a * math.cos(t) * math.cos(th) - b * math.sin(t) * math.sin(th)
    y = cy + a * math.cos(t) * math.sin(th) + b * math.sin(t) * math.cos(th)
    return np.array([x, y], np.float32)


def abbildung_ringe(ell, sch):
    cx, cy, a, b, ang = ell
    W, H = kanon_groesse(sch)
    R = sch["spiegel_mm"] / 2.0 * SKALA
    c = np.array([cx, cy], np.float32)
    p0 = ellipsen_punkt(cx, cy, a, b, ang, 0)
    p1 = ellipsen_punkt(cx, cy, a, b, ang, 90)
    u = (p0 - c) / np.linalg.norm(p0 - c)
    v = np.array([-u[1], u[0]], np.float32)
    if np.dot(v, p1 - c) < 0:
        v = -v
    cc = np.array([W / 2.0, H / 2.0], np.float32)
    src = np.float32([c, p0, p1])
    dst = np.float32([cc, cc + R * u, cc + R * v])
    return cv2.getAffineTransform(src, dst)


def _mittigste(kandidaten, w, h):
    """Bei 100 mm Brennweite sieht die Kamera ca. 1,6 x 1,2 m - Nachbarscheiben können im Bild sein.
    Unter den gut passenden Kandidaten (mind. halb so groß wie der größte) gewinnt der zur Bildmitte nächste."""
    if not kandidaten:
        return None
    gross = max(k[1] for k in kandidaten)
    gut = [k for k in kandidaten if k[1] >= 0.5 * gross]

    def abstand(k):
        e = k[2]
        cx, cy = (e[0], e[1]) if isinstance(e, tuple) else cv2.minAreaRect(e)[0]
        return math.hypot(cx - w / 2.0, cy - h / 2.0)
    return min(gut, key=abstand)[2]


def finde_silhouette(grau):
    """Dunkle, kompakte Fläche nahe der Bildmitte, die nicht den Bildrand berührt."""
    m = dunkle_maske(grau)
    h, w = m.shape
    cnts, hier = cv2.findContours(m, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    kandidaten = []
    for i, c in enumerate(cnts):
        if hier[0][i][3] != -1:
            continue
        fl = cv2.contourArea(c)
        x, y, bw, bh = cv2.boundingRect(c)
        if x <= 1 or y <= 1 or x + bw >= w - 1 or y + bh >= h - 1:
            continue
        if fl < 0.01 * h * w:
            continue
        hull_fl = cv2.contourArea(cv2.convexHull(c))
        if fl / max(1.0, hull_fl) < 0.6:
            continue
        kandidaten.append((1.0, fl, c))
    return _mittigste(kandidaten, w, h)


def abbildung_silhouette(kontur, sch):
    box = cv2.boxPoints(cv2.minAreaRect(kontur)).astype(np.float32)
    s = box.sum(1)
    d = box[:, 1] - box[:, 0]
    ol = box[np.argmin(s)]
    orr, ul = box[np.argmin(d)], box[np.argmax(d)]
    sw, sh = sch["silhouette_mm"]
    r = sch["rand_mm"]
    dst = np.float32([[r, r], [r + sw, r], [r, r + sh]]) * SKALA
    return cv2.getAffineTransform(np.float32([ol, orr, ul]), dst)


def erkenne_scheibe(bild, sch):
    grau = cv2.cvtColor(bild, cv2.COLOR_BGR2GRAY)
    if sch["typ"] == "ringe":
        ell = finde_spiegel(grau)
        return None if ell is None else abbildung_ringe(ell, sch)
    k = finde_silhouette(grau)
    return None if k is None else abbildung_silhouette(k, sch)


# ---------------------------------------------------------------------------
# Wertungszonen
# ---------------------------------------------------------------------------
def zonen_datei(key):
    return os.path.join(HIER, "zonen_%s.png" % key)


def erzeuge_zonen(key, sch):
    W, H = kanon_groesse(sch)
    if sch["typ"] == "ringe":
        z = np.zeros((H, W), np.uint8)
        cc = (W // 2, H // 2)
        for wert in sorted(sch["ringe_mm"]):  # außen -> innen
            r = int(round(sch["ringe_mm"][wert] / 2.0 * SKALA))
            cv2.circle(z, cc, r, int(wert), -1, lineType=cv2.LINE_8)
        cv2.circle(z, cc, int(round(sch["innenzehner_mm"] / 2.0 * SKALA)), X_WERT, -1)
        return z
    pfad = zonen_datei(key)
    if os.path.exists(pfad):
        z = cv2.imread(pfad, cv2.IMREAD_GRAYSCALE)
        if z is not None and z.shape == (H, W):
            return z
    return None  # noch nicht eingelernt


def knapp(x, y, kaliber_mm, sch, toleranz_mm=0.6):
    """True, wenn der Lochrand näher als toleranz_mm an einer Ringlinie liegt
    -> Grenzfall, bitte mit Lupe/Messlehre prüfen."""
    if sch is None or sch["typ"] != "ringe":
        return False
    W, H = kanon_groesse(sch)
    rand = math.hypot(x - W / 2.0, y - H / 2.0) / SKALA - kaliber_mm / 2.0
    radien = [d / 2.0 for d in sch["ringe_mm"].values()] + [sch["innenzehner_mm"] / 2.0]
    return min(abs(rand - r) for r in radien) < toleranz_mm


def bewerte(zonen, x, y, kaliber_mm, sch=None):
    """Höchster Zonenwert, den das Geschoß (Kreis mit Kaliber) berührt
    (ISSF: Berührung der Ringlinie zählt den höheren Wert)."""
    if sch is not None and sch["typ"] == "ringe":  # exakt rechnen
        W, H = kanon_groesse(sch)
        rand = math.hypot(x - W / 2.0, y - H / 2.0) / SKALA - kaliber_mm / 2.0
        if rand <= sch["innenzehner_mm"] / 2.0:
            return X_WERT
        for wert in sorted(sch["ringe_mm"], reverse=True):
            if rand <= sch["ringe_mm"][wert] / 2.0:
                return wert
        return 0
    if zonen is None:
        return -1
    r = int(math.ceil(kaliber_mm / 2.0 * SKALA))
    H, W = zonen.shape
    x0, x1 = max(0, int(x) - r), min(W, int(x) + r + 1)
    y0, y1 = max(0, int(y) - r), min(H, int(y) + r + 1)
    if x0 >= x1 or y0 >= y1:
        return 0
    yy, xx = np.mgrid[y0:y1, x0:x1]
    m = (xx - x) ** 2 + (yy - y) ** 2 <= r * r
    ausschnitt = zonen[y0:y1, x0:x1][m]
    return int(ausschnitt.max()) if ausschnitt.size else 0


# ---------------------------------------------------------------------------
# Treffererkennung
# ---------------------------------------------------------------------------
class Treffererkennung:
    def __init__(self, kaliber_mm, schwelle=28, schwelle_schwarz=12):
        self.kaliber = kaliber_mm
        self.schwelle = schwelle
        self.schwelle_schwarz = schwelle_schwarz
        r = 0.9 * kaliber_mm / 2.0 * SKALA  # Papier federt etwas zurück
        self.fl_loch = math.pi * r * r
        self.groessen = collections.deque(maxlen=12)  # gemessene Lochgröße / erwartete (Kaliber-Kontrolle)

    @staticmethod
    def ausrichten(ref, cur):
        """Gleicht kleine Bewegungen der Scheibe/Kamera aus (ECC, halbe Auflösung)."""
        try:
            r = cv2.resize(ref, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            c = cv2.resize(cur, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            warp = np.eye(2, 3, dtype=np.float32)
            krit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-4)
            _, warp = cv2.findTransformECC(r, c, warp, cv2.MOTION_EUCLIDEAN, krit, None, 5)
            warp[:, 2] *= 2.0
            if abs(warp[0, 2]) > 40 or abs(warp[1, 2]) > 40:
                return cur
            return cv2.warpAffine(cur, warp, (cur.shape[1], cur.shape[0]),
                                  flags=cv2.INTER_LINEAR + cv2.WARP_INVERSE_MAP,
                                  borderMode=cv2.BORDER_REPLICATE)
        except cv2.error:
            return cur

    def kaliber_hinweis(self):
        """Passt die gemessene Lochgröße zum eingestellten Kaliber? (ab 4 Löchern)"""
        if len(self.groessen) < 4:
            return ""
        m = sorted(self.groessen)[len(self.groessen) // 2]
        if m > 1.4:
            return "Löcher größer als das eingestellte Kaliber – Kaliber prüfen (sonst Doppeltreffer möglich)"
        if m < 0.55:
            return "Löcher kleiner als das eingestellte Kaliber – Kaliber prüfen"
        return ""

    def vergleiche(self, ref, cur):
        """Rückgabe: (liste neuer Lochpositionen [(x,y)], anteil_veraendert)"""
        # Helligkeit angleichen
        mr, mc = float(ref.mean()), float(cur.mean())
        if mc > 1:
            cur = cv2.convertScaleAbs(cur, alpha=mr / mc)
        d = cv2.absdiff(cv2.GaussianBlur(ref, (5, 5), 0),
                        cv2.GaussianBlur(cur, (5, 5), 0))
        rb = cv2.GaussianBlur(ref, (5, 5), 0)
        # im Schwarzen sind Löcher kontrastärmer -> dort empfindlicher
        dunkel = cv2.erode((rb < 70).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
        schwelle = np.where(dunkel, self.schwelle_schwarz, self.schwelle).astype(np.float32)
        # an Ringlinien/Kanten weniger empfindlich (kleine Restverschiebung)
        gx = cv2.Sobel(rb, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(rb, cv2.CV_32F, 0, 1, ksize=3)
        kante = cv2.dilate(cv2.magnitude(gx, gy), np.ones((3, 3), np.uint8))
        schwelle += 0.12 * kante
        m = (d.astype(np.float32) > schwelle).astype(np.uint8) * 255
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE,
                             cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
        anteil = float(np.count_nonzero(m)) / m.size
        if anteil > 0.03:
            return [], anteil
        n, lab, stats, cents = cv2.connectedComponentsWithStats(m, 8)
        loecher = []
        for i in range(1, n):
            fl = stats[i, cv2.CC_STAT_AREA]
            if fl < 0.35 * self.fl_loch or fl > 8 * self.fl_loch:
                continue
            # Lochgröße unabhängig vom Kontrast schätzen: Fläche über halber Maximal-Differenz
            komp = lab == i
            dmax = float(d[komp].max())
            fl_halb = int(np.count_nonzero(komp & (d >= 0.5 * dmax)))
            verh = fl_halb / self.fl_loch
            if verh < 2.6:
                self.groessen.append(verh)
            anzahl = 1 if verh < 1.6 else int(min(6, round(verh)))
            if anzahl == 1:
                loecher.append((float(cents[i][0]), float(cents[i][1])))
            else:  # mehrere zusammenhängende Löcher -> aufteilen
                ys, xs = np.nonzero(lab == i)
                pts = np.float32(np.column_stack([xs, ys]))
                krit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
                _, _, zentren = cv2.kmeans(pts, anzahl, None, krit, 5, cv2.KMEANS_PP_CENTERS)
                loecher += [(float(p[0]), float(p[1])) for p in zentren]
        return loecher, anteil


# ---------------------------------------------------------------------------
# Anzeige
# ---------------------------------------------------------------------------
FARBE_NEU = (0, 0, 255)
FARBE_ALT = (0, 200, 0)
PANEL_B = 380


def zeichne(kanon_bgr, treffer, sch, kaliber, hoehe, status, schwelle, zonen_fehlen):
    img = kanon_bgr.copy()
    r = int(round(kaliber / 2.0 * SKALA))
    for i, t in enumerate(treffer):
        farbe = FARBE_NEU if i == len(treffer) - 1 else FARBE_ALT
        p = (int(t["x"]), int(t["y"]))
        cv2.circle(img, p, r, farbe, 3)
        cv2.putText(img, str(i + 1), (p[0] + r + 4, p[1] - r), cv2.FONT_HERSHEY_SIMPLEX,
                    1.1, farbe, 3, cv2.LINE_AA)
    f = hoehe / float(img.shape[0])
    img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    panel = np.full((img.shape[0], PANEL_B, 3), 30, np.uint8)
    y = 40
    cv2.putText(panel, sch["name"], (15, y), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    y += 35
    cv2.putText(panel, status, (15, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 220, 255), 1)
    y += 45
    summe = sum(wert_punkte(t["wert"]) for t in treffer if t["wert"] >= 0)
    xs = sum(1 for t in treffer if t["wert"] == X_WERT)
    txt = "Treffer: %d   Summe: %d" % (len(treffer), summe)
    if sch["typ"] == "ringe" or xs:
        txt += "  (%dx X)" % xs
    cv2.putText(panel, txt, (15, y), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
    y += 20
    zeilen = max(1, (panel.shape[0] - y - 90) // 38)
    start = max(0, len(treffer) - zeilen)
    for i in range(start, len(treffer)):
        y += 38
        t = treffer[i]
        w = "?" if t["wert"] < 0 else wert_text(t["wert"])
        farbe = FARBE_NEU if i == len(treffer) - 1 else (220, 220, 220)
        zus = (" (Hand)" if t.get("hand") else "") + ("  knapp!" if t.get("knapp") else "")
        cv2.putText(panel, "%2d:  %s%s" % (i + 1, w, zus), (25, y),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, farbe, 2)
    hinweis = "N neu  F Fokus  Z Zonen  U zurueck  Q Ende"
    cv2.putText(panel, hinweis, (10, panel.shape[0] - 45), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (160, 160, 160), 1)
    cv2.putText(panel, "Empfindlichkeit (+/-): %d" % schwelle, (10, panel.shape[0] - 20),
                cv2.FONT_HERSHEY_SIMPLEX, 0.45, (160, 160, 160), 1)
    if zonen_fehlen:
        cv2.putText(img, "Zonen noch nicht eingelernt - Taste Z", (20, 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 255), 2)
    return np.hstack([img, panel]), f


def schaerfe(grau):
    return float(cv2.Laplacian(grau, cv2.CV_64F).var())


# ---------------------------------------------------------------------------
# Zonen einlernen (für PPC/PP1, funktioniert aber für jede Scheibe)
# ---------------------------------------------------------------------------
def zone_fuellen(grau, x, y, toleranz=14):
    """Fläche um (x, y) bis zur nächsten gedruckten Linie, inkl. Linie selbst."""
    H, W = grau.shape
    maske = np.zeros((H + 2, W + 2), np.uint8)
    cv2.floodFill(grau.copy(), maske, (int(x), int(y)), 0, toleranz, toleranz,
                  4 | cv2.FLOODFILL_MASK_ONLY | cv2.FLOODFILL_FIXED_RANGE | (255 << 8))
    reg = maske[1:-1, 1:-1]
    cnts, _ = cv2.findContours(reg, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    voll = np.zeros_like(reg)
    cv2.drawContours(voll, cnts, -1, 255, -1)  # Zahlen/Löcher in der Zone mitfüllen
    return cv2.dilate(voll, np.ones((5, 5), np.uint8)) > 0  # Ringlinie dazu


def zonen_einlernen(kanon_bgr, key, fenster):
    grau = cv2.GaussianBlur(cv2.cvtColor(kanon_bgr, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    H, W = grau.shape
    zonen = np.zeros((H, W), np.uint8)
    zustand = {"wert": 10}
    f = min(1.0, 950.0 / H)

    def klick(ev, x, y, flags, _):
        if ev != cv2.EVENT_LBUTTONDOWN:
            return
        voll = zone_fuellen(grau, x / f, y / f)
        zonen[voll] = np.maximum(zonen[voll], zustand["wert"])

    cv2.setMouseCallback(fenster, klick)
    farben = cv2.applyColorMap((np.arange(256) * 20 % 256).astype(np.uint8),
                               cv2.COLORMAP_JET).reshape(256, 3)
    while True:
        bunt = farben[zonen]
        vis = kanon_bgr.copy()
        sel = zonen > 0
        vis[sel] = (0.5 * vis[sel] + 0.5 * bunt[sel]).astype(np.uint8)
        vis = cv2.resize(vis, None, fx=f, fy=f)
        cv2.putText(vis, "ZONEN: Wert waehlen (1-9, 0=10, X), dann in Zone klicken",
                    (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
        cv2.putText(vis, "aktueller Wert: %s   S=speichern  R=von vorn  ESC=abbrechen"
                    % wert_text(zustand["wert"]), (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
        cv2.imshow(fenster, vis)
        k = cv2.waitKey(50) & 0xFF
        if k == 27:
            return None
        if k in (ord("x"), ord("X")):
            zustand["wert"] = X_WERT
        elif k == ord("0"):
            zustand["wert"] = 10
        elif ord("1") <= k <= ord("9"):
            zustand["wert"] = k - ord("0")
        elif k in (ord("r"), ord("R")):
            zonen[:] = 0
        elif k in (ord("s"), ord("S")):
            cv2.imwrite(zonen_datei(key), zonen)
            print("Zonen gespeichert:", zonen_datei(key))
            return zonen


# ---------------------------------------------------------------------------
# Hauptprogramm
# ---------------------------------------------------------------------------
class App:
    def __init__(self, args):
        self.a = args
        self.quelle = Bildquelle(args.quelle, args.breite, args.hoehe, args.mittelung,
                                 drehen=args.drehen)
        self.erk = Treffererkennung(args.kaliber, args.schwelle, max(6, args.schwelle // 3))
        self.anzeige = not args.ohne_anzeige
        self.fenster = "Trefferanzeige"
        os.makedirs(args.ergebnisse, exist_ok=True)
        self.csv_pfad = os.path.join(args.ergebnisse, dt.datetime.now().strftime("treffer_%Y%m%d_%H%M%S.csv"))
        with open(self.csv_pfad, "w", newline="") as fh:
            csv.writer(fh, delimiter=";").writerow(
                ["Zeit", "Scheibe", "Scheiben-Nr", "Schuss", "x_mm", "y_mm", "Wert", "Hand", "Grenzfall"])
        self.scheiben_nr = 0
        self.setze_scheibe(args.scheibe)
        self.fokus = False
        self.anz_faktor = 1.0
        if self.anzeige:
            cv2.namedWindow(self.fenster, cv2.WINDOW_NORMAL)
            if args.vollbild:
                cv2.setWindowProperty(self.fenster, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
            cv2.setMouseCallback(self.fenster, self.maus)

    # -- Zustand ----------------------------------------------------------
    def setze_scheibe(self, key):
        self.key = key
        self.sch = SCHEIBEN[key]
        self.zonen = erzeuge_zonen(key, self.sch)
        self.neue_scheibe()

    def neue_scheibe(self):
        self.M = None
        self.ref = None
        self.ref_bgr = None
        self.treffer = []
        self.kandidat = None
        self.stoerung = 0
        self.scheiben_nr += 1
        self.status = "Suche Scheibe ..."

    def kanon(self, bild):
        W, H = kanon_groesse(self.sch)
        return cv2.warpAffine(bild, self.M, (W, H), flags=cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=(60, 60, 60))

    def protokoll(self, t):
        sch_cx, sch_cy = (kanon_groesse(self.sch)[0] / 2.0, kanon_groesse(self.sch)[1] / 2.0)
        with open(self.csv_pfad, "a", newline="") as fh:
            csv.writer(fh, delimiter=";").writerow([
                dt.datetime.now().strftime("%H:%M:%S"), self.sch["name"], self.scheiben_nr,
                len(self.treffer), "%.1f" % ((t["x"] - sch_cx) / SKALA),
                "%.1f" % ((sch_cy - t["y"]) / SKALA), wert_text(t["wert"]),
                "ja" if t.get("hand") else "", "knapp" if t.get("knapp") else ""])

    def neuer_treffer(self, x, y, hand=False):
        t = {"x": x, "y": y, "wert": bewerte(self.zonen, x, y, self.a.kaliber, self.sch), "hand": hand,
             "knapp": knapp(x, y, self.a.kaliber, self.sch)}
        self.treffer.append(t)
        self.protokoll(t)
        print("Treffer %d: %s%s" % (len(self.treffer), wert_text(t["wert"]), " (Hand)" if hand else ""))

    def maus(self, ev, x, y, flags, _):
        if self.ref is None or self.fokus:
            return
        kx, ky = x / self.anz_faktor, y / self.anz_faktor
        if kx >= self.ref.shape[1]:
            return
        if ev == cv2.EVENT_LBUTTONDOWN:
            self.neuer_treffer(kx, ky, hand=True)
        elif ev == cv2.EVENT_RBUTTONDOWN and self.treffer:
            d = [math.hypot(t["x"] - kx, t["y"] - ky) for t in self.treffer]
            self.treffer.pop(int(np.argmin(d)))

    def speichern(self):
        if self.ref_bgr is None:
            return
        bild, _ = zeichne(self.ref_bgr, self.treffer, self.sch, self.a.kaliber,
                          self.ref_bgr.shape[0], "", self.erk.schwelle, False)
        p = os.path.join(self.a.ergebnisse, dt.datetime.now().strftime("scheibe_%Y%m%d_%H%M%S.png"))
        cv2.imwrite(p, bild)
        print("Gespeichert:", p)

    # -- ein Durchlauf ----------------------------------------------------
    def schritt(self, bild):
        if self.M is None:
            self.M = erkenne_scheibe(bild, self.sch)
            if self.M is None:
                self.status = "Suche Scheibe ... (%s)" % self.sch["name"]
                return bild
            self.ref_bgr = self.kanon(bild)
            self.ref = cv2.cvtColor(self.ref_bgr, cv2.COLOR_BGR2GRAY)
            self.status = "Scheibe erkannt - bereit"
            print("Scheibe erkannt:", self.sch["name"])
            return self.ref_bgr

        cur_bgr = self.kanon(bild)
        cur = Treffererkennung.ausrichten(self.ref, cv2.cvtColor(cur_bgr, cv2.COLOR_BGR2GRAY))
        loecher, anteil = self.erk.vergleiche(self.ref, cur)

        if anteil > 0.03:  # jemand im Bild, Licht, Scheibe gewechselt ...
            self.stoerung += 1
            self.kandidat = None
            self.status = "Stoerung im Bild ..."
            if self.stoerung >= self.a.neu_nach:
                print("Grosse Veraenderung -> neue Scheibe?")
                if self.treffer:
                    self.speichern()
                self.neue_scheibe()
            return self.ref_bgr
        self.stoerung = 0

        if not loecher:
            self.kandidat = None
            self.status = "bereit"
            return self.ref_bgr

        # Neue Löcher erst übernehmen, wenn sie im nächsten Bild noch da sind
        if self.kandidat is not None and len(self.kandidat) == len(loecher) and all(
                min(math.hypot(x - kx, y - ky) for kx, ky in self.kandidat) < 4 * SKALA
                for x, y in loecher):
            for x, y in loecher:
                self.neuer_treffer(x, y)
            self.ref = cur
            self.ref_bgr = cur_bgr
            self.kandidat = None
            self.status = "Treffer!"
        else:
            self.kandidat = loecher
            self.status = "pruefe ..."
        return self.ref_bgr

    def fokus_bild(self, bild):
        h, w = bild.shape[:2]
        cw, ch = min(w, 900), min(h, 700)
        x0, y0 = (w - cw) // 2, (h - ch) // 2
        crop = bild[y0:y0 + ch, x0:x0 + cw].copy()
        s = schaerfe(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY))
        self.fokus_max = max(getattr(self, "fokus_max", 0.0), s)
        cv2.putText(crop, "FOKUS  Schaerfe: %.0f   Maximum: %.0f" % (s, self.fokus_max), (10, 35),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 255), 2)
        balken = int((cw - 20) * s / max(1.0, self.fokus_max))
        cv2.rectangle(crop, (10, 50), (10 + balken, 70), (0, 0, 255), -1)
        cv2.putText(crop, "Am Ring drehen bis Maximum, dann F druecken", (10, ch - 15),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
        return crop

    def lauf(self):
        while True:
            if self.quelle.fertig():
                break
            bild = self.quelle.bild()
            if bild is None:
                time.sleep(0.2)
                continue
            if self.fokus and self.anzeige:
                cv2.imshow(self.fenster, self.fokus_bild(bild))
            else:
                kb = self.schritt(bild)
                if self.anzeige:
                    if self.ref is None:
                        f = self.a.anzeige_hoehe / float(kb.shape[0])
                        vis = cv2.resize(kb, None, fx=f, fy=f)
                        cv2.putText(vis, self.status, (20, 40), cv2.FONT_HERSHEY_SIMPLEX,
                                    1.0, (0, 0, 255), 2)
                    else:
                        vis, self.anz_faktor = zeichne(
                            kb, self.treffer, self.sch, self.a.kaliber, self.a.anzeige_hoehe,
                            self.status, self.erk.schwelle, self.zonen is None)
                    cv2.imshow(self.fenster, vis)
            if not self.anzeige:
                continue
            k = cv2.waitKey(max(1, self.a.pause_ms)) & 0xFF
            if k in (ord("q"), ord("Q"), 27):
                break
            elif k in (ord("n"), ord("N")):
                if self.treffer:
                    self.speichern()
                self.neue_scheibe()
            elif k in (ord("f"), ord("F")):
                self.fokus = not self.fokus
                self.fokus_max = 0.0
            elif k in (ord("u"), ord("U")) and self.treffer:
                self.treffer.pop()
            elif k in (ord("s"), ord("S")):
                self.speichern()
            elif k in (ord("+"), ord("=")):
                self.erk.schwelle = max(8, self.erk.schwelle - 2)
                self.erk.schwelle_schwarz = max(5, self.erk.schwelle // 3)
            elif k == ord("-"):
                self.erk.schwelle = min(80, self.erk.schwelle + 2)
                self.erk.schwelle_schwarz = max(5, self.erk.schwelle // 3)
            elif k in TASTE_SCHEIBE:
                self.setze_scheibe(TASTE_SCHEIBE[k])
            elif k in (ord("z"), ord("Z")) and self.ref_bgr is not None:
                z = zonen_einlernen(self.ref_bgr, self.key, self.fenster)
                cv2.setMouseCallback(self.fenster, self.maus)
                if z is not None:
                    self.zonen = z
                    for t in self.treffer:
                        t["wert"] = bewerte(self.zonen, t["x"], t["y"], self.a.kaliber, self.sch)
        if self.treffer:
            self.speichern()
        self.quelle.ende()
        if self.anzeige:
            cv2.destroyAllWindows()
        return self.treffer


def main():
    p = argparse.ArgumentParser(description="Optische Trefferanzeige")
    p.add_argument("--scheibe", default="praezision", choices=list(SCHEIBEN))
    p.add_argument("--kaliber", type=float, default=9.0, help="Geschoßdurchmesser in mm")
    p.add_argument("--quelle", default="pi", help="pi | USB-Nummer | Videodatei | Bildordner")
    p.add_argument("--breite", type=int, default=2028)
    p.add_argument("--hoehe", type=int, default=1520)
    p.add_argument("--drehen", type=int, default=0, choices=[0, 90, 180, 270],
                   help="Kamera hochkant montiert (z. B. für PPC-Scheiben)")
    p.add_argument("--mittelung", type=int, default=3, help="Bilder mitteln gegen Rauschen")
    p.add_argument("--schwelle", type=int, default=28, help="Helligkeitsdifferenz für ein Loch")
    p.add_argument("--neu-nach", type=int, default=8,
                   help="nach so vielen gestörten Bildern neue Scheibe suchen")
    p.add_argument("--pause-ms", type=int, default=300)
    p.add_argument("--anzeige-hoehe", type=int, default=1000)
    p.add_argument("--vollbild", action="store_true")
    p.add_argument("--ohne-anzeige", action="store_true")
    p.add_argument("--ergebnisse", default=os.path.join(HIER, "ergebnisse"))
    App(p.parse_args()).lauf()


if __name__ == "__main__":
    main()
