# some servers for Home Assistant

This is a repo of simple Home Assistant Apps for serving stuff.\

| Folder | What |
|---|---|
| `backup-upload-app` | uploads the newest automatic HA backup to Nextcloud in chunks |
| `bibliothek-app` | book catalogue (ISBN lookup, admin panel), publishes a page into the nginx website folder |
| `budget-app` | household ledger in GnuCash format; only the packaging, source and desktop program are in [Lord3n20/budget](https://github.com/Lord3n20/budget) |
| `colibri-app` | local language model ([colibri](https://github.com/JustVugg/colibri)) for the budget app |
| `matrix-server-app` | federating Matrix homeserver (Continuwuity), registers bridges from `/share/matrix/appservices` |
| `minecraft-server-app` | Minecraft Java server (Fabric, Voxy LOD, QoL mods) |
| `nextcloud-bruecke-app` | serves Nextcloud folders read-only over NFSv3 inside the app network |
| `nginx-webserver-app` | simple nginx web server |
| `download-mirror-app` | Datei-Mirror für downloads.enzoth.ink (Verzeichnis-Listing, nur lesen) |
| `nokia-bridge-app` | Home Assistant dashboard for an old Nokia phone |
| `nokia-signal-app` | Signal for an old Nokia phone |
| `nokia-schnellweg-app` | SchnellWeg connections, departures and map for an old Nokia phone |
| `routing-core-app` | public-transport router of [SchnellWeg](https://github.com/Lord3n20/SchnellWeg) (prebuilt image) |
| `routing-jobs-app` | data jobs of SchnellWeg (prebuilt image) |
| `searxng-app` | private metasearch engine for the budget report |
| `valhalla-app` | Valhalla service on the tiles of `routing-jobs-app` (prebuilt image) |

The matching phone apps (J2ME) are in [`nokia-s40-apps/`](nokia-s40-apps); they are not Home Assistant apps.
Budget desktop releases up to 0.19.0 stay under [Releases](https://github.com/Lord3n20/server-homeassistant/releases).

For installation add this repository to your Home Assistant App repositories.

[![Open your Home Assistant instance and show the app store with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_store.svg)](https://my.home-assistant.io/redirect/supervisor_store/?repository_url=https%3A%2F%2Fgithub.com%2FLord3n20%2Fserver-homeassistant)

Then you can install it via the appstore.
