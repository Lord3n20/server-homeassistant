"""Budget als Programm für macOS, Windows und Linux, ohne Home Assistant.

Derselbe Server wie im Add-on, aber nur auf 127.0.0.1 mit zufälligem Port und einem Sitzungs-Cookie, das nur
dieses Programm kennt (andere Webseiten im Browser kommen so nicht an die Daten). Ohne den Reiter Bank.
Claude kommt über Claude Desktop dran: das startet dieses Programm mit --mcp als MCP-Dienst (claude_mcp.py),
angemeldet wird unter Einstellungen → Claude. Das Fenster kommt von pywebview (macOS/Windows); fehlt es, öffnet sich der
Browser, und das Programm beendet sich, wenn das Panel ein paar Minuten nicht mehr gefragt hat.

Daten: macOS ~/Library/Application Support/Budget, Windows %APPDATA%\\Budget, Linux ~/.local/share/budget
(oder BUDGET_DATA). BUDGET_BROWSER=1 erzwingt den Browser.
"""
import http.cookies
import json
import os
import secrets
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path


def datenordner():
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Budget"
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home()) / "Budget"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "budget"


sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # buch.py & Co. liegen eine Ebene höher
os.environ.setdefault("BUDGET_DATA", str(datenordner()))
try:  # Zertifikate für die Kursabfrage, falls das gebündelte Python keine findet
    import certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
except ImportError:
    pass

import bank  # noqa: E402
import buch  # noqa: E402
import budget  # noqa: E402
import tresor  # noqa: E402

budget.DESIGN_STANDARD = "standard"  # eigene Farben nur auf Wunsch (Einstellungen → Darstellung)
import claude_mcp  # noqa: E402

KEKS = "budget_sitzung"
LEERLAUF = 300  # Sekunden ohne Anfrage, nach denen das Programm im Browser-Betrieb endet
INSTANZ = buch.DATA / "instanz.json"
SPERRE_NACH = 15 * 60  # Sekunden ohne Bedienung, nach denen der Server von sich aus sperrt (das Panel nach 10 Minuten)


def nach_entsperren():
    """Was beim Start auf die Daten wartet: alte Bankdaten aufräumen, fällige wiederkehrende Buchungen."""
    def arbeit():
        for f in (bank.aufraeumen, budget.faellige_buchen):
            try:
                f()
            except (buch.BuchFehler, OSError) as ex:
                print(f"Nach dem Entsperren: {ex}")
    threading.Thread(target=arbeit, daemon=True).start()


def tresor_anfrage(pfad, daten):
    """Einrichten, Entsperren, Sperren, Schlüssel zeigen. Liefert (Code, Antwort)."""
    if pfad == "/api/tresor/sperren":
        tresor.sperren()
        return 200, tresor.status(buch.DATA)
    if pfad == "/api/tresor/einrichten":
        if tresor.status(buch.DATA)["eingerichtet"]:
            return 400, {"fehler": "Die Verschlüsselung ist schon eingerichtet"}
        if tresor.touch_id("Budget-Daten verschlüsseln") is False:
            return 401, {"fehler": "Abgebrochen"}
        schluessel = tresor.neuer_schluessel()
        with buch.lock:
            tresor.schluesselbund_schreiben(schluessel)
            tresor.entsperren_mit(schluessel, buch.DATA)
            anzahl = tresor.alles_verschluesseln(buch.DATA)
        nach_entsperren()
        return 200, {"wiederherstellung": tresor.als_text(schluessel), "dateien": anzahl}
    if pfad == "/api/tresor/entsperren":
        text = str(daten.get("wiederherstellung") or "").strip()
        if text:
            schluessel = tresor.aus_text(text)
            tresor.entsperren_mit(schluessel, buch.DATA)
            if tresor.schluesselbund_lesen() != schluessel:
                tresor.schluesselbund_schreiben(schluessel)
        else:
            schluessel = tresor.schluesselbund_lesen()
            if schluessel is None:
                return 400, {"fehler": "Kein Schlüssel im Schlüsselbund. Bitte den Wiederherstellungsschlüssel eingeben."}
            if tresor.touch_id("Budget entsperren") is False:
                return 401, {"fehler": "Abgebrochen"}
            tresor.entsperren_mit(schluessel, buch.DATA)
        with buch.lock:
            tresor.alles_verschluesseln(buch.DATA)  # z. B. ein eingespieltes Backup im Klartext
        nach_entsperren()
        return 200, tresor.status(buch.DATA)
    if pfad == "/api/tresor/schluessel":
        if tresor.gesperrt():
            raise tresor.Gesperrt()
        if tresor.touch_id("Wiederherstellungsschlüssel anzeigen") is False:
            return 401, {"fehler": "Abgebrochen"}
        return 200, {"wiederherstellung": tresor.als_text(tresor._schluessel)}
    return None


