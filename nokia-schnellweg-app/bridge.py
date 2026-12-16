"""Nokia SchnellWeg bridge: public transport routing for old J2ME phones.

The phone cannot do modern TLS, so it talks plain HTTP to this app; every
request and answer is encrypted with ChaCha20 and authenticated with
HMAC-SHA256 (same protocol as nokia-signal, see README.md). This app asks
routing-core (SchnellWeg) inside the app network and turns the JSON into
short tab-separated text and small map pictures for the phone.
"""
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import socket
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

DATA = os.environ.get("DATA_DIR", "/data")
PORT = int(os.environ.get("PORT", "8080"))
MAX_BODY = 16 * 1024
MAX_SKEW = 600  # seconds a request timestamp may be off
TZ = ZoneInfo("Europe/Berlin")
STOPS_MAX_AGE = 6 * 3600
VERSION = "1.0.0"


def log(msg):
    print("[nokia-schnellweg] " + msg, flush=True)


def load_options():
    try:
        with open(os.path.join(DATA, "options.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


OPTS = load_options()
SERVER = (OPTS.get("server") or "http://91c9b2fc-routing-core:8090").rstrip("/")
USER = (OPTS.get("nutzer") or "").strip()


def load_key():
    """Key from the app options, otherwise a generated one kept in /data."""
    key = (OPTS.get("schluessel") or "").strip()
    if key:
        return key
    path = os.path.join(DATA, "key.txt")
    try:
        with open(path) as f:
            key = f.read().strip()
    except OSError:
        key = ""
    if not key:
        alphabet = "abcdefghijkmnpqrstuvwxyz23456789"
        key = "".join(secrets.choice(alphabet) for _ in range(24))
        with open(path, "w") as f:
            f.write(key)
    log("Schlüssel für das Handy: " + key)
    return key


KEY = load_key()


# --- protocol (identical to nokia-signal) -------------------------------------

def subkey(label):
    return hashlib.sha256((label + "\n" + KEY).encode("utf-8")).digest()


UP_ENC, UP_MAC = subkey("up-enc"), subkey("up-mac")
DOWN_ENC, DOWN_MAC = subkey("down-enc"), subkey("down-mac")


def chacha(key, nonce, data):
    c = Cipher(algorithms.ChaCha20(key, b"\0\0\0\0" + nonce), mode=None).encryptor()
    return c.update(data)


def seal(plain):
    nonce = os.urandom(12)
    ct = chacha(DOWN_ENC, nonce, plain)
    tag = hmac.new(DOWN_MAC, nonce + ct, hashlib.sha256).digest()[:16]
    return nonce + ct + tag


def unseal(frame):
    if len(frame) < 28:
        return None
    nonce, ct, tag = frame[:12], frame[12:-16], frame[-16:]
    good = hmac.new(UP_MAC, nonce + ct, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, good):
        return None
    return nonce, chacha(UP_ENC, nonce, ct)


_seen = {}
_seen_lock = threading.Lock()


def fresh_nonce(nonce):
    now = time.time()
    with _seen_lock:
        for n, t in list(_seen.items()):
            if now - t > 2 * MAX_SKEW:
                del _seen[n]
        if nonce in _seen:
            return False
        _seen[nonce] = now
        return True


# --- routing-core -------------------------------------------------------------

def base_url():
    """routing-core over IPv4: only addresses of the app network may name the user (NutzerVon)."""
    u = urllib.parse.urlsplit(SERVER)
    host = u.hostname
    try:
        host = socket.getaddrinfo(host, u.port or 80, socket.AF_INET)[0][4][0]
    except OSError:
        pass
    return "%s://%s%s%s" % (u.scheme, host, ":%d" % u.port if u.port else "", u.path)


def core(path, body=None, raw=False, timeout=30):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base_url() + path, data=data)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if USER:
        req.add_header("X-SchnellWeg-Nutzer", "CN=" + USER)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404 and raw:
            raise ValueError("Karte am Server noch nicht verfügbar")
        try:
            msg = json.loads(e.read()).get("error") or ""
        except ValueError:
            msg = ""
        raise ValueError("Server: %s" % (msg or e.code))
    except OSError as e:
        raise ValueError("Server nicht erreichbar (%s)" % getattr(e, "reason", e))
    return out if raw else json.loads(out)


def group(name):
    """Stop name without platform and direction: "Aachen Bushof H3" -> "Aachen Bushof"."""
    return re.sub(r"\s+(sw|lw|H\s?\d+[a-z]?)(\s*->.*)?$", "", (name or "").strip(), flags=re.I)


def shown(name):
    return re.sub(r"^Aachen\s+", "", re.sub(r"\s+(sw|lw)$", "", clean(name), flags=re.I))


class Stops:
    """All stops from /v1/stops: name search and positions of ride legs."""

    def __init__(self):
        self.lock = threading.Lock()
        self.loaded = 0
        self.pos = {}      # id -> (lat, lon)
        self.by_name = {}  # name -> [id, ...]

    def ensure(self):
        with self.lock:
            if self.pos and time.time() - self.loaded < STOPS_MAX_AGE:
                return
            d = core("/v1/stops", timeout=60)
            pos, by_name = {}, {}
            for s in d.get("stops") or []:
                pos[s[0]] = (s[2], s[3])
                by_name.setdefault(group(s[1]), []).append(s[0])
            self.pos, self.by_name, self.loaded = pos, by_name, time.time()
            log("%d Haltestellen geladen" % len(pos))

    def search(self, q, n=20):
        self.ensure()
        words = q.lower().split()
        if not words:
            return []
        hits = []
        for name in self.by_name:
            low = name.lower()
            if all(w in low for w in words):
                hits.append((0 if low.startswith(words[0]) or (", " + words[0]) in low else 1,
                             len(name), name))
        hits.sort()
        return [h[2] for h in hits[:n]]

    def near(self, lat, lon, radius=600, n=12):
        self.ensure()
        best = {}
        k = math.cos(math.radians(lat))
        for name, ids in self.by_name.items():
            for i in ids:
                a, b = self.pos[i]
                if abs(a - lat) > 0.01:
                    continue
                m = math.hypot((a - lat) * 111320, (b - lon) * 111320 * k)
                if m <= radius and m < best.get(name, 1e9):
                    best[name] = m
        return sorted(best.items(), key=lambda x: x[1])[:n]


stops = Stops()


# --- formatting ----------------------------------------------------------------

def clean(s):
    return (s or "").replace("\t", " ").replace("\n", " ").replace("\r", " ").strip()


def parse_t(s):
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(TZ)


def hm(t):
    return t.strftime("%H:%M") if t else ""


def mins(a, b):
    return int(round((a - b).total_seconds() / 60))


def short_head(h):
    return re.sub(r"\s+(sw|lw)\b.*$", "", clean(h), flags=re.I)


# --- polyline6 and map geometry ------------------------------------------------

def decode6(s):
    pts, i, lat, lon = [], 0, 0, 0
    while i < len(s):
        vals = []
        for _ in range(2):
            shift = res = 0
            while True:
                b = ord(s[i]) - 63
                i += 1
                res |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            vals.append(~(res >> 1) if res & 1 else res >> 1)
        lat += vals[0]
        lon += vals[1]
        pts.append((lat / 1e6, lon / 1e6))
    return pts


def encode6(pts):
    out, plat, plon = [], 0, 0
    for lat, lon in pts:
        a, b = int(round(lat * 1e6)), int(round(lon * 1e6))
        for v in (a - plat, b - plon):
            v = ~(v << 1) if v < 0 else v << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        plat, plon = a, b
    return "".join(out)


def thin(pts, limit=350):
    if len(pts) <= limit:
        return pts
    step = len(pts) / float(limit - 1)
    return [pts[int(i * step)] for i in range(limit - 1)] + [pts[-1]]


def merc(lat, lon):
    lat = max(-85.0, min(85.0, lat))
    x = (lon + 180.0) / 360.0
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2
    return x, y


def unmerc(x, y):
    lon = x * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y))))
    return lat, lon


