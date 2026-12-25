"""Game rules of this server: faster minecarts and sleeping.
Faster minecarts need the vanilla experiment "minecart_improvements" (full speed in curves, vanilla
clients can join). It is switched on in level.dat before the server starts; the game rules are set by
the data pack "regeln" on every load.
Usage: regeln.py WORLD_DIR"""
import gzip, io, json, os, shutil, struct, sys

TEMPO = 30       # blocks per second (vanilla 8, fastest horse about 14)
SCHLAFEN = 60    # percent of players that must sleep to skip the night
KOPF = 0.004     # chance of a mob head drop (0.4 %)
FEATURE, PACK = "minecraft:minecart_improvements", "minecart_improvements"

# Minimal NBT reader/writer; values are (tag type, payload), so writing keeps every type
ZAHL = {1: ">b", 2: ">h", 3: ">i", 4: ">q", 5: ">f", 6: ">d"}
FELD = {7: 1, 11: 4, 12: 8}  # arrays: size per element, kept as raw bytes

def lesen(f, t):
    def n(fmt):
        return struct.unpack(fmt, f.read(struct.calcsize(fmt)))[0]
    if t in ZAHL:
        return f.read(struct.calcsize(ZAHL[t]))
    if t == 8:
        return f.read(n(">H"))
    if t in FELD:
        k = n(">i")
        return k, f.read(k * FELD[t])
    if t == 9:
        u, k = n(">b"), n(">i")
        return u, [lesen(f, u) for _ in range(k)]
    c = {}  # 10: compound
    while True:
        u = n(">b")
        if not u:
            return c
        name = f.read(n(">H"))
        c[name] = (u, lesen(f, u))

def schreiben(f, t, v):
    if t in ZAHL:
        f.write(v)
    elif t == 8:
        f.write(struct.pack(">H", len(v)) + v)
    elif t in FELD:
        f.write(struct.pack(">i", v[0]) + v[1])
    elif t == 9:
        f.write(struct.pack(">bi", v[0], len(v[1])))
        for x in v[1]:
            schreiben(f, v[0], x)
    else:
        for name, (u, x) in v.items():
            f.write(struct.pack(">bH", u, len(name)) + name)
            schreiben(f, u, x)
        f.write(b"\0")

def laden(daten):
    f = io.BytesIO(daten)
    t, k = struct.unpack(">bH", f.read(3))
    return t, f.read(k), lesen(f, t)

def packen(t, name, wurzel):
    f = io.BytesIO()
    f.write(struct.pack(">bH", t, len(name)) + name)
    schreiben(f, t, wurzel)
    return f.getvalue()

def liste(compound, name):
    """The string list compound[name] as a python list (created if missing or empty)."""
    u, werte = compound.get(name, (9, (8, [])))[1]
    compound[name] = (9, (8, werte))
    return werte

def einschalten(level):
    roh = gzip.decompress(open(level, "rb").read())
    t, name, wurzel = laden(roh)
    if packen(t, name, wurzel) != roh:
        sys.exit("[regeln] level.dat nicht verlustfrei lesbar, nichts geändert")
    d = wurzel[b"Data"][1]
    features = liste(d, b"enabled_features")
    packs = d[b"DataPacks"][1]
    an, aus = liste(packs, b"Enabled"), liste(packs, b"Disabled")
    if FEATURE.encode() in features and PACK.encode() in an:
        return
    if not features:
        features.append(b"minecraft:vanilla")
    if FEATURE.encode() not in features:
        features.append(FEATURE.encode())
    if PACK.encode() not in an:
        an.append(PACK.encode())
    if PACK.encode() in aus:
        aus.remove(PACK.encode())
    shutil.copy2(level, level + ".vor-regeln")
    open(level + ".neu", "wb").write(gzip.compress(packen(t, name, wurzel)))
    shutil.copystat(level, level + ".neu")
    s = os.stat(level)
    os.chown(level + ".neu", s.st_uid, s.st_gid)
    os.replace(level + ".neu", level)
    print("[regeln] Experiment minecart_improvements eingeschaltet")

def koepfe(datei="/data/config/serilum/justmobheads.json"):
    """Just Mob Heads: every mob drops its head with KOPF percent (the mod writes the file on its first start)."""
    if not os.path.exists(datei):
        return
    c = json.load(open(datei))
    soll = {"mobSpecificDropChances": False, "enableStandardHeads": True,
            "overallDropChance": KOPF, "creeperSkeletonZombieDropChance": KOPF}
    for k, v in soll.items():
        if k not in c:
            print(f"[regeln] justmobheads.json: {k} fehlt")
            continue
        c[k]["value"] = v
    json.dump(c, open(datei, "w"), indent=2)

# Flan ships claim rules for mods that are not installed (Mekanism, Create ...): every load logged errors
FLAN_FEHLT = (r"flan/claim_interactions_override/(mekanism_bin|npc|storage_drawers|wrenches|wrenches_ae2)\.json",
              r"flan/claim_permission/create_contraption\.json")

def datapack(welt):
    ziel = os.path.join(welt, "datapacks", "regeln")
    shutil.rmtree(ziel, ignore_errors=True)
    def datei(pfad, text):
        pfad = os.path.join(ziel, pfad)
        os.makedirs(os.path.dirname(pfad), exist_ok=True)
        open(pfad, "w").write(text)
    datei("pack.mcmeta", json.dumps({
        "pack": {"description": "Spielregeln", "min_format": 121, "max_format": 999},
        "filter": {"block": [{"namespace": "flan", "path": p} for p in FLAN_FEHLT]}}))
    datei("data/minecraft/tags/function/load.json",
          json.dumps({"values": ["regeln:schlafen", "regeln:loren"]}))
    datei("data/regeln/function/schlafen.mcfunction", f"gamerule players_sleeping_percentage {SCHLAFEN}\n")
    datei("data/regeln/function/loren.mcfunction", f"gamerule max_minecart_speed {TEMPO}\n")

if __name__ == "__main__":
    koepfe()
    welt = sys.argv[1]
    level = os.path.join(welt, "level.dat")
    if os.path.exists(level):  # a new world gets both on the next start (INITIAL_ENABLED_PACKS covers the first)
        einschalten(level)
        datapack(welt)
