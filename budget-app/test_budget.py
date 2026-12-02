"""Prüft Buchhaltung, Dauerbuchungen und dass die Schnittstelle für Claude nur Ausgaben herausgibt.

Aufruf: python3 test_budget.py
"""
import gzip
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ["BUDGET_DATA"] = str(TMP)

import buch  # noqa: E402
import budget  # noqa: E402
import depot  # noqa: E402
import ausgaben  # noqa: E402
import bank  # noqa: E402
import tresor  # noqa: E402

NS = ('xmlns:gnc="http://www.gnucash.org/XML/gnc" xmlns:act="http://www.gnucash.org/XML/act" '
      'xmlns:book="http://www.gnucash.org/XML/book" xmlns:cd="http://www.gnucash.org/XML/cd" '
      'xmlns:cmdty="http://www.gnucash.org/XML/cmdty" xmlns:slot="http://www.gnucash.org/XML/slot" '
      'xmlns:split="http://www.gnucash.org/XML/split" xmlns:trn="http://www.gnucash.org/XML/trn" '
      'xmlns:ts="http://www.gnucash.org/XML/ts"')
ROOT, AKTIVA, GIRO, DEPOT, AUSG, LEB, EIN, BAF, EK, DEPOTORDNER, VERR = [f"{i:032x}" for i in range(1, 12)]


def konto(kid, name, typ, eltern=None, platzhalter=False):
    slots = ("<act:slots><slot><slot:key>placeholder</slot:key><slot:value type=\"string\">true</slot:value></slot></act:slots>"
             if platzhalter else "")
    obj = f'<act:parent type="guid">{eltern}</act:parent>' if eltern else ""
    wa = "<act:commodity><cmdty:space>CURRENCY</cmdty:space><cmdty:id>EUR</cmdty:id></act:commodity>" if typ != "ROOT" else ""
    return (f'<gnc:account version="2.0.0"><act:name>{name}</act:name><act:id type="guid">{kid}</act:id>'
            f"<act:type>{typ}</act:type>{wa}{slots}{obj}</gnc:account>\n")


def testbuch():
    konten = (konto(ROOT, "Root Account", "ROOT") + konto(AKTIVA, "Aktiva", "ASSET", ROOT, True)
              + konto(GIRO, "Girokonto", "BANK", AKTIVA) + konto(VERR, "Verrechnungskonto", "BANK", AKTIVA) + konto(DEPOTORDNER, "Depot", "ASSET", AKTIVA, True) + konto(DEPOT, "GEHEIMDEPOT", "ASSET", DEPOTORDNER)
              + konto(AUSG, "Ausgaben", "EXPENSE", ROOT, True) + konto(LEB, "Lebensmittel", "EXPENSE", AUSG)
              + konto(EIN, "Einnahmen", "INCOME", ROOT, True) + konto(BAF, "GEHEIMEINKOMMEN", "INCOME", EIN)
              + konto(EK, "Eroeffnung", "EQUITY", ROOT))
    start = buch.buchung_xml("a" * 32, date(2026, 10, 1), "GEHEIMSTART",
                             [(GIRO, 987654, ""), (DEPOT, 123456, ""), (EK, -1111110, "")])
    return (f'<?xml version="1.0" encoding="utf-8" ?>\n<gnc-v2 {NS}>\n<gnc:count-data cd:type="book">1</gnc:count-data>\n'
            f'<gnc:book version="2.0.0">\n<book:id type="guid">{"b" * 32}</book:id>\n'
            f'<gnc:count-data cd:type="account">10</gnc:count-data>\n<gnc:count-data cd:type="transaction">1</gnc:count-data>\n'
            f"{konten}{start}</gnc:book></gnc-v2>\n")


