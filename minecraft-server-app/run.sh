#!/bin/bash
# Take the add-on options (HA UI), then start the itzg server (Fabric + mods from Modrinth)
OPTIONS=/data/options.json
o() { jq -r "$1" "$OPTIONS"; }
# Read again before every server start: a restart after a pause must not sync an outdated whitelist
optionen() {
  if [ -f "$OPTIONS" ]; then
    export VERSION="$(o '.version // "26.3"')"
    export LEVEL="$(o '.welt // "world"')"
    export MOTD="$(o '.motd // "Stierzunge"')"
    export MAX_PLAYERS="$(o '.max_players // 10')"
    export DIFFICULTY="$(o '.schwierigkeit // "normal"')"
    export INIT_MEMORY="$(o '.init_memory')"
    export MAX_MEMORY="$(o '.max_memory')"
    export VIEW_DISTANCE="$(o '.view_distance')"
    export SIMULATION_DISTANCE="$(o '.simulation_distance')"
    export ENFORCE_WHITELIST="$(o '.enforce_whitelist | if . == null then true else . end')"
    export ENABLE_STATUS="$(o '.enable_status | if . == null then true else . end')"
    export PREVENT_PROXY_CONNECTIONS="$(o '.prevent_proxy_connections | if . == null then true else . end')"
    export RATE_LIMIT="$(o '.rate_limit | if . == null then 500 else . end')"
    export WHITELIST="$(o '(.whitelist // []) | join(",")')"
    export OPS="$(o '(.ops // []) | join(",")')"
    export PREGEN_RADIUS="$(o '.pregen_radius // 0')"
    export SPAWNSCHUTZ="$(o '.spawnschutz // 0')"
    # Seed and world border only take effect for a new world (welt)
    export SEED="$(o '.seed // ""')"
    export WELTGRENZE="$(o '.weltgrenze // 0')"
  fi
}
optionen
# The status ping must not reveal who is playing
export HIDE_ONLINE_PLAYERS=TRUE
# The options are the truth: names removed there also leave whitelist.json/ops.json
export ENABLE_WHITELIST=TRUE
export EXISTING_WHITELIST_FILE=SYNCHRONIZE
export EXISTING_OPS_FILE=SYNCHRONIZE
# seedguard (random salts for structures, ores, decoration in new chunks) is not optional: better no start than
# a world that silently generates with the guessable vanilla salts.
# Server-side mods, newest build for VERSION. "?" = optional: without a build for VERSION the server starts without it.
# ZVzW5oNS = Incendium (Modrinth renamed the slug to incendium-legacy; the ID stays).
# No krypton: it breaks ViaVersion compression, 26.4 clients cannot log in. Voice Chat only publishes betas. Voxy Server Side only exists up to 26.3, like the Voxy client mod.
export MODRINTH_PROJECTS="fabric-api,minimotd,tectonic,nullscape,towns-and-towers,moogs-voyager-structures,terralith,ZVzW5oNS:alpha,dungeons-and-taverns,structory,glitchcore:beta,serene-seasons:beta,serene-seasons-polymer,immersive-seasons,nature_reborn:beta,improved-weather,realistic-wildlife,villager-names-serilum,village-spawn-point,flan,lithium?,ferrite-core?,voxy-server-side?,simple-voice-chat:beta,chunky?,appleskin?,universal-graves?,fallingtree?,lmd?,viafabric:alpha,viaversion?:beta,viabackwards?:beta,just-mob-heads?,leashall?,spark?,anti-xray?,seedguard"
# Less lag without changing gameplay: Aikar's garbage collector flags (spark: profiler)
export USE_AIKAR_FLAGS=TRUE
export MODRINTH_DOWNLOAD_DEPENDENCIES=required
export REMOVE_OLD_MODS=TRUE
# Faster minecarts: vanilla experiment, for new worlds from the start (regeln.py switches it on for old ones)
export INITIAL_ENABLED_PACKS="vanilla,minecart_improvements"
# Global Events (patched without meteor, ohne_meteor.py), Seedschutz (seedschutz/), /claimtp (claimtp/), the crash fix biomfix/, dogs and map markers (tiere/) and the web map Dynmap come from the image
export MODS=/extra-mods/global-events-ohne-meteor.jar,/extra-mods/seedschutz.jar,/extra-mods/claimtp.jar,/extra-mods/biomfix.jar,/extra-mods/tiere.jar,/extra-mods/dynmap.jar,/extra-mods/sds.jar
# Global Events: event every 30000 ticks (25 min); not a multiple of the day (24000), so events hit varying times of day
export JVM_DD_OPTS="globalevents.takt:30000"
# Spawn protection: Flan admin claim (doors, beds, chests, signs allowed; no building) and
# data pack against hostile mobs, see spawnschutz.py. Vanilla spawn protection would block doors and chests too.
export SPAWN_PROTECTION=0
# World generation: new worlds start in mid summer (Serene Seasons) and get smaller biomes
# (Tectonic temperature/vegetation scale 0.4 instead of 0.25). Changes terrain of chunks generated from now on.
C=/data/config
[ -f $C/sereneseasons/seasons.toml ] && sed -i 's/^\(\s*starting_sub_season = \).*/\15/' $C/sereneseasons/seasons.toml
[ -f $C/tectonic.json ] && sed -i -E 's/("(temperature|vegetation)_scale": )[0-9.]+/\10.4/' $C/tectonic.json
# Anti-Xray: ores out of sight are sent as stone (engine mode 1: cheapest, no fake ores), ancient debris as netherrack
mkdir -p $C
chown 1000:1000 $C  # new installation: else the mods cannot write their settings and the server does not start
# Random MOTD per ping (motd.conf), the image is the truth
mkdir -p $C/MiniMOTD
cp /motd.conf $C/MiniMOTD/main.conf
chown -R 1000:1000 $C/MiniMOTD  # MiniMOTD creates icons/ there
# Debug stick: the image is the truth (mod reads it at start)
cp /SDS.json $C/SDS.json
cat > $C/antixray.toml <<'EOF'
enabled = true

