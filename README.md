# some servers for Home Assistant

This is a repo of simple Home Assistant Apps for serving stuff.\
It has a simple minecraft java server (Paper), a Rust minecraft server (`pumpkin-server-app`, Pumpkin), a simple nginx webserver, two bridges for an old Nokia phone
(`nokia-bridge-app` for the Home Assistant dashboard, `nokia-signal-app` for Signal) `bibliothek-app`,
a book catalogue (ISBN lookup, admin panel) that publishes a page into the nginx website folder, and `matrix-server-app`,
a federating Matrix homeserver (Continuwuity) that registers bridges dropped into `/share/matrix/appservices` by itself, and `routing-core-app`,
the public-transport router of [SchnellWeg](https://github.com/Lord3n20/SchnellWeg), with `routing-jobs-app` (its data jobs: OSM extract
and Valhalla tiles, started by an automation) and `valhalla-app` (Valhalla service on those tiles); all three use prebuilt images from GHCR.
`budget-app` is a household ledger in GnuCash format with an admin panel; Claude reaches it through Home Assistant scripts and only ever sees expenses. It also ships as a desktop program without Home Assistant (Claude via Claude Desktop as a local MCP server) (macOS DMG, Windows EXE, Linux AppImage) under [Releases](https://github.com/Lord3n20/budget/releases). Its source lives in [Lord3n20/budget](https://github.com/Lord3n20/budget); this folder only holds the packaging. Older desktop releases up to 0.19.0 stay under [Releases here](https://github.com/Lord3n20/server-homeassistant/releases).
`searxng-app` ("Suche (SearXNG)") is a private metasearch engine inside the app network that feeds current facts to the budget report.
`colibri-app` ("KI (colibri)") runs a local language model ([colibri](https://github.com/JustVugg/colibri), Qwen3.6-35B-A3B) heavily throttled for the budget app: bank categorisation and a monthly report; it starts only on demand and keeps a RAM reserve.
There is also `nextcloud-bruecke-app`, which serves Nextcloud folders read-only (rclone, no disk cache) over NFSv3 inside the app network, e.g. for Immich.
`backup-upload-app` uploads the newest automatic HA backup to Nextcloud in chunks, for backups too large for one upload.
The matching phone apps (J2ME) are in [`nokia-s40-apps/`](nokia-s40-apps); they are not Home Assistant apps.

For installation add this repository to your Home Assistant App repositories.

[![Open your Home Assistant instance and show the app store with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_store.svg)](https://my.home-assistant.io/redirect/supervisor_store/?repository_url=https%3A%2F%2Fgithub.com%2FLord3n20%2Fserver-homeassistant)

Then you can install it via the appstore.

<!--
Notes to developers after forking or using the github template feature:
- While developing comment out the 'image' key from 'example/config.yaml' to make the supervisor build the app locally.
  - Remember to put this back when pushing up your changes.
- When you merge to the 'main' branch of your repository a new build will be triggered.
  - Make sure you adjust the 'version' key in 'example/config.yaml' when you do that.
  - Make sure you update 'example/CHANGELOG.md' when you do that.
  - The first time this runs you might need to adjust the image configuration on github container registry to make it public.
  - You may also need to adjust the GitHub Actions configuration (Settings > Actions > General > Workflow > Read & Write).
- Update the repository check in '.github/workflows/build-app.yaml' to match your repository name
  (the 'github.repository' condition in the 'prepare' job).
- Adjust the 'image' key in 'example/config.yaml' so it points to your username instead of 'home-assistant'
  (e.g., 'ghcr.io/my-username/my-app').
- Rename the example directory.
  - The 'slug' key in 'example/config.yaml' should match the directory name.
- Adjust all keys/urls that point to 'home-assistant' to now point to your user/fork.
- Share your repository on the forums https://community.home-assistant.io/c/projects/9
- Do awesome stuff!
 -->