def starten(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"


def anfrage(url, daten=None, methode=None):
    roh = None if daten is None else json.dumps(daten).encode()
    req = urllib.request.Request(url, data=roh, method=methode)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as ex:
        with ex:
            return ex.code, ex.read().decode()


class Basis(unittest.TestCase):
    def setUp(self):
        for f in TMP.iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        buch.importieren(testbuch().encode())


class Buchhaltung(Basis):
    def test_ausgabe_mit_splits_geht_auf_und_zaehlt(self):
        buch.buchen("ausgabe", "2026-11-03", "HIT & Co", GIRO, [{"konto": LEB, "betrag": 1050, "memo": "A<B"}])
        konten, buchungen = buch.lesen()
        self.assertEqual(len(buchungen), 2)
        text = buch.BUCH.read_text()
        ET.fromstring(text)
        self.assertIn('cd:type="transaction">2<', text)
        self.assertEqual(budget.stand()["vermoegen"], 1111110 - 1050)

    def test_einnahme_und_umbuchung_vorzeichen(self):
        buch.buchen("einnahme", "2026-10-30", "BAföG", GIRO, [{"konto": BAF, "betrag": 85500}])
        buch.buchen("umbuchung", "2026-10-31", "Sparen", GIRO, [{"konto": DEPOT, "betrag": 5000}])
        m = budget.monat("2026-10")
        self.assertEqual(m["einnahmen"], 85500)
        self.assertEqual(m["ausgaben"], 0)
        salden = {k["pfad"]: k["saldo"] for k in budget.stand()["konten"]}
        self.assertEqual(salden["Aktiva:Girokonto"], 987654 + 85500 - 5000)
        self.assertEqual(salden["Aktiva:Depot:GEHEIMDEPOT"], 123456 + 5000)

    def test_jahresuebersicht_je_monat(self):
        buch.buchen("einnahme", "2026-10-30", "BAföG", GIRO, [{"konto": BAF, "betrag": 85500}])
        buch.buchen("umbuchung", "2026-10-31", "Sparen", GIRO, [{"konto": DEPOT, "betrag": 5000}])
        buch.buchen("ausgabe", "2026-11-03", "HIT", GIRO, [{"konto": LEB, "betrag": 1050}])
        j = budget.jahr("2026")
        okt, nov = j["monate"][9], j["monate"][10]
        self.assertEqual((okt["einnahmen"], okt["ins_depot"], okt["uebrig"]), (85500, 5000, 85500))
        self.assertEqual((nov["ausgaben"], nov["kategorien"]), (1050, {"Ausgaben:Lebensmittel": 1050}))
        self.assertEqual((j["einnahmen"], j["ausgaben"], j["ins_depot"]), (85500, 1050, 5000))
        self.assertEqual(len(j["monate"]), 12)
        with self.assertRaises(buch.BuchFehler):
            budget.jahr("26")
        # Vermögen je Monatsende: Oktober enthält BAföG, November zusätzlich den Einkauf.
        v = {x["monat"]: x["gesamt"] for x in j["vermoegen"]["monate"]}
        self.assertEqual(v["2026-11"] - v["2026-10"], -1050)
        self.assertEqual(nov["fest"] + nov["alltag"] + nov["gross"], 1050)

    def test_tage_fix_verteilt(self):
        budget.json_speichern(budget.EINSTELLUNGEN, {"fix_kategorien": ["Ausgaben:Lebensmittel"]})
        buch.buchen("ausgabe", "2026-11-01", "Miete-Ersatz", GIRO, [{"konto": LEB, "betrag": 30000}])
        budget.json_speichern(budget.EINSTELLUNGEN, {"fix_kategorien": []})
        buch.buchen("ausgabe", "2026-11-05", "HIT", GIRO, [{"konto": LEB, "betrag": 1050}])
        t = {x["datum"]: x for x in budget.tage("2026-11", 1)["tage"]}
        # Ohne Fix-Kategorie zählt alles am Buchungstag: 300 € am 1., 10,50 € am 5.
        self.assertEqual((t["2026-11-01"]["gross"], t["2026-11-05"]["alltag"], t["2026-11-03"]["fix"]), (30000, 1050, 0))
        # Als Fixkosten markiert: 300 € / 30 Tage = 10 € an jedem Tag im November.
        budget.json_speichern(budget.EINSTELLUNGEN, {"fix_kategorien": ["Ausgaben:Lebensmittel"]})
        t = {x["datum"]: x for x in budget.tage("2026-11", 1)["tage"]}
        self.assertEqual((t["2026-11-01"]["fix"], t["2026-11-03"]["fix"], t["2026-11-01"]["gross"]), (1035, 1035, 0))
        # Daten reichen nur bis zur letzten Buchung (5.11.): Tage danach zählen nicht als 0 €,
        # die Liste endet dort und Fixkosten zählen je Kategorie zu 5/30.
        d = budget.tage("2026-11", 1)
        self.assertEqual(d["tage"][-1]["datum"], "2026-11-05")
        # „bis“ nach dem Datenstand rückt auf dessen Monat; vor der ersten Buchung beginnt nichts.
        d3 = budget.tage("2027-02", 3)
        self.assertEqual((d3["bis"], d3["von"], d3["tage"][-1]["datum"]), ("2026-11", "2026-11-01", "2026-11-05"))
        self.assertEqual(d3["rand"], {"vor": []})  # vor dem 1.11. gibt es keine Daten
        # Ansicht ab 1.12.: die 6 importierten Tage davor liefert „rand“ für den Ø der letzten 7 Tage.
        buch.buchen("ausgabe", "2026-12-02", "Später", GIRO, [{"konto": LEB, "betrag": 100}])
        self.assertEqual(len(budget.tage("2026-12", 1)["rand"]["vor"]), 6)
        self.assertEqual([(x["pfad"], x["summe"]) for x in d["kategorien"]], [("Ausgaben:Lebensmittel", round(31050 * 5 / 30))])
        # Monat und Jahr nennen die Fix-Kategorien für „Was dich ein Tag kostet“.
        self.assertEqual(budget.monat("2026-11")["fix_kategorien"], ["Ausgaben:Lebensmittel"])
        self.assertEqual(budget.jahr("2026")["fix_kategorien"], ["Ausgaben:Lebensmittel"])
        self.assertEqual(budget.monat("gesamt")["fix_kategorien"], ["Ausgaben:Lebensmittel"])
        with self.assertRaises(buch.BuchFehler):
            budget.tage("2026-13", 1)

    def test_budget_je_kategorie(self):
        budget.json_speichern(budget.EINSTELLUNGEN, {"budgets": {"Ausgaben:Lebensmittel": 30000}})
        buch.buchen("ausgabe", "2026-11-03", "HIT", GIRO, [{"konto": LEB, "betrag": 1050}])
        k = {x["pfad"]: x for x in budget.monat("2026-11")["kategorien"]}
        self.assertEqual(k["Ausgaben:Lebensmittel"]["budget"], 30000)

    def test_falsche_konten_abgelehnt(self):
        for art, k, p in (("ausgabe", GIRO, BAF), ("einnahme", GIRO, LEB), ("ausgabe", GIRO, AUSG), ("umbuchung", GIRO, GIRO)):
            with self.assertRaises(buch.BuchFehler):
                buch.buchen(art, "2026-11-01", "x", k, [{"konto": p, "betrag": 100}])

    def test_aendern_und_loeschen(self):
        kid = buch.buchen("ausgabe", "2026-11-03", "alt", GIRO, [{"konto": LEB, "betrag": 100}])
        neu = buch.buchen("ausgabe", "2026-11-03", "neu", GIRO, [{"konto": LEB, "betrag": 200}], ersetzt=kid)
        _, b = buch.lesen()
        self.assertEqual([x["beschreibung"] for x in b if x["id"] != "a" * 32], ["neu"])
        buch.loeschen(neu)
        self.assertIn('cd:type="transaction">1<', buch.BUCH.read_text())
        self.assertTrue(list(buch.VERSIONEN.iterdir()))

    def test_import_gepackt_und_kaputt(self):
        self.assertEqual(buch.importieren(gzip.compress(testbuch().encode()))[1], 1)
        with self.assertRaises(buch.BuchFehler):
            buch.importieren(testbuch().replace("-1111110/100", "-1/100").encode())

    def test_betraege(self):
        self.assertEqual(buch.cent("12,50"), 1250)
        self.assertEqual(buch.cent("1.234,50"), 123450)
        self.assertEqual(buch.cent(12.5), 1250)
        for falsch in ("1,234", "abc", "NaN"):
            with self.assertRaises(buch.BuchFehler):
                buch.cent(falsch)

    def test_zeitumstellung(self):
        self.assertTrue(buch.zeitstempel(date(2026, 10, 24)).endswith("+0200"))
        self.assertTrue(buch.zeitstempel(date(2026, 10, 25)).endswith("+0100"))
        self.assertEqual(buch.lokales_datum("2026-10-06 22:30:00 +0000"), date(2026, 10, 7))


class Wiederkehrend(Basis):
    def eintrag(self, **mehr):
        return budget.wiederkehrend_pruefen({"art": "ausgabe", "name": "Miete", "betrag": "200,00", "konto": GIRO, "gegenkonto": LEB,
                                             "tag": 31, "alle_monate": 1, "naechste": "2026-08-31", **mehr})

    def test_nachholen_ohne_doppelte_und_monatsende(self):
        buch.json_speichern(ausgaben.WIEDERKEHREND, [self.eintrag()])
        self.assertEqual(budget.faellige_buchen(date(2026, 10, 31)), 3)
        self.assertEqual(budget.faellige_buchen(date(2026, 10, 31)), 0)
        daten = [z["datum"] for z in buch.ausgabezeilen()]
        self.assertEqual(daten, ["2026-08-31", "2026-09-30", "2026-10-31"])
        self.assertEqual(buch.json_laden(ausgaben.WIEDERKEHREND, [])[0]["naechste"], "2026-11-30")

    def test_absturz_zwischen_buch_und_zaehler(self):
        w = self.eintrag(naechste="2026-10-31")
        buch.json_speichern(ausgaben.WIEDERKEHREND, [w])
        budget.faellige_buchen(date(2026, 10, 31))
        buch.json_speichern(ausgaben.WIEDERKEHREND, [w])
        self.assertEqual(budget.faellige_buchen(date(2026, 10, 31)), 0)

    def test_pause_und_ende(self):
        buch.json_speichern(ausgaben.WIEDERKEHREND, [self.eintrag(aktiv=False), self.eintrag(ende="2026-08-31")])
        self.assertEqual(budget.faellige_buchen(date(2026, 12, 31)), 1)


class Schnittstelle(Basis):
    def setUp(self):
        super().setUp()
        self.url = starten(ausgaben.Handler)

    def rufe(self, name, **argumente):
        code, roh = anfrage(f"{self.url}/werkzeug/{name}", argumente)
        self.assertEqual(code, 200)
        return json.loads(roh), roh

    def bon(self, **mehr):
        return {"datum": "2026-11-03", "beschreibung": "Aldi", "zahlkonto": "Aktiva:Girokonto",
                "positionen": [{"kategorie": "Ausgaben:Lebensmittel", "betrag": "3,00"}], **mehr}

    def test_vorschlag_erst_nach_ok_und_nicht_doppelt(self):
        v, _ = self.rufe("ausgabe_vorschlagen", **self.bon(bonsumme="3,00"))
        self.assertTrue(v["ok"])
        self.assertEqual(buch.ausgabezeilen(), [])
        self.rufe("ausgabe_bestaetigen", vorschlag_id=v["vorschlag_id"])
        self.rufe("ausgabe_bestaetigen", vorschlag_id=v["vorschlag_id"])
        self.assertEqual(len(buch.ausgabezeilen()), 1)
        v2, _ = self.rufe("ausgabe_vorschlagen", **self.bon(datum="2026-11-04"))
        self.assertEqual(len(v2["duplikate"]), 1)
        self.assertFalse(self.rufe("ausgabe_bestaetigen", vorschlag_id=v2["vorschlag_id"])[0]["ok"])
        self.assertTrue(self.rufe("ausgabe_bestaetigen", vorschlag_id=v2["vorschlag_id"], trotz_duplikat=True)[0]["ok"])
        self.assertEqual(len(buch.ausgabezeilen()), 2)

    def test_einnahme_buchen_nach_ok(self):
        e = {"datum": "2026-11-03", "beschreibung": "Lohn", "zahlkonto": "Aktiva:Girokonto",
             "kategorie": "Einnahmen:GEHEIMEINKOMMEN", "betrag": "300,00"}
        v, _ = self.rufe("einnahme_vorschlagen", **e)
        self.assertEqual((v["art"], v["gesamt"], v["duplikate"]), ("einnahme", 300.0, []))
        self.assertEqual(budget.monat("2026-11")["einnahmen"], 0)
        self.rufe("ausgabe_bestaetigen", vorschlag_id=v["vorschlag_id"])
        self.assertEqual(budget.monat("2026-11")["einnahmen"], 30000)
        self.assertEqual(buch.ausgabezeilen(), [])
        v2, _ = self.rufe("einnahme_vorschlagen", **e)
        self.assertEqual(len(v2["duplikate"]), 1)
        self.assertFalse(self.rufe("ausgabe_bestaetigen", vorschlag_id=v2["vorschlag_id"])[0]["ok"])
        # Kurze Namen und andere Schreibweise gehen auch.
        for kurzname in ("GEHEIMEINKOMMEN", "einnahmen:geheimeinkommen"):
            self.assertTrue(self.rufe("einnahme_vorschlagen", **{**e, "kategorie": kurzname, "datum": "2026-10-20"})[0]["ok"], kurzname)
        # Über ausgabe_vorschlagen mit Einnahmekategorie wird es eine Einnahme (falls das Handy das neue Skript nicht kennt).
        f = self.rufe("ausgabe_vorschlagen", **self.bon(positionen=[{"kategorie": "GEHEIMEINKOMMEN", "betrag": "3"}]))[0]
        self.assertEqual((f["ok"], f["art"]), (True, "einnahme"))
        for mehr in ({"kategorie": "Ausgaben:Lebensmittel"}, {"betrag": "-5"}, {"zahlkonto": "Aktiva:Depot:GEHEIMDEPOT"}):
            self.assertFalse(self.rufe("einnahme_vorschlagen", **{**e, **mehr})[0]["ok"], mehr)
        # Gebuchte Einnahmen bleiben unsichtbar.
        self.assertNotIn("Lohn", self.rufe("ausgaben_lesen")[1] + self.rufe("monatsauswertung", monat="2026-11")[1])

    def test_umbuchung_nach_ok(self):
        u = {"datum": "2026-11-03", "beschreibung": "Aufs Verrechnungskonto", "von": "Girokonto", "auf": "Verrechnungskonto", "betrag": "50"}
        v, roh = self.rufe("umbuchung_vorschlagen", **u)
        self.assertEqual((v["art"], v["gesamt"], v["zahlkonto"]), ("umbuchung", 50.0, "Aktiva:Girokonto"))
        self.rufe("ausgabe_bestaetigen", vorschlag_id=v["vorschlag_id"])
        _, buchungen = buch.lesen()
        b = next(x for x in buchungen if x["beschreibung"] == "Aufs Verrechnungskonto")
        self.assertEqual(sorted((s["konto"], s["betrag"]) for s in b["splits"]), sorted([(GIRO, -5000), (VERR, 5000)]))
        self.assertEqual(buch.ausgabezeilen(), [])
        self.assertEqual(len(self.rufe("umbuchung_vorschlagen", **u)[0]["duplikate"]), 1)
        # Auch über ausgabe_vorschlagen mit einem Zahlkonto als Kategorie.
        f = self.rufe("ausgabe_vorschlagen", **self.bon(positionen=[{"kategorie": "Verrechnungskonto", "betrag": "7"}]))[0]
        self.assertEqual((f["ok"], f["art"]), (True, "umbuchung"))
        for mehr in ({"auf": "Girokonto"}, {"auf": "Aktiva:Depot:GEHEIMDEPOT"}, {"betrag": "-5"}, {"auf": "Lebensmittel"}):
            self.assertFalse(self.rufe("umbuchung_vorschlagen", **{**u, **mehr})[0]["ok"], mehr)

    def test_positionen_als_json_text_wie_aus_dem_skript(self):
        text = json.dumps([{"kategorie": "Ausgaben:Lebensmittel", "betrag": "2,50", "memo": "Äpfel"},
                           {"kategorie": "Ausgaben:Lebensmittel", "betrag": "0,50"}])
        v, _ = self.rufe("ausgabe_vorschlagen", **self.bon(positionen=text, bonsumme=3.0))
        self.assertEqual(v["gesamt"], 3.0)

    def test_falsche_eingaben_abgelehnt(self):
        self.assertFalse(self.rufe("ausgabe_vorschlagen", **self.bon(bonsumme="9,99"))[0]["ok"])
        self.assertFalse(self.rufe("ausgabe_vorschlagen", **self.bon(positionen="kein json"))[0]["ok"])
        # Gemischt aus Einnahme und Ausgabe geht nicht.
        for mehr in ({"positionen": [{"kategorie": "Einnahmen:GEHEIMEINKOMMEN", "betrag": "3"}, {"kategorie": "Lebensmittel", "betrag": "1"}]},
                     {"zahlkonto": "Aktiva:Depot:GEHEIMDEPOT"},
                     {"positionen": [{"kategorie": "Ausgaben:Lebensmittel", "betrag": "-3,00"}]},
                     {"datum": "2099-01-01"}):
            self.assertFalse(self.rufe("ausgabe_vorschlagen", **self.bon(**mehr))[0]["ok"], mehr)

    def test_keine_saldo_oder_einnahmedaten_nach_aussen(self):
        buch.buchen("einnahme", "2026-11-01", "GEHEIMEINGANG", GIRO, [{"konto": BAF, "betrag": 85577, "memo": "GEHEIMMEMO"}])
        buch.buchen("umbuchung", "2026-11-01", "GEHEIMSPARPLAN", GIRO, [{"konto": DEPOT, "betrag": 5011}])
        buch.buchen("ausgabe", "2026-11-02", "Erlaubt", GIRO, [{"konto": LEB, "betrag": 300}])
        buch.json_speichern(ausgaben.WIEDERKEHREND, [
            {"id": "x", "art": "einnahme", "name": "GEHEIMDAUER", "betrag": 85599, "konto": GIRO, "gegenkonto": BAF, "tag": 1, "alle_monate": 1, "naechste": "2030-01-01", "ende": "", "aktiv": True},
            {"id": "y", "art": "ausgabe", "name": "Abo", "betrag": 1700, "konto": GIRO, "gegenkonto": LEB, "tag": 1, "alle_monate": 1, "naechste": "2030-01-01", "ende": "", "aktiv": True}])
        k = self.rufe("kategorien_und_zahlkonten")[0]
        self.assertEqual(k["einnahmekategorien"], ["Einnahmen:GEHEIMEINKOMMEN"])
        for geheim in ("9876", "1234", "1111", "855", "50.11", "saldo", "vermoegen", "GEHEIMDEPOT"):
            self.assertNotIn(geheim, json.dumps(k), geheim)
        gesamt = ""
        for name, a in (("ausgaben_lesen", {}), ("monatsauswertung", {"monat": "2026-11"}),
                        ("wiederkehrende_ausgaben", {}), ("ausgabe_vorschlagen", self.bon(beschreibung="B"))):
            gesamt += self.rufe(name, **a)[1]
        self.assertIn("Erlaubt", gesamt)
        self.assertIn("Abo", gesamt)
        for geheim in ("GEHEIM", "9876", "1234", "1111", "855", "50.11", "saldo", "vermoegen"):
            self.assertNotIn(geheim, gesamt, geheim)
        # Auch Einnahmen und Umbuchungen lassen sich nicht stornieren.
        _, buchungen = buch.lesen()
        for b in buchungen:
            if b["beschreibung"].startswith("GEHEIM"):
                self.assertFalse(self.rufe("ausgabe_stornieren", id=b["id"])[0]["ok"])

    def test_monats_und_wochenbericht(self):
        for kennung in ("2026-10", "2026-W45"):
            self.assertTrue(self.rufe("monatsbericht_speichern", monat=kennung, text="Bericht")[0]["ok"], kennung)
        self.rufe("monatsbericht_speichern", monat="2026-W46", text="Neu")
        self.assertEqual(sorted(buch.json_laden(ausgaben.BERICHTE, {})), ["2026-10", "2026-W46"])
        self.rufe("monatsbericht_speichern", monat="2026-10", text="B", vorschlaege='[{"titel": "Abo", "betrag": "17,00"}]')
        self.assertTrue(self.rufe("monatsbericht_speichern", monat="2026-10", text="B", vorschlaege='[{"titel": "Abo", "betrag": "17,00", "kategorie": "Lebensmittel"}]')[0]["ok"])
        self.assertEqual(buch.json_laden(ausgaben.BERICHTE, {})["2026-10"]["vorschlaege"][0]["kategorie"], "Ausgaben:Lebensmittel")
        self.assertFalse(self.rufe("monatsbericht_speichern", monat="2026-10", text="B", vorschlaege='[{"titel": "Abo", "betrag": "17,00", "kategorie": "Gibtsnicht"}]')[0]["ok"])
        self.rufe("monatsbericht_speichern", monat="2026-10", text="B", vorschlaege='[{"titel": "Abo", "betrag": "17,00"}]')
        self.assertEqual(buch.json_laden(ausgaben.BERICHTE, {})["2026-10"]["vorschlaege"], [{"titel": "Abo", "betrag": 1700}])
        for falsch in ("2026-13", "2026-W54", "2026-W00", "letzte Woche"):
            self.assertFalse(self.rufe("monatsbericht_speichern", monat=falsch, text="Bericht")[0]["ok"], falsch)

    def test_panel_wege_gibt_es_hier_nicht(self):
        for pfad in ("/werkzeug/stand", "/api/stand", "/api/export", "/"):
            self.assertEqual(anfrage(f"{self.url}{pfad}", {})[0], 404, pfad)
            self.assertEqual(anfrage(f"{self.url}{pfad}")[0], 501, pfad)

    def test_fremde_adresse_abgewiesen(self):
        alt = ausgaben.ERLAUBT
        ausgaben.ERLAUBT = {"172.30.32.1"}
        try:
            self.assertEqual(anfrage(f"{self.url}/werkzeug/ausgaben_lesen", {})[0], 403)
        finally:
            ausgaben.ERLAUBT = alt


class Depot(Basis):
    def setUp(self):
        super().setUp()
        self.kurs = 12.0
        self.abrufe = []
        self.alt = depot.kurs_holen

        def holen(isin):
            self.abrufe.append(isin)
            return {"kurs": self.kurs, "vortag": 10.0, "quelle": "Test", "zeit": 1.0}
        depot.kurs_holen = holen
        depot.eintragen(DEPOT, {"isin": "IE00B4L5Y983", "stueck": "10,5", "kaufkurs": "10,00"})

    def tearDown(self):
        depot.kurs_holen = self.alt

    def test_gewinn_zum_kaufpreis(self):
        d = depot.uebersicht()
        p = d["positionen"][0]
        self.assertEqual((p["einstand"], p["wert"], p["gewinn"]), (10500, 12600, 2100))
        self.assertAlmostEqual(p["prozent"], 20.0)
        self.assertAlmostEqual(p["heute"], 20.0)
        self.assertEqual(d["gewinn"], 2100)

    def test_kurs_nur_einmal_pro_minute_und_letzter_bleibt(self):
        depot.uebersicht()
        depot.uebersicht()
        self.assertEqual(len(self.abrufe), 1)
        kurse = buch.json_laden(depot.KURSE, {})
        kurse["IE00B4L5Y983"]["abgerufen"] = 0
        buch.json_speichern(depot.KURSE, kurse)
        depot.kurs_holen = lambda isin: None
        self.assertEqual(depot.uebersicht()["positionen"][0]["kurs"], 12.0)

    def test_buchungen_werden_einmal_nachgezogen(self):
        morgen = date.fromordinal(date.today().toordinal() + 1)
        buch.buchen("umbuchung", morgen, "Sparplan", GIRO, [{"konto": DEPOT, "betrag": 6000}])
        depot.uebersicht()
        p = depot.uebersicht()["positionen"][0]
        self.assertEqual(p["einstand"], 16500)
        self.assertAlmostEqual(p["stueck"], 15.5)
        self.assertTrue(p["geschaetzt"])
        buch.buchen("umbuchung", morgen, "Verkauf", DEPOT, [{"konto": GIRO, "betrag": 9300}])
        p = depot.uebersicht()["positionen"][0]
        self.assertAlmostEqual(p["stueck"], 7.75)
        self.assertEqual(p["einstand"], 8250)

    def test_vermoegen_rechnet_mit_aktuellem_wert(self):
        depot.uebersicht()
        s = budget.stand()
        self.assertEqual(s["vermoegen"], 987654 + 12600)
        self.assertEqual(buch.lesen()[1][0]["splits"][1]["betrag"], 123456)

    def test_geldkurs_zuerst_sonst_mittelkurs(self):
        depot.kurs_holen = self.alt
        echt = depot.json_holen
        ls = [{"isin": "AT000000STR1", "instrumentId": 7}]
        chart = {"info": {"plotlines": [{"id": "previousDay", "value": 100.0}]},
                 "series": {"intraday": {"data": [[1793809140000, 103.2]]}}}

        def tradegate_ok(url):
            return {"bid": "1.102,80", "ask": "1.103,20", "last": "1.103,00", "close": 1101.5}
        depot.json_holen = tradegate_ok
        try:
            k = depot.kurs_holen("AT000000STR1")
            self.assertEqual((k["kurs"], k["vortag"], k["quelle"]), (1102.8, 1101.5, "Geldkurs Tradegate"))

            def ohne_tradegate(url):
                if "tradegate" in url:
                    return {"bid": 0, "close": 1}
                return ls if "search" in url else chart
            depot.json_holen = ohne_tradegate
            k = depot.kurs_holen("AT000000STR1")
            self.assertEqual((k["kurs"], k["quelle"]), (103.2, "Mittelkurs Lang & Schwarz"))
            self.assertEqual(k["zeit"], 1793809140 - 3600)

            def alles_kaputt(url):
                raise OSError("weg")
            depot.json_holen = alles_kaputt
            self.assertIsNone(depot.kurs_holen("AT000000STR1"))
        finally:
            depot.json_holen = echt

    def test_falsche_eingaben(self):
        for falsch in ({"isin": "ABC", "stueck": "1", "kaufkurs": "1"}, {"isin": "IE00B4L5Y983", "stueck": "0", "kaufkurs": "1"},
                       {"isin": "IE00B4L5Y983", "stueck": "x", "kaufkurs": "1"}, {"isin": "IE00B4L5Y983", "stueck": "1", "kaufkurs": "0"}):
            with self.assertRaises(buch.BuchFehler):
                depot.eintragen(DEPOT, falsch)
        with self.assertRaises(buch.BuchFehler):
            depot.eintragen(GIRO, {"isin": "IE00B4L5Y983", "stueck": "1", "kaufkurs": "1"})

    def test_claude_kommt_nicht_ans_depot(self):
        depot.uebersicht()
        url = starten(ausgaben.Handler)
        self.assertEqual(anfrage(f"{url}/api/depot")[0], 501)
        gesamt = ""
        for name in ausgaben.WERKZEUGE:
            if name in ("kategorien_und_zahlkonten", "ausgaben_lesen", "wiederkehrende_ausgaben"):
                gesamt += anfrage(f"{url}/werkzeug/{name}", {})[1]
        for geheim in ("IE00B4L5Y983", "12600", "GEHEIMDEPOT"):
            self.assertNotIn(geheim, gesamt)
        self.assertNotIn("depot", Path(ausgaben.__file__).read_text().replace("Depot", ""))


class Darstellung(Basis):
    def setUp(self):
        super().setUp()
        self.url = starten(budget.Handler)

    def test_design_und_farben(self):
        code, roh = anfrage(f"{self.url}/api/einstellungen")
        self.assertEqual(json.loads(roh)["design"], "custom")
        self.assertEqual(anfrage(f"{self.url}/api/einstellungen", {"sparziel": "10", "sparziel_datum": ""}, "PUT")[0], 200)
        self.assertEqual(anfrage(f"{self.url}/api/einstellungen", {"design": "standard"}, "PUT")[0], 200)
        self.assertEqual(anfrage(f"{self.url}/api/einstellungen", {"farben": {"akzent": "#123456"}}, "PUT")[0], 200)
        self.assertEqual(anfrage(f"{self.url}/api/einstellungen", {"design": "bunt"}, "PUT")[0], 400)
        self.assertEqual(anfrage(f"{self.url}/api/einstellungen", {"farben": {"akzent": "red;x"}}, "PUT")[0], 400)
        self.assertEqual(anfrage(f"{self.url}/api/einstellungen", {"farben": {"fremd": "#000000"}}, "PUT")[0], 400)
        # Ausgeblendete Reiter: nur die ausblendbaren, die Liste ersetzt die alte.
        self.assertEqual(anfrage(f"{self.url}/api/einstellungen", {"reiter_aus": ["depot", "analyse"]}, "PUT")[0], 200)
        self.assertEqual(anfrage(f"{self.url}/api/einstellungen", {"reiter_aus": ["konten"]}, "PUT")[0], 400)
        e = json.loads(anfrage(f"{self.url}/api/einstellungen")[1])
        self.assertEqual((e["design"], e["farben"], e["sparziel"]), ("standard", {"akzent": "#123456"}, 1000))
        self.assertEqual(e["reiter_aus"], ["analyse", "depot"])
        self.assertEqual(e["modus"], "dunkel")  # Vorgabe
        seite = anfrage(f"{self.url}/")[1]
        self.assertIn('data-design="standard" data-modus="dunkel" style="--c-akzent: #123456;"', seite)
        # Hell/Dunkel: nur die zwei Werte, und die Seite kommt gleich im gewählten Modus.
        self.assertEqual(anfrage(f"{self.url}/api/einstellungen", {"modus": "grau"}, "PUT")[0], 400)
        self.assertEqual(anfrage(f"{self.url}/api/einstellungen", {"modus": "hell"}, "PUT")[0], 200)
        self.assertIn('data-modus="hell"', anfrage(f"{self.url}/")[1])
        self.assertEqual(json.loads(anfrage(f"{self.url}/api/einstellungen")[1])["farben"], {"akzent": "#123456"})
        anfrage(f"{self.url}/api/einstellungen", {"sparziel": "", "sparziel_datum": ""}, "PUT")
        self.assertEqual(json.loads(anfrage(f"{self.url}/api/einstellungen")[1])["farben"], {"akzent": "#123456"})
        anfrage(f"{self.url}/api/einstellungen", {"farben": None}, "PUT")
        self.assertIsNone(json.loads(anfrage(f"{self.url}/api/einstellungen")[1])["farben"])


class Panel(Basis):
    def test_bericht_zahlen(self):
        buch.json_speichern(ausgaben.WIEDERKEHREND, [
            {"id": "y", "art": "ausgabe", "name": "Miete", "betrag": 20000, "konto": GIRO, "gegenkonto": LEB, "tag": 1, "alle_monate": 1, "naechste": "2030-01-01", "ende": "", "aktiv": True}])
        buch.buchen("ausgabe", "2026-09-30", "Davor", GIRO, [{"konto": LEB, "betrag": 500}])
        buch.buchen("ausgabe", "2026-10-02", "Miete", GIRO, [{"konto": LEB, "betrag": 20000}])
        buch.buchen("ausgabe", "2026-10-03", "Uhr Kauf", GIRO, [{"konto": LEB, "betrag": 18000}])
        buch.buchen("ausgabe", "2026-10-31", "Aldi Süd Weg (x)", GIRO, [{"konto": LEB, "betrag": 700}])
        buch.buchen("ausgabe", "2026-10-31", "Hopfen & Malz", GIRO, [{"konto": LEB, "betrag": 100}])
        buch.buchen("einnahme", "2026-10-30", "BAföG", GIRO, [{"konto": BAF, "betrag": 85500}])
        buch.json_speichern(ausgaben.BERICHTE, {"2026-10": {"text": "Kurz", "vorschlaege": [{"titel": "A", "betrag": 100}], "erstellt": "x"}})
        d = budget.bericht("2026-10")
        self.assertEqual((d["gesamt"], d["fix"], d["gross"], d["alltag"], d["vergleich"]), (38800, 20000, 18000, 800, 500))
        self.assertEqual(d["einnahmen"], 85500)
        self.assertEqual([q["betrag"] for q in d["einnahmequellen"]], [85500])
        self.assertEqual(len(d["verlauf"]), 31)
        self.assertEqual(d["verlauf"][30], 800)
        self.assertEqual(len(d["vergleich_verlauf"]), 30)
        k = {a["name"]: a for a in d["kuchen"]}
        self.assertEqual({n: a["betrag"] for n, a in k.items()}, {"Fest": 20000, "Alltag": 800, "Große Posten": 18000})
        self.assertEqual([h["name"] for h in k["Alltag"]["kategorien"][0]["haendler"]], ["Aldi Süd", "Weitere"])
        self.assertEqual(budget.kuchen_bauen({"A": {"K": {"Rest": -100, "X": 500}}}, 400)[0]["betrag"], 400)
        self.assertEqual(budget.kuchen_bauen({"A": {"K": {"Erstattung": -100, "X": 100}}}, 0), [])
        self.assertEqual(budget.stand()["vorschlaege"][0]["titel"], "A")
        self.assertEqual(d["trend"][-1]["ausgaben"], 38800)
        self.assertEqual(d["vorschlaege"][0]["titel"], "A")
        self.assertEqual(d["fest"], [{"beschreibung": "Miete", "betrag": 20000, "anzahl": 1}])
        self.assertNotIn("Miete", [x["beschreibung"] for x in d["posten"]])
        self.assertEqual(d["einnahmen_verlauf"][29], 85500)
        self.assertEqual(d["schnitt_monate"][0], "2026-09")
        self.assertEqual(sum(d["schnitt_verlauf"]), round(500 / len(d["schnitt_monate"])))
        self.assertEqual(sum(d["schnitt_einnahmen"]), 0)
        g = budget.bericht("gesamt")
        monate = budget.messmonate(*buch.lesen())
        self.assertEqual(monate[:2], ["2026-09", "2026-10"])
        self.assertEqual([t["titel"] for t in g["trend"]], monate)
        self.assertEqual((g["gesamt"], g["einnahmen"], g["vergleich"], g["verlauf"]), (38800 + 500, 85500, 0, []))
        self.assertEqual({k: g["trend"][1][k] for k in ("Fest", "Alltag", "Große Posten")}, {"Fest": 20000, "Alltag": 800, "Große Posten": 18000})
        buch.buchen("umbuchung", "2026-10-15", "Kauf", GIRO, [{"konto": DEPOT, "betrag": 5000}])
        self.assertEqual(budget.bericht("2026-10")["ins_depot"], 5000)
        self.assertEqual(budget.stand()["erspartes"], 123456 + 5000)
        self.assertEqual((g["vorschlaege"][0]["titel"], g["vorschlaege_aus"], g["text"]), ("A", "2026-10", ""))
        self.assertEqual([q["betrag"] for q in g["einnahmequellen"]], [85500])
        with self.assertRaises(buch.BuchFehler):
            budget.bericht("quatsch")

    def test_kategorien_mit_durchschnitt_der_messzeit(self):
        buch.buchen("ausgabe", "2026-08-05", "Aldi", GIRO, [{"konto": LEB, "betrag": 3000}])
        buch.buchen("ausgabe", "2026-10-05", "Aldi", GIRO, [{"konto": LEB, "betrag": 6000}])
        buch.buchen("ausgabe", "2026-10-06", "Aldi", GIRO, [{"konto": LEB, "betrag": 1000}])
        laufend = date.today().strftime("%Y-%m")
        buch.buchen("ausgabe", f"{laufend}-01", "Aldi", GIRO, [{"konto": LEB, "betrag": 99900}])
        m = budget.monat("2026-10")
        # August, September (leer) zählen mit, Oktober (gezeigt) und der laufende Monat nicht.
        self.assertEqual(m["schnitt_monate"][:2], ["2026-08", "2026-09"])
        self.assertNotIn("2026-10", m["schnitt_monate"])
        self.assertNotIn(laufend, m["schnitt_monate"])
        n = len(m["schnitt_monate"])
        self.assertEqual(m["kategorien"][0]["schnitt"], round(3000 / n))
        self.assertEqual(m["kategorien"][0]["betrag"], 7000)
        g = budget.monat("gesamt")
        self.assertEqual((g["ausgaben"], g["von"], g["buchungen"]), (3000 + 7000 + 99900, "2026-08", []))
        self.assertEqual(g["kategorien"][0]["schnitt"], round(10000 / len(g["schnitt_monate"])))
        aktuell = budget.monat(laufend)
        self.assertEqual(aktuell["kategorien"][0]["schnitt"], round(10000 / len(aktuell["schnitt_monate"])))

    def test_bericht_laufender_monat_endet_heute(self):
        heute = date.today()
        d = budget.bericht(heute.strftime("%Y-%m"))
        self.assertEqual(len(d["verlauf"]), heute.day)

    def test_api_ablauf(self):
        url = starten(budget.Handler)
        code, roh = anfrage(f"{url}/api/buchungen", {"art": "ausgabe", "datum": "2026-11-03", "beschreibung": "Bäcker", "konto": GIRO,
                                                         "positionen": [{"konto": LEB, "betrag": "2,40"}]})
        self.assertEqual(code, 200)
        kid = json.loads(roh)["id"]
        m = json.loads(anfrage(f"{url}/api/monat?m=2026-11")[1])
        self.assertEqual(m["ausgaben"], 240)
        self.assertTrue(m["buchungen"][0]["bearbeitbar"])
        self.assertEqual(anfrage(f"{url}/api/buchungen/{kid}", methode="DELETE")[0], 200)
        self.assertEqual(anfrage(f"{url}/api/buchungen", {"art": "ausgabe", "beschreibung": "x"})[0], 400)
        self.assertIn("Budget", anfrage(f"{url}/")[1])


class Bankumsaetze(Basis):
    """Umsätze aus der Chromium-Erweiterung: ablegen, einordnen, buchen; nach außen nur die Anzahl."""

    def umsaetze(self):
        return [{"datum": "2026-11-03", "betrag": "-12.50", "name": "REWE Markt", "zweck": "Karte"},
                {"datum": "2026-11-03", "betrag": "-12.50", "name": "REWE Markt", "zweck": "Karte"},
                {"datum": "2026-11-04", "betrag": 520, "name": "GEHEIMAMT", "zweck": "Foerderung"},
                {"datum": "2026-11-05", "betrag": "-100", "name": "Trade Republic", "zweck": "Sparen"},
                {"datum": "2026-11-06", "betrag": -3, "name": "Bäcker", "zweck": ""}]

    def test_einreichen_einordnen_und_buchen(self):
        buch.buchen("ausgabe", "2026-10-20", "REWE Markt", GIRO, [{"konto": LEB, "betrag": 800}])
        buch.buchen("ausgabe", "2026-11-06", "Bäcker vom Bon", GIRO, [{"konto": LEB, "betrag": 300}])
        bank.einstellungen_speichern({"konten": {"gls": GIRO}, "automatik": False})  # hier: alles von Hand
        url = starten(ausgaben.Handler)
        r, roh = json.loads(anfrage(f"{url}/werkzeug/bank_einreichen", {"bank": "gls", "umsaetze": self.umsaetze()})[1]), None
        self.assertEqual(r, {"ok": True, "neu": 5})
        roh = anfrage(f"{url}/werkzeug/bank_einreichen", {"bank": "gls", "umsaetze": self.umsaetze()})[1]
        self.assertEqual(json.loads(roh), {"ok": True, "neu": 0})  # zweimal geschickt, nichts doppelt
        self.assertFalse(json.loads(anfrage(f"{url}/werkzeug/bank_einreichen", {"bank": "x", "umsaetze": []})[1])["ok"])
        u = bank.offene()
        self.assertEqual([x["betrag"] for x in u], [-1250, -1250, 52000, -10000, -300])
        self.assertNotEqual(u[0]["id"], u[1]["id"])
        self.assertEqual((u[0]["vorschlag"], u[1]["vorschlag"]), (LEB, LEB))
        self.assertEqual(u[4]["duplikat"]["beschreibung"], "Bäcker vom Bon")
        bank.umsatz_buchen(u[0]["id"], LEB)
        bank.umsatz_buchen(u[2]["id"], BAF)
        bank.umsatz_buchen(u[3]["id"], VERR)
        bank.umsatz_ignorieren(u[4]["id"])
        with self.assertRaises(buch.BuchFehler):
            bank.umsatz_buchen(u[0]["id"], LEB)
        _, buchungen = buch.lesen()
        salden = {}
        for b in buchungen:
            for s in b["splits"]:
                salden[s["konto"]] = salden.get(s["konto"], 0) + s["betrag"]
        self.assertEqual((salden[VERR], salden[LEB], salden[BAF]), (10000, 800 + 300 + 1250, -52000))
        self.assertEqual(len(bank.offene()), 1)
        # Für Claude bleiben Einnahmen unsichtbar.
        self.assertNotIn("GEHEIMAMT", anfrage(f"{url}/werkzeug/ausgaben_lesen", {})[1])

    def test_ordergebuehr(self):
        def salden():
            werte = {}
            for b in buch.lesen()[1]:
                for sp in b["splits"]:
                    werte[sp["konto"]] = werte.get(sp["konto"], 0) + sp["betrag"]
            return werte
        url = starten(budget.Handler)
        kauf = {"art": "umbuchung", "datum": "2026-11-03", "beschreibung": "Kauf Apple", "konto": VERR,
                "positionen": [{"konto": DEPOT, "betrag": "100,00"}], "gebuehr": "1,00"}
        vorher = salden()
        code, roh = anfrage(f"{url}/api/buchungen", kauf)
        self.assertEqual(code, 400, roh)  # noch keine Gebühren-Kategorie: gar nichts buchen
        self.assertEqual(salden(), vorher)
        geb = buch.konto_anlegen("Ordergebühren", AUSG)
        self.assertEqual(anfrage(f"{url}/api/buchungen", kauf)[0], 200)
        jetzt = salden()
        self.assertEqual((jetzt[DEPOT] - vorher[DEPOT], jetzt[geb], jetzt[VERR] - vorher.get(VERR, 0)), (10000, 100, -10100))
        self.assertEqual(anfrage(f"{url}/api/buchungen", {**kauf, "art": "ausgabe", "positionen": [{"konto": LEB, "betrag": "1"}]})[0], 400)
        bank.einstellungen_speichern({"konten": {"gls": GIRO}})
        bank.einreichen("gls", self.umsaetze())
        u = bank.offene()
        with self.assertRaises(buch.BuchFehler):
            bank.umsatz_buchen(u[0]["id"], LEB, gebuehr=100)
        bank.umsatz_buchen(u[0]["id"], DEPOT, gebuehr=100)
        danach = salden()
        self.assertEqual((danach[DEPOT] - jetzt[DEPOT], danach[geb] - jetzt[geb]), (1150, 100))

    def test_kennung_der_bank_und_kontowahl(self):
        mit_id = [{"id": "tr-1", "datum": "2026-11-03", "betrag": -5, "name": "A"}]
        self.assertEqual(bank.einreichen("tr", mit_id), 1)
        self.assertEqual(bank.einreichen("tr", [{**mit_id[0], "name": "A geändert"}]), 0)
        # Nach einem Abruf zählt nur noch, was höchstens ein paar Tage vor ihm liegt.
        heute = date.today()
        alt = [{"datum": (heute - __import__("datetime").timedelta(days=d)).isoformat(), "betrag": -1, "name": f"Alt {d}"} for d in (30, 6, 4, 0)]
        self.assertEqual(bank.einreichen("tr", alt), 2)
        self.assertEqual(sorted(u["name"] for u in bank.offene() if u["name"].startswith("Alt")), ["Alt 0", "Alt 4"])
        for u in bank.offene():
            if u["name"].startswith("Alt"):
                bank.umsatz_ignorieren(u["id"])
        # Ohne Wahl wird das Zahlkonto genommen, dessen Name passt; hier gibt es keins.
        self.assertEqual(bank.buchkonten()["tr"], "")
        with self.assertRaises(buch.BuchFehler):
            bank.umsatz_buchen(bank.offene()[0]["id"], LEB)
        with self.assertRaises(buch.BuchFehler):
            bank.einstellungen_speichern({"konten": {"tr": LEB}})
        bank.einstellungen_speichern({"konten": {"tr": VERR}})
        bank.umsatz_buchen(bank.offene()[0]["id"], LEB)
        for kaputt in ([{"datum": "quatsch", "betrag": 1}], [{"datum": "2026-11-03", "betrag": "1,234"}], "keine Liste"):
            with self.assertRaises((buch.BuchFehler, ValueError)):
                bank.einreichen("tr", kaputt)
        url = starten(budget.Handler)
        g = json.loads(anfrage(f"{url}/api/bank")[1])
        self.assertEqual(g["konten"]["tr"], VERR)


class Kreditkarte(Basis):
    """TF Bank Mastercard Gold: Kreditkartenkonto (CREDIT), Käufe als Ausgabe, Rechnung als Umbuchung vom Giro."""

    def test_karte_anlegen_kaufen_und_zahlen(self):
        tf = buch.konto_anlegen("TF Bank", AKTIVA, "ordner")
        karte = buch.konto_anlegen("Mastercard Gold", tf, "kreditkarte")
        konten, _ = buch.lesen()
        self.assertEqual((konten[tf]["typ"], konten[tf]["platzhalter"], konten[karte]["typ"]), ("ASSET", True, "CREDIT"))
        with self.assertRaises(buch.BuchFehler):
            buch.konto_anlegen("Karte", AUSG, "kreditkarte")
        with self.assertRaises(buch.BuchFehler):
            buch.konto_anlegen("x", AKTIVA, "quatsch")
        vorher = budget.stand()["vermoegen"]
        buch.buchen("ausgabe", "2026-11-03", "Hotel Wien", karte, [{"konto": LEB, "betrag": 12000}])
        stand = budget.stand()
        salden = {k["pfad"]: k["saldo"] for k in stand["konten"]}
        self.assertEqual(salden["Aktiva:TF Bank:Mastercard Gold"], -12000)
        self.assertEqual(stand["vermoegen"], vorher - 12000)
        self.assertEqual(budget.monat("2026-11")["ausgaben"], 12000)
        # Die Rechnung vom Giro ausgleichen: keine neue Ausgabe, Karte wieder bei null.
        buch.buchen("umbuchung", "2026-11-20", "TF Bank Kartenrechnung", GIRO, [{"konto": karte, "betrag": 12000}])
        stand = budget.stand()
        self.assertEqual({k["pfad"]: k["saldo"] for k in stand["konten"]}["Aktiva:TF Bank:Mastercard Gold"], 0)
        self.assertEqual(stand["vermoegen"], vorher - 12000)
        self.assertEqual(budget.monat("2026-11")["ausgaben"], 12000)
        # Claude kann die Karte als Zahlkonto nehmen, sieht aber keinen Saldo.
        url = starten(ausgaben.Handler)
        roh = anfrage(f"{url}/werkzeug/kategorien_und_zahlkonten", {})[1]
        self.assertIn("Aktiva:TF Bank:Mastercard Gold", json.loads(roh)["zahlkonten"])
        self.assertNotIn("12000", roh)

    def test_tf_umsaetze_einreichen_und_doppelte_zahlung(self):
        tf = buch.konto_anlegen("TF Bank", AKTIVA, "ordner")
        karte = buch.konto_anlegen("Mastercard Gold", tf, "kreditkarte")
        self.assertEqual(bank.buchkonten()["tf"], karte)  # automatisch über den Namen
        self.assertEqual(bank.buchkonten()["gls"], "")
        # Zahlung schon vom Giro aus gebucht: kommt bei der Karte als „Schon drin“.
        buch.buchen("umbuchung", "2026-11-20", "TF Bank", GIRO, [{"konto": karte, "betrag": 5000}])
        self.assertEqual(bank.einreichen("tf", [
            {"id": "tf-1", "datum": "2026-11-03", "betrag": "-50.00", "name": "Hotel", "zweck": "Kauf"},
            {"id": "tf-2", "datum": "2026-11-21", "betrag": "50.00", "name": "Zahlung", "zweck": ""}]), 2)
        # Die Zahlung steht schon im Buch: das erledigt die Automatik selbst.
        kauf, = bank.offene()
        zahlung, = bank.automatisch_erledigt()
        self.assertEqual((zahlung["status"], zahlung["duplikat"]["beschreibung"]), ("ignoriert", "TF Bank"))
        bank.umsatz_buchen(kauf["id"], LEB)
        self.assertEqual({k["pfad"]: k["saldo"] for k in budget.stand()["konten"]}["Aktiva:TF Bank:Mastercard Gold"], 0)

    def test_konto_art_ueber_die_api(self):
        url = starten(budget.Handler)
        code, roh = anfrage(f"{url}/api/konten", {"name": "TF Bank Mastercard Gold", "eltern": AKTIVA, "art": "kreditkarte"})
        self.assertEqual(code, 200, roh)
        konten, _ = buch.lesen()
        self.assertEqual(konten[json.loads(roh)["id"]]["typ"], "CREDIT")


class FalscheKI:
    """Antwortet wie die App „KI (colibri)“, je nach Aufgabe im Systemtext."""
    anfragen = []

    @staticmethod
    def handler():
        from http.server import BaseHTTPRequestHandler

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                k = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                system, nutzer = k["messages"][0]["content"], k["messages"][1]["content"]
                FalscheKI.anfragen.append((system, nutzer))
                if "Buchstabe" in system:
                    text = "\n".join(f"{i + 1}: {'a' if 'EXTRABLATT' in z else 'keine'}"
                                      for i, z in enumerate(l for l in nutzer.splitlines() if "Umsatz:" in l))
                elif "Gesamtfazit" in system:
                    text = "<think>…</think>GEHEIMGESAMT: läuft."
                elif "Depot-Update" in system:
                    text = "<think>…</think>Ruhige Woche, nichts Wichtiges."
                elif "Kategorie" in system and "Frühere" in system:
                    text = "\n".join(f"{i + 1}: {'Ausgaben:Lebensmittel' if 'Markt' in z else 'Erfunden'}"
                                      for i, z in enumerate(nutzer.splitlines()))
                else:
                    text = ('<think>rechnen …</think>{"fazit": "GEHEIMFAZIT lokal", "vorschlaege": '
                            '[{"titel": "Weniger Snacks", "betrag": 15, "kategorie": "Lebensmittel"}], '
                            '"depot": "Nichts Wichtiges."}')
                roh = json.dumps({"choices": [{"message": {"content": text}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(roh)))
                self.end_headers()
                self.wfile.write(roh)
        return H


class BankAutomatik(Basis):
    """Was sicher ist, erledigt die App selbst; den Rest beantwortet die lokale KI."""

    def setUp(self):
        super().setUp()
        import lokal_ki
        self.ki = lokal_ki
        self.ki.URL = starten(FalscheKI.handler())
        FalscheKI.anfragen.clear()
        self.tr = buch.konto_anlegen("Trade Republic", AKTIVA)
        bank.einstellungen_speichern({"konten": {"gls": GIRO, "tr": self.tr}})

    def tearDown(self):
        self.ki.URL = ""

    def salden(self):
        werte = {}
        for b in buch.lesen()[1]:
            for sp in b["splits"]:
                werte[sp["konto"]] = werte.get(sp["konto"], 0) + sp["betrag"]
        return werte

    def test_umbuchung_zwischen_banken_und_rueckgaengig(self):
        vorher = self.salden()
        bank.einreichen("gls", [{"datum": "2026-11-10", "betrag": "-200", "name": "Trade Republic Bank", "zweck": "Einzahlung"}])
        bank.einreichen("tr", [{"id": "t1", "datum": "2026-11-11", "betrag": "200", "name": "Einzahlung", "zweck": ""}])
        self.assertEqual(bank.offene(), [])
        ab, zu = sorted(bank.automatisch_erledigt(), key=lambda u: u["bank"])
        self.assertEqual(ab["buchung_id"], zu["buchung_id"])
        self.assertIn("Umbuchung GLS Bank → Trade Republic", ab["auto"])
        self.assertEqual(self.salden()[self.tr], 20000)
        url = starten(budget.Handler)
        self.assertEqual(anfrage(f"{url}/api/bank/umsaetze/{ab['id']}/zuruecksetzen", {})[0], 200)
        self.assertEqual(len(bank.offene()), 2)
        self.assertEqual(self.salden().get(self.tr, 0), vorher.get(self.tr, 0))
        # Zurückgenommenes bleibt von Hand: nichts wird erneut automatisch gebucht.
        bank.einreichen("gls", [{"datum": "2026-11-12", "betrag": "-1", "name": "x", "zweck": ""}])
        self.assertEqual(len([u for u in bank.offene() if u["betrag"] == -20000 or u["betrag"] == 20000]), 2)
        # Bucht man eine Seite als Umbuchung auf die andere Bank, ist das Gegenstück mit erledigt.
        offen = {u["bank"]: u for u in bank.offene() if abs(u["betrag"]) == 20000}
        bank.umsatz_buchen(offen["gls"]["id"], self.tr)
        self.assertEqual([u for u in bank.offene() if abs(u["betrag"]) == 20000], [])

    def test_bekannt_doppelt_und_ki(self):
        buch.buchen("ausgabe", "2026-10-20", "REWE Markt", GIRO, [{"konto": LEB, "betrag": 800}])
        buch.buchen("ausgabe", "2026-11-06", "Bäcker vom Bon", GIRO, [{"konto": LEB, "betrag": 300}])
        buch.buchen("ausgabe", "2026-11-07", "Cafe Extrablatt", VERR, [{"konto": LEB, "betrag": 1000}])
        neu = bank.einreichen("gls", [
            {"datum": "2026-11-03", "betrag": "-12.50", "name": "REWE Markt", "zweck": "Karte"},
            {"datum": "2026-11-06", "betrag": "-3", "name": "Bäcker", "zweck": ""},
            {"datum": "2026-11-08", "betrag": "-11.50", "name": "CAFE EXTRABLATT AACHEN", "zweck": ""},
            {"datum": "2026-11-09", "betrag": "-7.20", "name": "Hit Markt", "zweck": ""},
            {"datum": "2026-11-09", "betrag": "-30", "name": "Unbekannt GmbH", "zweck": ""}])
        self.assertEqual(neu, 5)
        erledigt = {u["name"]: u for u in bank.automatisch_erledigt()}
        self.assertEqual(erledigt["REWE Markt"]["auto"], "Bekannter Empfänger: Lebensmittel")
        self.assertEqual(erledigt["Bäcker"]["status"], "ignoriert")
        offen = {u["name"]: u for u in bank.offene()}
        self.assertEqual(offen["CAFE EXTRABLATT AACHEN"]["kandidaten"][0]["beschreibung"], "Cafe Extrablatt")
        self.assertEqual({u["ki"] for u in offen.values()}, {"wartet"})
        self.ki.bank_einordnen()
        offen = {u["name"]: u for u in bank.offene()}
        # Bon mit anderem Betrag auf anderem Konto: die KI erkennt ihn, der Umsatz bleibt zum Abhaken.
        self.assertEqual(offen["CAFE EXTRABLATT AACHEN"]["ki_duplikat"]["beschreibung"], "Cafe Extrablatt")
        # Erfundene Kategorie: kein Vorschlag, bleibt offen.
        self.assertNotIn("ki_vorschlag", offen["Unbekannt GmbH"])
        self.assertEqual({u["name"]: u for u in bank.automatisch_erledigt()}["Hit Markt"]["auto"], "Kategorie von der KI: Lebensmittel")
        self.assertEqual(set(offen), {"CAFE EXTRABLATT AACHEN", "Unbekannt GmbH"})
        # An die KI gehen Umsätze, Kategorien und frühere Zuordnungen, aber keine Salden oder Depot.
        gesendet = json.dumps(FalscheKI.anfragen)
        for geheim in ("GEHEIMSTART", "GEHEIMDEPOT", "9876", "1234"):
            self.assertNotIn(geheim, gesendet)

    def test_haendler_mit_anderer_nummer(self):
        for d in ("2026-10-02", "2026-10-09"):
            buch.buchen("ausgabe", d, f"REWE Markt GmbH {d[-2:]}11", GIRO, [{"konto": LEB, "betrag": 800}])
        bank.einreichen("gls", [{"datum": "2026-11-03", "betrag": "-9", "name": "REWE Markt GmbH 4799", "zweck": ""}])
        self.assertEqual(bank.automatisch_erledigt()[0]["auto"], "Bekannter Empfänger: Lebensmittel")
        self.assertEqual(bank.haendler("REWE SAGT DANKE 4711"), "rewe")
        # Hinter PayPal stecken wechselnde Händler: nur vorschlagen, nie automatisch.
        for d in ("2026-10-02", "2026-10-09"):
            buch.buchen("ausgabe", d, "PayPal Europe", GIRO, [{"konto": LEB, "betrag": 500}])
        bank.einreichen("gls", [{"datum": date.today().isoformat(), "betrag": "-20", "name": "PayPal Europe", "zweck": "Steam"}])
        paypal, = [u for u in bank.offene() if u["name"] == "PayPal Europe"]
        self.assertEqual((paypal["vorschlag"], paypal["sicher"], paypal["ki"]), (LEB, False, "wartet"))

    def test_automatik_aus(self):
        buch.buchen("ausgabe", "2026-10-20", "REWE Markt", GIRO, [{"konto": LEB, "betrag": 800}])
        bank.einstellungen_speichern({"konten": {"gls": GIRO}, "automatik": False})
        bank.einreichen("gls", [{"datum": "2026-11-03", "betrag": "-12.50", "name": "REWE Markt", "zweck": ""}])
        self.ki.bank_einordnen()
        self.assertEqual(len(bank.offene()), 1)
        self.assertEqual(bank.automatisch_erledigt(), [])

    def test_depot_update_sonntags(self):
        sonntag = datetime(2026, 11, 22, 4)
        self.assertFalse(self.ki.depot_update_faellig(datetime(2026, 11, 21, 4)))
        self.assertTrue(self.ki.depot_update_faellig(sonntag))
        self.assertFalse(self.ki.depot_update_erstellen())  # ohne Depot nichts
        orig = self.ki.depot_zeilen
        self.ki.depot_zeilen = lambda: ["Depot: Wert 100.00 EUR. Positionen:", "- Test ETF (IE00TEST): 100.00 EUR"]
        try:
            self.assertTrue(self.ki.depot_update_erstellen())
        finally:
            self.ki.depot_zeilen = orig
        self.assertIn("Depot-Update", FalscheKI.anfragen[-1][0])
        url = starten(budget.Handler)
        self.assertTrue(json.loads(anfrage(f"{url}/api/depot")[1])["update"]["text"])
        jahr, woche, _ = date.today().isocalendar()
        self.assertEqual(json.loads(anfrage(f"{url}/api/depot")[1])["update"]["woche"], f"{jahr}-W{woche:02d}")

    def test_lokaler_monatsbericht(self):
        buch.buchen("ausgabe", "2026-11-03", "REWE Markt", GIRO, [{"konto": LEB, "betrag": 800}])
        buch.buchen("ausgabe", "2026-09-03", "REWE Markt", GIRO, [{"konto": LEB, "betrag": 900}])
        self.assertEqual(self.ki.bericht_faellig(datetime(2026, 12, 1, 3)), "2026-11")
        self.assertIsNone(self.ki.bericht_faellig(datetime(2026, 12, 9, 3)))
        self.ki.bericht_erstellen("2026-11")
        self.assertIsNone(self.ki.bericht_faellig(datetime(2026, 12, 1, 3)))
        # Zweiter Durchgang prüft den Entwurf gegen die Daten.
        self.assertTrue(FalscheKI.anfragen[-1][0].startswith("Du prüfst den Entwurf"))
        self.assertIn("Entwurf:", FalscheKI.anfragen[-1][1])
        self.assertIn("Händler je Kategorie", FalscheKI.anfragen[-1][1])
        self.assertIn("Rückblick der letzten 12 Monate", FalscheKI.anfragen[-1][1])
        # Die lokale KI darf (anders als Claude) Einnahmen und Kontostände sehen (Enzo 20.11.).
        self.assertIn("GEHEIMDEPOT: 1234.56", FalscheKI.anfragen[-1][1])
        self.assertIn("Vermögen:", FalscheKI.anfragen[-1][1])
        self.assertEqual(budget.stand()["vorschlaege"][0]["titel"], "Weniger Snacks")
        d = budget.bericht("2026-11")
        self.assertEqual((d["text"], d["text_lokal"], d["depot_text"]), ("GEHEIMFAZIT lokal", "", "Nichts Wichtiges."))
        self.assertEqual(d["vorschlaege"][0]["kategorie"], "Ausgaben:Lebensmittel")
        # Claudes Bericht kommt dazu, der lokale bleibt daneben.
        ausgaben.w_bericht({"monat": "2026-11", "text": "Von Claude", "vorschlaege": []})
        d = budget.bericht("2026-11")
        self.assertEqual((d["text"], d["text_lokal"]), ("Von Claude", "GEHEIMFAZIT lokal"))
        self.assertEqual(d["vorschlaege"][0]["titel"], "Weniger Snacks")
        # Rückmeldung: 👍/👎 und Hinweise gehen in den nächsten Bericht.
        url = starten(budget.Handler)
        self.assertEqual(anfrage(f"{url}/api/bericht/bewertung", {"monat": "2026-11", "titel": "Weniger Snacks", "wert": -1})[0], 200)
        self.assertEqual(anfrage(f"{url}/api/bericht/bewertung", {"monat": "2026-11", "titel": "x", "wert": 5})[0], 400)
        self.assertEqual(anfrage(f"{url}/api/einstellungen", {"ki_hinweise": "Mensa bleibt."}, "PUT")[0], 200)
        self.assertEqual(budget.bericht("2026-11")["bewertungen"], {"Weniger Snacks": -1})
        self.assertEqual(json.loads(anfrage(f"{url}/api/einstellungen")[1])["ki_hinweise"], "Mensa bleibt.")
        eingabe = self.ki.bericht_eingabe("2026-12")
        self.assertIn("Mensa bleibt.", eingabe)
        self.assertIn("unpassend fand (so etwas nicht mehr vorschlagen): Weniger Snacks (2026-11)", eingabe)
        # Das Sparziel bleibt dabei erhalten.
        anfrage(f"{url}/api/einstellungen", {"sparziel": "100", "sparziel_datum": "2027-01-01"}, "PUT")
        self.assertEqual(json.loads(anfrage(f"{url}/api/einstellungen")[1])["ki_hinweise"], "Mensa bleibt.")
        # Mit der Suche: allgemeine Fragen und Treffer gehen mit, keine Beträge in die Anfragen.
        gefragt = []
        class Suche(__import__("http.server").server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                gefragt.append(urllib.parse.unquote_plus(self.path))
                roh = json.dumps({"results": [{"title": "Zinsen", "content": "Tagesgeld 2,5 %", "url": "https://x.example"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(roh)))
                self.end_headers()
                self.wfile.write(roh)
        self.ki.SUCHE = starten(Suche)
        try:
            self.ki.bericht_erstellen("2026-11")
        finally:
            self.ki.SUCHE = ""
        self.assertIn("Aus dem Netz", FalscheKI.anfragen[-2][1])
        self.assertIn("Tagesgeld 2,5 %", FalscheKI.anfragen[-2][1])
        self.assertTrue(gefragt and not any("8.00" in g or "9868" in g for g in gefragt))
        # Die Anweisung kommt aus der Konfiguration der App, das Antwortformat bleibt fest dran.
        buch.json_speichern(TMP / "options.json", {"bericht_anweisung": "Sei streng."})
        self.ki.bericht_erstellen("2026-11")
        self.assertTrue(FalscheKI.anfragen[-2][0].startswith("Sei streng.\n\nAntworte nur mit JSON"))
        self.assertIn("Sei streng.", FalscheKI.anfragen[-1][0])
        self.assertEqual(budget.bericht("2026-11")["text"], "Von Claude")

    def test_analyse_gesamtfazit_und_anweisungen(self):
        buch.buchen("ausgabe", "2026-10-03", "REWE Markt", GIRO, [{"konto": LEB, "betrag": 900}])
        buch.buchen("ausgabe", "2026-11-03", "REWE Markt", GIRO, [{"konto": LEB, "betrag": 800}])
        ausgaben.w_bericht({"monat": "2026-10", "text": "Oktober von Claude", "vorschlaege": []})
        url = starten(budget.Handler)
        a = json.loads(anfrage(f"{url}/api/analyse")[1])
        self.assertEqual((a["gesamt"], a["laeuft"], a["ki"]), ({}, False, True))
        self.assertEqual([w["name"] for w in a["anweisungen"]], ["bericht", "pruefung", "gesamt", "depot"])
        self.assertIn("2026-10", a["monate"])
        m = json.loads(anfrage(f"{url}/api/analyse?k=2026-10")[1])["monat"]
        self.assertEqual((m["claude"]["text"], m["lokal"]["text"]), ("Oktober von Claude", ""))
        self.assertEqual(anfrage(f"{url}/api/analyse?k=quatsch")[0], 400)
        # Gesamtfazit von Hand: bekommt den ganzen Zeitraum, die Monatsfazits und das Vermögen.
        self.assertEqual(anfrage(f"{url}/api/analyse/neu", {"ziel": "gesamt"})[0], 200)
        for _ in range(100):
            if not self.ki.laeuft():
                break
            time.sleep(0.05)
        system, nutzer = FalscheKI.anfragen[-1]
        self.assertTrue(system.endswith(self.ki.GESAMT_FORMAT))
        self.assertIn("Jeder Monat", nutzer)
        self.assertIn("- 2026-10: Oktober von Claude", nutzer)
        self.assertIn("Vermögen:", nutzer)
        self.assertEqual(json.loads(anfrage(f"{url}/api/analyse")[1])["gesamt"]["text"], "GEHEIMGESAMT: läuft.")
        self.assertEqual(anfrage(f"{url}/api/analyse/neu", {"ziel": "2026-13"})[0], 400)
        # Monat von Hand: Monatsbericht, danach Gesamtfazit.
        FalscheKI.anfragen.clear()
        self.assertEqual(anfrage(f"{url}/api/analyse/neu", {"ziel": "2026-10"})[0], 200)
        # Solange einer läuft, kein zweiter.
        self.assertEqual(anfrage(f"{url}/api/analyse/neu", {"ziel": "gesamt"})[0], 400)
        for _ in range(100):
            if not self.ki.laeuft():
                break
            time.sleep(0.05)
        self.assertEqual(len(FalscheKI.anfragen), 3)
        self.assertEqual(budget.bericht("2026-10")["text_lokal"], "GEHEIMFAZIT lokal")
        # Die ganze Anweisung ist änderbar; das Format bleibt dran, leer holt die Vorgabe zurück.
        self.assertEqual(anfrage(f"{url}/api/analyse/anweisung", {"name": "gesamt", "text": "Nur ein Satz."}, "PUT")[0], 200)
        self.assertEqual(anfrage(f"{url}/api/analyse/anweisung", {"name": "bericht", "text": "Sei knapp."}, "PUT")[0], 200)
        self.assertEqual(anfrage(f"{url}/api/analyse/anweisung", {"name": "depot", "text": "Kurz."}, "PUT")[0], 200)
        self.assertEqual(anfrage(f"{url}/api/analyse/anweisung", {"name": "gibtsnicht", "text": "x"}, "PUT")[0], 400)
        self.assertEqual(anfrage(f"{url}/api/analyse/anweisung", {"name": "gesamt", "text": "x" * 9000}, "PUT")[0], 400)
        self.ki.gesamt_erstellen()
        self.assertEqual(FalscheKI.anfragen[-1][0], "Nur ein Satz.\n\n" + self.ki.GESAMT_FORMAT)
        self.ki.bericht_erstellen("2026-10")
        self.assertTrue(FalscheKI.anfragen[-2][0].startswith("Sei knapp.\n\nAntworte nur mit JSON"))
        self.assertIn("Anweisung:\nSei knapp.", FalscheKI.anfragen[-1][0])
        liste = {w["name"]: w for w in self.ki.anweisungen_liste()}
        self.assertTrue(liste["gesamt"]["eigen"] and liste["bericht"]["eigen"])
        self.assertEqual(liste["depot"]["text"], "Kurz.")
        # Das Sparziel und die Hinweise bleiben dabei erhalten.
        anfrage(f"{url}/api/einstellungen", {"ki_hinweise": "Mensa bleibt."}, "PUT")
        self.assertEqual(anfrage(f"{url}/api/analyse/anweisung", {"name": "gesamt", "text": ""}, "PUT")[0], 200)
        a = json.loads(anfrage(f"{url}/api/analyse")[1])
        self.assertEqual(a["hinweise"], "Mensa bleibt.")
        liste = {w["name"]: w for w in a["anweisungen"]}
        self.assertEqual((liste["gesamt"]["eigen"], liste["gesamt"]["text"]), (False, self.ki.GESAMT_ANWEISUNG))
        self.assertIn("Mensa bleibt.", self.ki.gesamt_eingabe())


class NeuesBuch(unittest.TestCase):
    def setUp(self):
        for f in TMP.iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()

    def test_leeres_buch_mit_startwerten(self):
        url = starten(budget.Handler)
        code, text = anfrage(f"{url}/api/neu", {"giro": "1.234,56", "bargeld": "40"})
        self.assertEqual(code, 200, text)
        konten, buchungen = buch.lesen()
        pfade = {k["pfad"]: k for k in konten.values()}
        for p in ("Aktiva:Girokonto", "Aktiva:Bargeld", "Ausgaben:Lebensmittel", "Einnahmen:Gehalt", "Eigenkapital:Anfangsbestand"):
            self.assertIn(p, pfade)
        stand = budget.stand()
        salden = {k["pfad"]: k["saldo"] for k in stand["konten"]}
        self.assertEqual(salden["Aktiva:Girokonto"], 123456)
        self.assertEqual(salden["Aktiva:Bargeld"], 4000)
        self.assertEqual(len(buchungen), 1)
        # Danach läuft alles wie gewohnt; ein zweites Anlegen überschreibt nichts.
        self.assertEqual(anfrage(f"{url}/api/neu", {})[0], 400)
        buch.buchen("ausgabe", "2026-11-01", "Bäcker", pfade["Aktiva:Bargeld"]["id"],
                    [{"konto": pfade["Ausgaben:Lebensmittel"]["id"], "betrag": 350}])
        self.assertEqual(budget.bericht("2026-11")["gesamt"], 350)

    def test_leeres_buch_ohne_startwerte(self):
        buch.neu_anlegen()
        self.assertEqual(buch.lesen()[1], [])


class Desktop(Basis):
    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(Path(__file__).with_name("desktop")))
        import budget_desktop
        self.d = budget_desktop
        self.d.DesktopHandler.token = "t" * 40
        self.url = starten(self.d.DesktopHandler)

    def test_ohne_keks_kein_zugriff(self):
        self.assertEqual(anfrage(f"{self.url}/api/stand")[0], 403)
        self.assertEqual(anfrage(f"{self.url}/")[0], 403)
        self.assertEqual(anfrage(f"{self.url}/start?t=falsch")[0], 403)

    def test_start_setzt_keks_und_panel_ohne_bank(self):
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        with opener.open(f"{self.url}/start?t={'t' * 40}") as r:
            panel = r.read().decode()
        self.assertIn("#bankReiter { display: none; }", panel)
        self.assertIn("Sie bleibt auf diesem Rechner.", panel)
        self.assertNotIn("Claude bekommt", panel)
        with opener.open(f"{self.url}/api/stand") as r:
            self.assertEqual(r.status, 200)
        req = urllib.request.Request(f"{self.url}/api/stand", headers={"Cookie": "budget_sitzung=falsch"})
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(req)


class ClaudeDesktop(Basis):
    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(Path(__file__).with_name("desktop")))
        import claude_mcp
        self.c = claude_mcp
        self.konfig = TMP / "Claude" / "claude_desktop_config.json"
        self.konfig.parent.mkdir()
        self.konfig.write_text(json.dumps({"mcpServers": {"anderer": {"command": "x"}}, "sonst": 1}))
        self.alt = claude_mcp.claude_konfigurationen
        claude_mcp.claude_konfigurationen = lambda: [self.konfig]

    def tearDown(self):
        self.c.claude_konfigurationen = self.alt

    def rpc(self, schluessel, methode, params=None, kennung=1):
        return self.c.bearbeiten({"jsonrpc": "2.0", "id": kennung, "method": methode, "params": params or {}}, schluessel)

    def aufruf(self, schluessel, name, argumente=None):
        r = self.rpc(schluessel, "tools/call", {"name": name, "arguments": argumente or {}})["result"]
        return r["isError"], r["content"][0]["text"]

    def test_ohne_anmeldung_nur_hinweis(self):
        init = self.rpc("", "initialize", {"protocolVersion": "2025-06-18"})["result"]
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        namen = {w["name"] for w in self.rpc("", "tools/list")["result"]["tools"]}
        self.assertIn("ausgabe_vorschlagen", namen)
        self.assertNotIn("bank_einreichen", namen)
        fehler, text = self.aufruf("irgendwas", "kategorien_und_zahlkonten")
        self.assertTrue(fehler)
        self.assertIn("nicht mit Claude verbunden", text)
        self.assertIsNone(self.c.bearbeiten({"jsonrpc": "2.0", "method": "notifications/initialized"}, ""))

    def test_anmelden_buchen_abmelden(self):
        s = self.c.anmelden()
        eintrag = json.loads(self.konfig.read_text())
        self.assertEqual(eintrag["sonst"], 1)
        self.assertIn("anderer", eintrag["mcpServers"])
        args = eintrag["mcpServers"]["budget"]["args"]
        schluessel = args[args.index("--schluessel") + 1]
        self.assertTrue(s["angemeldet"])
        fehler, text = self.aufruf(schluessel, "kategorien_und_zahlkonten")
        self.assertFalse(fehler, text)
        self.assertNotIn("GEHEIMDEPOT", text)  # Einnahmekategorien dürfen mit Namen drin sein, das Depot nicht
        fehler, text = self.aufruf(schluessel, "ausgabe_vorschlagen", {
            "datum": "2026-11-02", "beschreibung": "Rewe", "zahlkonto": "Girokonto", "bonsumme": 4.5,
            "positionen": [{"kategorie": "Lebensmittel", "betrag": "4,50", "memo": "Brot"}]})
        self.assertFalse(fehler, text)
        vid = json.loads(text)["vorschlag_id"]
        self.assertEqual(buch.ausgabezeilen("2026-11-02", "2026-11-02"), [])
        fehler, text = self.aufruf(schluessel, "ausgabe_bestaetigen", {"vorschlag_id": vid})
        self.assertFalse(fehler, text)
        self.assertEqual(buch.ausgabezeilen("2026-11-02", "2026-11-02")[0]["gesamt"], 450)
        fehler, text = self.aufruf(schluessel, "ausgabe_vorschlagen", {"datum": "2026-11-02", "beschreibung": "x",
                                                                       "zahlkonto": "Girokonto", "positionen": []})
        self.assertTrue(fehler)
        self.c.abmelden()
        self.assertNotIn("budget", json.loads(self.konfig.read_text())["mcpServers"])
        self.assertTrue(self.aufruf(schluessel, "kategorien_und_zahlkonten")[0])

    def test_stdio_dienst(self):
        import subprocess
        self.c.anmelden()
        args = json.loads(self.konfig.read_text())["mcpServers"]["budget"]["args"]
        befehl = [sys.executable, str(Path(__file__).with_name("desktop") / "budget_desktop.py"), *args[1:]]
        eingabe = "\n".join(json.dumps(n) for n in (
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "monatsauswertung", "arguments": {"monat": "2026-10"}}})) + "\n"
        r = subprocess.run(befehl, input=eingabe.encode(), capture_output=True, timeout=30,
                           env={**os.environ, "BUDGET_DATA": str(TMP), "BUDGET_TRESOR": "0"})
        zeilen = [json.loads(z) for z in r.stdout.decode().splitlines()]
        self.assertEqual([z["id"] for z in zeilen], [1, 2], r.stderr.decode())
        self.assertFalse(zeilen[1]["result"]["isError"], zeilen[1])

    def test_sperre_ueber_prozesse(self):
        import subprocess
        code = ("import os,sys,time; sys.path.insert(0, sys.argv[1]); import buch\n"
                "with buch.lock:\n    print('drin', flush=True); time.sleep(1.5)")
        p = subprocess.Popen([sys.executable, "-c", code, str(Path(__file__).parent)], stdout=subprocess.PIPE,
                             env={**os.environ, "BUDGET_DATA": str(TMP)})
        self.assertEqual(p.stdout.readline().strip(), b"drin")
        start = time.monotonic()
        with buch.lock:
            gewartet = time.monotonic() - start
        p.wait()
        p.stdout.close()
        self.assertGreater(gewartet, 0.8)



try:
    import cryptography  # noqa: F401
    MIT_KRYPTO = True
except ImportError:
    MIT_KRYPTO = False


@unittest.skipUnless(MIT_KRYPTO, "cryptography fehlt (nur das Desktop-Programm verschlüsselt)")
class Verschluesselung(Basis):
    def tearDown(self):
        tresor.aktiv = False
        tresor.sperren()

    def test_alles_verschluesselt_und_gesperrt_unlesbar(self):
        import tresor as t
        budget.json_speichern(budget.EINSTELLUNGEN, {"sparziel": 100})
        schluessel = t.neuer_schluessel()
        t.aktiv = True
        t.entsperren_mit(schluessel, buch.DATA)
        self.assertGreaterEqual(t.alles_verschluesseln(buch.DATA), 2)
        roh = buch.BUCH.read_bytes()
        self.assertTrue(t.verschluesselt(roh))
        self.assertNotIn(b"GEHEIM", roh)
        self.assertNotIn(b"sparziel", budget.EINSTELLUNGEN.read_bytes())
        # Entsperrt: Buchen und Lesen wie immer, auch alte Versionen landen verschlüsselt.
        buch.buchen("ausgabe", "2026-11-03", "HIT", GIRO, [{"konto": LEB, "betrag": 1050}])
        self.assertEqual(budget.monat("2026-11")["ausgaben"], 1050)
        for v in buch.VERSIONEN.glob("*.gnucash"):
            self.assertTrue(t.verschluesselt(v.read_bytes()))
        # Gesperrt: weder lesen noch schreiben, auch nicht als Klartext.
        t.sperren()
        with self.assertRaises(t.Gesperrt):
            buch.lesen()
        with self.assertRaises(t.Gesperrt):
            budget.json_speichern(budget.EINSTELLUNGEN, {"x": 1})
        self.assertEqual(budget.design()["design"], budget.DESIGN_STANDARD)
        # Falscher Schlüssel passt nicht, der richtige (auch als Text) schon.
        with self.assertRaises(t.Gesperrt):
            t.entsperren_mit(t.neuer_schluessel(), buch.DATA)
        t.entsperren_mit(t.aus_text(t.als_text(schluessel)), buch.DATA)
        self.assertEqual(json.loads(t.lesen(budget.EINSTELLUNGEN))["sparziel"], 100)

    def test_gesperrt_gibt_423(self):
        import tresor as t
        t.aktiv = True
        t.entsperren_mit(t.neuer_schluessel(), buch.DATA)
        t.alles_verschluesseln(buch.DATA)
        t.sperren()
        basis = starten(budget.Handler)
        code, _ = anfrage(f"{basis}/api/stand")
        self.assertEqual(code, 423)
        code, text = anfrage(f"{basis}/")
        self.assertEqual(code, 200)

    def test_klartext_dateien_bleiben_lesbar(self):
        import tresor as t
        t.aktiv = True
        t.entsperren_mit(t.neuer_schluessel(), buch.DATA)
        budget.json_speichern(buch.DATA / "instanz.json", {"port": 1})
        t.alles_verschluesseln(buch.DATA)
        self.assertEqual(json.loads((buch.DATA / "instanz.json").read_text()), {"port": 1})

class CsvDaten(Basis):
    """Import/Export als CSV im GnuCash-Format, auf den Tag genau."""

    def setUp(self):
        super().setUp()
        import csvdaten
        self.c = csvdaten
        self.a = buch.buchen("ausgabe", "2026-11-03", "HIT; \"Markt\"", GIRO, [{"konto": LEB, "betrag": 1050, "memo": "Brot"}])
        self.b = buch.buchen("ausgabe", "2026-11-04", "Bäcker", GIRO, [{"konto": LEB, "betrag": 320}])
        self.d = buch.buchen("einnahme", "2026-11-30", "BAföG", GIRO, [{"konto": BAF, "betrag": 85500}])

    def test_zahlen_und_daten_lesen(self):
        from fractions import Fraction
        self.assertEqual(self.c.zahl_lesen("-1.234,50"), Fraction(-246900, 200))
        self.assertEqual(self.c.zahl_lesen("1234.5"), Fraction(24690, 20))
        self.assertEqual(self.c.zahl_lesen("12,50 €"), Fraction(25, 2))
        self.assertIsNone(self.c.zahl_lesen(""))
        self.assertEqual(self.c.datum_lesen("03.11.2026"), date(2026, 11, 3))
        self.assertEqual(self.c.datum_lesen("2026-11-03"), date(2026, 11, 3))
        self.assertEqual(self.c.datum_lesen("11/03/2026"), date(2026, 11, 3))
        self.assertEqual(self.c.zahl_text(Fraction(-1050, 100)), "-10,50")
        self.assertEqual(self.c.zehner_bruch(Fraction(1, 8)), "125/1000")

    def test_export_tagesgenau_und_wieder_einlesen(self):
        text, n, _ = self.c.exportieren("2026-11-03", "2026-11-04")
        zeilen = text.splitlines()
        self.assertEqual(n, 2)
        self.assertEqual(len(zeilen), 1 + 4)  # Kopf und je zwei Splits
        self.assertTrue(zeilen[0].startswith('"Datum";"BuchungsID";"Nummer";"Beschreibung"'))
        self.assertIn('"03.11.2026";"' + self.a + '"', text)
        self.assertIn('"HIT; ""Markt"""', text)  # Trennzeichen und Anführungszeichen sauber maskiert
        self.assertNotIn("BAföG", text)  # 30.11. liegt außerhalb
        # Dieselbe Datei steht schon komplett im Buch.
        r = self.c.pruefen(text.encode())
        self.assertEqual((r["format"], r["neu"], r["vorhanden"], r["fehler"]), ("gnucash", 0, 2, 0))
        # Eine Buchung löschen: beim Import kommt genau sie zurück, mit ihrer ID, Memo und Betrag.
        buch.loeschen(self.a)
        r = self.c.importieren(text.encode())
        self.assertEqual((r["gebucht"], r["vorhanden"]), (1, 1))
        _, liste = buch.lesen()
        zurueck = next(b for b in liste if b["id"] == self.a)
        self.assertEqual((zurueck["datum"], zurueck["beschreibung"]), ("2026-11-03", 'HIT; "Markt"'))
        self.assertEqual(sorted((s["konto"], s["betrag"], s["memo"]) for s in zurueck["splits"]),
                         sorted([(LEB, 1050, "Brot"), (GIRO, -1050, "")]))
        self.assertEqual(self.c.importieren(text.encode())["gebucht"], 0)  # zweimal importieren bucht nichts doppelt
        # Ohne Buchungs-ID (z. B. von Hand gebaut): Zeilen mit gleichen Angaben werden eine Buchung, solange sie
        # noch nicht aufgeht; zwei gleiche, je für sich aufgehende Buchungen bleiben getrennt.
        ohne = "\n".join([zeilen[0]] + [z.replace(f'"{self.b}"', '""').replace("04.11.2026", "07.11.2026")
                                        for z in zeilen[1:] if self.b in z] * 2) + "\n"
        r = self.c.pruefen(ohne.encode())
        self.assertEqual((r["neu"], r["fehler"]), (2, 0))

    def test_einfaches_format_wie_gnucash_import(self):
        datei = ("Datum;Beschreibung;Notiz;Konto;Gegenkonto;Betrag\n"
                 "2026-11-03;HIT;;Aktiva:Girokonto;Ausgaben:Lebensmittel;-10,50\n"      # steht schon drin
                 "2026-11-05;Mensa;Karte;Aktiva:Girokonto;Ausgaben:Lebensmittel;-4,20\n"
                 "2026-11-05;Mensa;Karte;Aktiva:Girokonto;Ausgaben:Lebensmittel;-4,20\n"  # zweimal am selben Tag: beides neu
                 "2026-11-06;Kino;;Aktiva:Girokonto;Ausgaben:Freizeit;-9,00\n"           # Kategorie fehlt im Buch
                 "2026-12-01;Später;;Aktiva:Girokonto;Ausgaben:Lebensmittel;-1,00\n").encode("utf-8")
        r = self.c.pruefen(datei, "2026-11-01", "2026-11-30")
        self.assertEqual((r["format"], r["neu"], r["vorhanden"], r["fehler"], r["ausserhalb"]), ("einfach", 2, 1, 1, 1))
        self.assertIn("Ausgaben:Freizeit", next(x for x in r["liste"] if x["status"] == "fehler")["grund"])
        self.assertEqual(self.c.importieren(datei, "2026-11-01", "2026-11-30")["gebucht"], 2)
        _, liste = buch.lesen()
        mensa = [b for b in liste if b["beschreibung"] == "Mensa"]
        self.assertEqual([s["betrag"] for s in mensa[0]["splits"]], [-420, 420])
        self.assertEqual(len(mensa), 2)
        # Und das einfache Format exportiert genau so zurück (Betrag aus Sicht des Girokontos).
        text, n, _ = self.c.exportieren("2026-11-05", "2026-11-05", "einfach", "iso")
        self.assertEqual(text.splitlines(), ["Datum;Beschreibung;Notiz;Konto;Gegenkonto;Betrag"]
                         + ["2026-11-05;Mensa;Karte;Aktiva:Girokonto;Ausgaben:Lebensmittel;-4,20"] * 2)

    def test_fehlerhafte_dateien(self):
        with self.assertRaises(buch.BuchFehler):
            self.c.pruefen(b"a;b;c\n1;2;3\n")
        with self.assertRaises(buch.BuchFehler):
            self.c.exportieren("2026-12-01", "2026-11-01")
        # Geht nicht auf: wird gemeldet, nicht gebucht.
        text, _, _ = self.c.exportieren("2026-11-04", "2026-11-04")
        kaputt = text.replace('"-3,20"', '"-3,00"')
        buch.loeschen(self.b)
        r = self.c.pruefen(kaputt.encode())
        self.assertEqual((r["neu"], r["fehler"]), (0, 1))
        self.assertEqual(self.c.importieren(kaputt.encode())["gebucht"], 0)

    def test_schnittstelle(self):
        url = starten(budget.Handler)
        code, text = anfrage(f"{url}/api/daten/export?von=2026-11-01&bis=2026-11-30&format=einfach&datum=de")
        self.assertEqual(code, 200)
        self.assertEqual(len(text.splitlines()), 4)
        self.assertEqual(json.loads(anfrage(f"{url}/api/daten/zaehlen?von=2026-11-04&bis=2026-11-30")[1])["anzahl"], 2)
        req = urllib.request.Request(f"{url}/api/daten/pruefen?von=&bis=", data=text.encode(), method="POST")
        with urllib.request.urlopen(req) as r:
            self.assertEqual(json.loads(r.read())["vorhanden"], 3)

    def test_zeitraum_loeschen(self):
        v = self.c.loeschen_vorschau("2026-11-04", "2026-11-30")
        self.assertEqual((v["anzahl"], v["ausgaben"], v["einnahmen"]), (2, 1, 1))
        with self.assertRaises(buch.BuchFehler):  # Anzahl passt nicht zur Vorschau: nichts passiert
            self.c.loeschen("2026-11-04", "2026-11-30", 3)
        with self.assertRaises(buch.BuchFehler):
            self.c.loeschen_vorschau("", "2026-11-30")
        url = starten(budget.Handler)
        self.assertEqual(json.loads(anfrage(f"{url}/api/daten/loeschen?von=2026-11-04&bis=2026-11-30")[1])["anzahl"], 2)
        req = urllib.request.Request(f"{url}/api/daten/loeschen", method="POST",
                                     data=json.dumps({"von": "2026-11-04", "bis": "2026-11-30", "anzahl": 2}).encode())
        with urllib.request.urlopen(req) as r:
            self.assertEqual(json.loads(r.read())["geloescht"], 2)
        _, liste = buch.lesen()
        self.assertEqual([b["id"] for b in liste if b["id"] in (self.a, self.b, self.d)], [self.a])
        self.assertIn('cd:type="transaction">' + str(len(liste)) + "<", buch.buch_text())


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1, exit=False)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
