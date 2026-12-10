# Download-Mirror

Liefert `/media/download` (Media > My Media > download) als durchsuchbares Verzeichnis aus, wie ein Linux-Mirror.
Nur lesen (GET/HEAD), Dateien mit Punkt am Anfang bleiben verborgen (halbe Uploads).

NPM: `downloads.enzoth.ink` → `http://91c9b2fc-download-mirror:8080`. Kein Port nach außen.

Hochladen: `budget-server/ausliefern/hochladen.sh` oder per SSH nach `/media/download/<ordner>/`.
