"""Budget: Haushaltsbuch im GnuCash-Format mit Panel und Schnittstelle für Claude.

Das Ingress-Panel (panel.html) spricht mit der JSON-API hier und ist der einzige
Weg zu Salden, Einnahmen, Umbuchungen, Depot und den Bankumsätzen aus der Erweiterung (bank.py). Claude kommt über Skripte in Home
Assistant auf einen internen Port (ausgaben.py), der nur Ausgaben kennt. Wiederkehrende Buchungen liegen in
/data/wiederkehrend.json und werden fällig automatisch ins Buch geschrieben.
"""
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import buch
import ausgaben
import bank
import depot
import lokal_ki
from buch import BuchFehler, DATA, cent, json_laden, json_speichern, lock

PANEL = Path(__file__).with_name("panel.html")
DESIGNS = ("custom", "standard")
DESIGN_STANDARD = "custom"  # Darstellung ohne gespeicherte Wahl; das Desktop-Programm setzt "standard"
FARBNAMEN = ("bg", "card", "text", "akzent", "kontrast", "krit")  # eigene Farben für „Custom“ (Vorgaben im Panel-CSS)
PORT = int(os.environ.get("BUDGET_PORT", "8099"))
AUSGABEN_PORT = int(os.environ.get("BUDGET_AUSGABEN_PORT", "8098"))
# Nur das Ingress-Gateway des Supervisors darf zugreifen (lokal zum Testen auch 127.0.0.1).
ERLAUBT = {"172.30.32.2", "127.0.0.1", "::1"}
EINSTELLUNGEN = DATA / "einstellungen.json"
MAX_IMPORT = 20 * 1024 * 1024
MAX_JSON = 1024 * 1024
GROSSER_POSTEN = 5000  # Cent; ab hier zählt eine Ausgabe nicht mehr als Alltag
KLEINER_ANTEIL = 0.015  # Händler unter diesem Anteil am Monat laufen im Kuchen unter „Weitere“


# ---------- Wiederkehrend ----------

def wiederkehrend_pruefen(daten, alt=None):
    art = daten.get("art")
    name = str(daten.get("name") or "").strip()
    if not name:
        raise BuchFehler("Name fehlt")
    betrag = cent(daten.get("betrag"))
    if betrag <= 0:
        raise BuchFehler("Der Betrag muss über 0 € liegen")
    tag_im_monat = int(daten.get("tag") or 0)
    alle = int(daten.get("alle_monate") or 0)
    if not 1 <= tag_im_monat <= 31 or alle not in (1, 2, 3, 6, 12):
        raise BuchFehler("Tag oder Rhythmus passt nicht")
    konten, _ = buch.lesen()
    buch.splits_bauen(konten, art, daten.get("konto"), [{"konto": daten.get("gegenkonto"), "betrag": betrag}])
    naechste = buch.tag(daten.get("naechste"))
    ende = buch.tag(daten["ende"]).isoformat() if daten.get("ende") else ""
    return {"id": (alt or {}).get("id") or secrets.token_hex(8), "art": art, "name": name, "betrag": betrag,
            "konto": daten["konto"], "gegenkonto": daten["gegenkonto"], "tag": tag_im_monat, "alle_monate": alle,
            "naechste": naechste.isoformat(), "ende": ende, "aktiv": daten.get("aktiv", True) is not False}


def faellige_buchen(heute=None):
    """Bucht alles Fällige; die Markierung im Memo verhindert Doppelte nach einem Absturz."""
    heute = heute or date.today()
    with lock:
        if not buch.vorhanden():
            return 0
        liste = json_laden(ausgaben.WIEDERKEHREND, [])
        gebucht = 0
        for w in liste:
            while w.get("aktiv", True) and w["naechste"] <= heute.isoformat() and (not w["ende"] or w["naechste"] <= w["ende"]):
                memo = f"Wiederkehrend {w['id']} {w['naechste']}"
                _, buchungen = buch.lesen()
                if not any(s["memo"] == memo for b in buchungen for s in b["splits"]):
                    buch.buchen(w["art"], w["naechste"], w["name"], w["konto"],
                                [{"konto": w["gegenkonto"], "betrag": w["betrag"], "memo": memo}])
                    gebucht += 1
                w["naechste"] = buch.monat_plus(date.fromisoformat(w["naechste"]), w["alle_monate"], w["tag"]).isoformat()
                json_speichern(ausgaben.WIEDERKEHREND, liste)
        return gebucht


def faellige_schleife():
    while True:
        try:
            faellige_buchen()
        except (BuchFehler, OSError) as ex:
            print(f"Wiederkehrende Buchungen: {ex}")
        time.sleep(3600)


# ---------- Sicht fürs Panel ----------

