"""MCP-Endpunkt der Bibliothek (Streamable HTTP, zustandslos, nur JSON-Antworten).

Gedacht für den Sammel-Connector „Claude Server (MCP)“, der im Add-on-Netz
http://<hostname>:8099/mcp mit dem Token aus der Option hub_token aufruft.
Ohne Token ist der Endpunkt aus. Nach außen ist Port 8099 nicht freigegeben.
"""
import hmac
import json
import traceback

import bibliothek as b
import platten as pl

VERSIONEN = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_ANFRAGE = 8 * 1024 * 1024  # Cover von Claude kommen als Base64


def token():
    return str(b.optionen().get("hub_token") or "").strip()


# ---------- Tools ----------

KURZ = ("id", "titel", "autor", "jahr", "genre", "status", "bewertung", "leihe", "oeffentlich")
AENDERBAR = {
    "titel": {"type": "string"}, "untertitel": {"type": "string"}, "autor": {"type": "string"},
    "verlag": {"type": "string"}, "jahr": {"type": "string"}, "seiten": {"type": "string"},
    "genre": {"type": "string"},
    "status": {"type": "string", "enum": list(b.STATUS), "description": "lese = am Lesen"},
    "bewertung": {"type": "integer", "minimum": 0, "maximum": 5, "description": "0 = keine"},
    "oeffentlich": {"type": "boolean", "description": "Auf der Website zeigen"},
    "notiz": {"type": "string", "description": "Private Notiz, nur im Panel"},
    "gelesen_am": {"type": "string", "description": "JJJJ-MM-TT"},
    "leihe": {"type": "string", "enum": list(b.LEIHE),
              "description": "verliehen = an jemanden ausgeliehen, geliehen = von jemandem geliehen, leer = zurück"},
    "leihe_person": {"type": "string"},
    "isbn": {"type": "string", "description": "ISBN-10 oder -13 (wird zu ISBN-13), leer = keine"},
    "leihe_seit": {"type": "string", "description": "JJJJ-MM-TT, Standard heute"},
}


def t_auflisten(a):
    buecher = sorted(b.laden(), key=b.sortierschluessel)
    zaehler = {s: sum(1 for x in buecher if x.get("status") == s) for s in b.STATUS}
    q = (a.get("suche") or "").lower().strip()
    if q:
        buecher = [x for x in buecher if any(q in str(x.get(k, "")).lower()
                   for k in ("titel", "untertitel", "autor", "verlag", "isbn", "notiz", "leihe_person"))]
    for k in ("status", "genre"):
        if a.get(k):
            buecher = [x for x in buecher if (x.get(k) or "").lower() == a[k].lower()]
    if a.get("autor"):
        buecher = [x for x in buecher if a["autor"].lower() in (x.get("autor") or "").lower()]
    if a.get("leihe"):
        buecher = [x for x in buecher if x.get("leihe") == a["leihe"]]
    if "oeffentlich" in a:
        buecher = [x for x in buecher if bool(x.get("oeffentlich")) == bool(a["oeffentlich"])]
    if a.get("bewertet"):
        buecher = [x for x in buecher if (x.get("bewertung") or 0) > 0]
    gesamt = len(buecher)
    limit = max(1, min(int(a.get("limit") or 100), 500))
    return {"gesamt_im_regal": sum(zaehler.values()), "nach_status": zaehler,
            "treffer": gesamt, "gezeigt": min(gesamt, limit),
            "buecher": [{k: x.get(k) for k in KURZ} for x in buecher[:limit]]}


def t_details(a):
    buch = next((x for x in b.laden() if x["id"] == a.get("id")), None)
    if not buch:
        raise KeyError("Buch nicht gefunden")
    return {k: v for k, v in buch.items() if k != "cover"} | {"hat_cover": bool(buch.get("cover"))}


