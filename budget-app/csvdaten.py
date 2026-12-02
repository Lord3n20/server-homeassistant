"""Buchungen als CSV im Format von GnuCash, auf den Tag genau für einen Zeitraum.

Export:
  * „gnucash“: wie GnuCash 5 „Datei → Exportieren → Buchungen nach CSV exportieren“ (nicht „einfaches Layout“),
    eine Zeile je Teilbuchung, Kopf wie im deutschen GnuCash. GnuCash liest das mit
    „Datei → Importieren → Buchungen aus CSV importieren“ und der Vorlage „GnuCash Export Format“ wieder ein.
  * „einfach“: Datum;Beschreibung;Notiz;Konto;Gegenkonto;Betrag (zweiteiliger GnuCash-Import), Betrag aus
    Sicht von „Konto“. Buchungen mit Wertpapieren passen da nicht hinein und fehlen (wird gemeldet).

Import: beide Formate (auch der englische GnuCash-Export und die 16-spaltige Variante von GnuCash 4).
Was schon im Buch steht (gleiche Buchungs-ID oder gleicher Tag mit gleichen Konten und Beträgen), wird
übersprungen; gebucht wird alles Neue in einem Schritt, das alte Buch bleibt als Version erhalten.
"""

import csv
import io
import re
import uuid
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import buch
from buch import BuchFehler, CMDTY, GNC, SLOT, SPLIT, TRN, TS

# Spalten des GnuCash-Exports (deutsches GnuCash 5.10; englisch: Date, Transaction ID, …). Betrag und Wert
# heißen im Deutschen beide „Wert mit Symbol“ / „Wert numerisch.“, deshalb wird nach Position gelesen.
KOPF_GNUCASH = ["Datum", "BuchungsID", "Nummer", "Beschreibung", "Bemerkungen", "Währung/Wertpapier",
                "Stornierungsbegründung", "Aktion", "Buchungstext", "Volle Kontobezeichnung", "Kontobezeichnung",
                "Wert mit Symbol", "Wert numerisch.", "Wert mit Symbol", "Wert numerisch.", "Abgleichen",
                "Datum des Abgleichs", "Kurs/Preis"]
KOPF_EINFACH = ["Datum", "Beschreibung", "Notiz", "Konto", "Gegenkonto", "Betrag"]
FORMATE = ("gnucash", "einfach")
DATUMSFORMATE = {"de": "%d.%m.%Y", "iso": "%Y-%m-%d"}
# Abgleich-Status: im XML n/c/y/f/v, im deutschen GnuCash n/b/j/f/u.
ABGLEICH_AUS = {"n": "n", "c": "b", "y": "j", "f": "f", "v": "u"}
ABGLEICH_EIN = {"n": "n", "c": "c", "b": "c", "y": "y", "j": "y", "f": "f", "v": "v", "u": "v"}
ID_SPALTE = {"transaction id", "buchungsid"}
# Spaltennamen für das zweiteilige Format (klein geschrieben, deutsch und englisch).
NAMEN = {
    "datum": {"datum", "date"},
    "nummer": {"nummer", "number", "num"},
    "beschreibung": {"beschreibung", "description"},
    "notiz": {"notiz", "notizen", "bemerkung", "bemerkungen", "notes"},
    "memo": {"buchungstext", "memo"},
    "konto": {"konto", "account", "volle kontobezeichnung", "full account name"},
    "gegenkonto": {"gegenkonto", "transferkonto", "transfer account"},
    "betrag": {"betrag", "amount", "wert numerisch.", "amount num."},
    "einzahlung": {"einzahlung", "deposit"},
    "auszahlung": {"auszahlung", "withdrawal"},
}
MAX_LISTE = 1000
MAX_DATEI = 20 * 1024 * 1024  # so viele Buchungen zeigt die Vorschau höchstens einzeln


# ---------- Hilfen ----------

def zeitraum(von, bis):
    """Von/Bis als Datum (beide Tage eingeschlossen); leer heißt offen."""
    a = buch.tag(von) if von else None
    b = buch.tag(bis) if bis else None
    if a and b and a > b:
        raise BuchFehler("„Von“ liegt nach „Bis“")
    return a, b


