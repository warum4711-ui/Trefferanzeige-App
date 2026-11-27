# -*- coding: utf-8 -*-
"""Trainingsanalyse: Trefferbild, Vergleich mit früheren Trainings, Trend.

Ein Training (= Sitzung) umfasst alle Scheiben vom Start des Trainings bis
„Beenden“. Koordinaten in mm relativ zur Scheibenmitte, x nach rechts, y nach oben.
"""
import math

import trefferanzeige as ta

MIN_SCHUSS_TREND = 5   # Trainings mit weniger Schuss zählen nicht für Vergleich/Trend


# ------------------------------------------------------------ Kennzahlen
def _median(w):
    w = sorted(w)
    n = len(w)
    if not n:
        return 0.0
    return w[n // 2] if n % 2 else (w[n // 2 - 1] + w[n // 2]) / 2.0


def richtung_text(x, y):
    """Lage als Text, z. B. '18 mm tief links' (Uhrzeit als Zusatz)."""
    d = math.hypot(x, y)
    if d < 1:
        return "mittig", 0
    winkel = math.degrees(math.atan2(x, y)) % 360      # 0° = oben, im Uhrzeigersinn
    uhr = int(round(winkel / 30.0)) % 12 or 12
    teile = []
    if abs(y) >= 0.4 * d:
        teile.append("hoch" if y > 0 else "tief")
    if abs(x) >= 0.4 * d:
        teile.append("rechts" if x > 0 else "links")
    return " ".join(teile), uhr


# Häufige Ursachen nach Lage des mittleren Treffpunkts (Rechtshänder, Uhrzeit)
URSACHEN_RECHTS = {
    12: "Rückstoß wird vorweggenommen (Handballen drückt nach oben) oder Korn steht zu hoch im Visier.",
    1: "Handballen drückt nach oben („Heeling“) beim Schuss.",
    2: "Daumen drückt seitlich gegen den Griff.",
    3: "Zu wenig Finger am Abzug oder Daumen drückt mit.",
    4: "Griff zu locker, Handgelenk gibt nach rechts unten nach.",
    5: "Griff zu locker, Handgelenk gibt nach rechts unten nach.",
    6: "Handgelenk knickt nach unten ab, Korn zu tief im Visier oder „Mucken“ vor dem Schuss.",
    7: "Abzug wird gerissen, Hand verkrampft beim Schuss („Mucken“).",
    8: "Abzug wird gerissen, ganze Hand drückt mit (Griff verkrampft).",
    9: "Zu viel Finger im Abzug (Abzug wird nach links gezogen).",
    10: "Zu viel Finger im Abzug, Handgelenk kippt nach oben.",
    11: "Rückstoß wird vorweggenommen, Handgelenk kippt nach oben links.",
}


def _spiegel_uhr(uhr):
    return (12 - uhr) % 12 or 12


def kennzahlen(treffer, bewerb, hand="rechts"):
    """treffer: Liste von dicts mit x, y (mm) und wert (Ringwert, X = ta.X_WERT, -1 = unbekannt)."""
    n = len(treffer)
    k = {"schuss": n}
    if not n:
        return k
    werte = [t["wert"] for t in treffer if t["wert"] is not None and t["wert"] >= 0]
    pkt = [ta.wert_punkte(w) for w in werte]
    k["ringe"] = sum(pkt)
    k["schnitt"] = round(sum(pkt) / len(pkt), 2) if pkt else None
    k["x"] = sum(1 for w in werte if w == ta.X_WERT)
    k["zehner"] = sum(1 for w in werte if w == ta.X_WERT or w == 10)
    k["zehner_quote"] = round(100.0 * k["zehner"] / len(werte)) if werte else 0
    vert = {}
    for w in werte:
        s = ta.wert_text(w)
        vert[s] = vert.get(s, 0) + 1
    k["verteilung"] = vert

    xs = [t["x"] for t in treffer]
    ys = [t["y"] for t in treffer]
    mx, my = sum(xs) / n, sum(ys) / n
    k["mtp"] = [round(mx, 1), round(my, 1)]
    k["mtp_abstand"] = round(math.hypot(mx, my), 1)
    lage, uhr = richtung_text(mx, my)
    k["mtp_text"] = lage
    k["mtp_uhr"] = uhr
    rad = [math.hypot(x - mx, y - my) for x, y in zip(xs, ys)]
    k["r50"] = round(_median(rad), 1)                       # Kreis um MTP mit 50 % der Treffer
    k["r_mittel"] = round(sum(rad) / n, 1)
    k["abstand_mitte"] = round(sum(math.hypot(x, y) for x, y in zip(xs, ys)) / n, 1)
    ext = 0.0
    for i in range(n):
        for j in range(i + 1, n):
            ext = max(ext, math.hypot(xs[i] - xs[j], ys[i] - ys[j]))
    k["streukreis"] = round(ext + ta_kaliber(), 1)          # äußerer Lochrand zu Lochrand
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs) / n)
    sy = math.sqrt(sum((y - my) ** 2 for y in ys) / n)
    k["sd"] = [round(sx, 1), round(sy, 1)]

    # Ermüdung / Konzentration: erste gegen zweite Hälfte
    if len(pkt) >= 10:
        h = len(pkt) // 2
        k["haelften"] = [round(sum(pkt[:h]) / h, 2), round(sum(pkt[h:]) / (len(pkt) - h), 2)]

    k["hinweise"] = hinweise(k, hand)
    return k