class DesktopHandler(budget.Handler):
    token = ""
    browser = False
    zuletzt = time.monotonic()
    bedient = time.monotonic()  # letzte Anfrage, die nach Bedienung aussieht (für die Auto-Sperre)

    def keks_passt(self):
        try:
            keks = http.cookies.SimpleCookie(self.headers.get("Cookie") or "")
        except http.cookies.CookieError:
            return False
        return KEKS in keks and secrets.compare_digest(keks[KEKS].value.encode(), self.token.encode())

    def erlaubt(self):
        DesktopHandler.zuletzt = jetzt = time.monotonic()
        if self.client_address[0] in ("127.0.0.1", "::1") and self.keks_passt():
            pfad = urllib.parse.urlsplit(self.path).path
            if pfad not in ("/api/puls", "/api/tresor", "/"):
                if not tresor.gesperrt() and jetzt - DesktopHandler.bedient > SPERRE_NACH:
                    tresor.sperren()
                DesktopHandler.bedient = jetzt
            return True
        self.fehler(403, "Bitte Budget neu öffnen")
        return False

    def do_GET(self):
        teile = urllib.parse.urlsplit(self.path)
        if teile.path != "/start":
            return super().do_GET()
        t = urllib.parse.parse_qs(teile.query).get("t", [""])[0]
        if self.client_address[0] not in ("127.0.0.1", "::1") or not secrets.compare_digest(t.encode(), self.token.encode()):
            return self.fehler(403, "Bitte Budget neu öffnen")
        self.send_response(302)
        self.send_header("Location", "/")
        self.send_header("Set-Cookie", f"{KEKS}={self.token}; Path=/; HttpOnly; SameSite=Strict")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def lesen(self):
        pfad = urllib.parse.urlsplit(self.path).path
        if pfad == "/api/puls":
            return self.antwort(200, {"ok": True})
        if pfad == "/api/claude":
            return self.antwort(200, claude_mcp.status())
        if pfad == "/api/tresor":
            return self.antwort(200, {**tresor.status(buch.DATA), "sperre_minuten": 10})
        return super().lesen()

    def anlegen(self):
        pfad = urllib.parse.urlsplit(self.path).path
        if pfad == "/api/claude/anmelden":
            return self.antwort(200, claude_mcp.anmelden())
        if pfad == "/api/claude/abmelden":
            return self.antwort(200, claude_mcp.abmelden())
        if pfad.startswith("/api/tresor/"):
            roh = self.koerper()
            ergebnis = tresor_anfrage(pfad, json.loads(roh) if roh.strip() else {})
            if ergebnis:
                return self.antwort(*ergebnis)
        return super().anlegen()

    def panel(self):
        text = budget.mit_design(budget.PANEL.read_text(encoding="utf-8"))
        text = text.replace("Sie bleibt auf diesem Server, Claude bekommt nur Ausgaben zu sehen.",
                            "Sie bleibt auf diesem Rechner.")
        text = text.replace('<div data-seite="einstellungen">', '<div data-seite="einstellungen">' + CLAUDE_KARTE, 1)
        text = text.replace("</body>", CLAUDE_SKRIPT + "\n" + TRESOR_HTML + TRESOR_SKRIPT + "\n</body>", 1)
        text = text.replace('<div data-seite="einstellungen">', '<div data-seite="einstellungen">' + TRESOR_KARTE, 1)
        # BUDGET_DESKTOP: Panel weiß, dass es in der Desktop-App läuft (u. a. Reiter ausblenden, siehe panel.html).
        zusatz = "<script>window.BUDGET_DESKTOP = true;</script><style>#bankReiter { display: none; } #clJson { white-space: pre-wrap; word-break: break-all; font-size: 0.8rem; }"
        zusatz += " #clAnweisung { width: 100%; min-height: 7em; font: inherit; }" + TRESOR_STIL + "</style>"
        if self.browser:
            zusatz += '<script>setInterval(() => fetch("api/puls").catch(() => {}), 30000);</script>'
        return text.replace("</head>", zusatz + "\n</head>", 1).encode()


