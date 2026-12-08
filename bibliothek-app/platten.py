"""Plattensammlung (Vinyl) als zweiter Teil der Bibliothek.

Daten in /data/platten.json, Cover wie bei den Büchern in /data/cover/ (IDs beginnen mit „p“).
Metadaten und Cover kommen von MusicBrainz und dem Cover Art Archive (ohne Schlüssel),
Cover ersatzweise von Deezer und iTunes (Album-Cover, Künstler und Titel müssen passen).
Der Preis ist eine Schätzung (meist von Claude über MCP eingetragen) mit Spanne, Begründung
und Datum. Platten kommen nicht auf die Website.
"""
import json
import os
import re
import secrets
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

import bibliothek as b

PLATTEN = b.DATA / "platten.json"
SEITE = b.PANEL.with_name("platten.html")
MB = "https://musicbrainz.org/ws/2/"
ZUSTAND = ("", "M", "NM", "VG+", "VG", "G+", "G", "F", "P")
MB_UA = "Bibliothek-HA-App/1.8 (private Plattensammlung)"
FELDER = ("kuenstler", "titel", "ausgabe", "label", "katalognummer", "jahr", "land", "format", "genre",
          "barcode", "mbid", "zustand_platte", "zustand_huelle", "preis", "preis_spanne",
          "preis_begruendung", "preis_stand", "kaufpreis", "notiz", "bewertung", "standort")

lock = threading.Lock()
_mb_lock = threading.Lock()
_mb_zuletzt = [0.0]


# ---------- Speicher ----------

def laden():
    try:
        return json.loads(PLATTEN.read_text())
    except FileNotFoundError:
        return []


def speichern(platten):
    tmp = PLATTEN.with_suffix(".tmp")
    tmp.write_text(json.dumps(platten, ensure_ascii=False, indent=1))
    os.replace(tmp, PLATTEN)


def sortierschluessel(p):
    k = (p.get("kuenstler") or "~").lower()
    k = re.sub(r"^(the|die|der|das|les|los|la) ", "", k)
    return (k, p.get("jahr") or "9999", (p.get("titel") or "").lower())


# ---------- Schrank-Sortierung ----------
# Genre-Blöcke in Schrankreihenfolge; ein Genre gehört zum ersten Block, dessen Stichwort darin vorkommt.
SCHRANK_BLOECKE = [
    ("Klassik & Oper", ("klassik", "classical", "oper", "barock")),
    ("Jazz", ("jazz", "boogie", "swing")),
    ("Rock, Folk & Blues", ("rock", "folk", "blues", "beat", "country", "punk")),
    ("Pop, Disco & Elektro", ("pop", "electr", "elektro", "synth", "disco", "dance", "soul", "funk",
                              "latin", "vocal", "soundtrack", "hip hop", "house", "techno")),
    ("Schlager, Mundart & Weihnachten", ("schlager", "karneval", "mundart", "volks", "christmas", "weihnacht")),
    ("Studentenlieder & Parodie", ("studentenlied", "kommers", "parodie", "comedy")),
]
# Speziellere Blöcke zuerst prüfen, sonst landet z. B. „Schlager-Pop“ bei Pop
SCHRANK_PRUEFREIHE = [5, 4, 0, 1, 2, 3]
SCHRANK_REST = "Ohne passendes Genre"
# Platten von Papa (Notiz beginnt mit „Von Papa“) stehen getrennt hinter den eigenen, mit denselben Blöcken.
# Platten mit Standort (z. B. „Clubraum“) liegen nicht im Schrank: je Standort eigener Abschnitt, eigene Zählung.
SCHRANK_PAPA = "Von Papa"


def von_papa(p):
    return (p.get("notiz") or "").strip().lower().startswith("von papa")


def schrank_block(p):
    g = (p.get("genre") or "").lower()
    for nr in SCHRANK_PRUEFREIHE:
        name, worte = SCHRANK_BLOECKE[nr]
        if any(w in g for w in worte):
            return nr, name
    return len(SCHRANK_BLOECKE), SCHRANK_REST