_KALIBER = [9.0]


def ta_kaliber():
    return _KALIBER[0]


def hinweise(k, hand):
    h = []
    n = k["schuss"]
    if n < 5:
        h.append("Für eine Auswertung des Trefferbildes bitte mindestens 5 Schuss abgeben.")
        return h
    signifikant = k["mtp_abstand"] > max(8.0, 0.6 * k["r50"])
    if signifikant:
        uhr = k["mtp_uhr"] if hand == "rechts" else _spiegel_uhr(k["mtp_uhr"])
        h.append("Treffpunktlage %s (%d Uhr, %s mm von der Mitte). Häufige Ursache: %s"
                 % (k["mtp_text"], k["mtp_uhr"], _zahl(k["mtp_abstand"]), URSACHEN_RECHTS[uhr]))
    else:
        h.append("Treffpunktlage passt: Die Gruppe sitzt mittig (Abweichung %s mm)." % _zahl(k["mtp_abstand"]))
    sx, sy = k["sd"]
    if sy > 1.5 * sx and sy > 6:
        h.append("Gruppe ist senkrecht gestreckt: auf gleichmäßiges Visierbild (Kornhöhe), "
                 "Atmung und ruhigen Stand achten.")
    elif sx > 1.5 * sy and sx > 6:
        h.append("Gruppe ist waagrecht gestreckt: Abzug gerade nach hinten durchziehen, "
                 "Griffdruck gleichmäßig halten.")
    if "haelften" in k:
        a, b = k["haelften"]
        if b < a - 0.4:
            h.append("Zweite Hälfte schwächer (%s → %s Ringe/Schuss): Pausen einplanen, "
                     "Konzentration oder Kraft lassen nach." % (_zahl(a), _zahl(b)))
        elif b > a + 0.4:
            h.append("Zweite Hälfte besser (%s → %s Ringe/Schuss): Einschießen dauert, "
                     "Probeschüsse bewusst nutzen." % (_zahl(a), _zahl(b)))
    return h


def _datum(iso, zeit=True):
    iso = iso or ""
    if len(iso) < 10:
        return iso
    d = "%s.%s.%s" % (iso[8:10], iso[5:7], iso[0:4])
    return d + (" " + iso[11:16] if zeit and len(iso) >= 16 else "")


def _zahl(v, stellen=1):
    if v is None:
        return "–"
    s = ("%." + str(stellen) + "f") % v
    return s.replace(".", ",")