def stand():
    konten, buchungen = buch.lesen()
    salden = {}
    for b in buchungen:
        for s in b["splits"]:
            salden[s["konto"]] = salden.get(s["konto"], 0) + s["betrag"]
    aktiv = [k for k in konten.values() if k["typ"] in buch.VERMOEGEN_TYPEN and k["waehrung"] == "EUR"]
    aktuell = depot.aktuelle_werte()
    liste = [{"pfad": k["pfad"], "saldo": aktuell.get(k["id"], salden.get(k["id"], 0)), "typ": k["typ"], "aktuell": k["id"] in aktuell}
             for k in sorted(aktiv, key=lambda k: k["pfad"]) if not k["platzhalter"]]
    vermoegen = sum(x["saldo"] for x in liste)
    # Erspartes = alles, was im Depot liegt (Enzo 11.11.). Das Sparziel misst sich am Gesamtvermögen.
    erspartes = sum(x["saldo"] for x, k in zip(liste, [k for k in sorted(aktiv, key=lambda k: k["pfad"]) if not k["platzhalter"]])
                    if depot.ist_position(k))
    e = json_laden(EINSTELLUNGEN, {})
    ziel = None
    if e.get("sparziel") and e.get("sparziel_datum"):
        z = date.fromisoformat(e["sparziel_datum"])
        heute = date.today()
        monate = max(1, (z.year - heute.year) * 12 + z.month - heute.month + (z.day >= heute.day))
        ziel = {"betrag": e["sparziel"], "datum": e["sparziel_datum"], "monate": monate,
                "fehlt": max(0, e["sparziel"] - vermoegen), "pro_monat": max(0, e["sparziel"] - vermoegen) // monate}
    monate = sorted({b["datum"][:7] for b in buchungen if any(konten[s["konto"]]["typ"] in ("EXPENSE", "INCOME") for s in b["splits"])})
    berichte = json_laden(ausgaben.BERICHTE, {})
    mit_vorschlaegen = sorted(k for k, v in berichte.items() if "W" not in k and vorschlaege_von(v))
    quelle = mit_vorschlaegen[-1] if mit_vorschlaegen else ""
    return {"konten": liste, "vermoegen": vermoegen, "erspartes": erspartes, "ziel": ziel, "monate": monate,
            "vorschlaege": vorschlaege_von(berichte.get(quelle, {})), "vorschlaege_aus": quelle}


def vorschlaege_von(v):
    """Sparvorschläge eines Berichts: die von Claude, sonst die der lokalen KI."""
    return v.get("vorschlaege") or (v.get("lokal") or {}).get("vorschlaege") or []


def kontenliste():
    konten, _ = buch.lesen()
    return [{"id": k["id"], "pfad": k["pfad"], "typ": k["typ"], "platzhalter": k["platzhalter"]}
            for k in sorted(konten.values(), key=lambda k: k["pfad"]) if k["typ"] != "ROOT"]


def messmonate(konten, buchungen, heute=None):
    """Alle Kalendermonate vom ersten Monat mit Einnahme/Ausgabe bis zum laufenden Monat (lückenlos)."""
    heute = heute or date.today()
    belegt = [b["datum"][:7] for b in buchungen if any(konten[s["konto"]]["typ"] in ("EXPENSE", "INCOME") for s in b["splits"])]
    ende = heute.strftime("%Y-%m")
    if not belegt:
        return [ende]
    j, n = int(min(belegt)[:4]), int(min(belegt)[5:])
    liste = []
    while f"{j}-{n:02d}" <= max(ende, max(belegt)):
        liste.append(f"{j}-{n:02d}")
        j, n = (j + 1, 1) if n == 12 else (j, n + 1)
    return liste


def gesamtmonat():
    """Wie monat(), aber über die ganze Messzeit: Summen je Kategorie und Ø je abgeschlossenem Monat."""
    konten, buchungen = buch.lesen()
    laufend = date.today().strftime("%Y-%m")
    monate = messmonate(konten, buchungen)
    voll = [x for x in monate if x != laufend]
    ausgaben, einnahmen, schnitt_summen, kurs = {}, 0, {}, 0
    for b in buchungen:
        for s in b["splits"]:
            k = konten[s["konto"]]
            if k["typ"] == "EXPENSE":
                ausgaben[k["pfad"]] = ausgaben.get(k["pfad"], 0) + s["betrag"]
                if b["datum"][:7] in voll:
                    schnitt_summen[k["pfad"]] = schnitt_summen.get(k["pfad"], 0) + s["betrag"]
            elif k["typ"] == "INCOME" and "Kursgewinn" in k["name"]:
                kurs -= s["betrag"]
            elif k["typ"] == "INCOME":
                einnahmen -= s["betrag"]
    schnitt = {p: round(v / len(voll)) for p, v in schnitt_summen.items()} if voll else {}
    return {"monat": "gesamt", "vormonat": "", "einnahmen": einnahmen, "ausgaben": sum(ausgaben.values()), "kurs": kurs,
            "ausgaben_vormonat": 0, "schnitt_monate": voll, "ausgaben_schnitt": sum(schnitt.values()), "von": monate[0],
            "kategorien": [{"pfad": p, "betrag": ausgaben.get(p, 0), "vormonat": 0, "schnitt": schnitt.get(p, 0)}
                           for p in sorted(set(ausgaben) | set(schnitt), key=lambda p: -ausgaben.get(p, 0))],
            "einnahmequellen": [], "buchungen": []}


def monat(m):
    if m == "gesamt":
        return gesamtmonat()
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m or ""):
        raise BuchFehler("Monat im Format JJJJ-MM angeben")
    jahr, nr = int(m[:4]), int(m[5:])
    vor = f"{jahr - 1}-12" if nr == 1 else f"{jahr}-{nr - 1:02d}"
    konten, buchungen = buch.lesen()
    ausgaben, einnahmen, kurs, davor = {}, {}, 0, {}
    zeilen = []
    for b in buchungen:
        for s in b["splits"]:
            k = konten[s["konto"]]
            if b["datum"][:7] == vor and k["typ"] == "EXPENSE":
                davor[k["pfad"]] = davor.get(k["pfad"], 0) + s["betrag"]
            if b["datum"][:7] != m:
                continue
            if k["typ"] == "EXPENSE":
                ausgaben[k["pfad"]] = ausgaben.get(k["pfad"], 0) + s["betrag"]
            elif k["typ"] == "INCOME" and "Kursgewinn" in k["name"]:
                kurs -= s["betrag"]
            elif k["typ"] == "INCOME":
                einnahmen[k["pfad"]] = einnahmen.get(k["pfad"], 0) - s["betrag"]
        if b["datum"][:7] == m:
            art, konto, positionen, einfach = buch.einordnen(konten, b)
            zeilen.append({"id": b["id"], "datum": b["datum"], "beschreibung": b["beschreibung"], "art": art,
                           "konto": konto, "konto_name": konten[konto]["pfad"] if konto else "",
                           "bearbeitbar": einfach, "gesamt": sum(p["betrag"] for p in positionen),
                           "positionen": [{"konto": p["konto"], "konto_name": konten[p["konto"]]["pfad"],
                                           "betrag": p["betrag"], "memo": p["memo"]} for p in positionen]})
    zeilen.sort(key=lambda z: z["datum"], reverse=True)
    summe_ein, summe_aus = sum(einnahmen.values()), sum(ausgaben.values())
    # Vergleich: Durchschnitt je Monat über die ganze bisherige Messzeit, ohne den gezeigten
    # und ohne den laufenden (noch unvollständigen) Monat.
    laufend = date.today().strftime("%Y-%m")
    schnitt_monate = [x for x in messmonate(konten, buchungen) if x not in (m, laufend)]
    summen = {}
    for b in buchungen:
        if b["datum"][:7] in schnitt_monate:
            for s in b["splits"]:
                k = konten[s["konto"]]
                if k["typ"] == "EXPENSE":
                    summen[k["pfad"]] = summen.get(k["pfad"], 0) + s["betrag"]
    schnitt = {p: round(v / len(schnitt_monate)) for p, v in summen.items()} if schnitt_monate else {}
    return {"monat": m, "vormonat": vor, "einnahmen": summe_ein, "ausgaben": summe_aus, "kurs": kurs,
            "ausgaben_vormonat": sum(davor.values()), "schnitt_monate": schnitt_monate,
            "ausgaben_schnitt": sum(schnitt.values()), "kategorien": [
                {"pfad": p, "betrag": ausgaben.get(p, 0), "vormonat": davor.get(p, 0), "schnitt": schnitt.get(p, 0)}
                for p in sorted(set(ausgaben) | set(schnitt), key=lambda p: (-ausgaben.get(p, 0), -schnitt.get(p, 0)))],
            "einnahmequellen": [{"pfad": p, "betrag": b} for p, b in sorted(einnahmen.items(), key=lambda x: -x[1])],
            "buchungen": zeilen}


