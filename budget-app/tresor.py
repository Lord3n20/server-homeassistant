"""Verschlüsselte Daten im Desktop-Programm (macOS): AES-256-GCM, Schlüssel im Schlüsselbund.

Nur das Desktop-Programm schaltet das ein (`aktiv = True`); das Home-Assistant-Add-on bleibt wie bisher.
Jede Datei im Datenordner (Buch, alte Versionen, JSON-Dateien) liegt dann als
MAGIC + Nonce + Chiffretext auf der Platte, außer den wenigen Dateien in KLARTEXT, die schon vor dem
Entsperren lesbar sein müssen (laufende Instanz, Claude-Anmeldung). Den Schlüssel gibt es erst nach
Touch ID oder dem Mac-Passwort (LocalAuthentication) oder mit dem Wiederherstellungsschlüssel. Gesperrt
heißt: der Schlüssel ist nicht im Speicher, verschlüsselte Dateien lassen sich weder lesen noch schreiben.

Grenze: Wer als derselbe Benutzer Programme auf dem entsperrten Mac ausführt, kommt an den Schlüsselbund.
Geschützt sind Kopien der Dateien (Backups, Cloud-Ordner, ein kopierter Ordner) und das Programm selbst.
"""
import base64
import os
import subprocess
import sys
import threading
from pathlib import Path

MAGIC = b"BUDGETENC1\n"
KLARTEXT = {"instanz.json", "claude.json", ".sperre"}
DIENST = os.environ.get("BUDGET_SCHLUESSELBUND", "Budget")
KONTO = "Datenschluessel"
SECURITY = "/usr/bin/security"

aktiv = False
_schluessel = None
_lock = threading.Lock()


class Gesperrt(PermissionError):
    """Die Daten sind verschlüsselt und Budget ist gesperrt."""

    def __init__(self, text="Budget ist gesperrt. Öffne Budget und entsperre es."):
        super().__init__(text)


def gesperrt():
    return aktiv and _schluessel is None


def sperren():
    global _schluessel
    with _lock:
        _schluessel = None


def _aes(schluessel):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # erst hier: das Add-on braucht es nicht
    return AESGCM(schluessel)


def verschluesselt(roh):
    return roh[:len(MAGIC)] == MAGIC


def klartext_datei(pfad):
    return Path(pfad).name in KLARTEXT


def entschluesseln(roh, schluessel=None):
    if not verschluesselt(roh):
        return roh
    k = schluessel or _schluessel
    if k is None:
        raise Gesperrt()
    n = len(MAGIC)
    try:
        return _aes(k).decrypt(roh[n:n + 12], roh[n + 12:], MAGIC)
    except Exception:
        raise Gesperrt("Der Schlüssel passt nicht zu den Daten")


def verschluesseln(roh, schluessel=None):
    k = schluessel or _schluessel
    nonce = os.urandom(12)
    return MAGIC + nonce + _aes(k).encrypt(nonce, roh, MAGIC)


# ---------- Dateien ----------

def lesen(pfad):
    """Bytes einer Datei im Klartext (FileNotFoundError wie gewohnt)."""
    roh = Path(pfad).read_bytes()
    return roh if klartext_datei(pfad) else entschluesseln(roh)


def schreiben(pfad, roh):
    """Schreibt atomar; im Desktop-Programm verschlüsselt (gesperrt: Fehler statt Klartext)."""
    pfad = Path(pfad)
    if aktiv and not klartext_datei(pfad):
        if _schluessel is None:
            raise Gesperrt()
        roh = verschluesseln(roh)
    tmp = pfad.with_name(pfad.name + ".tmp")
    tmp.write_bytes(roh)
    os.replace(tmp, pfad)


def alles_verschluesseln(ordner):
    """Verschlüsselt jede noch lesbare Datei im Datenordner (erster Start, Daten aus einem Backup)."""
    anzahl = 0
    for pfad in sorted(Path(ordner).rglob("*")):
        if not pfad.is_file() or klartext_datei(pfad) or pfad.suffix == ".tmp":
            continue
        roh = pfad.read_bytes()
        if not verschluesselt(roh):
            schreiben(pfad, roh)
            anzahl += 1
    return anzahl


def daten_verschluesselt(ordner):
    buch = Path(ordner) / "haushaltsbuch.gnucash"
    return buch.exists() and verschluesselt(buch.read_bytes()[:len(MAGIC)])


