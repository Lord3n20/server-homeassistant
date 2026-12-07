"""MCP-Endpunkt der Bibliothek (Streamable HTTP, zustandslos, nur JSON-Antworten).

Gedacht für den Sammel-Connector „Claude Server (MCP)“, der im Add-on-Netz
http://<hostname>:8099/mcp mit dem Token aus der Option hub_token aufruft.
Ohne Token ist der Endpunkt aus. Nach außen ist Port 8099 nicht freigegeben.
"""
import hmac
import json

import bibliothek as b

VERSIONEN = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_ANFRAGE = 1024 * 1024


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
NACH_NAME = {t[0]: t for t in TOOLS}


def tool_liste():
    return [{"name": n, "description": d, "inputSchema": s,
             "annotations": {"readOnlyHint": nur_lesen, "destructiveHint": False, "openWorldHint": False}}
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
        return {"content": [{"type": "text", "text": f"Fehler: {text}"}], "isError": True}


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
                   "serverInfo": {"name": "bibliothek", "version": "1.5.1"},
                   "instructions": "Enzos private Bibliothek (Bücherregal) mit Lesestatus, Bewertung und Ausleihe."})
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
