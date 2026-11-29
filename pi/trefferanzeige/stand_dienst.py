#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Stand-Dienst – läuft auf JEDEM Stand-Pi (Kamera an der Feuerlinie).
Er erkennt Scheibe und Treffer und stellt alles der Zentrale per Netzwerk
zur Verfügung. Eine eigene Bedienung hat der Stand-Pi nicht.

    python3 stand_dienst.py                    # Pi-Kamera, Port 8081
    python3 stand_dienst.py --drehen 90        # Kamera hochkant (PPC)
"""
import argparse
import time
import logging
logging.getLogger("werkzeug").setLevel(logging.WARNING)  # keine Zeile pro Abfrage im Protokoll
import os

import cv2
import numpy as np
from flask import Flask, Response, jsonify, request

import trefferanzeige as ta
from stand import Stand


def stand_zustand(st):
    with st.lock:
        W, H = st.kanon_groesse()
        return {
            "key": st.key, "bereit": st.bereit, "status": st.status, "version": st.version,
            "kanon": [W, H], "zonen_fehlen": st.zonen is None and st.sch["typ"] == "zonen",
            "fokus": round(st.fokus_wert), "erfassen": st.erfassen, "kaliber_hinweis": st.erk.kaliber_hinweis(),
            "laser": st.laser_an, "laser_verfuegbar": st.laser.verfuegbar,
            "laser_rest": max(0, round(st._laser_bis - time.time())) if st._laser_bis else 0,
            "treffer": [{k: t.get(k) for k in ("x", "y", "wert", "hand", "knapp", "wert_fix")}
                        for t in st.treffer],
        }


def baue_stand_app(st):
    app = Flask(__name__)
    app.json.sort_keys = False
    zonen = {"z": None}

    def ok(**kw):
        kw.setdefault("ok", True)
        return jsonify(kw)

    def jpg(d):
        return Response(d, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.route("/s/zustand")
    def zustand():
        return jsonify(stand_zustand(st))

    @app.route("/s/bild.jpg")
    def bild():
        m = request.args.get("markiert")
        return jpg(st.jpeg(int(request.args.get("b", 1100)), int(m) if m not in (None, "") else None,
                           int(request.args.get("q", 85))))

    @app.route("/s/live.jpg")
    def live():
        return jpg(st.live_jpeg(int(request.args.get("b", 1100))))

    @app.route("/s/fokus.jpg")
    def fokus():
        return jpg(st.fokus_jpeg())

    @app.route("/s/roh.jpg")
    def roh():
        d = st.roh_jpeg()
        if d is None:
            return Response("kein Kamerabild", status=503)
        return jpg(d)

    @app.route("/s/<aktion>", methods=["POST"])
    def aktion(aktion):
        d = request.get_json(silent=True, force=True) or {}
        if aktion == "scheibe":
            st.set_scheibe(d["key"])
        elif aktion == "neue_scheibe":
            st.neue_scheibe()
        elif aktion == "nullstellen":
            st.nullstellen()
        elif aktion == "laser":
            st.laser_setzen(bool(d.get("an")))
        elif aktion == "modus":
            if "erfassen" in d:
                st.erfassen = bool(d["erfassen"])
            if "auto_neu" in d:
                st.auto_neue_scheibe = bool(d["auto_neu"])
        elif aktion == "einstellungen":
            if "kaliber" in d:
                st.set_kaliber(d["kaliber"])
            if "schwelle" in d:
                st.set_schwelle(d["schwelle"])
        else:
            return ok(ok=False, fehler="unbekannt")
        return ok(zustand=stand_zustand(st))

    @app.route("/s/treffer/<aktion>", methods=["POST"])
    def treffer(aktion):
        d = request.get_json(force=True)
        if aktion == "neu":
            st.hand_treffer(d["x"], d["y"])
        elif aktion == "loeschen":
            st.treffer_loeschen(int(d["i"]))
        elif aktion == "wert":
            st.treffer_wert(int(d["i"]), int(d["wert"]))
        elif aktion == "verschieben":
            st.treffer_verschieben(int(d["i"]), d["x"], d["y"])
        return ok(zustand=stand_zustand(st))

    # ---- Zonen einlernen / verteilen (PPC, PP1)
    @app.route("/s/zonen/<aktion>", methods=["POST"])
    def zonen_aktion(aktion):
        d = request.get_json(silent=True, force=True) or {}
        if aktion == "start":
            st.set_scheibe(d["scheibe"])
            zonen["z"] = None
        elif aktion == "klick":
            with st.lock:
                if st.ref_bgr is None:
                    return ok(ok=False, fehler="Scheibe noch nicht erkannt")
                grau = cv2.GaussianBlur(cv2.cvtColor(st.ref_bgr, cv2.COLOR_BGR2GRAY), (5, 5), 0)
            if zonen["z"] is None or zonen["z"].shape != grau.shape:
                zonen["z"] = np.zeros(grau.shape, np.uint8)
            m = ta.zone_fuellen(grau, d["x"], d["y"])
            zonen["z"][m] = np.maximum(zonen["z"][m], int(d["wert"]))
        elif aktion == "reset":
            zonen["z"] = None
        elif aktion == "speichern":
            if zonen["z"] is None:
                return ok(ok=False, fehler="keine Zonen")
            cv2.imwrite(ta.zonen_datei(st.key), zonen["z"])
            st.zonen_neu_laden()
        return ok()

    @app.route("/s/zonen/bild.jpg")
    def zonen_bild():
        if zonen["z"] is None:
            return jpg(st.jpeg(1100))
        return jpg(st.zonen_jpeg(zonen["z"]))

    @app.route("/s/zonen/datei/<key>", methods=["GET", "POST"])
    def zonen_datei(key):
        if key not in ta.SCHEIBEN:
            return ok(ok=False, fehler="unbekannte Scheibe")
        pfad = ta.zonen_datei(key)
        if request.method == "POST":
            with open(pfad, "wb") as fh:
                fh.write(request.get_data())
            if st.key == key:
                st.zonen_neu_laden()
            return ok()
        if not os.path.exists(pfad):
            return ok(ok=False, fehler="keine Zonen"), 404
        with open(pfad, "rb") as fh:
            return Response(fh.read(), mimetype="image/png")

    return app


def main():
    p = argparse.ArgumentParser(description="Stand-Dienst (Kamera + Auswertung)")
    p.add_argument("--quelle", default="pi", help="pi | USB-Nummer | Videodatei")
    p.add_argument("--breite", type=int, default=4056, help="Kamera-Auflösung (100-mm-Objektiv: 4056)")
    p.add_argument("--hoehe", type=int, default=3040, help="Kamera-Auflösung (100-mm-Objektiv: 3040)")
    p.add_argument("--drehen", type=int, default=0, choices=[0, 90, 180, 270])
    p.add_argument("--mittelung", type=int, default=3)
    p.add_argument("--port", type=int, default=8081)
    p.add_argument("--laser-pin", type=int, default=0, help="GPIO eines Ziel-Lasers, z. B. 17 (Standard 0 = kein Laser)")
    a = p.parse_args()
    try:
        quelle = ta.Bildquelle(a.quelle, a.breite, a.hoehe, a.mittelung, drehen=a.drehen)
    except (Exception, SystemExit) as e:   # ohne Kamera trotzdem starten, Zentrale zeigt den Fehler
        print("FEHLER Kamera:", e)
        from zentrale import KeineKamera
        quelle = KeineKamera("Kamera nicht gefunden – Strom ab, Kamerakabel an beiden Enden prüfen, "
                             "dann neu starten (%s)" % str(e)[:80])
    from stand import Laser
    st = Stand(quelle, laser=Laser(a.laser_pin))
    print("Stand-Dienst auf Port %d" % a.port)
    baue_stand_app(st).run(host="0.0.0.0", port=a.port, threaded=True)


if __name__ == "__main__":
    main()