# ------------------------------------------------------------ Daten
def sitzungen(db, name, bewerb, kaliber_standard=9.0):
    """Alle gespeicherten Trainings eines Schützen, älteste zuerst, mit Treffern."""
    zeilen = db.alle(
        "SELECT d.id did, COALESCE(d.sitzung, substr(d.beginn,1,10)) sitzung, d.beginn, d.scheibe, "
        "COALESCE(d.kaliber, ?) kaliber, "
        "t.x_mm, t.y_mm, t.wert, t.nr, s.id sid "
        "FROM durchgaenge d JOIN serien s ON s.durchgang_id=d.id JOIN treffer t ON t.serie_id=s.id "
        "WHERE d.modus='training' AND d.status='fertig' AND d.name=? AND d.bewerb=? "
        "ORDER BY d.beginn, d.id, t.nr", (kaliber_standard, name, bewerb))
    erg = {}
    for z in zeilen:
        s = erg.setdefault(z["sitzung"], {"sitzung": z["sitzung"], "beginn": z["beginn"],
                                          "kaliber": round(float(z["kaliber"]), 1), "scheiben": [], "treffer": []})
        if not s["scheiben"] or s["scheiben"][-1] != z["did"]:
            s["scheiben"].append(z["did"])
        s["treffer"].append({"x": z["x_mm"], "y": z["y_mm"], "wert": z["wert"],
                             "scheibe": len(s["scheiben"]) - 1})
    return sorted(erg.values(), key=lambda s: s["beginn"] or "")


def _regression(werte):
    n = len(werte)
    if n < 3:
        return None
    mx = (n - 1) / 2.0
    my = sum(werte) / n
    nenner = sum((i - mx) ** 2 for i in range(n))
    return sum((i - mx) * (w - my) for i, w in enumerate(werte)) / nenner