PROJEKT_ANWEISUNG = (
    "Kassenbons: Lies jeden Bon (Datum, Händler, Positionen, Summe, wie bezahlt). Hast du die Budget-Werkzeuge "
    "(Claude Desktop am Rechner), ordne die Kategorien zu, leg einen Vorschlag an und buche nach meinem OK. Hast du "
    "sie nicht (Handy, Web), schreib den Bon kurz als Liste und vermerke „noch nicht eingetragen“. Sage ich später am "
    "Rechner „eintragen“, trägst du alle Bons aus diesem Chat ein, die noch nicht eingetragen sind; meldet ein "
    "Vorschlag ein mögliches Duplikat, frag nach.")

CLAUDE_KARTE = f"""
      <section class="card" id="claudeKarte">
        <h2>Claude</h2>
        <p class="gedaempft" id="clStatus"></p>
        <p class="gedaempft" id="clWarn"></p>
        <div><button class="primaer" id="clAn">Mit Claude Desktop verbinden</button> <button id="clAb" hidden>Abmelden</button></div>
        <details style="margin-top:10px"><summary>Kassenbons vom Handy</summary>
          <p class="gedaempft">Claude auf dem Handy kommt nicht an Budget. Leg in Claude ein Projekt „Budget“ an, gib ihm diese
          Anweisung und lad die Bons dort im Chat hoch. Am Rechner denselben Chat in Claude Desktop öffnen und „eintragen“ schreiben.</p>
          <textarea id="clAnweisung" readonly>{PROJEKT_ANWEISUNG}</textarea></details>
        <details id="clJsonBox" hidden><summary>Für andere MCP-Programme</summary><pre id="clJson"></pre></details>
      </section>"""

CLAUDE_SKRIPT = """<script>
const claudeLaden = sicher(async () => {
  const s = await api("api/claude");
  $("#clStatus").textContent = s.angemeldet
    ? `Verbunden seit ${s.seit}${s.zuletzt ? `, zuletzt benutzt ${s.zuletzt}` : ""}. Fehlt Budget in Claude Desktop, Claude Desktop einmal ganz beenden und neu öffnen.`
    : "Nicht verbunden. Claude sieht danach nur Ausgaben, Kategorien und Kontonamen, keine Salden und keine Einnahmen. Gebucht wird erst nach deinem OK.";
  $("#clAn").textContent = s.angemeldet ? "Neu verbinden" : "Mit Claude Desktop verbinden";
  $("#clAb").hidden = !s.angemeldet;
  $("#clWarn").textContent = s.warnung || "";
  $("#clJsonBox").hidden = !s.eintrag;
  $("#clJson").textContent = s.eintrag ? JSON.stringify(s.eintrag, null, 2) : "";
});
$("#clAn").onclick = sicher(async () => {
  await api("api/claude/anmelden", json("POST", {}));
  toast("Verbunden. Claude Desktop jetzt ganz beenden und neu öffnen.");
  await claudeLaden();
});
$("#clAb").onclick = sicher(async () => {
  await api("api/claude/abmelden", json("POST", {}));
  toast("Abgemeldet");
  await claudeLaden();
});
claudeLaden();
</script>"""


