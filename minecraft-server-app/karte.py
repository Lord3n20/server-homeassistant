"""Settings of the web map BlueMap, written before every server start (missing keys keep BlueMap's defaults).
Usage: karte.py"""
import os

ORDNER = "/data/config/bluemap"  # BlueMap on Fabric reads its settings here
DATEIEN = {
    # download-accept: BlueMap needs the textures of the Minecraft client from Mojang. One thread: rendering
    # must not slow the game down.
    "core.conf": 'accept-download: true\nrender-thread-count: 1\ndata: "bluemap"\nmetrics: false\n',
    # the map is public: no player positions, and rendering pauses as long as somebody is playing
    "plugin.conf": "live-player-markers: false\nplayer-render-limit: 1\nskin-download: false\n",
}

os.makedirs(ORDNER, exist_ok=True)
for name, text in DATEIEN.items():
    open(os.path.join(ORDNER, name), "w").write(text)
# we run as root, the server does not: BlueMap creates further files in its folder
besitzer = os.stat("/data")
for pfad in [ORDNER] + [os.path.join(ORDNER, name) for name in DATEIEN]:
    os.chown(pfad, besitzer.st_uid, besitzer.st_gid)