def analyse(db, name, bewerb, sitzung=None, live=None, hand="rechts", kaliber=9.0, kaliber_filter=None,
            live_kaliber=None):
    """Analyse einer Sitzung (Standard: die neueste) mit Vergleich und Trend.

    live: noch nicht gespeicherte Treffer der laufenden Scheibe (gehören zur Sitzung `sitzung`)."""
    alle = sitzungen(db, name, bewerb, kaliber)
    if live:
        s = next((x for x in alle if x["sitzung"] == sitzung), None)
        if s is None:
            s = {"sitzung": sitzung, "beginn": sitzung, "kaliber": round(float(live_kaliber or kaliber), 1),
                 "scheiben": [], "treffer": []}
            alle.append(s)
        nr = len(s["scheiben"])
        s["scheiben"].append("live")
        s["treffer"] += [dict(t, scheibe=nr) for t in live]
    if not alle:
        return {"leer": True, "name": name, "bewerb": bewerb, "liste": []}
    # Nur Trainings mit demselben Kaliber vergleichen (.22 und 9 mm sind nicht vergleichbar)
    alle.sort(key=lambda s: s["beginn"] or "")
    kaliber_liste = sorted({s["kaliber"] for s in alle})
    if kaliber_filter is None:
        ziel = next((s for s in alle if s["sitzung"] == sitzung), None) if sitzung else None
        kaliber_filter = (ziel or alle[-1])["kaliber"]
    kaliber_filter = round(float(kaliber_filter), 1)
    alle = [s for s in alle if s["kaliber"] == kaliber_filter] or alle
    _KALIBER[0] = kaliber_filter

    for s in alle:
        s["k"] = kennzahlen(s["treffer"], bewerb, hand)
    akt = next((s for s in alle if s["sitzung"] == sitzung), None) if sitzung else None
    akt = akt or alle[-1]
    i_akt = alle.index(akt)

    # Vergleich: bis zu 5 vorhergehende Trainings mit genug Schuss
    vorher = [s for s in alle[:i_akt] if s["k"]["schuss"] >= MIN_SCHUSS_TREND][-5:]
    vergleich = None
    if vorher:
        def mittel(f):
            w = [f(s["k"]) for s in vorher if f(s["k"]) is not None]
            return round(sum(w) / len(w), 2) if w else None
        vergleich = {
            "anzahl": len(vorher),
            "schnitt": mittel(lambda k: k.get("schnitt")),
            "r50": mittel(lambda k: k.get("r50")),
            "zehner_quote": mittel(lambda k: k.get("zehner_quote")),
            "mtp": [mittel(lambda k: k["mtp"][0]), mittel(lambda k: k["mtp"][1])],
            "bester": max((s["k"].get("schnitt") or 0) for s in alle if s["k"]["schuss"] >= MIN_SCHUSS_TREND),
        }
        ka = akt["k"]
        if ka.get("schnitt") is not None and vergleich["schnitt"] is not None:
            vergleich["d_schnitt"] = round(ka["schnitt"] - vergleich["schnitt"], 2)
        if vergleich["r50"] is not None and ka.get("r50") is not None:
            vergleich["d_r50"] = round(ka["r50"] - vergleich["r50"], 1)
        if vergleich.get("zehner_quote") is not None and ka.get("zehner_quote") is not None:
            vergleich["d_zehner_quote"] = round(ka["zehner_quote"] - vergleich["zehner_quote"])

    # Trend über die Trainings bis einschließlich des gewählten
    reihe = [s for s in alle[:i_akt + 1] if s["k"]["schuss"] >= MIN_SCHUSS_TREND]
    punkte = [{"sitzung": s["sitzung"], "datum": (s["beginn"] or "")[:10], "schuss": s["k"]["schuss"],
               "schnitt": s["k"].get("schnitt"), "r50": s["k"].get("r50"), "mtp": s["k"]["mtp"]}
              for s in reihe][-30:]
    trend = {"punkte": punkte}
    letzte = [p for p in punkte[-10:] if p["schnitt"] is not None]
    st = _regression([p["schnitt"] for p in letzte])
    sr = _regression([p["r50"] for p in letzte if p["r50"] is not None])
    trend["steigung_schnitt"] = None if st is None else round(st, 3)
    trend["steigung_r50"] = None if sr is None else round(sr, 2)
    trend["text"] = trend_text(st, sr, len(letzte))
    # gleichbleibende Treffpunktlage über die letzten 3 Trainings -> Visier korrigieren
    l3 = [p for p in punkte[-3:]]
    if len(l3) == 3:
        mx = sum(p["mtp"][0] for p in l3) / 3.0
        my = sum(p["mtp"][1] for p in l3) / 3.0
        gleich = all(p["mtp"][0] * mx > 0 for p in l3) if abs(mx) > 10 else False
        gleich_y = all(p["mtp"][1] * my > 0 for p in l3) if abs(my) > 10 else False
        if gleich or gleich_y:
            teile = []
            if gleich_y:
                teile.append("%s mm %s" % (_zahl(abs(my), 0), "tief" if my < 0 else "hoch"))
            if gleich:
                teile.append("%s mm %s" % (_zahl(abs(mx), 0), "links" if mx < 0 else "rechts"))
            trend["visier"] = ("In den letzten 3 Trainings lag der Treffpunkt immer %s. Liegt das nicht "
                               "an der Technik, das Visier entsprechend nachstellen." % " und ".join(teile))

    liste = [{"sitzung": s["sitzung"], "datum": _datum(s["beginn"]),
              "schuss": s["k"]["schuss"], "ringe": s["k"].get("ringe"), "schnitt": s["k"].get("schnitt"),
              "scheiben": len(s["scheiben"])} for s in reversed(alle)]
    return {"leer": False, "name": name, "bewerb": bewerb, "sitzung": akt["sitzung"],
            "kaliber": kaliber_filter, "kaliber_liste": kaliber_liste,
            "datum": _datum(akt["beginn"]),
            "scheiben": len(akt["scheiben"]), "live": bool(live) and akt["sitzung"] == sitzung,
            "treffer": akt["treffer"], "k": akt["k"], "vergleich": vergleich, "trend": trend, "liste": liste}


def trend_text(st, sr, n):
    if st is None:
        return "Für eine Trendaussage braucht es mindestens 3 Trainings mit je %d Schuss." % MIN_SCHUSS_TREND
    if abs(st) < 0.02:
        t = "Ringe pro Schuss stabil"
    elif st > 0:
        t = "Ringe pro Schuss steigen um %s je Training" % _zahl(st, 2)
    else:
        t = "Ringe pro Schuss fallen um %s je Training" % _zahl(abs(st), 2)
    if sr is not None:
        if abs(sr) < 0.3:
            t += ", Streuung gleichbleibend"
        elif sr < 0:
            t += ", Gruppe wird enger (%s mm je Training)" % _zahl(abs(sr))
        else:
            t += ", Gruppe wird weiter (%s mm je Training)" % _zahl(sr)
    return t + " (letzte %d Trainings)." % n
