"""Spawn protection: writes the data pack "spawnschutz" into the world.
Reads the world spawn from level.dat and removes hostile mobs in a square of
RADIUS blocks around it every second (killed in the void: no drops at spawn).
Usage: spawnschutz.py WORLD_DIR RADIUS"""
import gzip, json, os, shutil, struct, sys

welt, radius = sys.argv[1], int(sys.argv[2])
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
          "silverfish", "endermite", "breeze", "creaking", "zombie_horse", "skeleton_horse",
          "zombie_nautilus", "camel_husk", "guardian", "elder_guardian"]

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
    "schedule function spawnschutz:pruefen 1s replace\n")
# into the void first, then kill: drops and XP fall out of the world
schreiben("data/spawnschutz/function/weg.mcfunction", "tp @s ~ -200 ~\nkill @s\n")
schreiben("data/spawnschutz/function/rein.mcfunction", "tag @s add spawnschutz\n"
    'title @s actionbar {"text":"Spawnschutz: hier bist du sicher","color":"green"}\n')
schreiben("data/spawnschutz/function/raus.mcfunction", "tag @s remove spawnschutz\n"
    'title @s actionbar {"text":"Du verlässt den Spawnschutz","color":"gold"}\n')
print(f"[spawnschutz] {radius} Blöcke um {x} {z}")