TRESOR_STIL = """
  #tresor { position: fixed; inset: 0; z-index: 20; background: var(--bg); display: grid; place-items: center; padding: 16px; }
  #tresor .card { max-width: 520px; width: 100%; }
  #tresor .schluessel { font: 600 1.05rem ui-monospace, SFMono-Regular, Menlo, monospace; letter-spacing: 0.03em; padding: 12px;
    background: var(--feld); border-radius: 8px; word-break: break-all; user-select: all; margin: 10px 0; }
  #trSperren { margin-left: auto; }
"""

TRESOR_HTML = """
<div id="tresor" hidden role="dialog" aria-modal="true" aria-labelledby="trTitel">
  <section class="card">
    <h2 id="trTitel">Budget ist gesperrt</h2>
    <p class="gedaempft" id="trText"></p>
    <div id="trStart">
      <div class="aktionen"><button class="primaer" id="trTouch">Mit Touch ID entsperren</button></div>
      <details id="trWieder" style="margin-top:14px"><summary class="gedaempft" style="cursor:pointer">Mit Wiederherstellungsschlüssel öffnen</summary>
        <form id="trForm" class="aktionen"><input id="trSchluessel" autocomplete="off" spellcheck="false" placeholder="XXXX-XXXX-…" aria-label="Wiederherstellungsschlüssel">
        <button>Öffnen</button></form></details>
    </div>
    <div id="trNeu" hidden>
      <p>Das ist dein <b>Wiederherstellungsschlüssel</b>. Speichere ihn jetzt sicher, z. B. im Passwortmanager oder ausgedruckt.
      Ohne ihn sind die Daten verloren, falls der Schlüsselbund auf diesem Mac verloren geht (neuer Mac ohne Übernahme, Neuinstallation).</p>
      <div class="schluessel" id="trSchluesselNeu"></div>
      <div class="aktionen"><button id="trKopieren">Kopieren</button><button class="primaer" id="trWeiter">Gespeichert, weiter</button></div>
    </div>
  </section>
</div>"""

TRESOR_KARTE = """
      <section class="card" id="tresorKarte" hidden>
        <h2>Verschlüsselung</h2>
        <p class="gedaempft">Alle Daten liegen verschlüsselt auf dem Mac (AES-256). Der Schlüssel steckt im Schlüsselbund und wird mit
        Touch ID oder dem Mac-Passwort freigegeben. Nach 10 Minuten ohne Bedienung sperrt sich Budget. „Buch herunterladen“ liefert
        die GnuCash-Datei unverschlüsselt, zum Öffnen in GnuCash.</p>
        <div class="aktionen"><button id="trZeigen">Wiederherstellungsschlüssel anzeigen</button><button id="trJetzt">Jetzt sperren</button></div>
        <div class="schluessel" id="trSchluesselKarte" hidden></div>
      </section>"""