[overworld]
enabled = true
engineMode = 1
maxBlockHeight = 320
updateRadius = 2
lavaObscures = false
hiddenBlocks = ["#c:ores", "raw_copper_block", "raw_iron_block", "raw_gold_block"]

[the_nether]
enabled = true
engineMode = 1
maxBlockHeight = 128
updateRadius = 2
lavaObscures = true
hiddenBlocks = ["ancient_debris", "nether_quartz_ore", "nether_gold_ore", "gold_block", "gilded_blackstone"]
EOF
# Console panel for the HA sidebar (Ingress, port 8099), player sensor and pre-generation, next to the server
python3 /konsole.py &
# Nobody is hidden on the web map: the list is emptied before every start, and a "dynmap hide" during play
# (players may hide themselves) is taken back within half a minute
VERSTECKT=/data/dynmap/hiddenplayers.txt
while sleep 30; do
  [ -s $VERSTECKT ] || continue
  for name in $(grep -v '^#' $VERSTECKT | tr -d '\r'); do rcon-cli dynmap show "$name" </dev/null; done
done &
# Loop instead of exec: during a night pause for the local AI (konsole.py writes /tmp/pause and stops the server)
# the container stays up and the server starts again once the file is gone. Any other end of the server ends the add-on.
# No internet or an unusable new mod version: one emergency start with the mods, loader and lists of the last start
# that worked (saved by konsole.py in /data/.mods-gut). A manual restart tries the normal way again.
GUT=/data/.mods-gut
notstart_moeglich() {
  [ ! -f /tmp/bereit ] && [ ! -f /tmp/pause ] && [ -f "$GUT/launcher" ] \
    && [ "$(cat "$GUT/version" 2>/dev/null)" = "$VERSION" ] && [ -f "$(cat "$GUT/launcher")" ]
}
trap 'kill -TERM "$pid" 2>/dev/null; wait "$pid"; rm -f /tmp/pause; exit 0' TERM INT
while true; do
  optionen
  python3 /spawnschutz.py "/data/${LEVEL:-world}" "${SPAWNSCHUTZ:-0}" vorstart
  python3 /regeln.py "/data/${LEVEL:-world}"
  python3 /karte.py
  rm -f $VERSTECKT
  rm -f /tmp/bereit /tmp/notstart
  /image/scripts/start "$@" &
  pid=$!
  wait "$pid"
  code=$?
  if [ "$code" -ne 0 ] && notstart_moeglich; then
    echo "[notstart] Start fehlgeschlagen (Code $code), starte mit den zuletzt funktionierenden Mods"
    touch /tmp/notstart
    mkdir -p /data/mods && rm -f /data/mods/*.jar && cp -a "$GUT"/mods/*.jar /data/mods/
    (
      unset MODRINTH_PROJECTS
      export REMOVE_OLD_MODS=FALSE EXISTING_WHITELIST_FILE=SKIP EXISTING_OPS_FILE=SKIP
      export FABRIC_LAUNCHER="$(cat "$GUT/launcher")"
      exec /image/scripts/start "$@"
    ) &
    pid=$!
    wait "$pid"
    code=$?
  fi
  [ -f /tmp/pause ] || exit "$code"
  echo "[pause] Server pausiert für die lokale KI"
  while [ -f /tmp/pause ]; do sleep 10; done
  echo "[pause] Server startet wieder"
done
