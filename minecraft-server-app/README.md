Vanilla Minecraft Java server on Fabric, based on https://github.com/itzg/docker-minecraft-server.
Ports: 25565/tcp (game), 24454/udp (Simple Voice Chat), 8100/tcp (web map, only inside the container network; the reverse proxy publishes it). Whitelist on; answers pings with a random MOTD, player names hidden.

Server-side mods (downloaded from Modrinth on every start, newest build for `version`):
- Fabric API
- MiniMOTD: random MOTD per ping (`motd.conf`)
- Lithium, FerriteCore, spark (profiler, `spark health`); Java runs with Aikar's flags
- ViaVersion, ViaBackwards, ViaFabric (alpha): older and 26.4.x clients can join (ViaVersion betas; no Krypton, it breaks the login)
- No anti-cheat: GrimAC 2.3.74 kicks players on 26.3 (block states above 15 bits), fix only in alpha builds
- Anti Xray (DrexHD): hidden overworld ores and ancient debris are not sent to clients (`config/antixray.toml`,
  written by run.sh at every start)
- LetMeDespawn: mobs that picked up items despawn again (less lag)
- Just Mob Heads: every mob drops its head with 0.4 % (regeln.py sets the mod config)
- LeashAll: players and all mobs can be leashed
- Game rules (regeln.py): minecarts up to 30 blocks/s (vanilla experiment `minecart_improvements`, needs long powered rails), 60 % of the players sleeping skips the night
- Dynmap CE (pinned in the Dockerfile): web map on port 8100 (karte.py): low resolution, one low-priority render thread, full renders wait while somebody is playing (the empty server pauses, so block changes must render during play), online players appear live on the map with face, health and armor, nobody can stay hidden (`dynmap hide` is undone, run.sh), no chat. Updates itself on block changes; `dynmap fullrender world` renders everything once
- Voxy Server Side: sends far terrain to players with the Voxy client mod
- Tectonic (overworld terrain), Nullscape (End terrain), Towns and Towers, Moog's Voyager Structures: world generation, server-only (libraries come as dependencies)
- Terralith (biomes), Incendium (Nether), Dungeons and Taverns, Structory: more world generation
- Serene Seasons (+ Polymer patch, server-only) and Immersive Seasons: seasons, snow cover in winter
- Nature Reborn: vegetation spreads/dies, animals breed by biome; Improved Weather: more weather
- Realistic Wildlife: pack hunting, herds flee; Global Events: blood moon, caravan, golden hour every 25 min (meteor turned off by patch, ohne_meteor.py; operators can still start it with `/globalevents start meteor`)
- Villager Names: villagers get names; Village Spawn Point: a new world spawns in the village nearest to 0 0
- Spawn protection (`spawnschutz`, blocks): Flan admin claim, everyone may use blocks (doors, chests, signs ...) and trade, but not build, break, hurt mobs or villagers or start raids; no PvP, explosions or fire damage; players can claim 5000 blocks of area each outside spawn (golden hoe, `/flan menu`); players inside cannot die (only void and `/kill`) and do not get hungry, hostile mobs are removed, notice on entering/leaving (data pack written by spawnschutz.py)
- Chunky: pre-generates the world (`pregen_radius` blocks around 0 0, started once per world)
- Simple Voice Chat, AppleSkin, Universal Graves: optional for players / items stay in a grave on death
- FallingTree: cutting one log with an axe fells the whole tree (server-side only)

World-generation mods only affect newly generated chunks: change `welt` for a fresh world.
Players need for Voxy: Fabric, Sodium, Voxy and Voxy Server Side (same Minecraft version as the server).
Everything else is optional on the client; vanilla clients can join too.

`version` defaults to 26.3 because Voxy and Voxy Server Side have no newer build yet. Minecraft cannot
load a world in an older version than the one that last saved it, so for a downgrade pick a new world name.

Whitelist and ops are add-on options; they replace whitelist.json/ops.json on every start.

Console: the sidebar entry "Minecraft-Konsole" (admins only, via Ingress) shows the live server log and
sends commands through RCON, e.g. `list`, `say …`, `chunky progress`. RCON is not published as a port.
The number of players online is reported as `sensor.minecraft_spieler`.

Night pause for the local AI: between 2 and 8 o'clock the app "KI (colibri)" may ask the server to pause when
RAM is short. Players see a 5-minute countdown in chat (no countdown when nobody is online), the server stops,
and starts again when the AI is done, at 8 o'clock at the latest.

Emergency start: once the server is up, its mods and Fabric launcher are remembered in `/data/.mods-gut`. If a later
start fails before the server is ready (no internet, broken mod update), it starts once more with those, without
downloads. The sensor attribute `notstart` tells so; a restart tries the normal way again.

Short help: every player sees it once in chat, `/trigger hilfe` shows it again. The environment variable
`KARTE_URL` (https) adds a link to the web map.

## Dogs and other animals

Own mod `tiere/`: a tamed dog that is not told to sit and not leashed is teleported to its owner once it is 100
blocks away (same dimension), also when the owner is in a boat or swimming. 100 blocks is within the simulation
distance, so the dog is still loaded. Not while the owner flies or is in lava. The web map has a layer "Tiere" with
tamed dogs, allays and named mobs; an unloaded one stays at its last position, a dead one disappears.

## /claimtp

`/claimtp` teleports to your own Flan claim (own mod `claimtp/`, no operator rights needed). It costs 10 iron
ingots with a cooldown of 30 minutes. With several claims it lists them (click or `/claimtp <number|name>`).
The target is the claim home (`/flan setHome`) or a safe spot in the claim; nothing is taken if the teleport
fails. Item, price and cooldown: `config/claimtp.properties`, applied immediately.

## Crash fix for season changes

Own mod `biomfix/` (since 4.18.1): antixray 1.4.17 crashed the server when biomes were sent again (season change
with Serene Seasons, `/fillbiome`). Can go once antixray handles this itself.

## Seed protection

Against seed finders and SeedCracker. `/seed` is for operators only (vanilla). The world seed stays unchanged.

- SeedGuard: random salts for structures, ores and decoration in chunks generated from now on
  (`world/*-seeds.json`, keep them with the world).
- Own mod `seedschutz/`: clients get a random value instead of the seed hash, slime chunks use a random salt
  (old slime farms move), strongholds stay at their vanilla positions (`config/seedschutz-*`, keep them).
- Still derivable: everything from chunks generated before 4.14.0, strongholds, end pillars, terrain and biomes.

**Debug-Stick** (seit 4.17.0): Stock + Chorusfrucht. Linksklick wählt die Eigenschaft, Rechtsklick ändert sie
(Schleichen: rückwärts). Nur im eigenen oder vertrauten Claim; nur Ausrichtung, Form und Verbindungen.