def kuchen_bauen(baum, gesamt):
    """Art -> Kategorie -> Händler; Kleinstes läuft je Kategorie unter „Weitere“."""
    grenze = max(gesamt, 0) * KLEINER_ANTEIL
    kuchen = []
    for art, kategorien in baum.items():
        aeste = []
        for pfad, haendler in kategorien.items():
            gross, weitere = [], 0
            # Erstattungen unter anderem Namen mindern die größten Händler der Kategorie.
            offen = -sum(b for b in haendler.values() if b < 0)
            for name, betrag in sorted(haendler.items(), key=lambda x: -x[1]):
                abzug = min(offen, max(betrag, 0))
                offen -= abzug
                betrag -= abzug
                if betrag <= 0:
                    continue
                if betrag >= grenze or not gross:
                    gross.append({"name": name, "betrag": betrag})
                else:
                    weitere += betrag
            if weitere:
                gross.append({"name": "Weitere", "betrag": weitere})
            if gross:
                aeste.append({"name": pfad, "betrag": sum(h["betrag"] for h in gross), "haendler": gross})
        aeste.sort(key=lambda a: -a["betrag"])
        if aeste:
            kuchen.append({"name": art, "betrag": sum(a["betrag"] for a in aeste), "kategorien": aeste})
    return kuchen