def fit_zoom(pts, w, h):
    xs, ys = zip(*(merc(a, b) for a, b in pts))
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    dx, dy = max(max(xs) - min(xs), 1e-9), max(max(ys) - min(ys), 1e-9)
    z = math.floor(math.log2(min(w * 0.85 / (dx * 256), h * 0.85 / (dy * 256))))
    lat, lon = unmerc(cx, cy)
    return lat, lon, max(5, min(17, z))


# --- routes kept for "later", details and the map ---------------------------------

routes = OrderedDict()  # rid -> {"req": dict, "journeys": [...], "from": (lat,lon), "to": (lat,lon)}
routes_lock = threading.Lock()


def keep_route(entry):
    rid = secrets.token_hex(4)
    with routes_lock:
        routes[rid] = entry
        while len(routes) > 30:
            routes.popitem(last=False)
    return rid


def get_route(rid):
    with routes_lock:
        r = routes.get(rid)
    if r is None:
        raise ValueError("Verbindung abgelaufen, bitte neu suchen")
    return r


def journey_points(r, j):
    """Path of journey j: walking shapes, stops of the rides, start and end."""
    pts = [r["from"]]
    for leg in r["journeys"][j].get("legs") or []:
        if leg.get("shape"):
            pts.extend(decode6(leg["shape"]))
        elif leg.get("stops"):
            pts.extend(stops.pos[s] for s in leg["stops"] if s in stops.pos)
        else:
            for end in ("from", "to"):
                s = leg.get(end)
                if s and s.get("id") in stops.pos:
                    pts.append(stops.pos[s["id"]])
    pts.append(r["to"])
    return pts


