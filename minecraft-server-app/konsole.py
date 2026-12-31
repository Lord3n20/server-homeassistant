#!/usr/bin/env python3
"""Minecraft console as a Home Assistant sidebar panel (Ingress).

Shows logs/latest.log live and sends commands with rcon-cli. Only answers
requests coming through Home Assistant's Ingress proxy, so the panel is as
protected as Home Assistant itself (admins only, see panel_admin).
Every minute it reports the number of players online to Home Assistant as
sensor.minecraft_spieler. Once per world it starts Chunky pre-generation
(option pregen_radius), so Voxy Server Side has far terrain to send.
Between 2 and 8 o'clock the local AI (app colibri) may ask for a pause (POST /pause from the app network):
players get a countdown, the server stops, and starts again when the AI is done (8 o'clock at the latest).
"""
import glob
import gzip
import ipaddress
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8099
INGRESS_IP = "172.30.32.2"
LOG = "/data/logs/latest.log"
FIRST_BYTES = 96 * 1024
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|§[0-9a-fk-or]")
# Every rcon-cli call (also our own) logs two of these lines.
NOISE = re.compile(r"\[RCON (Listener|Client)[^\]]*\]: Thread RCON Client")


def read_log(pos):
    """New log text from byte `pos` on (-1: the last part); restarts when the log was rotated."""
    try:
        size = os.path.getsize(LOG)
    except OSError:
        return {"pos": 0, "text": "", "reset": True}
    reset = pos < 0 or pos > size
    start = max(0, size - FIRST_BYTES) if pos < 0 else (0 if pos > size else pos)
    with open(LOG, "rb") as f:
        f.seek(start)
        data = f.read(size - start)
    if start and reset:
        data = data.split(b"\n", 1)[-1]  # begin at a whole line
    end = start + len(data)
    if data and not data.endswith(b"\n"):  # leave a half-written line for the next poll
        cut = data.rfind(b"\n") + 1
        end -= len(data) - cut
        data = data[:cut]
    lines = [ln for ln in ANSI.sub("", data.decode("utf-8", "replace")).splitlines() if not NOISE.search(ln)]
    return {"pos": end, "text": "\n".join(lines), "reset": reset}


def run_command(cmd):
    try:
        r = subprocess.run(["rcon-cli", cmd], capture_output=True, text=True, timeout=30, cwd="/data")
    except subprocess.TimeoutExpired:
        return False, "Keine Antwort vom Server (Zeitlimit)."
    except OSError as e:
        return False, f"rcon-cli nicht startbar: {e}"
    out = ANSI.sub("", (r.stdout or "") + (r.stderr or "")).strip()
    if r.returncode != 0:
        return False, out or "Server nicht erreichbar – läuft er noch oder startet gerade?"
    return True, out


SENSOR_URL = "http://supervisor/core/api/states/sensor.minecraft_spieler"


def varint(n):
    out = b""
    while True:
        n, b = n >> 7, n & 127
        out += bytes([b | 128 if n else b])
        if not n:
            return out