def bericht(kennung):
    """Alle Zahlen für die Grafiken eines Monats (JJJJ-MM) oder der ganzen Messzeit ("gesamt")."""
    heute = date.today()
    zeilen = buch.ausgabezeilen()
    konten, buchungen = buch.lesen()
    dauer = {(konten[w["gegenkonto"]]["pfad"], w["betrag"]) for w in json_laden(ausgaben.WIEDERKEHREND, [])
             if w["art"] == "ausgabe" and w["gegenkonto"] in konten}

    def ist_fix(z):
        return any(p["memo"].startswith("Wiederkehrend ") or (p["kategorie"], p["betrag"]) in dauer for p in z["positionen"])

    def im(von, bis):
        return [z for z in zeilen if von.isoformat() <= z["datum"] <= bis.isoformat()]

    def summe(liste):
        return sum(z["gesamt"] for z in liste)

    def je_tag(liste, von, tage):
        werte = [0] * tage
        for z in liste:
            werte[(date.fromisoformat(z["datum"]) - von).days] += z["gesamt"]
        return werte

    def art_von(z):
        return "Fest" if ist_fix(z) else "Große Posten" if z["gesamt"] >= GROSSER_POSTEN else "Alltag"

    gesamt = kennung == "gesamt"
    if not gesamt and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", kennung or ""):
        raise BuchFehler("Zeitraum nicht lesbar")
    # Einnahmen je Monat; je Konto nur für den gezeigten Zeitraum (für den Geldfluss im Panel).
    einnahmen, quellen = {}, {}
    for b in buchungen:
        for s in b["splits"]:
            k = konten[s["konto"]]
            if k["typ"] == "INCOME" and "Kursgewinn" not in k["name"]:
                einnahmen[b["datum"][:7]] = einnahmen.get(b["datum"][:7], 0) - s["betrag"]
                if gesamt or b["datum"][:7] == kennung:
                    quellen[k["pfad"]] = quellen.get(k["pfad"], 0) - s["betrag"]
    if gesamt:
        monate = messmonate(konten, buchungen, heute)
        # Bis Monatsende wie monat("gesamt"), damit Kacheln, Kategorien und Fluss dieselben Summen zeigen.
        von, bis = date.fromisoformat(f"{monate[0]}-01"), buch.monat_plus(heute.replace(day=1), 0, 31)
        vor_von, vor_bis = von, von - timedelta(days=1)
        titel, vergleich_titel = monate[0], ""
        tage, vor_tage = 0, 0
        trend = []
        for m in monate:
            liste = [z for z in zeilen if z["datum"][:7] == m]
            eintrag = {"titel": m, "ausgaben": summe(liste), "einnahmen": einnahmen.get(m, 0)}
            for art in ("Fest", "Alltag", "Große Posten"):
                eintrag[art] = summe([z for z in liste if art_von(z) == art])
            trend.append(eintrag)
        einnahmen_zeitraum = sum(einnahmen.values())
    else:
        von = date.fromisoformat(f"{kennung}-01")
        bis = buch.monat_plus(von, 0, 31)
        vor_von = buch.monat_plus(von, -1, 1)
        vor_bis = von - timedelta(days=1)
        titel, vergleich_titel = kennung, vor_von.strftime("%Y-%m")
        tage, vor_tage = (min(bis, max(heute, von)) - von).days + 1, (vor_bis - vor_von).days + 1
        trend = []
        for i in range(5, -1, -1):
            start = buch.monat_plus(von, -i, 1)
            schluessel = start.strftime("%Y-%m")
            trend.append({"titel": schluessel, "ausgaben": summe(im(start, buch.monat_plus(start, 0, 31))),
                          "einnahmen": einnahmen.get(schluessel, 0)})
        einnahmen_zeitraum = einnahmen.get(kennung, 0)

    jetzt, davor = im(von, bis), im(vor_von, vor_bis)
    # Was im Zeitraum ins Depot ging (Käufe minus Verkäufe), zählt als gespart. Kursgewinne und Eröffnung nicht.
    ins_depot = 0
    for b in buchungen:
        if von.isoformat() <= b["datum"] <= bis.isoformat() and not any("Kursgewinn" in konten[s["konto"]]["name"] or konten[s["konto"]]["typ"] == "EQUITY" for s in b["splits"]):
            ins_depot += sum(s["betrag"] for s in b["splits"] if depot.ist_position(konten[s["konto"]]))
    fix = [z for z in jetzt if ist_fix(z)]
    gross = [z for z in jetzt if not ist_fix(z) and z["gesamt"] >= GROSSER_POSTEN]
    baum = {"Fest": {}, "Alltag": {}, "Große Posten": {}}
    for z in jetzt:
        art = art_von(z)
        woerter = z["beschreibung"].split("(")[0].split()
        name = " ".join(woerter[:3] if woerter[1:2] == ["&"] else woerter[:2]) or z["beschreibung"]
        for p in z["positionen"]:
            ast = baum[art].setdefault(p["kategorie"], {})
            ast[name] = ast.get(name, 0) + p["betrag"]
    kuchen = kuchen_bauen(baum, summe(jetzt))

    fest_summen = {}
    for z in fix:
        f = fest_summen.setdefault(z["beschreibung"], {"beschreibung": z["beschreibung"], "betrag": 0, "anzahl": 0})
        f["betrag"] += z["gesamt"]
        f["anzahl"] += 1
    fest_liste = sorted(fest_summen.values(), key=lambda f: -f["betrag"])

    # Monatsaufbau: Einnahmen je Tag und der Ø-Verlauf der Ausgaben je Tag über alle bisherigen Monate
    # (ohne den gezeigten und den laufenden), damit man sieht, wo man am Tag X sonst steht.
    ein_tage, schnitt_tage, schnitt_ein, schnitt_monate = [], [], [], []
    if not gesamt:
        ein_tage = [0] * tage
        for b in buchungen:
            if von.isoformat() <= b["datum"] <= bis.isoformat():
                for s in b["splits"]:
                    k = konten[s["konto"]]
                    if k["typ"] == "INCOME" and "Kursgewinn" not in k["name"]:
                        tag_nr = (date.fromisoformat(b["datum"]) - von).days
                        if tag_nr < tage:
                            ein_tage[tag_nr] -= s["betrag"]
        laufend = heute.strftime("%Y-%m")
        schnitt_monate = [x for x in messmonate(konten, buchungen, heute) if x not in (kennung, laufend)]
        summen = [0] * 31
        for z in zeilen:
            if z["datum"][:7] in schnitt_monate:
                summen[int(z["datum"][8:10]) - 1] += z["gesamt"]
        schnitt_tage = [round(v / len(schnitt_monate)) for v in summen] if schnitt_monate else []
        ein_summen = [0] * 31
        for b in buchungen:
            if b["datum"][:7] in schnitt_monate:
                for s in b["splits"]:
                    k = konten[s["konto"]]
                    if k["typ"] == "INCOME" and "Kursgewinn" not in k["name"]:
                        ein_summen[int(b["datum"][8:10]) - 1] -= s["betrag"]
        schnitt_ein = [round(v / len(schnitt_monate)) for v in ein_summen] if schnitt_monate else []

    berichte = json_laden(ausgaben.BERICHTE, {})
    text = {} if gesamt else berichte.get(kennung) or {}
    lokal = text.get("lokal") or {}

    # Die Gesamtübersicht zeigt die Sparvorschläge aus dem neuesten Monatsbericht.
    mit_vorschlaegen = sorted(k for k, v in berichte.items() if "W" not in k and vorschlaege_von(v))
    quelle = (mit_vorschlaegen[-1] if mit_vorschlaegen else "") if gesamt else kennung
    return {
        "kennung": kennung, "titel": titel, "vergleich_titel": vergleich_titel, "von": von.isoformat(),
        "gesamt": summe(jetzt), "vergleich": summe(davor), "fix": summe(fix), "gross": summe(gross),
        "alltag": summe(jetzt) - summe(fix) - summe(gross),
        "einnahmen": einnahmen_zeitraum, "ins_depot": ins_depot,
        "verlauf": je_tag(jetzt, von, (bis - von).days + 1)[:tage],
        "vergleich_verlauf": je_tag(davor, vor_von, vor_tage),
        "kuchen": kuchen,
        "einnahmequellen": [{"name": p, "betrag": b} for p, b in sorted(quellen.items(), key=lambda x: -x[1]) if b > 0],
        # Größte Posten ohne Festes; das Feste steht zusammengefasst je Beschreibung darüber.
        "posten": [{"datum": z["datum"], "beschreibung": z["beschreibung"], "betrag": z["gesamt"]}
                   for z in sorted((z for z in jetzt if not ist_fix(z)), key=lambda z: -z["gesamt"])[:5]],
        "fest": fest_liste,
        "einnahmen_verlauf": ein_tage, "schnitt_verlauf": schnitt_tage, "schnitt_einnahmen": schnitt_ein, "schnitt_monate": schnitt_monate,
        "trend": trend, "text": text.get("text") or lokal.get("text", ""),
        "text_lokal": lokal.get("text", "") if text.get("text") else "",
        "depot_text": lokal.get("depot", ""),
        "vorschlaege": vorschlaege_von(berichte.get(quelle, {})), "vorschlaege_aus": quelle,
        "bewertungen": lokal_ki.bewertungen(quelle) if quelle else {}, "ki": lokal_ki.an(),
    }