def t_katalog(a):
    titel, autor, frei = ((a.get(k) or "").strip() for k in ("titel", "autor", "stichworte"))
    if not (titel or autor or frei):
        raise ValueError("Titel, Autor oder Stichworte angeben")
    treffer, fehler = b.suchen(titel, autor, frei)
    felder = ("isbn", "titel", "untertitel", "autor", "verlag", "jahr", "seiten", "genre", "cover_url")
    return {"treffer": [{k: t.get(k, "") for k in felder} for t in treffer[:20]], "fehler": fehler}


def t_isbn(a):
    isbn = b.isbn_normalisieren(a.get("isbn"))
    if not isbn:
        raise ValueError("Das ist keine gültige ISBN")
    try:
        buch, neu = b.isbn_hinzufuegen(isbn)
    except b.NichtErreichbar as ex:
        raise ValueError(f"{ex} gerade nicht erreichbar – bitte gleich noch einmal versuchen")
    return {"neu": neu, "buch": {k: buch.get(k) for k in KURZ}}


def t_hinzufuegen(a):
    felder = {k: v for k, v in a.items() if k in b.FELDER or k == "cover_url"}
    buch, neu = b.buch_neu(felder)
    return {"neu": neu, "buch": {k: buch.get(k) for k in KURZ}}


def t_aendern(a):
    aenderung = {k: v for k, v in a.items() if k in AENDERBAR}
    if not aenderung:
        raise ValueError("Keine Änderung angegeben")
    buch = b.buch_aendern(a.get("id"), aenderung)
    return {"buch": {k: buch.get(k) for k in KURZ + ("isbn", "leihe_person", "leihe_seit", "gelesen_am", "notiz")}}


def schema(props, pflicht=()):
    return {"type": "object", "properties": props, "required": list(pflicht), "additionalProperties": False}