def im_zeitraum(d, a, b):
    return (not a or d >= a) and (not b or d <= b)


def zahl_text(wert, stellen=2):
    """Fraction → „-1234,50“ (Komma, ohne Tausenderpunkte, wie die „numerisch“-Spalten von GnuCash)."""
    d = Decimal(wert.numerator) / Decimal(wert.denominator)
    for s in range(stellen, 10):
        if d * 10 ** s == (d * 10 ** s).to_integral_value():
            stellen = s
            break
    else:
        stellen = 9
    return f"{d:.{stellen}f}".replace(".", ",")


def zahl_lesen(text):
    """„-1.234,50“, „1234.5“, „12,50 €“ → Fraction; leer → None."""
    t = re.sub(r"[^\d,.\-+]", "", (text or "").replace("−", "-"))
    if not t or t in "+-":
        return None
    if "," in t and "." in t:
        dezimal = "," if t.rfind(",") > t.rfind(".") else "."
    elif t.count(",") == 1:
        dezimal = ","
    elif t.count(".") == 1:
        dezimal = "."
    else:
        dezimal = None  # nur Tausendertrenner oder gar keiner
    tausend = {",": ".", ".": ","}.get(dezimal, ",.")
    for z in tausend:
        t = t.replace(z, "")
    try:
        return Fraction(Decimal(t.replace(",", ".")))
    except (InvalidOperation, ValueError):
        raise BuchFehler(f"Betrag nicht lesbar: {text}")


def datum_lesen(text):
    t = (text or "").strip()
    try:
        if m := re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", t):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := re.fullmatch(r"(\d{1,2})[.-](\d{1,2})[.-](\d{4}|\d{2})", t):
            j = int(m[3])
            return date(j + 2000 if j < 100 else j, int(m[2]), int(m[1]))
        if m := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})", t):
            a, b, j = int(m[1]), int(m[2]), int(m[3])
            j = j + 2000 if j < 100 else j
            return date(j, b, a) if a > 12 else date(j, a, b)  # sonst US-Format Monat/Tag
    except ValueError:
        pass
    raise BuchFehler(f"Datum nicht lesbar: {text}")


def zehner_bruch(wert):
    """Fraction als „Zähler/10^k“ wie im GnuCash-XML."""
    k = 0
    while (wert * 10 ** k).denominator != 1:
        k += 1
        if k > 9:
            wert = Fraction(round(wert * 10 ** 9), 10 ** 9)
            k = 9
            break
    return f"{int(wert * 10 ** k)}/{10 ** k}"


# ---------- Buch lesen (mit allem, was der Export braucht) ----------

def details(text=None):
    """Konten und Buchungen mit Wert UND Menge je Split, Notiz, Nummer, Abgleich."""
    text = text if text is not None else buch.buch_text()
    konten, _ = buch.auswerten(text)  # prüft zugleich, dass alles aufgeht
    book = ET.fromstring(text).find(f"{GNC}book")
    liste = []
    for t in book.findall(f"{GNC}transaction"):
        slots = {s.findtext(f"{SLOT}key"): s.findtext(f"{SLOT}value") or "" for s in t.findall(f"{TRN}slots/slot")}
        splits = []
        for s in t.findall(f"{TRN}splits/{TRN}split"):
            abgleich_datum = s.findtext(f"{SPLIT}reconcile-date/{TS}date")
            splits.append({
                "konto": s.findtext(f"{SPLIT}account"),
                "wert": Fraction(s.findtext(f"{SPLIT}value")),
                "menge": Fraction(s.findtext(f"{SPLIT}quantity")),
                "memo": s.findtext(f"{SPLIT}memo") or "",
                "aktion": s.findtext(f"{SPLIT}action") or "",
                "abgleich": s.findtext(f"{SPLIT}reconciled-state") or "n",
                "abgleich_datum": buch.lokales_datum(abgleich_datum) if abgleich_datum else None,
            })
        liste.append({
            "id": t.findtext(f"{TRN}id"),
            "datum": buch.lokales_datum(t.findtext(f"{TRN}date-posted/{TS}date")),
            "nummer": t.findtext(f"{TRN}num") or "",
            "beschreibung": t.findtext(f"{TRN}description") or "",
            "notiz": slots.get("notes", ""),
            "storno": slots.get("void-reason", ""),
            "waehrung": t.findtext(f"{TRN}currency/{CMDTY}id") or "EUR",
            "splits": splits,
        })
    liste.sort(key=lambda b: (b["datum"], b["beschreibung"]))
    return konten, liste


