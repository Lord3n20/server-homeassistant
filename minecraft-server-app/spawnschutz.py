"""Spawn protection: Flan settings and the data pack "spawnschutz" in the world.
Reads the world spawn from level.dat and removes hostile mobs in a square of
RADIUS blocks around it every second (killed in the void: no drops at spawn).
Usage: spawnschutz.py WORLD_DIR RADIUS [vorstart]"""
import gzip, json, os, re, shutil, struct, sys

welt, radius = sys.argv[1], int(sys.argv[2])

# Flan: in the spawn claim everyone may use blocks and trade, but not build, break, hurt mobs (villagers
# count as hurt_animal/hurt_named) or start raids. These permissions go only into the admin claim at spawn
# (written before the server starts, so a newly created spawn claim gets them on the next start).
# Also off: managing the claim, PvP and world damage (explosions, fire, wither: Flan's global flags).
ERLAUBT = ["animal_interact", "anvil", "armorstand", "beacon", "bed", "boat", "button_lever", "chorus_fruit",
           "cushion", "door", "drop", "enchantment", "ender_pearl", "enderchest", "fence_gate", "interact_block",
           "interact_sign", "itemframe_rotate", "jukebox", "lectern_take", "minecart", "noteblock",
           "open_container", "pickup", "portal", "pressure_plate", "projectiles", "redstone", "sulfur_cube",
           "target_block", "trading", "trapdoor", "wind_charge", "xp"]
# once allowed (4.8.0), now back to Flan's default (off)
VERBOTEN = ["place", "break", "break_non_living", "bucket", "trample", "archeology", "raid", "hurt_animal",
            "hurt_named", "endcrystal_place"]
CLAIM_BLOECKE = 5000  # area in blocks each player may claim (golden hoe)
flan = "/data/config/flan/flan_config.json"
if os.path.exists(flan):  # Flan writes its defaults on the first start; only add to them
    c = json.load(open(flan))
    alle = c.setdefault("globalDefaultPerms", {}).setdefault("*", {})
    # Claims of players keep Flan's strict defaults: strangers may not open chests or doors
    for p in ERLAUBT + VERBOTEN:
        alle.pop("flan:" + p, None)
    c["startingBlocks"] = CLAIM_BLOECKE
    c["maxClaimBlocks"] = CLAIM_BLOECKE  # cap: no more blocks for playing time
    c["defaultClaimDepth"] = 255  # claims reach down to bedrock (Flan's default: only 10 blocks)
    json.dump(c, open(flan, "w"), indent=2)
ziel = os.path.join(welt, "datapacks", "spawnschutz")
shutil.rmtree(ziel, ignore_errors=True)
level = os.path.join(welt, "level.dat")
if radius <= 0 or not os.path.exists(level):
    sys.exit(0)  # off, or new world: written on the next start

# level.dat: compound "spawn" with int array "pos" (x, y, z)
b = gzip.decompress(open(level, "rb").read())
i = b.find(b"\x0b\x00\x03pos")
if i < 0:
    print("[spawnschutz] kein Spawnpunkt in level.dat"); sys.exit(0)
x, _, z = struct.unpack(">iii", b[i + 10:i + 22])

FEINDE = ["zombie", "husk", "drowned", "zombie_villager", "skeleton", "stray", "bogged",
          "parched", "creeper", "spider", "cave_spider", "witch", "enderman", "slime",
          "phantom", "pillager", "vindicator", "evoker", "illusioner", "ravager", "vex",
          "silverfish", "endermite", "breeze", "creaking", "guardian", "elder_guardian"]
# not in the list: skeleton_horse, zombie_horse, zombie_nautilus, camel_husk (players can ride them)

def schreiben(pfad, text):
    pfad = os.path.join(ziel, pfad)
    os.makedirs(os.path.dirname(pfad), exist_ok=True)
    open(pfad, "w").write(text)

schreiben("pack.mcmeta", json.dumps({"pack": {"description": "Spawnschutz", "min_format": 121, "max_format": 999}}))
schreiben("data/spawnschutz/tags/entity_type/feinde.json", json.dumps(
    {"values": [{"id": "minecraft:" + f, "required": False} for f in FEINDE]}))