TRESOR_SKRIPT = """<script>
let trStatus = null, trRuhe = Date.now();
const trPost = async (pfad, body = {}) => {
  const r = await fetch(pfad, json("POST", body));
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.fehler || `Fehler ${r.status}`);
  return d;
};
async function tresorPruefen() {
  trStatus = await (await fetch("api/tresor")).json();
  $("#tresorKarte").hidden = !trStatus.aktiv;
  if (!trStatus.aktiv || !trStatus.gesperrt) { $("#tresor").hidden = true; return; }
  const neu = !trStatus.eingerichtet;
  $("#trTitel").textContent = neu ? "Daten verschlüsseln" : "Budget ist gesperrt";
  $("#trText").textContent = neu
    ? "Budget verschlüsselt jetzt alle Daten auf diesem Mac. Der Schlüssel kommt in deinen Schlüsselbund und wird mit Touch ID oder deinem Mac-Passwort freigegeben. Danach bekommst du einmal einen Wiederherstellungsschlüssel."
    : trStatus.im_schluesselbund ? "Entsperre mit Touch ID oder deinem Mac-Passwort." : "Im Schlüsselbund dieses Macs ist kein Schlüssel. Gib den Wiederherstellungsschlüssel ein.";
  $("#trTouch").textContent = neu ? "Mit Touch ID verschlüsseln" : "Mit Touch ID entsperren";
  $("#trTouch").hidden = !neu && !trStatus.im_schluesselbund;
  $("#trWieder").hidden = neu;
  $("#trWieder").open = !neu && !trStatus.im_schluesselbund;
  $("#trStart").hidden = false; $("#trNeu").hidden = true;
  $("#tresor").hidden = false;
  $("#trTouch").focus();
}
addEventListener("budget-gesperrt", () => tresorPruefen());
$("#trTouch").onclick = sicher(async () => {
  if (!trStatus.eingerichtet) {
    const d = await trPost("api/tresor/einrichten");
    $("#trSchluesselNeu").textContent = d.wiederherstellung;
    $("#trStart").hidden = true; $("#trNeu").hidden = false;
    $("#trTitel").textContent = "Verschlüsselt";
    $("#trText").textContent = d.dateien === 1 ? "1 Datei ist jetzt verschlüsselt." : `${d.dateien} Dateien sind jetzt verschlüsselt.`;
    return;
  }
  await trPost("api/tresor/entsperren");
  location.reload();
});
$("#trForm").onsubmit = sicher(async (e) => {
  e.preventDefault();
  await trPost("api/tresor/entsperren", { wiederherstellung: $("#trSchluessel").value });
  location.reload();
});
$("#trKopieren").onclick = () => navigator.clipboard.writeText($("#trSchluesselNeu").textContent).then(() => toast("Kopiert"));
$("#trWeiter").onclick = () => location.reload();
$("#trZeigen").onclick = sicher(async () => {
  const d = await trPost("api/tresor/schluessel");
  $("#trSchluesselKarte").textContent = d.wiederherstellung; $("#trSchluesselKarte").hidden = false;
});
const trSperren = sicher(async () => { await trPost("api/tresor/sperren"); await tresorPruefen(); });
$("#trJetzt").onclick = trSperren;
// Sperren-Knopf in der Reiterleiste und Auto-Sperre nach 10 Minuten ohne Bedienung.
$("nav.reiter").insertAdjacentHTML("beforeend", '<button type="button" id="trSperren" title="Budget sperren">🔒 Sperren</button>');
$("#trSperren").onclick = trSperren;
["pointermove", "pointerdown", "keydown", "wheel"].forEach((ev) => addEventListener(ev, () => { trRuhe = Date.now(); }, { passive: true }));
setInterval(() => {
  if (trStatus && trStatus.aktiv && $("#tresor").hidden && Date.now() - trRuhe > (trStatus.sperre_minuten || 10) * 60000) trSperren();
}, 20000);
tresorPruefen();
</script>"""


def app_entsperrt():
    """Für den MCP-Dienst: ob das laufende Budget entsperrt ist (sonst bleibt auch Claude draußen)."""
    try:
        info = json.loads(INSTANZ.read_text())
        req = urllib.request.Request(f"http://127.0.0.1:{int(info['port'])}/api/tresor",
                                     headers={"Cookie": f"{KEKS}={info['token']}"})
        with urllib.request.urlopen(req, timeout=3) as r:
            return not json.loads(r.read()).get("gesperrt", True)
    except (OSError, ValueError, KeyError):
        return False