def route_text(rid, d):
    lines = ["R\t%s\t%d" % (rid, 1 if d.get("rt") else 0)]
    for j in d["journeys"]:
        legs = j.get("legs") or []
        dep, arr = parse_t(j["dep"]), parse_t(j["arr"])
        arr_rt = parse_t(j.get("arr_rt"))
        rides = [l for l in legs if l.get("mode") == "ride"]
        late = mins(arr_rt, arr) if arr_rt else ""
        warn = []
        if j.get("risk") == "anschluss":
            warn.append("Anschluss gefährdet")
        if j.get("risk") == "ausfall":
            warn.append("Fahrt/Halt fällt aus")
        if any(l.get("fern") for l in rides):
            warn.append("Fernverkehr")
        first = ""
        if rides:
            f = rides[0]
            first = "ab %s %s" % (shown(f["from"]["name"]), hm(parse_t(f.get("dep_rt") or f["dep"])))
        lines.append("J\t%s\t%s\t%d\t%s\t%d\t%s\t%s\t%s" % (
            hm(dep), hm(arr_rt or arr), mins(arr_rt or arr, dep),
            " > ".join(clean(l.get("line")) for l in rides) or "zu Fuß",
            max(0, len(rides) - 1), late, first, ", ".join(warn)))
        for i, l in enumerate(legs):
            ldep = parse_t(l["dep"])
            ldep_rt = parse_t(l.get("dep_rt"))
            if l.get("mode") == "ride":
                larr = parse_t(l.get("arr_rt") or l["arr"])
                txt = "%s %s: %s bis %s, an %s" % (
                    clean(l.get("line")), ("> " + short_head(l.get("headsign"))) if l.get("headsign") else "",
                    shown(l["from"]["name"]), shown(l["to"]["name"]), hm(larr))
                late = mins(ldep_rt, ldep) if ldep_rt else None
                if late:
                    txt += " (%+d)" % late
                if l.get("canceled"):
                    txt += " FÄLLT AUS"
                if l.get("risk"):
                    txt += " Anschluss gefährdet"
                lines.append("S\t%s\tF\t%s" % (hm(ldep_rt or ldep), txt))
            else:
                to = shown(l["to"]["name"]) if l.get("to") else "Ziel"
                lines.append("S\t%s\tW\tzu Fuß %d min bis %s" % (
                    hm(ldep), max(1, mins(parse_t(l["arr"]), ldep)), to))
    return "\n".join(lines) + "\n"


def do_route(req, a_from, a_to):
    d = core("/v1/route", req, timeout=60)
    d["journeys"] = [j for j in d.get("journeys") or [] if j.get("legs")]
    if not d["journeys"]:
        raise ValueError("Keine Verbindung gefunden")
    rid = keep_route({"req": req, "journeys": d["journeys"], "from": a_from, "to": a_to})
    return route_text(rid, d)


def when(text, arrive):
    """'' = now, 'HH:MM' = next such time (today, or tomorrow if long past)."""
    now = datetime.now(TZ)
    if not text:
        return None
    h, m = text.split(":")
    t = now.replace(hour=int(h), minute=int(m), second=0, microsecond=0)
    if t < now - timedelta(hours=3):
        t += timedelta(days=1)
    return t


# --- commands --------------------------------------------------------------------

def num(s):
    return float(s.replace(",", "."))


def cmd_ping(f, p):
    return "SchnellWeg\t%s\n" % VERSION