def analyse(kennung):
    """Reiter Analyse: Fazit für „gesamt“ oder einen Monat, dazu die Anweisungen an die lokale KI."""
    konten, buchungen = buch.lesen()
    aus = {"monate": sorted(messmonate(konten, buchungen), reverse=True), "ki": lokal_ki.an(),
           "laeuft": lokal_ki.laeuft(), "status": lokal_ki.zustand["bericht"]}
    if lokal_ki.an():
        aus.update(anweisungen=lokal_ki.anweisungen_liste(), hinweise=lokal_ki.hinweise())
    aus["reaktion"] = lokal_ki.reaktionen().get(kennung)
    if kennung == "gesamt":
        aus["gesamt"] = json_laden(lokal_ki.GESAMT, {})
        return aus
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", kennung):
        raise BuchFehler("Zeitraum gesamt oder JJJJ-MM angeben")
    b = json_laden(ausgaben.BERICHTE, {}).get(kennung) or {}
    lokal = b.get("lokal") or {}
    aus["monat"] = {"kennung": kennung, "claude": {"text": b.get("text", ""), "erstellt": b.get("erstellt", "")},
                    "lokal": {"text": lokal.get("text", ""), "depot": lokal.get("depot", ""), "erstellt": lokal.get("erstellt", ""),
                              "punkte": lokal.get("punkte") or [], "rezept": lokal.get("rezept", "")},
                    "vorschlaege": vorschlaege_von(b)}
    return aus