def mcp_vorab():
    """Vor jedem Claude-Werkzeug: Schlüssel holen, wenn Budget offen und entsperrt ist; sonst ein Hinweis."""
    if not tresor.aktiv:
        return None
    if not app_entsperrt():
        tresor.sperren()
        return ("Budget ist gesperrt oder nicht geöffnet. Der Nutzer muss das Budget-Programm öffnen und mit Touch ID "
                "entsperren; danach den Aufruf wiederholen.")
    if tresor.gesperrt():
        schluessel = tresor.schluesselbund_lesen()
        if schluessel is None:
            return "Budget findet seinen Schlüssel nicht im Schlüsselbund."
        tresor.entsperren_mit(schluessel, buch.DATA)
    return None


def laufende_instanz():
    """Adresse eines schon laufenden Budget mit denselben Daten, sonst None."""
    try:
        info = json.loads(INSTANZ.read_text())
        basis = f"http://127.0.0.1:{int(info['port'])}"
        req = urllib.request.Request(basis + "/api/status", headers={"Cookie": f"{KEKS}={info['token']}"})
        with urllib.request.urlopen(req, timeout=2) as r:
            if r.status == 200:
                return f"{basis}/start?t={info['token']}"
    except (OSError, ValueError, KeyError):
        pass
    return None


def browser_oeffnen(url):
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
        # PyInstaller biegt die Bibliothekspfade um; der Browser soll die des Systems nehmen.
        alt = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        os.environ.pop("LD_LIBRARY_PATH", None)
        if alt:
            os.environ["LD_LIBRARY_PATH"] = alt
    if not webbrowser.open(url):
        print(f"Budget läuft unter {url}")


def beenden(code=0):
    with buch.lock:  # nicht mitten im Schreiben aufhören
        INSTANZ.unlink(missing_ok=True)
        os._exit(code)


def fenster(url):
    """True, wenn ein eigenes Fenster lief (und geschlossen wurde)."""
    if os.environ.get("BUDGET_BROWSER"):
        return False
    try:
        import webview
    except ImportError:
        return False
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        # Hintergrund wie die Seite, damit beim Start nichts weiß aufblitzt (gesperrt: dunkel, die Vorgabe).
        grund = "#f4f5f7" if budget.design()["modus"] == "hell" else "#0a0a0b"
        webview.create_window("Budget", url, width=1500, height=920, min_size=(380, 500), maximized=True,
                              background_color=grund)
        webview.start()
        return True
    except Exception as ex:  # z. B. fehlende WebView2-Laufzeit unter Windows
        print(f"Kein Fenster möglich ({ex}), nehme den Browser")
        return False


def main():
    buch.DATA.mkdir(parents=True, exist_ok=True)
    tresor.aktiv = sys.platform == "darwin" and os.environ.get("BUDGET_TRESOR", "1") != "0"
    claude_mcp.vorab = mcp_vorab
    if "--mcp" in sys.argv:
        i = sys.argv.index("--schluessel") + 1 if "--schluessel" in sys.argv else 0
        return claude_mcp.dienst(sys.argv[i] if 0 < i < len(sys.argv) else "")
    schon = laufende_instanz()
    if schon:
        browser_oeffnen(schon)
        return
    DesktopHandler.token = secrets.token_urlsafe(32)
    server = ThreadingHTTPServer(("127.0.0.1", 0), DesktopHandler)
    port = server.server_address[1]
    budget.json_speichern(INSTANZ, {"port": port, "token": DesktopHandler.token, "pid": os.getpid()})
    threading.Thread(target=budget.faellige_schleife, daemon=True).start()
    if not tresor.aktiv:
        bank.aufraeumen()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/start?t={DesktopHandler.token}"
    if fenster(url):
        beenden()
    DesktopHandler.browser = True
    DesktopHandler.zuletzt = time.monotonic()
    browser_oeffnen(url)
    try:
        while time.monotonic() - DesktopHandler.zuletzt < LEERLAUF:
            time.sleep(10)
    except KeyboardInterrupt:
        pass
    beenden()


if __name__ == "__main__":
    main()