def status_ping():
    """(online, max) from the server list ping, or None. Unlike RCON it leaves no lines in the server log."""
    port = int(os.environ.get("SERVER_PORT") or 25565)

    def read_varint(f):
        n = shift = 0
        while True:
            b = f.read(1)
            if not b or shift > 28:
                raise ValueError("Verbindung beendet")
            n |= (b[0] & 127) << shift
            shift += 7
            if not b[0] & 128:
                return n

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s, s.makefile("rb") as f:
            host = b"localhost"
            hello = b"\0" + varint(0) + varint(len(host)) + host + struct.pack(">H", port) + varint(1)
            s.sendall(varint(len(hello)) + hello + b"\x01\x00")
            read_varint(f)  # packet length
            if read_varint(f) != 0:
                return None
            data = json.loads(f.read(read_varint(f)))["players"]
            return int(data["online"]), int(data["max"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def players_now():
    """(online, max): by status ping, by RCON if the ping is switched off (enable_status) or fails."""
    count = status_ping()
    if count is None:
        ok, out = run_command("list")
        m = re.search(r"There are (\d+) of a max of (\d+)", out) if ok else None
        count = (int(m.group(1)), int(m.group(2))) if m else None
    return count


def players_sensor():
    """Sends the player count to Home Assistant every minute; skips while the server is not reachable."""
    while True:
        count = players_now()
        if count:
            body = json.dumps({"state": count[0], "attributes": {
                "friendly_name": "Minecraft – Spieler online", "unit_of_measurement": "Spieler",
                "state_class": "measurement", "icon": "mdi:minecraft", "max_players": count[1],
                "notstart": os.path.exists("/tmp/notstart")}})
            try:
                req = urllib.request.Request(SENSOR_URL, body.encode(), method="POST", headers={
                    "Authorization": "Bearer " + os.environ["SUPERVISOR_TOKEN"],
                    "Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=10).close()
            except (OSError, KeyError) as e:
                print(f"Spielerzahl nicht gemeldet: {e}", flush=True)
        time.sleep(60)


def spawn_claim(welt):
    """Once per world and size: Flan admin claim over the spawn protection area (corners from spawnschutz.py)."""
    try:
        x1, z1, x2, z2 = open(f"{welt}/datapacks/spawnschutz/claim.txt").read().split()
    except OSError:
        return
    marker = f"{welt}/.flan-claim-{x1}-{z1}-{x2}-{z2}"
    if os.path.exists(marker):
        return
    run_command(f"forceload add {x1} {z1} {x2} {z2}")
    for _ in range(12):  # the corners must be loaded; forced chunks load over the next ticks
        time.sleep(5)
        ok, out = run_command(f"flan add {x1} -64 {z1} {x2} 319 {z2} minecraft:overworld +Admin")
        if "not loaded" not in out.lower():
            break
    run_command("forceload remove all")
    print(f"[spawnschutz] Flan-Claim: {out.strip()}", flush=True)
    if ok and out.strip() and not any(w in out.lower() for w in ("fail", "couldn")):
        open(marker, "w").close()


def weltgrenze(welt):
    """Once per world and size: world border (option weltgrenze = edge length) centred on the spawn from level.dat."""
    seite = int(os.environ.get("WELTGRENZE") or 0)
    marker = f"{welt}/.weltgrenze-{seite}"
    if seite <= 0 or os.path.exists(marker):
        return
    try:
        b = gzip.decompress(open(f"{welt}/level.dat", "rb").read())
        i = b.find(b"\x0b\x00\x03pos")
        x, _, z = struct.unpack(">iii", b[i + 10:i + 22])
    except (OSError, struct.error):
        return
    ok1, out1 = run_command(f"worldborder center {x} {z}")
    ok2, out2 = run_command(f"worldborder set {seite}")
    print(f"[weltgrenze] {out1.strip()} / {out2.strip()}", flush=True)
    if ok1 and ok2:
        open(marker, "w").close()


GUT = "/data/.mods-gut"


def mods_sichern():
    """The server is up: remember its mods and Fabric launcher for an emergency start (run.sh)."""
    open("/tmp/bereit", "w").close()
    if os.path.exists("/tmp/notstart"):
        return
    version = os.environ.get("VERSION", "")
    neu = GUT + ".neu"
    try:
        launcher = max(glob.glob(f"/data/fabric-server-mc.{glob.escape(version)}-*.jar"), key=os.path.getmtime)
        shutil.rmtree(neu, ignore_errors=True)
        os.makedirs(f"{neu}/mods")
        for jar in glob.glob("/data/mods/*.jar"):
            shutil.copy2(jar, f"{neu}/mods/")
        for name, text in (("version", version), ("launcher", launcher)):
            with open(f"{neu}/{name}", "w") as f:
                f.write(text)
        owner = os.stat("/data")
        for ordner, _, dateien in os.walk(neu):
            for pfad in [ordner] + [os.path.join(ordner, d) for d in dateien]:
                os.chown(pfad, owner.st_uid, owner.st_gid)
        shutil.rmtree(GUT, ignore_errors=True)
        os.rename(neu, GUT)
        print("[notstart] Mods dieses Starts als funktionierend gemerkt", flush=True)
    except (OSError, ValueError) as e:
        print(f"[notstart] Mods nicht gesichert: {e}", flush=True)


def pregen():
    """Waits for the server, then continues an interrupted Chunky run or starts the first one for this world."""
    radius = int(os.environ.get("PREGEN_RADIUS") or 0)
    marker = f"/data/.pregen-{os.environ.get('LEVEL', 'world')}"
    while not run_command("list")[0]:
        time.sleep(15)
    mods_sichern()
    # Spawn protection again now that the server runs: a new world has level.dat (spawn point) only now,
    # and Flan has written its config on the first start. Then load both.
    welt = f"/data/{os.environ.get('LEVEL', 'world')}"
    subprocess.run(["python3", "/spawnschutz.py", welt, os.environ.get("SPAWNSCHUTZ") or "0"])
    run_command("reload")
    run_command("flan reload")
    spawn_claim(welt)
    weltgrenze(welt)
    if os.path.exists(marker):
        run_command("chunky continue")
    elif radius > 0:
        for cmd in ("chunky world minecraft:overworld", "chunky shape square", "chunky spawn",
                    f"chunky radius {radius}", "chunky start"):
            run_command(cmd)
        open(marker, "w").close()


APP_NET = ipaddress.ip_network("172.30.32.0/23")
COLIBRI = "http://91c9b2fc-colibri:8100/status"
PAUSE_FILE = "/tmp/pause"
PAUSE_HOURS = range(2, 8)
pause_lock = threading.Lock()


def players():
    count = players_now()
    return count[0] if count else None


def countdown_seconds():
    n = players()
    return None if n is None else (300 if n else 0)


def colibri_engine():
    try:
        with urllib.request.urlopen(COLIBRI, timeout=10) as r:
            return json.load(r).get("engine", "")
    except (OSError, ValueError):
        return ""


def pause(seconds):
    """Countdown for players, stop, wait until colibri is done (or 8 o'clock), then let run.sh start the server again."""
    try:
        steps = [(300, "5 Minuten"), (60, "1 Minute"), (10, "10 Sekunden")]
        left = seconds
        for at, text in steps:
            if left >= at:
                time.sleep(left - at)
                left = at
                run_command(f"say Der Server macht gleich eine Pause für die lokale KI (bis spätestens 8 Uhr) – in {text}.")
        time.sleep(left)
        open(PAUSE_FILE, "w").close()
        run_command("stop")
        start, seen = time.time(), False
        while True:
            time.sleep(30)
            engine = colibri_engine()
            seen = seen or engine in ("startet", "läuft")
            if time.localtime().tm_hour not in PAUSE_HOURS:
                break
            if seen and engine not in ("startet", "läuft"):
                break
            if not seen and time.time() - start > 20 * 60:
                break
    finally:
        try:
            os.remove(PAUSE_FILE)
        except OSError:
            pass
        pause_lock.release()
    threading.Thread(target=pregen, daemon=True).start()


def request_pause():
    """Answer to POST /pause: seconds until the server stops, or a reason why not."""
    if time.localtime().tm_hour not in PAUSE_HOURS:
        return 409, {"ok": False, "text": "Pause nur zwischen 2 und 8 Uhr"}
    if not pause_lock.acquire(blocking=False):
        return 409, {"ok": False, "text": "Pause läuft schon"}
    seconds = countdown_seconds()
    if seconds is None:
        pause_lock.release()
        return 409, {"ok": False, "text": "Server läuft nicht"}
    threading.Thread(target=pause, args=(seconds,), daemon=True).start()
    return 200, {"ok": True, "sekunden": seconds}


PAGE = """<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Minecraft-Konsole</title>
<style>
:root{--bg:#f6f7f9;--panel:#ffffff;--text:#1d2329;--muted:#66707a;--line:#dde1e6;--accent:#2e7d32;
--warn:#a15c00;--err:#c62828;--cmd:#1565c0;--term:#fbfcfd}
@media (prefers-color-scheme:dark){:root{--bg:#111418;--panel:#1a1e23;--text:#e3e6ea;--muted:#8d96a0;
--line:#2b3138;--accent:#66bb6a;--warn:#ffb74d;--err:#ef5350;--cmd:#64b5f6;--term:#0d1013}}
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{background:var(--bg);color:var(--text);font:15px/1.4 system-ui,sans-serif;display:flex;flex-direction:column}
header{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line);background:var(--panel)}
h1{font-size:17px;margin:0 auto 0 0;font-weight:600}
button{font:inherit;font-size:14px;padding:6px 12px;border-radius:8px;border:1px solid var(--line);
background:var(--panel);color:var(--text);cursor:pointer}
button:hover{border-color:var(--accent)}
label{font-size:14px;color:var(--muted);display:flex;gap:6px;align-items:center}
#log{flex:1;overflow:auto;margin:0;padding:10px 16px;background:var(--term);
font:13px/1.45 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:pre-wrap;word-break:break-word}
#log .w{color:var(--warn)} #log .e{color:var(--err)}
#log .c{color:var(--cmd);font-weight:600;margin-top:6px}
#log .r{color:var(--text);border-left:3px solid var(--cmd);padding-left:8px;margin-bottom:6px}
#log .f{color:var(--err);border-left:3px solid var(--err);padding-left:8px;margin-bottom:6px}
form{display:flex;gap:8px;padding:10px 16px calc(10px + env(safe-area-inset-bottom));border-top:1px solid var(--line);background:var(--panel)}
#cmd{flex:1;min-width:0;font:14px ui-monospace,Menlo,Consolas,monospace;padding:8px 10px;border-radius:8px;
border:1px solid var(--line);background:var(--term);color:var(--text)}
#cmd:focus{outline:2px solid var(--accent);outline-offset:-1px}
#send{background:var(--accent);border-color:var(--accent);color:#fff}
#jump{position:fixed;right:24px;bottom:76px;display:none}
</style></head><body>
<header>
<h1>Minecraft-Konsole</h1>
<button data-cmd="list">Spieler</button>
<button data-cmd="tps">TPS</button>
<button data-cmd="chunky progress">Chunky</button>
<button data-cmd="save-all">Speichern</button>
<label><input type="checkbox" id="quiet" checked>Chunky-Meldungen ausblenden</label>
</header>
<div id="log"></div>
<button id="jump">↓ Neueste</button>
<form id="f" autocomplete="off">
<input id="cmd" placeholder="Befehl ohne /, z. B. say Hallo" autocapitalize="off" spellcheck="false">
<button id="send">Senden</button>
</form>
<script>
const log = document.getElementById("log"), cmd = document.getElementById("cmd"),
      quiet = document.getElementById("quiet"), jump = document.getElementById("jump");
let pos = -1, hist = [], hi = 0;
try { hist = JSON.parse(localStorage.getItem("mc-hist") || "[]"); quiet.checked = localStorage.getItem("mc-quiet") !== "0"; } catch (e) {}
hi = hist.length;
const atBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 40;
function add(text, cls) {
  const keep = atBottom(), d = document.createElement("div");
  d.textContent = text; if (cls) d.className = cls;
  log.appendChild(d);
  while (log.childElementCount > 4000) log.firstChild.remove();
  if (keep) log.scrollTop = log.scrollHeight;
}
function addLines(text) {
  for (const ln of text.split("\\n")) {
    if (!ln) continue;
    if (quiet.checked && /\\[Chunky\\] Task running/.test(ln)) continue;
    add(ln, /\\/(ERROR|FATAL)\\]|Exception/.test(ln) ? "e" : /\\/WARN\\]/.test(ln) ? "w" : "");
  }
}
// Server or app off: ask less often (every failed request ends up as an error in the proxy log)
let wait = 1500;
async function poll() {
  if (document.hidden) { setTimeout(poll, 1500); return; }
  try {
    const r = await fetch("log?pos=" + pos, {cache: "no-store"});
    const j = await r.json();
    if (j.reset && pos !== -1) add("— Log neu begonnen (Server-Neustart) —", "c");
    pos = j.pos; if (j.text) addLines(j.text);
    wait = 1500;
  } catch (e) { wait = Math.min(wait * 2, 60000); }
  setTimeout(poll, wait);
}
async function send(c) {
  c = c.trim().replace(/^\\//, ""); if (!c) return;
  if (hist[hist.length - 1] !== c) { hist.push(c); hist = hist.slice(-100); }
  hi = hist.length; try { localStorage.setItem("mc-hist", JSON.stringify(hist)); } catch (e) {}
  add("> " + c, "c"); log.scrollTop = log.scrollHeight;
  try {
    const r = await fetch("befehl", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({cmd: c})});
    const j = await r.json();
    add(j.text || "(keine Ausgabe)", j.ok ? "r" : "f");
  } catch (e) { add("Konsole nicht erreichbar: " + e, "f"); }
}
document.getElementById("f").onsubmit = e => { e.preventDefault(); send(cmd.value); cmd.value = ""; };
document.querySelectorAll("[data-cmd]").forEach(b => b.onclick = () => send(b.dataset.cmd));
cmd.onkeydown = e => {
  if (e.key === "ArrowUp" && hi > 0) { cmd.value = hist[--hi]; e.preventDefault(); }
  else if (e.key === "ArrowDown") { hi = Math.min(hist.length, hi + 1); cmd.value = hist[hi] || ""; e.preventDefault(); }
};
quiet.onchange = () => { try { localStorage.setItem("mc-quiet", quiet.checked ? "1" : "0"); } catch (e) {} };
log.onscroll = () => { jump.style.display = atBottom() ? "none" : "block"; };
jump.onclick = () => { log.scrollTop = log.scrollHeight; };
poll(); cmd.focus();
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = (json.dumps(body) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _allowed(self):
        if self.client_address[0] == INGRESS_IP:
            return True
        self._send(403, "nur über Home Assistant", "text/plain")
        return False

    def do_GET(self):  # noqa: N802
        if not self._allowed():
            return
        path, _, query = self.path.partition("?")
        if path.endswith("/log"):
            m = re.search(r"(?:^|&)pos=(-?\d+)", query)
            return self._send(200, read_log(int(m.group(1)) if m else -1))
        self._send(200, PAGE, "text/html")

    def do_POST(self):  # noqa: N802
        if self.path == "/pause":
            try:
                ok = ipaddress.ip_address(self.client_address[0]) in APP_NET
            except ValueError:
                ok = False
            if not ok:
                return self._send(403, {"ok": False, "text": "nur aus dem App-Netz"})
            code, body = request_pause()
            return self._send(code, body)
        if not self._allowed():
            return
        if not self.path.split("?")[0].endswith("/befehl"):
            return self._send(404, {"ok": False, "text": "unbekannt"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            c = str(json.loads(self.rfile.read(min(n, 4096)) or b"{}").get("cmd", "")).strip()
        except ValueError:
            c = ""
        if not c or "\n" in c:
            return self._send(400, {"ok": False, "text": "Kein gültiger Befehl."})
        ok, text = run_command(c)
        self._send(200, {"ok": ok, "text": text})


if __name__ == "__main__":
    threading.Thread(target=players_sensor, daemon=True).start()
    threading.Thread(target=pregen, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