def positionen_lesen(daten):
    return [{"konto": p.get("konto"), "betrag": cent(p.get("betrag")), "memo": str(p.get("memo") or "").strip()}
            for p in daten.get("positionen") or []]


# ---------- HTTP ----------


def design():
    e = json_laden(EINSTELLUNGEN, {})
    d = e.get("design")
    return {"design": d if d in DESIGNS else DESIGN_STANDARD, "farben": e.get("farben") or None}


def mit_design(text):
    """Setzt Darstellung und eigene Farben schon beim Ausliefern, damit nichts aufblitzt."""
    d = design()
    stil = "".join(f"--c-{k}: {v}; " for k, v in (d["farben"] or {}).items())
    return text.replace('<html lang="de">', f'<html lang="de" data-design="{d["design"]}" style="{stil.strip()}">', 1)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def antwort(self, code, daten=None, typ="application/json; charset=utf-8", roh=None, kopf=None):
        roh = roh if roh is not None else json.dumps(daten, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(roh)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (kopf or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(roh)

    def fehler(self, code, text):
        self.antwort(code, {"fehler": text})

    def koerper(self, grenze=MAX_JSON):
        laenge = int(self.headers.get("Content-Length") or 0)
        if laenge > grenze:
            raise BuchFehler("Die Datei ist zu groß")
        return self.rfile.read(laenge)

    def panel(self):
        return mit_design(PANEL.read_text(encoding="utf-8")).encode()

    def erlaubt(self):
        if self.client_address[0] in ERLAUBT:
            return True
        self.fehler(403, "Nur über das Home-Assistant-Panel erreichbar")
        return False

    def ausfuehren(self, arbeit):
        if not self.erlaubt():
            return
        try:
            arbeit()
        except (BuchFehler, ValueError, KeyError, TypeError) as ex:
            self.fehler(400, str(ex) if isinstance(ex, BuchFehler) else "Ungültige Eingabe")

    def do_GET(self):
        self.ausfuehren(self.lesen)

    def do_POST(self):
        self.ausfuehren(self.anlegen)

    def do_PUT(self):
        self.ausfuehren(self.aendern)

    def do_DELETE(self):
        self.ausfuehren(self.entfernen)

    def lesen(self):
        teile = urllib.parse.urlsplit(self.path)
        pfad, q = teile.path, urllib.parse.parse_qs(teile.query)
        if pfad == "/":
            return self.antwort(200, typ="text/html; charset=utf-8", roh=self.panel())
        if pfad == "/api/status":
            return self.antwort(200, {"buch": buch.vorhanden()})
        if pfad == "/api/stand":
            return self.antwort(200, stand())
        if pfad == "/api/konten":
            return self.antwort(200, {"konten": kontenliste()})
        if pfad == "/api/monat":
            return self.antwort(200, monat(q.get("m", [""])[0]))
        if pfad == "/api/wiederkehrend":
            return self.antwort(200, {"liste": json_laden(ausgaben.WIEDERKEHREND, [])})
        if pfad == "/api/vorschlaege":
            return self.antwort(200, {"liste": [v for v in ausgaben.vorschlaege_laden() if v["status"] == "offen"]})
        if pfad == "/api/depot":
            return self.antwort(200, {**depot.uebersicht(), "update": json_laden(lokal_ki.DEPOT_UPDATE, {})})
        if pfad == "/api/bank":
            return self.antwort(200, {**bank.einstellungen_lesen(), "umsaetze": bank.offene(),
                                      "automatisch": bank.automatisch_erledigt(), "ki": lokal_ki.an(), "ki_status": lokal_ki.status()})
        if pfad == "/api/bericht":
            return self.antwort(200, bericht(q.get("k", ["gesamt"])[0]))
        if pfad == "/api/einstellungen":
            return self.antwort(200, {**json_laden(EINSTELLUNGEN, {}), **design(), "ki": lokal_ki.an()})
        if pfad == "/api/analyse":
            return self.antwort(200, analyse(q.get("k", ["gesamt"])[0]))
        if pfad == "/api/export":
            return self.antwort(200, typ="application/octet-stream", roh=buch.BUCH.read_bytes(), kopf={
                "Content-Disposition": 'attachment; filename="haushaltsbuch.gnucash"'})
        self.fehler(404, "Nicht gefunden")

    def anlegen(self):
        pfad = urllib.parse.urlsplit(self.path).path
        if pfad == "/api/import":
            konten, buchungen = buch.importieren(self.koerper(MAX_IMPORT))
            faellige_buchen()
            return self.antwort(200, {"konten": konten, "buchungen": buchungen})
        daten = json.loads(self.koerper() or b"{}")
        if pfad == "/api/neu":
            konten, buchungen = buch.neu_anlegen({"Girokonto": cent(daten.get("giro") or 0),
                                                  "Bargeld": cent(daten.get("bargeld") or 0)})
            return self.antwort(200, {"konten": konten, "buchungen": buchungen})
        if pfad == "/api/analyse/neu":
            lokal_ki.auftrag(str(daten.get("ziel") or ""))
            return self.antwort(200, {"ok": True})
        if pfad == "/api/analyse/reaktion":
            lokal_ki.reagieren(daten.get("kennung"), daten.get("wert"), daten.get("text"))
            return self.antwort(200, {"reaktion": lokal_ki.reaktionen().get(str(daten.get("kennung")))})
        if pfad == "/api/bericht/bewertung":
            lokal_ki.bewerten(str(daten.get("monat") or ""), str(daten.get("titel") or ""), daten.get("wert"))
            return self.antwort(200, {"ok": True})
        if pfad == "/api/buchungen":
            gebuehr = cent(daten["gebuehr"]) if daten.get("gebuehr") not in (None, "", 0) else 0
            if gebuehr and daten.get("art") != "umbuchung":
                raise BuchFehler("Die Ordergebühr gibt es nur bei Umbuchungen aufs Depot")
            if gebuehr:
                buch.gebuehrenkonto(buch.lesen()[0])  # vorher prüfen, damit nicht nur die Hälfte gebucht wird
            kennung = buch.buchen(daten.get("art"), daten.get("datum"), daten.get("beschreibung"),
                                  daten.get("konto"), positionen_lesen(daten))
            if gebuehr:
                buch.gebuehr_buchen(daten.get("datum"), daten.get("konto"), gebuehr, daten.get("beschreibung") or "")
            return self.antwort(200, {"id": kennung})
        if pfad == "/api/konten":
            return self.antwort(200, {"id": buch.konto_anlegen(daten.get("name"), daten.get("eltern"), daten.get("art") or "konto")})
        if pfad == "/api/wiederkehrend":
            with lock:
                liste = json_laden(ausgaben.WIEDERKEHREND, [])
                liste.append(wiederkehrend_pruefen(daten))
                json_speichern(ausgaben.WIEDERKEHREND, liste)
            return self.antwort(200, {"gebucht": faellige_buchen()})
        m = re.fullmatch(r"/api/bank/umsaetze/(\w+)/(buchen|ignorieren|zuruecksetzen)", pfad)
        if m and m[2] == "zuruecksetzen":
            bank.umsatz_zuruecksetzen(m[1])
            return self.antwort(200, {"ok": True})
        if m and m[2] == "buchen":
            return self.antwort(200, {"id": bank.umsatz_buchen(m[1], daten.get("gegenkonto"), daten.get("beschreibung"),
                                                                  cent(daten["gebuehr"]) if daten.get("gebuehr") else 0)})
        if m:
            bank.umsatz_ignorieren(m[1])
            return self.antwort(200, {"ok": True})
        m = re.fullmatch(r"/api/vorschlaege/(\w+)/(buchen|verwerfen)", pfad)
        if m and m[2] == "buchen":
            ausgaben.vorschlag_buchen(m[1], daten.get("trotz_duplikat") is True)
            return self.antwort(200, {"ok": True})
        if m:
            ausgaben.vorschlag_verwerfen(m[1])
            return self.antwort(200, {"ok": True})
        self.fehler(404, "Nicht gefunden")

    def aendern(self):
        pfad = urllib.parse.urlsplit(self.path).path
        daten = json.loads(self.koerper() or b"{}")
        m = re.fullmatch(r"/api/buchungen/(\w+)", pfad)
        if m:
            kennung = buch.buchen(daten.get("art"), daten.get("datum"), daten.get("beschreibung"),
                                  daten.get("konto"), positionen_lesen(daten), ersetzt=m[1])
            return self.antwort(200, {"id": kennung})
        m = re.fullmatch(r"/api/depot/(\w+)", pfad)
        if m:
            depot.eintragen(m[1], daten)
            return self.antwort(200, {"ok": True})
        m = re.fullmatch(r"/api/wiederkehrend/(\w+)", pfad)
        if m:
            with lock:
                liste = json_laden(ausgaben.WIEDERKEHREND, [])
                i = next((i for i, w in enumerate(liste) if w["id"] == m[1]), None)
                if i is None:
                    raise BuchFehler("Eintrag nicht gefunden")
                liste[i] = wiederkehrend_pruefen(daten, liste[i])
                json_speichern(ausgaben.WIEDERKEHREND, liste)
            return self.antwort(200, {"gebucht": faellige_buchen()})
        if pfad == "/api/analyse/anweisung":
            lokal_ki.anweisung_speichern(str(daten.get("name") or ""), daten.get("text"))
            return self.antwort(200, {"anweisungen": lokal_ki.anweisungen_liste()})
        if pfad == "/api/bank/einstellungen":
            bank.einstellungen_speichern(daten)
            return self.antwort(200, {"ok": True})
        if pfad == "/api/einstellungen" and ("design" in daten or "farben" in daten):
            e = json_laden(EINSTELLUNGEN, {})
            if "design" in daten:
                if daten["design"] not in DESIGNS:
                    return self.fehler(400, "Unbekannte Darstellung")
                e["design"] = daten["design"]
            if "farben" in daten:
                f = daten["farben"] or {}
                if not isinstance(f, dict) or any(k not in FARBNAMEN or not re.fullmatch(r"#[0-9a-fA-F]{6}", str(v))
                                                  for k, v in f.items()):
                    return self.fehler(400, "Ungültige Farben")
                e["farben"] = f or None
            json_speichern(EINSTELLUNGEN, e)
            return self.antwort(200, design())
        if pfad == "/api/einstellungen" and "ki_hinweise" in daten:
            text = str(daten["ki_hinweise"] or "").strip()
            if len(text) > lokal_ki.MAX_HINWEISE:
                raise BuchFehler(f"Höchstens {lokal_ki.MAX_HINWEISE} Zeichen")
            json_speichern(EINSTELLUNGEN, {**json_laden(EINSTELLUNGEN, {}), "ki_hinweise": text})
            return self.antwort(200, {"ok": True})
        if pfad == "/api/einstellungen":
            ziel = cent(daten["sparziel"]) if daten.get("sparziel") not in (None, "") else 0
            termin = buch.tag(daten["sparziel_datum"]).isoformat() if daten.get("sparziel_datum") else ""
            json_speichern(EINSTELLUNGEN, {**json_laden(EINSTELLUNGEN, {}), "sparziel": ziel, "sparziel_datum": termin})
            return self.antwort(200, {"ok": True})
        self.fehler(404, "Nicht gefunden")

    def entfernen(self):
        pfad = urllib.parse.urlsplit(self.path).path
        m = re.fullmatch(r"/api/buchungen/(\w+)", pfad)
        if m:
            buch.loeschen(m[1])
            return self.antwort(200, {"ok": True})
        m = re.fullmatch(r"/api/depot/(\w+)", pfad)
        if m:
            depot.entfernen(m[1])
            return self.antwort(200, {"ok": True})
        m = re.fullmatch(r"/api/wiederkehrend/(\w+)", pfad)
        if m:
            with lock:
                liste = json_laden(ausgaben.WIEDERKEHREND, [])
                json_speichern(ausgaben.WIEDERKEHREND, [w for w in liste if w["id"] != m[1]])
            return self.antwort(200, {"ok": True})
        self.fehler(404, "Nicht gefunden")


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=faellige_schleife, daemon=True).start()
    threading.Thread(target=lokal_ki.schleife, daemon=True).start()
    bank.aufraeumen()
    threading.Thread(target=ThreadingHTTPServer(("0.0.0.0", AUSGABEN_PORT), ausgaben.Handler).serve_forever, daemon=True).start()
    print(f"Budget läuft: Panel auf Port {PORT}, Ausgaben-Schnittstelle auf Port {AUSGABEN_PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