def _ohne_akzent(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def schrank_name(p, block):
    """In der Klassik nach Komponist („Smetana: …“ im Titel), sonst nach Künstler (ohne Artikel)."""
    if block == 0:
        titel = p.get("titel") or ""
        if ":" in titel:
            komponist = titel.split(":")[0].strip().split()[-1]
            return _ohne_akzent(komponist.lower())
    return _ohne_akzent(sortierschluessel(p)[0])


def schrankschluessel(p):
    nr, _ = schrank_block(p)
    return (von_papa(p), nr, schrank_name(p, nr), p.get("jahr") or "9999", (p.get("titel") or "").lower())


def schrank_blockname(p):
    teile = [(p.get("standort") or "").strip(), SCHRANK_PAPA if von_papa(p) else "", schrank_block(p)[1]]
    return " · ".join(t for t in teile if t)


def mit_schrank(platten):
    """Kopien der Platten mit schrank = {block, nr, ort, reihe}, Reihenfolge wie gespeichert.

    nr = Platz ab 1, je Standort neu gezählt (leer = Enzos Schrank); reihe = Gesamtreihenfolge
    (erst der Schrank, dann die anderen Standorte nach Name)."""
    ort = lambda p: (p.get("standort") or "").strip()
    reihe = sorted(platten, key=lambda p: (ort(p) != "", ort(p).lower(), schrankschluessel(p)))
    rang, zaehler = {}, {}
    for i, p in enumerate(reihe, 1):
        zaehler[ort(p)] = zaehler.get(ort(p), 0) + 1
        rang[p["id"]] = (zaehler[ort(p)], i)
    return [p | {"schrank": {"block": schrank_blockname(p), "ort": ort(p) or "Schrank",
                             "nr": rang[p["id"]][0], "reihe": rang[p["id"]][1]}} for p in platten]


def gesamtwert(platten):
    return round(sum(p.get("preis") or 0 for p in platten), 2)


# ---------- MusicBrainz ----------

def mb_holen(pfad, params):
    # MusicBrainz erlaubt höchstens eine Anfrage pro Sekunde.
    with _mb_lock:
        warten = 1.1 - (time.monotonic() - _mb_zuletzt[0])
        if warten > 0:
            time.sleep(warten)
        url = MB + pfad + "?" + urllib.parse.urlencode({**params, "fmt": "json"})
        req = urllib.request.Request(url, headers={"User-Agent": MB_UA, "Accept": "application/json"})
        for versuch in range(4):
            try:
                with urllib.request.urlopen(req, timeout=20) as antwort:
                    return json.loads(antwort.read())
            except urllib.error.HTTPError as ex:
                # 503 = MusicBrainz überlastet oder Drosselung: kurz warten, nochmal
                if ex.code != 503 or versuch == 3:
                    raise
                time.sleep(2 + 2 * versuch)
            finally:
                _mb_zuletzt[0] = time.monotonic()


def lucene(text):
    return '"' + re.sub(r'([\\"])', r"\\\1", text.strip()) + '"'


def format_text(r):
    medien = r.get("media") or []
    formate = [m.get("format") or "" for m in medien]
    teile = []
    if formate:
        erstes = formate[0] or "?"
        teile.append(f"{len(formate)}×{erstes}" if len(formate) > 1 and len(set(formate)) == 1
                     else " + ".join(f or "?" for f in formate))
    typ = (r.get("release-group") or {}).get("primary-type")
    if typ:
        teile.append(typ)
    return " · ".join(teile)


def ist_vinyl(r):
    return any("vinyl" in (m.get("format") or "").lower() for m in r.get("media") or [])


def mb_satz(r):
    kuenstler = "".join((a.get("name") or (a.get("artist") or {}).get("name", "")) + (a.get("joinphrase") or "")
                        for a in r.get("artist-credit") or [])
    labels = r.get("label-info") or []
    label = ", ".join(dict.fromkeys(((l.get("label") or {}).get("name") or "") for l in labels if l.get("label")))
    katalog = ", ".join(dict.fromkeys(l.get("catalog-number") or "" for l in labels if l.get("catalog-number")))
    gruppe = r.get("release-group") or {}
    def nach_stimmen(liste):
        return [g.get("name") for g in sorted(liste or [], key=lambda g: -(g.get("count") or 0)) if g.get("name")]
    namen = nach_stimmen(gruppe.get("genres")) or nach_stimmen(r.get("genres")) or nach_stimmen(r.get("tags"))
    return {
        "mbid": r.get("id", ""),
        "rgid": gruppe.get("id", ""),
        "kuenstler": kuenstler,
        "titel": r.get("title", ""),
        "ausgabe": " · ".join(x for x in (r.get("disambiguation"), r.get("packaging")) if x and x != "None"),
        "label": label,
        "katalognummer": katalog,
        "jahr": (r.get("date") or "")[:4],
        "land": r.get("country") or "",
        "format": format_text(r),
        "genre": (namen[0] or "").title() if namen else "",
        "barcode": r.get("barcode") or "",
        "vinyl": ist_vinyl(r),
        "cover_url": f"https://coverartarchive.org/release/{r['id']}/front-250" if r.get("id") else "",
    }


def mb_suche(titel="", kuenstler="", barcode="", katalognummer="", nur_vinyl=True):
    teile = []
    if barcode:
        teile.append("barcode:" + re.sub(r"\D", "", barcode))
    if katalognummer:
        teile.append("catno:" + lucene(katalognummer))
    if titel:
        teile.append("release:" + lucene(titel))
    if kuenstler:
        teile.append("artist:" + lucene(kuenstler))
    if not teile:
        raise ValueError("Titel, Künstler, Barcode oder Katalognummer angeben")
    # Der Format-Filter der MusicBrainz-Suche verschluckt viele Pressungen ("12\" Vinyl"),
    # daher breit holen und hier filtern.
    daten = mb_holen("release/", {"query": " AND ".join(teile), "limit": "100"})
    treffer = [mb_satz(r) for r in daten.get("releases", [])]
    if nur_vinyl:
        vinyl = [t for t in treffer if t["vinyl"]]
        treffer = vinyl or treffer  # gar kein Vinyl dabei: lieber alles zeigen als nichts
    return treffer


def mb_release(mbid):
    if not re.fullmatch(r"[0-9a-f-]{36}", mbid or ""):
        raise ValueError("Ungültige MusicBrainz-ID")
    try:
        r = mb_holen(f"release/{mbid}", {"inc": "artist-credits labels release-groups media genres tags"})
    except urllib.error.HTTPError as ex:
        if ex.code == 404:
            raise LookupError("MusicBrainz kennt diese Release-ID nicht")
        raise
    return mb_satz(r)


def cover_urls(satz):
    urls = []
    if satz.get("mbid"):
        urls.append(f"https://coverartarchive.org/release/{satz['mbid']}/front-500")
    if satz.get("rgid"):
        urls.append(f"https://coverartarchive.org/release-group/{satz['rgid']}/front-500")
    return urls


# ---------- Weitere Cover-Quellen (ohne Schlüssel) ----------
# Deezer und iTunes kennen Alben, nicht Pressungen: das Cover ist das des Albums.

def norm(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = re.sub(r"[\(\[].*?[\)\]]", "", text)  # (Remastered), [Deluxe] …
    text = re.sub(r"\s+-\s+(ep|single)$", "", text)
    return re.sub(r"[^a-z0-9]", "", text.replace("&", "and"))


def passt(kuenstler, titel, k2, t2):
    nk, nk2, nt, nt2 = norm(kuenstler), norm(k2), norm(titel), norm(t2)
    if not nt or not nt2:
        return False
    kuenstler_ok = not nk or (nk2 and (nk in nk2 or nk2 in nk))
    titel_ok = nt == nt2 or (min(len(nt), len(nt2)) >= 4 and (nt2.startswith(nt) or nt.startswith(nt2)))
    return bool(kuenstler_ok and titel_ok)


def json_holen(url):
    return json.loads(b.holen(url, timeout=10)[0])


def deezer(kuenstler, titel):
    q = f'artist:"{kuenstler}" album:"{titel}"' if kuenstler else titel
    daten = json_holen("https://api.deezer.com/search/album?" + urllib.parse.urlencode({"q": q, "limit": "10"}))
    return [{"quelle": "Deezer", "klein": d.get("cover_medium"), "gross": d.get("cover_xl") or d.get("cover_big")}
            for d in daten.get("data", [])
            if d.get("cover_medium") and passt(kuenstler, titel, (d.get("artist") or {}).get("name"), d.get("title"))]


def itunes(kuenstler, titel):
    daten = json_holen("https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"term": f"{kuenstler} {titel}".strip(), "entity": "album", "limit": "15", "country": "DE"}))
    return [{"quelle": "iTunes", "klein": d["artworkUrl100"].replace("100x100bb", "300x300bb"),
             "gross": d["artworkUrl100"].replace("100x100bb", "600x600bb")}
            for d in daten.get("results", [])
            if d.get("artworkUrl100") and passt(kuenstler, titel, d.get("artistName"), d.get("collectionName"))]


def cover_vorschlaege(p, mb=True):
    """Alle Cover-Kandidaten einer Platte: Cover Art Archive (Pressung, Album), Deezer, iTunes."""
    liste = []
    if mb and p.get("mbid"):
        satz = {"mbid": p["mbid"]}
        try:
            satz = mb_release(p["mbid"])
        except (urllib.error.URLError, OSError, ValueError, LookupError):
            pass
        liste.append({"quelle": "MusicBrainz (Pressung)", "klein": f"https://coverartarchive.org/release/{p['mbid']}/front-250",
                      "gross": f"https://coverartarchive.org/release/{p['mbid']}/front-500"})
        if satz.get("rgid"):
            liste.append({"quelle": "MusicBrainz (Album)", "klein": f"https://coverartarchive.org/release-group/{satz['rgid']}/front-250",
                          "gross": f"https://coverartarchive.org/release-group/{satz['rgid']}/front-500"})
    if p.get("titel"):
        for quelle in (deezer, itunes):
            try:
                liste += quelle(p.get("kuenstler") or "", p["titel"])[:4]
            except (urllib.error.URLError, OSError, ValueError) as ex:
                print(f"Cover {quelle.__name__}: {ex}")
    gesehen, eindeutig = set(), []
    for v in liste:
        if v["gross"] not in gesehen:
            gesehen.add(v["gross"])
            eindeutig.append(v)
    return eindeutig


def cover_mit_ersatz(platte, urls):
    """Erst die genannten Adressen, sonst Deezer/iTunes. → True, wenn ein Cover gespeichert wurde."""
    if b.cover_suchen(platte, urls):
        return True
    return b.cover_suchen(platte, [v["gross"] for v in cover_vorschlaege(platte, mb=False)])


# ---------- Platten ----------

def zahl(v, name):
    if v in (None, ""):
        return 0.0
    try:
        z = round(float(str(v).replace("€", "").replace(",", ".").strip()), 2)
    except ValueError:
        raise ValueError(f"{name} muss eine Zahl in Euro sein")
    if z < 0:
        raise ValueError(f"{name} darf nicht negativ sein")
    return z


def bereinigen(eingabe):
    p = {}
    for k in FELDER:
        if k not in eingabe:
            continue
        v = eingabe[k]
        if k in ("preis", "kaufpreis"):
            p[k] = zahl(v, "Preis" if k == "preis" else "Kaufpreis")
        elif k in ("zustand_platte", "zustand_huelle"):
            v = str(v or "").strip().upper()
            if v not in ZUSTAND:
                raise ValueError("Zustand: M, NM, VG+, VG, G+, G, F oder P")
            p[k] = v
        elif k == "bewertung":
            try:
                p[k] = int(v or 0)
            except (TypeError, ValueError):
                raise ValueError("Bewertung muss 0 bis 5 sein")
            if not 0 <= p[k] <= 5:
                raise ValueError("Bewertung muss 0 bis 5 sein")
        elif k == "mbid":
            v = str(v or "").strip().lower()
            if v and not re.fullmatch(r"[0-9a-f-]{36}", v):
                raise ValueError("Ungültige MusicBrainz-ID")
            p[k] = v
        else:
            p[k] = str(v or "").strip()[:1000 if k in ("notiz", "preis_begruendung") else 300]
    return p


def finden(platten, pid):
    p = next((x for x in platten if x["id"] == pid), None)
    if not p:
        raise KeyError("Platte nicht gefunden")
    return p


def platte_neu(eingabe):
    """Platte anlegen → (platte, neu). Mit mbid werden fehlende Angaben und das Cover von MusicBrainz geholt."""
    felder = bereinigen(eingabe)
    satz = {}
    if felder.get("mbid"):
        try:
            satz = mb_release(felder["mbid"])
        except (urllib.error.URLError, OSError) as ex:
            print(f"MusicBrainz: {ex}")  # dann eben nur mit den mitgegebenen Angaben
            if not felder.get("titel"):
                raise ValueError("MusicBrainz gerade nicht erreichbar – gleich noch einmal versuchen "
                                 "oder Titel und Künstler aus dem Suchtreffer mitgeben")
    with lock:
        platten = laden()
        if felder.get("mbid") and not eingabe.get("doppelt_ok"):
            vorhanden = next((x for x in platten if x.get("mbid") == felder["mbid"]), None)
            if vorhanden:
                return vorhanden, False
    neu = {k: "" for k in FELDER} | {"preis": 0.0, "kaufpreis": 0.0, "bewertung": 0, "cover": ""}
    for k in ("kuenstler", "titel", "ausgabe", "label", "katalognummer", "jahr", "land", "format", "genre", "barcode"):
        neu[k] = felder.get(k) or satz.get(k, "")
    neu.update({k: v for k, v in felder.items() if k not in neu or v not in ("", None)})
    if not neu["titel"]:
        raise ValueError("Titel fehlt")
    if neu["preis"] and not neu.get("preis_stand"):
        neu["preis_stand"] = date.today().isoformat()
    neu["id"] = "p" + secrets.token_hex(5)
    neu["hinzugefuegt"] = date.today().isoformat()
    urls = cover_urls(satz or felder)
    url = str(eingabe.get("cover_url") or "")
    if url.startswith("https://"):
        urls.insert(0, url.replace("/front-250", "/front-500"))
    cover_mit_ersatz(neu, urls)
    with lock:
        platten = laden()
        platten.append(neu)
        speichern(platten)
    return neu, True


def platte_aendern(pid, eingabe):
    aenderung = bereinigen(eingabe)
    with lock:
        platten = laden()
        p = finden(platten, pid)
        if "titel" in aenderung and not aenderung["titel"]:
            raise ValueError("Titel darf nicht leer sein")
        if "preis" in aenderung and aenderung["preis"] != p.get("preis") and "preis_stand" not in aenderung:
            aenderung["preis_stand"] = date.today().isoformat() if aenderung["preis"] else ""
        p.update(aenderung)
        speichern(platten)
    return p


def platte_loeschen(pid):
    with lock:
        platten = laden()
        p = finden(platten, pid)
        platten.remove(p)
        if p.get("cover"):
            (b.COVER / p["cover"]).unlink(missing_ok=True)
        speichern(platten)


def cover_neu_suchen(pid):
    with lock:
        p = dict(finden(laden(), pid))
    satz = {"mbid": p.get("mbid")}
    if p.get("mbid"):
        try:
            satz = mb_release(p["mbid"])
        except (urllib.error.URLError, OSError, ValueError, LookupError):
            pass
    if not cover_mit_ersatz(p, cover_urls(satz)):
        raise LookupError("Kein Cover gefunden – lade eins hoch")
    with lock:
        platten = laden()
        finden(platten, pid)["cover"] = p["cover"]
        speichern(platten)
        return finden(platten, pid)


def cover_von_url(pid, url):
    url = str(url or "").strip()
    if not url.startswith("https://"):
        raise ValueError("Cover-Adresse muss mit https:// beginnen")
    with lock:
        p = dict(finden(laden(), pid))
    if not b.cover_suchen(p, [url]):
        raise LookupError("Unter dieser Adresse ist kein brauchbares Bild")
    with lock:
        platten = laden()
        finden(platten, pid)["cover"] = p["cover"]
        speichern(platten)
        return finden(platten, pid)


def cover_hochladen(pid, daten):
    with lock:
        platten = laden()
        p = finden(platten, pid)
        b.cover_speichern(p, daten)
        speichern(platten)
    return p


# ---------- HTTP (Panel) ----------

def http_get(h, p):
    if p.path in ("/platten", "/platten.html"):
        return h.antwort(200, typ="text/html; charset=utf-8", roh=SEITE.read_bytes())
    if p.path == "/api/platten":
        with lock:
            platten = laden()
        return h.antwort(200, {"platten": mit_schrank(platten), "gesamtwert": gesamtwert(platten)})
    m = re.fullmatch(r"/api/platten/(p\w+)/cover-vorschlaege", p.path)
    if m:
        with lock:
            platte = next((x for x in laden() if x["id"] == m.group(1)), None)
        if not platte:
            return h.fehler(404, "Platte nicht gefunden")
        return h.antwort(200, {"vorschlaege": cover_vorschlaege(platte)})
    if p.path == "/api/platten/suche":
        q = urllib.parse.parse_qs(p.query)
        try:
            treffer = mb_suche(*(q.get(k, [""])[0] for k in ("titel", "kuenstler", "barcode", "katalognummer")),
                               nur_vinyl=q.get("alle", [""])[0] != "1")
        except (urllib.error.URLError, OSError) as ex:
            return h.fehler(503, f"MusicBrainz gerade nicht erreichbar ({ex})")
        except ValueError as ex:
            return h.fehler(400, str(ex))
        return h.antwort(200, {"treffer": treffer})
    return h.fehler(404, "Nicht gefunden")


def http_schreiben(h, methode, pfad):
    try:
        if methode == "POST" and pfad == "/api/platten":
            platte, neu = platte_neu(h.koerper())
            return h.antwort(200, {"platte": platte, "neu": neu})
        m = re.fullmatch(r"/api/platten/(p\w+)(/cover|/cover-suchen|/cover-url)?", pfad)
        if not m:
            return h.fehler(404, "Nicht gefunden")
        pid, rest = m.groups()
        if methode == "PATCH" and not rest:
            return h.antwort(200, {"platte": platte_aendern(pid, h.koerper())})
        if methode == "DELETE" and not rest:
            platte_loeschen(pid)
            return h.antwort(200, {"ok": True})
        if methode == "PUT" and rest == "/cover":
            return h.antwort(200, {"platte": cover_hochladen(pid, h.koerper(roh=True))})
        if methode == "POST" and rest == "/cover-url":
            return h.antwort(200, {"platte": cover_von_url(pid, h.koerper().get("url"))})
        if methode == "POST" and rest == "/cover-suchen":
            return h.antwort(200, {"platte": cover_neu_suchen(pid)})
        return h.fehler(404, "Nicht gefunden")
    except KeyError as ex:
        return h.fehler(404, ex.args[0])
    except LookupError as ex:
        return h.fehler(404, str(ex))
    except ValueError as ex:
        return h.fehler(400, str(ex))