def cmd_fav(f, p):
    if not USER:
        return ""
    d = core("/v1/favoriten")
    out = []
    for e in d.get("eintraege") or []:
        if "ordner" in e or e.get("lat") is None or e.get("lon") is None:
            continue
        out.append("%s\t%s\t%.6f\t%.6f" % (clean(e.get("name")), clean(e.get("detail")), e["lat"], e["lon"]))
    return "\n".join(out) + "\n" if out else ""


def cmd_suche(f, p):
    q = f[1].strip()
    if len(q) < 2:
        raise ValueError("Mindestens 2 Zeichen")
    d = core("/v1/search", {"q": q, "n": 12, "near": [50.75, 6.1]})
    return "".join("%s\t%s\t%.6f\t%.6f\n" % (clean(h.get("name")), clean(h.get("detail") or h.get("kind")),
                                             h["lat"], h["lon"]) for h in d.get("hits") or [])


def cmd_halte(f, p):
    names = stops.search(f[1])
    if not names:
        raise ValueError("Keine Haltestelle gefunden")
    return "".join(clean(n) + "\t\n" for n in names)


def cmd_nah(f, p):
    found = stops.near(num(f[1]), num(f[2]))
    if not found:
        raise ValueError("Keine Haltestelle in 600 m")
    return "".join("%s\t%d m\n" % (clean(n), m) for n, m in found)


def cmd_abf(f, p):
    name = f[1]
    stops.ensure()
    ids = stops.by_name.get(name)
    if not ids:
        raise ValueError("Haltestelle unbekannt")
    d = core("/v1/departures", {"stops": ids[:30], "n": 6})
    now = datetime.now(TZ)
    seen, rows = set(), []
    for sid in ids[:30]:
        for a in (d.get("departures") or {}).get(sid) or []:
            if a.get("trip_id") in seen:
                continue
            seen.add(a.get("trip_id"))
            plan = parse_t(a["dep"])
            real = parse_t(a.get("dep_rt"))
            rows.append((real or plan, plan, real, a))
    rows.sort(key=lambda r: r[0])
    out = ["%s\t%d" % (clean(name), 1 if d.get("rt") else 0)]
    for t, plan, real, a in rows[:20]:
        until = mins(t, now)
        if a.get("canceled"):
            state = "fällt aus"
        elif until < -1:
            state = "überfällig"
        elif until <= 0:
            state = "jetzt"
        else:
            state = "%d min" % until
        late = "" if real is None else str(mins(real, plan))
        out.append("%s\t%s\t%s\t%s\t%s" % (hm(plan), clean(a.get("line")), short_head(a.get("headsign")),
                                           late, state))
    return "\n".join(out) + "\n"


def cmd_route(f, p):
    a = (num(f[1]), num(f[2]))
    b = (num(f[3]), num(f[4]))
    req = {"from": {"lat": a[0], "lon": a[1]}, "to": {"lat": b[0], "lon": b[1]}}
    t = when(f[5] if len(f) > 5 else "", False)
    if t is not None:
        req["time"] = t.isoformat()
        req["ankunft"] = len(f) > 6 and f[6] == "1"
    return do_route(req, a, b)


def cmd_spaeter(f, p):
    r = get_route(f[1])
    req = dict(r["req"])
    req.pop("ankunft", None)
    last = max(parse_t(j["dep"]) for j in r["journeys"])
    req["time"] = (last + timedelta(minutes=1)).isoformat()
    return do_route(req, r["from"], r["to"])


def cmd_neu(f, p):
    """Same search again, for fresh real-time data."""
    r = get_route(f[1])
    return do_route(r["req"], r["from"], r["to"])