TOOLS = [
    ("buecher_auflisten", t_auflisten, True,
     "Bücher in Enzos Bibliothek auflisten und filtern (sortiert nach Autor). Liefert auch Zählungen nach Status. "
     "Für alle Felder eines Buchs buch_details nutzen.",
     schema({"suche": {"type": "string", "description": "Text in Titel, Autor, Verlag, ISBN, Notiz oder Ausleih-Person"},
             "status": {"type": "string", "enum": list(b.STATUS)},
             "genre": {"type": "string"}, "autor": {"type": "string"},
             "leihe": {"type": "string", "enum": ["verliehen", "geliehen"]},
             "oeffentlich": {"type": "boolean", "description": "false = nur die auf der Website ausgeblendeten"},
             "bewertet": {"type": "boolean", "description": "nur Bücher mit Sternen"},
             "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100}})),
    ("buch_details", t_details, True, "Alle Angaben zu einem Buch (inkl. Notiz, ISBN, Ausleihe).",
     schema({"id": {"type": "string"}}, ["id"])),
    ("katalog_suchen", t_katalog, True,
     "In Deutscher Nationalbibliothek und Open Library nach Ausgaben suchen (legt nichts an). "
     "Einen Treffer danach mit buch_per_isbn oder buch_hinzufuegen eintragen.",
     schema({"titel": {"type": "string"}, "autor": {"type": "string"}, "stichworte": {"type": "string"}})),
    ("buch_per_isbn", t_isbn, False,
     "Buch per ISBN-10/13 nachschlagen und in die Bibliothek eintragen (Status ungelesen, auf der Website sichtbar). "
     "Ist die ISBN schon da, wird nichts doppelt angelegt.",
     schema({"isbn": {"type": "string"}}, ["isbn"])),
    ("buch_hinzufuegen", t_hinzufuegen, False,
     "Buch von Hand oder aus einem katalog_suchen-Treffer eintragen.",
     schema(AENDERBAR | {"cover_url": {"type": "string", "description": "https-Adresse eines Coverbilds"}}, ["titel"])),
    ("buch_aendern", t_aendern, False,
     "Angaben eines Buchs ändern, z. B. Status (gelesen setzt gelesen_am auf heute), Bewertung, Genre, Notiz, "
     "Ausleihe (leihe leer = zurückgegeben), ISBN. Nur angegebene Felder ändern sich. Die Website wird danach aktualisiert.",
     schema(AENDERBAR | {"id": {"type": "string"}}, ["id"])),
]

# ---------- Platten ----------

P_KURZ = ("id", "kuenstler", "titel", "jahr", "format", "label", "katalognummer", "genre",
          "zustand_platte", "zustand_huelle", "preis", "preis_stand", "standort")
ZUSTAND_TEXT = "Goldmine-Skala: M, NM, VG+, VG, G+, G, F, P (leer = unbekannt)"
P_AENDERBAR = {
    "kuenstler": {"type": "string"}, "titel": {"type": "string"},
    "ausgabe": {"type": "string", "description": "Besonderheit der Ausgabe, z. B. Remaster, Limited, farbiges Vinyl, Gatefold"},
    "label": {"type": "string"}, "katalognummer": {"type": "string"},
    "jahr": {"type": "string", "description": "Jahr dieser Pressung"},
    "land": {"type": "string", "description": "Pressland, z. B. DE, US, UK"},
    "format": {"type": "string", "description": 'z. B. 12" Vinyl · Album, 2×12" Vinyl, 7" Single'},
    "genre": {"type": "string"}, "barcode": {"type": "string"},
    "zustand_platte": {"type": "string", "enum": list(pl.ZUSTAND), "description": ZUSTAND_TEXT},
    "zustand_huelle": {"type": "string", "enum": list(pl.ZUSTAND), "description": ZUSTAND_TEXT},
    "preis": {"type": "number", "minimum": 0,
              "description": "Geschätzter heutiger Marktwert in Euro (Gebrauchtmarkt, diese Pressung, dieser Zustand)"},
    "preis_spanne": {"type": "string", "description": "Spanne der Schätzung, z. B. „15–25 €“"},
    "preis_begruendung": {"type": "string",
                          "description": "Kurz: worauf die Schätzung beruht (Pressung, Zustand, Seltenheit, übliche Verkaufspreise)"},
    "kaufpreis": {"type": "number", "minimum": 0, "description": "Was Enzo bezahlt hat, in Euro"},
    "bewertung": {"type": "integer", "minimum": 0, "maximum": 5, "description": "0 = keine"},
    "notiz": {"type": "string"},
    "standort": {"type": "string", "description": "Wo die Platte liegt, wenn nicht in Enzos Schrank, z. B. „Clubraum“ (leer = bei Enzo)"},
}


def t_p_auflisten(a):
    platten = sorted(pl.mit_schrank(pl.laden()), key=pl.sortierschluessel)
    alle = platten
    q = (a.get("suche") or "").lower().strip()
    if q:
        platten = [x for x in platten if any(q in str(x.get(k, "")).lower() for k in
                   ("kuenstler", "titel", "label", "katalognummer", "barcode", "genre", "notiz"))]
    if a.get("genre"):
        platten = [x for x in platten if (x.get("genre") or "").lower() == a["genre"].lower()]
    if a.get("ohne_preis"):
        platten = [x for x in platten if not x.get("preis")]
    sortierung = a.get("sortierung") or "kuenstler"
    if sortierung == "wert":
        platten.sort(key=lambda x: -(x.get("preis") or 0))
    elif sortierung == "jahr":
        platten.sort(key=lambda x: x.get("jahr") or "9999")
    elif sortierung == "neu":
        platten.sort(key=lambda x: x.get("hinzugefuegt") or "", reverse=True)
    elif sortierung == "titel":
        platten.sort(key=lambda x: (x.get("titel") or "").lower())
    elif sortierung == "schrank":
        platten.sort(key=lambda x: x["schrank"]["reihe"])
    limit = max(1, min(int(a.get("limit") or 100), 500))
    return {"anzahl": len(alle), "gesamtwert_eur": pl.gesamtwert(alle),
            "ohne_preis": sum(1 for x in alle if not x.get("preis")),
            "treffer": len(platten), "gezeigt": min(len(platten), limit),
            "platten": [{k: x.get(k) for k in P_KURZ + ("schrank",)} for x in platten[:limit]]}


def t_p_details(a):
    p = pl.finden(pl.laden(), a.get("id"))
    return {k: v for k, v in p.items() if k != "cover"} | {"hat_cover": bool(p.get("cover"))}


def t_p_katalog(a):
    try:
        treffer = pl.mb_suche(*(str(a.get(k) or "") for k in ("titel", "kuenstler", "barcode", "katalognummer")),
                              nur_vinyl=a.get("nur_vinyl", True))
    except OSError as ex:
        raise ValueError(f"MusicBrainz gerade nicht erreichbar ({ex}) – gleich noch einmal versuchen")
    return {"treffer": [{k: v for k, v in t.items() if k != "cover_url"} for t in treffer[:20]]}


def t_p_hinzufuegen(a):
    platte, neu = pl.platte_neu({k: v for k, v in a.items() if k in pl.FELDER or k in ("cover_url", "doppelt_ok")})
    antwort = {"neu": neu, "platte": {k: platte.get(k) for k in P_KURZ} | {"hat_cover": bool(platte.get("cover"))}}
    if not neu:
        antwort["hinweis"] = ("Diese Pressung (mbid) ist schon eingetragen. Ist es ein zweites Exemplar, "
                              "mit doppelt_ok=true noch einmal aufrufen.")
    return antwort


def t_p_aendern(a):
    aenderung = {k: v for k, v in a.items() if k in P_AENDERBAR or k == "mbid"}
    if not aenderung:
        raise ValueError("Keine Änderung angegeben")
    p = pl.platte_aendern(a.get("id"), aenderung)
    return {"platte": {k: v for k, v in p.items() if k != "cover"}}


PREIS_HINWEIS = ("Preis immer mitgeben: geschätzter heutiger Gebrauchtmarktwert in Euro für genau diese Pressung "
                 "im angegebenen Zustand (Orientierung: übliche Discogs-/eBay-Verkaufspreise; Erstpressungen, "
                 "Limitierungen und Zustand berücksichtigen), dazu preis_spanne und eine kurze preis_begruendung. "
                 "Ist der Zustand unbekannt, von VG+ ausgehen und das in der Begründung sagen.")

TOOLS += [
    ("platten_auflisten", t_p_auflisten, True,
     "Schallplatten in Enzos Sammlung auflisten und filtern (sortiert nach Künstler, dann Jahr). "
     "Liefert Anzahl, geschätzten Gesamtwert und wie viele noch keinen Preis haben. "
     "sortierung schrank = Einräumreihenfolge im Plattenschrank (Genre-Blöcke, darin A–Z, Klassik nach Komponist; "
     "Platten mit Notiz „Von Papa …“ getrennt dahinter, Platten mit standort (z. B. Clubraum) als eigene Abschnitte "
     "mit eigener Zählung); jede Platte trägt schrank = {block, ort, nr (Platz an diesem Ort), reihe}.",
     schema({"suche": {"type": "string", "description": "Text in Künstler, Titel, Label, Katalognummer, Barcode, Genre, Notiz"},
             "genre": {"type": "string"},
             "ohne_preis": {"type": "boolean", "description": "nur Platten ohne Preisschätzung"},
             "sortierung": {"type": "string", "enum": ["kuenstler", "titel", "wert", "jahr", "neu", "schrank"], "default": "kuenstler"},
             "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100}})),
    ("platte_details", t_p_details, True, "Alle Angaben zu einer Platte (inkl. Preisbegründung, Kaufpreis, Notiz).",
     schema({"id": {"type": "string"}}, ["id"])),
    ("platten_katalog_suchen", t_p_katalog, True,
     "Bei MusicBrainz nach Pressungen suchen (legt nichts an): per Barcode, Katalognummer (steht auf Label/Rücken), "
     "Titel und/oder Künstler. Jeder Treffer hat eine mbid; die beste passende Pressung (Land, Jahr, Label, "
     "Katalognummer) mit platte_hinzufuegen eintragen.",
     schema({"titel": {"type": "string"}, "kuenstler": {"type": "string"}, "barcode": {"type": "string"},
             "katalognummer": {"type": "string"},
             "nur_vinyl": {"type": "boolean", "default": True}})),
    ("platte_hinzufuegen", t_p_hinzufuegen, False,
     "Schallplatte in die Sammlung eintragen. Mit mbid (aus platten_katalog_suchen) füllt die App fehlende Angaben, "
     "Genre und Cover von MusicBrainz selbst; trotzdem titel, kuenstler, jahr, label, katalognummer und format aus "
     "dem Treffer mitgeben, dann klappt es auch, wenn MusicBrainz kurz nicht antwortet. Ohne mbid mindestens titel "
     "und kuenstler angeben. " + PREIS_HINWEIS,
     schema(P_AENDERBAR | {"mbid": {"type": "string", "description": "MusicBrainz-Release-ID der Pressung"},
                           "cover_url": {"type": "string", "description": "https-Adresse eines Coverbilds (nur ohne mbid nötig)"},
                           "doppelt_ok": {"type": "boolean", "description": "zweites Exemplar derselben Pressung anlegen"}},
            ["preis", "preis_spanne", "preis_begruendung"])),
    ("platte_aendern", t_p_aendern, False,
     "Angaben einer Platte ändern, z. B. Zustand, Preisschätzung (setzt preis_stand auf heute), Kaufpreis, Notiz, "
     "Bewertung, mbid. Nur angegebene Felder ändern sich. Bei neuer Preisschätzung auch preis_spanne und "
     "preis_begruendung mitgeben.",
     schema(P_AENDERBAR | {"id": {"type": "string"}, "mbid": {"type": "string"}}, ["id"])),
]

# ---------- Cover von Claude ----------

def t_buch_cover(a):
    daten = b.bild_von_claude(a)
    with b.lock:
        buecher = b.laden()
        buch = next((x for x in buecher if x["id"] == a.get("id")), None)
        if not buch:
            raise KeyError("Buch nicht gefunden")
        b.cover_speichern(buch, daten)
        b.nach_aenderung(buecher)
    return {"ok": True, "id": buch["id"], "titel": buch.get("titel"), "cover_bytes": len(daten)}


def t_buch_loeschen(a):
    buch = b.buch_loeschen(a.get("id"))
    return {"geloescht": True, "id": buch["id"], "titel": buch.get("titel"), "autor": buch.get("autor")}


def t_platte_loeschen(a):
    with pl.lock:
        p = dict(pl.finden(pl.laden(), a.get("id")))
    pl.platte_loeschen(a.get("id"))
    return {"geloescht": True, "id": p["id"], "titel": p.get("titel"), "kuenstler": p.get("kuenstler")}


def t_buch_cover_suchen(a):
    buch = b.buch_cover_suchen(a.get("id"))
    return {"ok": True, "id": buch["id"], "titel": buch.get("titel")}


def t_platte_cover_vorschlaege(a):
    with pl.lock:
        p = dict(pl.finden(pl.laden(), a.get("id")))
    return {"vorschlaege": [{"quelle": v["quelle"], "url": v["gross"]} for v in pl.cover_vorschlaege(p)],
            "hinweis": "Einen davon mit platte_cover_setzen (url) übernehmen."}


def t_website(a):
    with b.lock:
        buecher = b.laden()
        b.nach_aenderung(buecher)
    v = b.letzte_veroeffentlichung
    if v.get("fehler"):
        raise ValueError(f"Website konnte nicht aktualisiert werden: {v['fehler']}")
    return {"ok": True, "buecher_auf_website": sum(1 for x in buecher if x.get("oeffentlich")),
            "datei": f"/media/{b.website_ordner()[1]}/buecher.json"}


def t_platte_cover(a):
    p = pl.cover_hochladen(a.get("id"), b.bild_von_claude(a))
    return {"ok": True, "id": p["id"], "titel": p.get("titel")}


COVER_ARGS = {
    "id": {"type": "string"},
    "url": {"type": "string", "description": "https-Adresse des Bildes (bis 3 MB)"},
    "bild_base64": {"type": "string",
                    "description": "Das Bild selbst als Base64 (JPEG/PNG/WebP, ohne oder mit data:-Präfix), z. B. ein "
                                   "Foto aus dem Chat. Vorher in der Code-Ausführung auf höchstens 800 px verkleinern "
                                   "(JPEG, Qualität 80), damit die Übergabe klein bleibt."},
    "zuschnitt": {"type": "object", "additionalProperties": False,
                  "description": "Ausschnitt in Prozent des Originalbilds (nach EXIF-Drehung). Weglassen = ganzes Bild.",
                  "properties": {"links": {"type": "number"}, "oben": {"type": "number"},
                                 "breite": {"type": "number"}, "hoehe": {"type": "number"}},
                  "required": ["links", "oben", "breite", "hoehe"]},
}
COVER_HINWEIS = ("Entweder url (auch Discogs-/Wikipedia-Bildadressen gehen) oder bild_base64. Ist das Bild ein Foto (Hand, Tisch, Regal, schräger Rand im Bild), "
                 "selbst den Ausschnitt bestimmen und als zuschnitt mitgeben, sodass nur das Cover bleibt. "
                 "Die App dreht nach EXIF, schneidet zu und verkleinert auf 600 px.")

TOOLS += [
    ("platte_cover_setzen", t_platte_cover, False,
     "Cover einer Platte setzen oder ersetzen (quadratisch zuschneiden). " + COVER_HINWEIS,
     schema(COVER_ARGS, ["id"])),
    ("buch_cover_setzen", t_buch_cover, False,
     "Cover eines Buchs setzen oder ersetzen (Hochformat, etwa 2:3, nur die Vorderseite). " + COVER_HINWEIS,
     schema(COVER_ARGS, ["id"])),
    ("buch_cover_suchen", t_buch_cover_suchen, False,
     "Cover eines Buchs automatisch per ISBN bei DNB und Open Library suchen und setzen.",
     schema({"id": {"type": "string"}}, ["id"])),
    ("platte_cover_vorschlaege", t_platte_cover_vorschlaege, True,
     "Cover-Kandidaten einer Platte von MusicBrainz (Pressung/Album), Deezer und iTunes auflisten (setzt nichts).",
     schema({"id": {"type": "string"}}, ["id"])),
    ("buch_loeschen", t_buch_loeschen, False,
     "Buch endgültig aus der Bibliothek löschen (samt Cover; verschwindet auch von der Website). "
     "Nur auf ausdrücklichen Wunsch von Enzo.",
     schema({"id": {"type": "string"}}, ["id"])),
    ("platte_loeschen", t_platte_loeschen, False,
     "Platte endgültig aus der Sammlung löschen (samt Cover). Nur auf ausdrücklichen Wunsch von Enzo.",
     schema({"id": {"type": "string"}}, ["id"])),
    ("website_aktualisieren", t_website, False,
     "buecher.json für die Website neu schreiben (passiert nach jeder Änderung ohnehin automatisch).",
     schema({})),
]
DESTRUKTIV = {"buch_loeschen", "platte_loeschen"}
NACH_NAME = {t[0]: t for t in TOOLS}


def tool_liste():
    return [{"name": n, "description": d, "inputSchema": s,
             "annotations": {"readOnlyHint": nur_lesen, "destructiveHint": n in DESTRUKTIV, "openWorldHint": False}}
            for n, _, nur_lesen, d, s in TOOLS]


def tool_aufrufen(name, argumente):
    t = NACH_NAME.get(name)
    if not t:
        return None
    try:
        ergebnis = t[1](argumente or {})
        return {"content": [{"type": "text", "text": json.dumps(ergebnis, ensure_ascii=False)}]}
    except (ValueError, KeyError, LookupError, TypeError) as ex:
        text = ex.args[0] if ex.args else str(ex)
        print(f"MCP {name}: {text}")
        return {"content": [{"type": "text", "text": f"Fehler: {text}"}], "isError": True}
    except Exception as ex:  # nichts soll als stummer 500er beim Hub enden
        traceback.print_exc()
        return {"content": [{"type": "text", "text": f"Fehler in der App: {type(ex).__name__}: {ex}"}], "isError": True}


# ---------- JSON-RPC ----------

def bearbeiten(nachricht):
    """Eine JSON-RPC-Nachricht → Antwort-Objekt oder None (Benachrichtigung)."""
    if not isinstance(nachricht, dict) or nachricht.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    if "id" not in nachricht or "method" not in nachricht:
        return None  # Benachrichtigung oder Antwort des Clients
    mid, methode, p = nachricht["id"], nachricht["method"], nachricht.get("params") or {}

    def ok(ergebnis):
        return {"jsonrpc": "2.0", "id": mid, "result": ergebnis}

    if methode == "initialize":
        gewuenscht = p.get("protocolVersion")
        return ok({"protocolVersion": gewuenscht if gewuenscht in VERSIONEN else VERSIONEN[0],
                   "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": "bibliothek", "version": "1.8.0"},
                   "instructions": "Enzos private Bibliothek: Bücherregal (Lesestatus, Bewertung, Ausleihe) und "
                                   "Schallplattensammlung (Pressung, Zustand, geschätzter Wert in Euro). "
                                   "Platten: erst platten_katalog_suchen, dann platte_hinzufuegen mit mbid und "
                                   "immer mit Preisschätzung."})
    if methode == "ping":
        return ok({})
    if methode == "tools/list":
        return ok({"tools": tool_liste()})
    if methode == "tools/call":
        ergebnis = tool_aufrufen(p.get("name"), p.get("arguments"))
        if ergebnis is None:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unbekanntes Tool: {p.get('name')}"}}
        return ok(ergebnis)
    if methode in ("resources/list", "prompts/list"):
        return ok({methode.split("/")[0]: []})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Unbekannte Methode: {methode}"}}


# ---------- HTTP ----------

def berechtigt(handler):
    erwartet = token()
    if not erwartet:
        handler.fehler(404, "MCP ist aus (Option hub_token leer)")
        return False
    kopf = handler.headers.get("Authorization") or ""
    if not (kopf.startswith("Bearer ") and hmac.compare_digest(kopf[7:].strip().encode(), erwartet.encode())):
        handler.send_response(401)
        handler.send_header("WWW-Authenticate", "Bearer")
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return False
    return True


def http_get(handler):
    # Kein Server-Stream: zustandsloser Server, nur POST.
    if berechtigt(handler):
        handler.send_response(405)
        handler.send_header("Allow", "POST")
        handler.send_header("Content-Length", "0")
        handler.end_headers()


def http_post(handler):
    if not berechtigt(handler):
        return
    try:
        laenge = int(handler.headers.get("Content-Length") or 0)
        if laenge > MAX_ANFRAGE:
            raise ValueError
        daten = json.loads(handler.rfile.read(laenge) or b"null")
    except ValueError:
        return handler.antwort(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
    if isinstance(daten, list):
        antworten = [a for a in map(bearbeiten, daten) if a is not None]
    else:
        antworten = bearbeiten(daten)
    if not antworten:
        handler.send_response(202)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return
    handler.antwort(200, antworten)