def passt(schluessel, ordner):
    """Ob ein Schlüssel die vorhandenen verschlüsselten Daten öffnet (ohne verschlüsselte Daten: ja)."""
    buch = Path(ordner) / "haushaltsbuch.gnucash"
    if not daten_verschluesselt(ordner):
        return True
    try:
        entschluesseln(buch.read_bytes(), schluessel)
        return True
    except Gesperrt:
        return False


# ---------- Schlüssel ----------

def als_text(schluessel):
    """Wiederherstellungsschlüssel zum Aufschreiben: Base32 in Vierergruppen."""
    t = base64.b32encode(schluessel).decode().rstrip("=")
    return "-".join(t[i:i + 4] for i in range(0, len(t), 4))


def aus_text(text):
    t = "".join(ch for ch in str(text).upper() if ch.isalnum())
    try:
        k = base64.b32decode(t + "=" * (-len(t) % 8))
    except ValueError:
        raise Gesperrt("Das ist kein gültiger Wiederherstellungsschlüssel")
    if len(k) != 32:
        raise Gesperrt("Das ist kein gültiger Wiederherstellungsschlüssel")
    return k


def neuer_schluessel():
    return os.urandom(32)


def _test_datei():
    # Nur für Tests: Schlüssel in einer Datei statt im Schlüsselbund.
    d = os.environ.get("BUDGET_SCHLUESSEL_DATEI")
    return Path(d) if d else None


def schluesselbund_lesen():
    """Schlüssel aus dem macOS-Schlüsselbund oder None."""
    if _test_datei():
        return aus_text(_test_datei().read_text()) if _test_datei().exists() else None
    if sys.platform != "darwin":
        return None
    r = subprocess.run([SECURITY, "find-generic-password", "-s", DIENST, "-a", KONTO, "-w"],
                       capture_output=True, text=True, timeout=30)
    return aus_text(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None


def schluesselbund_schreiben(schluessel):
    if _test_datei():
        _test_datei().write_text(als_text(schluessel))
        return
    # Über „security -i“ (Befehl auf stdin), damit der Schlüssel nicht in der Prozessliste steht.
    befehl = f'add-generic-password -U -s "{DIENST}" -a "{KONTO}" -l "Budget Datenschlüssel" -w "{als_text(schluessel)}"\n'
    r = subprocess.run([SECURITY, "-i"], input=befehl, capture_output=True, text=True, timeout=30)
    if r.returncode != 0 or schluesselbund_lesen() != schluessel:
        raise OSError(f"Schlüssel konnte nicht im Schlüsselbund gespeichert werden {r.stderr.strip()}")


def touch_id(grund):
    """Fragt Touch ID oder das Mac-Passwort ab. True bei Erfolg; None, wenn es hier nicht geht."""
    if os.environ.get("BUDGET_TOUCHID_TEST"):
        return os.environ["BUDGET_TOUCHID_TEST"] == "ja"
    try:
        from LocalAuthentication import LAContext, LAPolicyDeviceOwnerAuthentication
    except ImportError:
        return None
    ctx = LAContext.new()
    fertig, ergebnis = threading.Event(), {}

    def antwort(ok, fehler):
        ergebnis["ok"] = bool(ok)
        fertig.set()
    ctx.evaluatePolicy_localizedReason_reply_(LAPolicyDeviceOwnerAuthentication, grund, antwort)
    fertig.wait(180)
    return ergebnis.get("ok", False)


def touch_id_moeglich():
    if os.environ.get("BUDGET_TOUCHID_TEST"):
        return True
    try:
        import LocalAuthentication  # noqa: F401
        return True
    except ImportError:
        return False


# ---------- Entsperren ----------

def entsperren_mit(schluessel, ordner):
    global _schluessel
    if not passt(schluessel, ordner):
        raise Gesperrt("Der Schlüssel passt nicht zu den Daten")
    with _lock:
        _schluessel = schluessel


def status(ordner):
    im_bund = schluesselbund_lesen() is not None
    return {"aktiv": aktiv, "gesperrt": gesperrt(), "eingerichtet": im_bund or daten_verschluesselt(ordner),
            "im_schluesselbund": im_bund, "touch_id": touch_id_moeglich()}