def cmd_karte(f, p):
    # karte w h lat lon z dx dy rid j mlat mlon
    f = f + [""] * (12 - len(f))
    w = max(64, min(240, int(f[1])))
    h = max(64, min(320, int(f[2])))
    line, marks = None, []
    if f[8]:
        stops.ensure()
        r = get_route(f[8])
        j = int(f[9] or 0)
        pts = journey_points(r, j)
        line = encode6(thin(pts))
        marks += [r["from"], r["to"]]
    if f[10]:
        marks.append((num(f[10]), num(f[11])))
    if f[3]:
        lat, lon, z = num(f[3]), num(f[4]), int(f[5])
    elif f[8]:
        lat, lon, z = fit_zoom(pts, w, h)
    elif marks:
        lat, lon, z = marks[-1][0], marks[-1][1], 15
    else:
        lat, lon, z = 50.7753, 6.0839, 13
    z = max(3, min(18, z))
    size = 256.0 * (1 << z)
    cx, cy = merc(lat, lon)
    cx += int(f[6] or 0) / size
    cy += int(f[7] or 0) / size
    lat, lon = unmerc(cx, cy)
    n, w_ = unmerc(cx - w / 2 / size, cy - h / 2 / size)
    s, e = unmerc(cx + w / 2 / size, cy + h / 2 / size)
    q = {"w": w, "h": h, "f": "jpg",
         "bbox": "%.6f,%.6f,%.6f,%.6f" % (s, w_, n, e)}
    if line:
        q["linie"] = line
    if marks:
        q["punkte"] = ";".join("%.6f,%.6f" % m for m in marks)
    img = core("/v1/karte/bild?" + urllib.parse.urlencode(q), raw=True)
    return ("%.6f\t%.6f\t%d\n" % (lat, lon, z)).encode("ascii") + img


COMMANDS = {
    "ping": cmd_ping, "fav": cmd_fav, "suche": cmd_suche, "halte": cmd_halte, "nah": cmd_nah,
    "abf": cmd_abf, "route": cmd_route, "spaeter": cmd_spaeter, "neu": cmd_neu, "karte": cmd_karte,
}


def dispatch(fields, payload):
    fn = COMMANDS.get(fields[0] if fields else "")
    if fn is None:
        raise ValueError("unbekannter Befehl")
    try:
        return fn(fields, payload)
    except (IndexError, KeyError, TypeError) as e:
        log("Fehler in %s: %r" % (fields[0], e))
        raise ValueError("defekte Anfrage")


# --- HTTP ---------------------------------------------------------------------------

_fails = {"n": 0, "t": 0.0}
_fails_lock = threading.Lock()


class PhoneHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def reply(self, code, body, ctype="application/octet-stream"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def plain(self, code, text):
        self.reply(code, text.encode("utf-8"), "text/plain; charset=utf-8")

    def do_GET(self):
        self.plain(200, "Nokia-SchnellWeg-Brücke läuft.\n")

    def do_POST(self):
        if urllib.parse.urlsplit(self.path).path != "/x":
            return self.plain(404, "ERR\tunbekannte Adresse")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            return self.plain(413, "ERR\tAnfrage zu groß")
        opened = unseal(self.rfile.read(n))
        if opened is None:
            with _fails_lock:
                if time.time() - _fails["t"] > 60:
                    _fails.update(n=0, t=time.time())
                _fails["n"] += 1
                slow = _fails["n"] > 5
            if slow:
                time.sleep(5)
            return self.plain(403, "ERR\tSchlüssel falsch")
        nonce, plain = opened
        try:
            (hlen,) = struct.unpack(">I", plain[:4])
            fields = plain[4:4 + hlen].decode("utf-8").split("\t")
            payload = plain[4 + hlen:]
            sent = int(fields.pop(0)) / 1000
        except (struct.error, ValueError, IndexError, UnicodeDecodeError):
            return self.reply(200, seal(b"ERR\tdefekte Anfrage\n"))
        if abs(time.time() - sent) > MAX_SKEW:
            return self.reply(200, seal(b"ERR\tZEIT\t%d\n" % int(time.time() * 1000)))
        if not fresh_nonce(nonce):
            return self.reply(200, seal(b"ERR\tdoppelte Anfrage\n"))
        if fields:
            log("Handy: " + fields[0])
        try:
            res = dispatch(fields, payload)
        except ValueError as e:
            return self.reply(200, seal(("ERR\t%s\n" % e).encode("utf-8")))
        except Exception as e:
            log("Fehler: %r" % e)
            return self.reply(200, seal(b"ERR\tinterner Fehler\n"))
        body = b"OK\n" + (res if isinstance(res, bytes) else res.encode("utf-8"))
        self.reply(200, seal(body))

    def log_message(self, fmt, *args):
        pass


def main():
    log("Server %s, Favoriten von %s" % (SERVER, USER or "-"))
    threading.Thread(target=lambda: _try(stops.ensure), daemon=True).start()
    log("Lausche auf Port %d" % PORT)
    try:
        ThreadingHTTPServer(("0.0.0.0", PORT), PhoneHandler).serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)


def _try(fn):
    try:
        fn()
    except Exception as e:
        log("Haltestellen später: %s" % e)


if __name__ == "__main__":
    main()