def schluessel(datum, splits):
    """Tag plus Konten und Beträge (Cent): erkennt dieselbe Buchung auch ohne ID."""
    return datum, tuple(sorted((s["konto"], round(s["wert"] * 100)) for s in splits))


# ---------- Export ----------

def exportieren(von="", bis="", format_="gnucash", datum_format="de"):
    """Liefert (CSV-Text, Anzahl Buchungen, Anzahl übersprungen)."""
    if format_ not in FORMATE:
        raise BuchFehler("Unbekanntes Format")
    if datum_format not in DATUMSFORMATE:
        raise BuchFehler("Unbekanntes Datumsformat")
    a, b = zeitraum(von, bis)
    konten, liste = details()
    liste = [t for t in liste if im_zeitraum(t["datum"], a, b)]
    df = DATUMSFORMATE[datum_format]
    puffer = io.StringIO()
    if format_ == "gnucash":
        w = csv.writer(puffer, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\n")
        w.writerow(KOPF_GNUCASH)
        for t in liste:
            for s in t["splits"]:
                k = konten[s["konto"]]
                sym = "€" if k["waehrung"] == "EUR" else k["waehrung"]
                euro = k["waehrung"] == "EUR"
                preis = s["wert"] / s["menge"] if s["menge"] else Fraction(0)
                w.writerow([
                    t["datum"].strftime(df), t["id"], t["nummer"], t["beschreibung"], t["notiz"],
                    f"CURRENCY::{t['waehrung']}", t["storno"], s["aktion"], s["memo"], k["pfad"], k["name"],
                    f"{zahl_text(s['menge'], 2 if euro else 0)} {sym}", zahl_text(s["menge"], 2 if euro else 0),
                    f"{zahl_text(s['wert'])} €", zahl_text(s["wert"]),
                    ABGLEICH_AUS.get(s["abgleich"], "n"),
                    s["abgleich_datum"].strftime(df) if s["abgleich"] == "y" and s["abgleich_datum"] else "",
                    zahl_text(Fraction(round(preis * 10 ** 6), 10 ** 6)),
                ])
        return puffer.getvalue(), len(liste), 0
    # Zweiteilig: „Konto“ ist das Zahlkonto der Buchung, je weiterem Split eine Zeile.
    w = csv.writer(puffer, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
    w.writerow(KOPF_EINFACH)
    anzahl = uebersprungen = 0
    rang = lambda s: (0 if konten[s["konto"]]["typ"] in buch.ZAHLKONTO_TYPEN
                      else 1 if konten[s["konto"]]["typ"] in buch.VERMOEGEN_TYPEN else 2)
    for t in liste:
        if any(konten[s["konto"]]["waehrung"] != "EUR" for s in t["splits"]) or len(t["splits"]) < 2:
            uebersprungen += 1
            continue
        haupt = min(t["splits"], key=rang)
        for s in t["splits"]:
            if s is haupt:
                continue
            w.writerow([t["datum"].strftime(df), t["beschreibung"], s["memo"] or t["notiz"],
                        konten[haupt["konto"]]["pfad"], konten[s["konto"]]["pfad"], zahl_text(-s["wert"])])
        anzahl += 1
    return puffer.getvalue(), anzahl, uebersprungen


def zaehlen(von="", bis=""):
    a, b = zeitraum(von, bis)
    _, liste = details()
    drin = [t for t in liste if im_zeitraum(t["datum"], a, b)]
    return {"anzahl": len(drin), "erste": liste[0]["datum"].isoformat() if liste else "",
            "letzte": liste[-1]["datum"].isoformat() if liste else ""}


# ---------- Import: Datei lesen ----------

def zeilen_lesen(roh):
    if len(roh) > MAX_DATEI:
        raise BuchFehler("Die Datei ist zu groß")
    for kodierung in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = roh.decode(kodierung)
            break
        except UnicodeDecodeError:
            continue
    erste = text.lstrip().split("\n", 1)[0]
    trenner = max(";,\t", key=lambda z: erste.count(z))
    zeilen = [z for z in csv.reader(io.StringIO(text), delimiter=trenner) if any(f.strip() for f in z)]
    if len(zeilen) < 2:
        raise BuchFehler("Die CSV-Datei enthält keine Buchungen")
    if len(zeilen) > 100_000:
        raise BuchFehler("Zu viele Zeilen")
    return [f.strip() for f in zeilen[0]], zeilen[1:]


def gnucash_lesen(kopf, zeilen):
    """GnuCash-Export (18 Spalten, oder 16 bei GnuCash 4 ohne „Wert“): nach Buchungs-ID zusammenfassen.
    Ohne ID wie GnuCash: eine Zeile gehört zur vorigen Buchung, wenn ihre Buchungsangaben (Datum, Nummer,
    Beschreibung, Notiz, Währung) leer oder gleich sind; zusätzlich nur, solange die vorige noch nicht aufgeht,
    damit zwei gleiche Buchungen am selben Tag (zweimal 2,60 € Roller) getrennt bleiben."""
    lang = len(kopf) == 18
    gruppen, letzte = {}, None
    for nr, z in enumerate(zeilen, start=2):
        z = (z + [""] * len(kopf))[:len(kopf)]
        tid = z[1].strip().lower()
        felder = (z[0].strip(), z[2].strip(), z[3].strip(), z[4].strip(), z[5].strip())
        vorige = gruppen.get(letzte)
        offen = vorige is not None and not vorige["id"] and sum(s["wert"] or 0 for s in vorige["splits"]) != 0
        if tid:
            schl = tid
        elif vorige is not None and not felder[0] and not felder[2]:
            schl = letzte  # Folgezeile ohne Buchungsangaben gehört zur vorigen Buchung
        elif offen and all(not f or f == v for f, v in zip(felder, vorige["felder"])):
            schl = letzte
        else:
            schl = f"zeile-{nr}"
        letzte = schl
        if schl not in gruppen:
            gruppen[schl] = {"id": tid if re.fullmatch(r"[0-9a-f]{32}", tid) else None, "zeile": nr, "felder": felder,
                             "datum_text": z[0], "nummer": z[2], "beschreibung": z[3], "notiz": z[4],
                             "waehrung": z[5], "splits": [], "fehler": []}
        g = gruppen[schl]
        try:
            menge = zahl_lesen(z[12])
            wert = zahl_lesen(z[14]) if lang else None
            preis = zahl_lesen(z[17] if lang else z[15])
            if wert is None and menge is not None:
                wert = Fraction(round(menge * preis * 100), 100) if preis not in (None, 0) else menge
            g["splits"].append({"pfad": z[9].strip(), "menge": menge, "wert": wert, "memo": z[8], "aktion": z[7],
                                "abgleich": ABGLEICH_EIN.get(z[15 if lang else 13].strip().lower(), "n")})
        except BuchFehler as ex:
            g["fehler"].append(f"Zeile {nr}: {ex}")
    return list(gruppen.values())


def einfach_lesen(kopf, zeilen):
    """Zweiteiliges Format: je Zeile eine Buchung Konto ↔ Gegenkonto, Betrag aus Sicht von Konto."""
    spalte = {}
    for i, name in enumerate(kopf):
        for feld, namen in NAMEN.items():
            if name.lower() in namen and feld not in spalte:
                spalte[feld] = i
    if not {"datum", "konto", "gegenkonto"} <= spalte.keys() or not ({"betrag"} & spalte.keys() or {"einzahlung", "auszahlung"} & spalte.keys()):
        raise BuchFehler("Unbekanntes CSV-Format. Erwartet wird ein GnuCash-Buchungsexport oder die Spalten "
                         "Datum;Beschreibung;Notiz;Konto;Gegenkonto;Betrag.")
    feld = lambda z, f: z[spalte[f]].strip() if f in spalte and spalte[f] < len(z) else ""
    liste = []
    for nr, z in enumerate(zeilen, start=2):
        g = {"id": None, "zeile": nr, "datum_text": feld(z, "datum"), "nummer": feld(z, "nummer"),
             "beschreibung": feld(z, "beschreibung"), "notiz": feld(z, "notiz"), "waehrung": "", "splits": [], "fehler": []}
        try:
            if "betrag" in spalte:
                betrag = zahl_lesen(feld(z, "betrag")) or Fraction(0)
            else:
                betrag = (zahl_lesen(feld(z, "einzahlung")) or 0) - (zahl_lesen(feld(z, "auszahlung")) or 0)
            memo = feld(z, "memo")
            g["splits"] = [{"pfad": feld(z, "konto"), "menge": betrag, "wert": betrag, "memo": "", "aktion": "", "abgleich": "n"},
                           {"pfad": feld(z, "gegenkonto"), "menge": -betrag, "wert": -betrag, "memo": memo, "aktion": "", "abgleich": "n"}]
        except BuchFehler as ex:
            g["fehler"].append(f"Zeile {nr}: {ex}")
        liste.append(g)
    return liste


def datei_lesen(roh):
    kopf, zeilen = zeilen_lesen(roh)
    if len(kopf) in (16, 18) and kopf[1].lower() in ID_SPALTE:
        return "gnucash", gnucash_lesen(kopf, zeilen)
    return "einfach", einfach_lesen(kopf, zeilen)


# ---------- Import: prüfen und buchen ----------

def pruefen_intern(roh, von="", bis=""):
    a, b = zeitraum(von, bis)
    format_, gruppen = datei_lesen(roh)
    text = buch.buch_text()
    konten, liste = details(text)
    nach_pfad = {k["pfad"]: k for k in konten.values()}
    ids = {t["id"] for t in liste}
    vorhanden = Counter(schluessel(t["datum"], t["splits"]) for t in liste)
    ergebnis, daten = [], []
    for g in gruppen:
        fehler = list(g["fehler"])
        try:
            g["datum"] = datum_lesen(g["datum_text"])
        except BuchFehler as ex:
            g["datum"] = None
            fehler.append(str(ex))
        if g["datum"]:
            daten.append(g["datum"])
        if g["datum"] and not im_zeitraum(g["datum"], a, b):
            g["status"] = "ausserhalb"
            ergebnis.append(g)
            continue
        if g["waehrung"] and not g["waehrung"].upper().endswith("EUR"):
            fehler.append(f"Währung {g['waehrung']} wird nicht unterstützt (nur EUR)")
        for s in g["splits"]:
            k = nach_pfad.get(s["pfad"])
            if not s["pfad"]:
                fehler.append("Konto fehlt")
            elif not k:
                fehler.append(f"Konto nicht im Buch: {s['pfad']}")
            elif k["platzhalter"]:
                fehler.append(f"{s['pfad']} ist ein Ordner und kann nicht bebucht werden")
            else:
                s["konto"] = k["id"]
                if s["wert"] is None:
                    fehler.append(f"Betrag fehlt bei {s['pfad']}")
                elif s["wert"] * 100 != round(s["wert"] * 100):
                    fehler.append(f"Betrag mit mehr als zwei Nachkommastellen bei {s['pfad']}")
                elif k["waehrung"] == "EUR":
                    if s["menge"] is not None and s["menge"] != s["wert"]:
                        fehler.append(f"Menge und Wert unterscheiden sich bei {s['pfad']}")
                    s["menge"] = s["wert"]
                elif format_ == "einfach":
                    fehler.append(f"{s['pfad']} ist ein Wertpapierkonto: nur im GnuCash-Exportformat möglich")
                elif s["menge"] is None:
                    fehler.append(f"Menge fehlt bei {s['pfad']}")
        if not fehler:
            if not g["splits"] or not any(s["wert"] for s in g["splits"]):
                fehler.append("Buchung ohne Betrag")
            elif sum(s["wert"] for s in g["splits"]) != 0:
                fehler.append("Buchung geht nicht auf 0 auf")
            elif not g["beschreibung"]:
                g["beschreibung"] = "(ohne Beschreibung)"
        if fehler:
            g["status"], g["grund"] = "fehler", "; ".join(dict.fromkeys(fehler))
        elif g["id"] and g["id"] in ids:
            g["status"], g["grund"] = "vorhanden", "gleiche Buchungs-ID steht schon im Buch"
            s_ = schluessel(g["datum"], g["splits"])
            if vorhanden[s_]:
                vorhanden[s_] -= 1
        elif vorhanden[schluessel(g["datum"], g["splits"])]:
            vorhanden[schluessel(g["datum"], g["splits"])] -= 1
            g["status"], g["grund"] = "vorhanden", "gleicher Tag, gleiche Konten und Beträge"
        else:
            g["status"], g["grund"] = "neu", ""
        ergebnis.append(g)
    return format_, ergebnis, konten, text, daten


def pruefen(roh, von="", bis=""):
    format_, ergebnis, konten, _, daten = pruefen_intern(roh, von, bis)
    zahlen = Counter(g["status"] for g in ergebnis)
    sichtbar = [g for g in ergebnis if g["status"] != "ausserhalb"]
    reihenfolge = {"fehler": 0, "neu": 1, "vorhanden": 2}
    sichtbar.sort(key=lambda g: (reihenfolge[g["status"]], g["datum"] or date.min))
    return {
        "format": format_,
        "datei_von": min(daten).isoformat() if daten else "", "datei_bis": max(daten).isoformat() if daten else "",
        "neu": zahlen["neu"], "vorhanden": zahlen["vorhanden"], "fehler": zahlen["fehler"], "ausserhalb": zahlen["ausserhalb"],
        "liste": [{"status": g["status"], "grund": g.get("grund", ""), "zeile": g["zeile"],
                   "datum": g["datum"].isoformat() if g["datum"] else g["datum_text"], "beschreibung": g["beschreibung"],
                   "splits": [{"konto": s["pfad"], "betrag": round(s["wert"] * 100) if s["wert"] is not None else None}
                              for s in g["splits"]]} for g in sichtbar[:MAX_LISTE]],
        "gekuerzt": max(0, len(sichtbar) - MAX_LISTE),
    }


def buchung_xml(g, buchung_id):
    notiz = (f"<trn:slots><slot><slot:key>notes</slot:key><slot:value type=\"string\">{escape(g['notiz'])}"
             f"</slot:value></slot></trn:slots>") if g["notiz"] else ""
    nummer = f"<trn:num>{escape(g['nummer'])}</trn:num>" if g["nummer"] else ""
    teile = []
    for s in g["splits"]:
        teile.append(
            f'<trn:split><split:id type="guid">{uuid.uuid4().hex}</split:id>'
            + (f"<split:memo>{escape(s['memo'])}</split:memo>" if s["memo"] else "")
            + (f"<split:action>{escape(s['aktion'])}</split:action>" if s["aktion"] else "")
            + f"<split:reconciled-state>{s['abgleich']}</split:reconciled-state>"
            + f"<split:value>{zehner_bruch(s['wert'])}</split:value><split:quantity>{zehner_bruch(s['menge'])}</split:quantity>"
            + f'<split:account type="guid">{s["konto"]}</split:account></trn:split>')
    return (f'<gnc:transaction version="2.0.0"><trn:id type="guid">{buchung_id}</trn:id>'
            f"<trn:currency><cmdty:space>CURRENCY</cmdty:space><cmdty:id>EUR</cmdty:id></trn:currency>{nummer}"
            f"<trn:date-posted><ts:date>{buch.zeitstempel(g['datum'])}</ts:date></trn:date-posted>"
            f"<trn:date-entered><ts:date>{buch.zeitstempel(date.today())}</ts:date></trn:date-entered>"
            f"<trn:description>{escape(g['beschreibung'])}</trn:description>{notiz}"
            f"<trn:splits>{''.join(teile)}</trn:splits></gnc:transaction>\n")


def importieren(roh, von="", bis=""):
    """Bucht alle neuen Buchungen der Datei (im Zeitraum) in einem Schritt. Liefert die Zahlen."""
    with buch.lock:
        _, ergebnis, _, text, _ = pruefen_intern(roh, von, bis)
        neu = [g for g in ergebnis if g["status"] == "neu"]
        if neu:
            benutzt = set()
            xml = []
            for g in neu:
                bid = g["id"] if g["id"] and g["id"] not in benutzt else uuid.uuid4().hex
                benutzt.add(bid)
                xml.append(buchung_xml(g, bid))
            stelle = text.rfind("</gnc:book>")
            buch.schreiben(buch.zaehler(text[:stelle] + "".join(xml) + text[stelle:], "transaction", len(neu)))
    zahlen = Counter(g["status"] for g in ergebnis)
    return {"gebucht": len(neu), "vorhanden": zahlen["vorhanden"], "fehler": zahlen["fehler"], "ausserhalb": zahlen["ausserhalb"]}


# ---------- Zeitraum löschen ----------

def _zum_loeschen(konten, liste, von, bis, mit_eroeffnung):
    if not von or not bis:
        raise BuchFehler("Von und Bis angeben")
    a, b = zeitraum(von, bis)
    treffer, arten = [], Counter()
    for t in liste:
        if not im_zeitraum(t["datum"], a, b):
            continue
        typen = {konten[s["konto"]]["typ"] for s in t["splits"]}
        art = ("ausgaben" if "EXPENSE" in typen else "einnahmen" if "INCOME" in typen
               else "eroeffnung" if "EQUITY" in typen else "umbuchungen")
        if art == "eroeffnung" and not mit_eroeffnung:
            arten["eroeffnung_bleibt"] += 1
            continue
        treffer.append(t["id"])
        arten[art] += 1
    return treffer, arten


def loeschen_vorschau(von, bis, mit_eroeffnung=False):
    konten, liste = details()
    treffer, arten = _zum_loeschen(konten, liste, von, bis, mit_eroeffnung)
    return {"anzahl": len(treffer), **{k: arten[k] for k in ("ausgaben", "einnahmen", "umbuchungen", "eroeffnung", "eroeffnung_bleibt")}}


def loeschen(von, bis, anzahl, mit_eroeffnung=False):
    """Löscht alle Buchungen im Zeitraum (beide Tage eingeschlossen). `anzahl` muss zur Vorschau passen,
    damit nichts anderes gelöscht wird, als der Nutzer gesehen hat. Das alte Buch bleibt als Version."""
    with buch.lock:
        text = buch.buch_text()
        konten, liste = details(text)
        treffer, _ = _zum_loeschen(konten, liste, von, bis, mit_eroeffnung)
        if len(treffer) != int(anzahl):
            raise BuchFehler("Das Buch hat sich inzwischen geändert, bitte noch einmal prüfen")
        if not treffer:
            return 0
        weg = set(treffer)
        geloescht = 0

        def ersetzen(m):
            nonlocal geloescht
            if m[1] in weg:
                geloescht += 1
                return ""
            return m[0]

        neu = re.sub(r'<gnc:transaction\b(?:(?!</gnc:transaction>).)*?<trn:id type="guid">([0-9a-f]{32})</trn:id>'
                     r'.*?</gnc:transaction>\s*', ersetzen, text, flags=re.S)
        if geloescht != len(weg):
            raise BuchFehler("Buchungen nicht eindeutig gefunden, nichts gelöscht")
        buch.schreiben(buch.zaehler(neu, "transaction", -geloescht))
    return geloescht
