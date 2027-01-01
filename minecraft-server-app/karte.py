"""Settings of the web map Dynmap: the default configuration from the jar, changed and written before every
server start. Usage: karte.py"""
import os
import re
import zipfile

JAR = "/extra-mods/dynmap.jar"
ORDNER = "/data/dynmap"  # Dynmap on Fabric reads its settings here

# The map is public and must cost little: every online player live (face, position, health, armor), no chat, one low-priority render thread,
# full renders wait while somebody is playing, block changes are rendered right away.
WERTE = {
    "deftemplatesuffix": "lowres",
    "webserver-port": "8100",  # where the reverse proxy already looks
    "tiles-rendered-at-once": "1",
    "usenormalthreadpriority": "false",
    "renderinterval": "2",
    "renderaccelerateinterval": "1.0",
    "timesliceinterval": "0.05",
    "maxchunkspertick": "50",
    "fullrenderplayerlimit": "1",
    "updateplayerlimit": "0",  # else never updated: the empty server pauses, nothing renders then
    "display-whitelist": "false",
    "showplayerfacesinmenu": "true",
    "showplayerfaces": "true",  # skins in list and on the markers
    "showplayerhealth": "true",  # health and armor bars under the markers
    "hide-if-invisiblity-potion": "false",  # nobody is hidden on the map
    "allowwebchat": "false",
    "sendhealth": "true",
    "sendposition": "true",
    "joinmessage": '""',
    "quitmessage": '""',
}
ZUSATZ = "hideores: true\n"
OHNE = re.compile(r"SimpleWebChatComponent|type: (chat|chatballoon|chatbox)\s")

text = zipfile.ZipFile(JAR).read("configuration.txt").decode().replace("\r\n", "\n")
# components are list items "  - class:" with deeper indented, empty or comment lines
text = re.sub(r"(?m)^  - class: .*\n(?:(?:    .*|[ \t]*|[ \t]*#.*)\n)*",
              lambda m: "" if OHNE.search(m.group(0)) else m.group(0), text)
for name, wert in WERTE.items():
    text, n = re.subn(rf"(?m)^( *){re.escape(name)}:.*$", lambda m: f"{m.group(1)}{name}: {wert}", text)
    if not n:
        raise SystemExit(f"karte.py: Dynmap setting {name} not found")

os.makedirs(ORDNER, exist_ok=True)
datei = os.path.join(ORDNER, "configuration.txt")
open(datei, "w").write(text + "\n" + ZUSATZ)
# we run as root, the server does not: Dynmap creates further files in its folder
besitzer = os.stat("/data")
for pfad in (ORDNER, datei):
    os.chown(pfad, besitzer.st_uid, besitzer.st_gid)