schreiben("data/minecraft/tags/function/load.json", json.dumps({"values": ["spawnschutz:pruefen"]}))
box = f"x={x - radius},y=-64,z={z - radius},dx={2 * radius},dy=400,dz={2 * radius}"
schreiben("data/spawnschutz/function/pruefen.mcfunction",
    f"execute in minecraft:overworld as @e[type=#spawnschutz:feinde,{box}] at @s run function spawnschutz:weg\n"
    # notice on entering and leaving (the tag remembers who is inside)
    f"execute in minecraft:overworld as @a[tag=!spawnschutz,{box}] run function spawnschutz:rein\n"
    f"execute in minecraft:overworld as @a[tag=spawnschutz] unless entity @s[{box}] run function spawnschutz:raus\n"
    # players inside cannot die (resistance V blocks all damage but void and /kill) and do not get hungry
    f"execute in minecraft:overworld run effect give @a[{box}] minecraft:resistance 3 4 true\n"
    f"execute in minecraft:overworld run effect give @a[{box}] minecraft:saturation 3 0 true\n"
    "schedule function spawnschutz:pruefen 1s replace\n")
# into the void first, then kill: drops and XP fall out of the world
# never with a player riding: the teleport would take the player along
schreiben("data/spawnschutz/function/weg.mcfunction",
    "execute on passengers if entity @s[type=player] run return 0\ntp @s ~ -200 ~\nkill @s\n")
schreiben("data/spawnschutz/function/rein.mcfunction", "tag @s add spawnschutz\n"
    'title @s actionbar {"text":"Spawnschutz: hier bist du sicher","color":"green"}\n')
schreiben("data/spawnschutz/function/raus.mcfunction", "tag @s remove spawnschutz\n"
    'title @s actionbar {"text":"Du verlässt den Spawnschutz","color":"gold"}\n')
open(os.path.join(ziel, "claim.txt"), "w").write(f"{x - radius} {z - radius} {x + radius} {z + radius}")
print(f"[spawnschutz] {radius} Blöcke um {x} {z}")

# Size or spawn changed: resize the existing admin claim instead of a second one (Flan refuses overlaps).
# Only before the server starts (argument "vorstart"): a running Flan would overwrite the file.
if len(sys.argv) > 3 and sys.argv[3] == "vorstart":
    x1, z1, x2, z2 = x - radius, z - radius, x + radius, z + radius
    neu = f".flan-claim-{x1}-{z1}-{x2}-{z2}"
    alt = [m for m in os.listdir(welt) if m.startswith(".flan-claim-") and m != neu]
    datei = os.path.join(welt, "dimensions/minecraft/overworld/data/claims/!AdminClaims.json")
    if alt and os.path.exists(datei):
        claims, geaendert = json.load(open(datei)), False
        for m in alt:
            # marker ".flan-claim-X1-Z1-X2-Z2", numbers may be negative: "55--535-255--335"
            t = re.fullmatch(r"\.flan-claim-(-?\d+)-(-?\d+)-(-?\d+)-(-?\d+)", m)
            if not t:
                continue
            a = [int(v) for v in t.groups()]
            for c in claims:
                if c.get("PosxXzZY", [])[:4] == [a[0], a[2], a[1], a[3]]:
                    c["PosxXzZY"] = [x1, x2, z1, z2, -64]
                    c["Home"] = [x, c.get("Home", [0, 64, 0])[1], z]
                    print(f"[spawnschutz] Flan-Claim angepasst: {a} -> {[x1, z1, x2, z2]}")
                    os.remove(os.path.join(welt, m))
                    open(os.path.join(welt, neu), "w").close()
                    geaendert = True
        if geaendert:
            json.dump(claims, open(datei, "w"), indent=2)

    # Flan ignores globalDefaultPerms in admin claims: write the permissions into the spawn claim itself
    if os.path.exists(datei):
        claims, geaendert = json.load(open(datei)), False
        for c in claims:
            if c.get("PosxXzZY", [])[:4] != [x1, x2, z1, z2]:
                continue
            alt_rechte = c.get("GlobalPerms", [])
            rechte = [p for p in alt_rechte if p not in {"flan:" + v for v in VERBOTEN}]
            rechte += ["flan:" + p for p in ERLAUBT if "flan:" + p not in rechte]
            if rechte != alt_rechte:
                c["GlobalPerms"], geaendert = rechte, True
        if geaendert:
            json.dump(claims, open(datei, "w"), indent=2)
            print("[spawnschutz] Rechte im Spawn-Claim gesetzt")
