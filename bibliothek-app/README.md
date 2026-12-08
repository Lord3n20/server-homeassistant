# Bibliothek

Home-Assistant-App für den eigenen Bücherschrank und die Schallplattensammlung. Bücher kommen über die ISBN, eine Suche nach
Titel/Autor oder von Hand hinein. Im Panel „Bibliothek“ (Seitenleiste) lassen sie sich nach Status
(am Lesen, gelesen, ungelesen), Genre und Autor sortieren und bearbeiten.

Nach jeder Änderung schreibt die App die öffentlichen Daten als `buecher.json` nach
`/media/<website_ordner>/` (Standard: `website/bibliothek`), den die nginx-App dieses Repos
ausliefert. Die Seite selbst (`bibliothek/index.html`) gehört zur Website, wird dort gepflegt
und lädt nur diese Datei – nichts von fremden Servern.

`buecher.json` enthält je Buch nur Titel, Untertitel, Autor, Verlag, Jahr, Genre, Status,
Bewertung und ob es geliehen ist. Cover, Notizen, ISBN und Namen aus der Ausleihe bleiben im Panel.

## Daten

- Buchdaten: Deutsche Nationalbibliothek (SRU-Schnittstelle, ohne Schlüssel), ersatzweise Open Library.
  Das Genre wird aus der DNB-Sachgruppe vorgeschlagen (z. B. „B“ → Belletristik, 100 → Philosophie)
  und lässt sich frei ändern.
- Cover: DNB, sonst Open Library; eigene Fotos lassen sich im Panel hochladen (werden vorher auf
  600 px verkleinert).
- Gespeichert in `/data/buecher.json` und `/data/cover/`, also Teil der normalen HA-Backups.
- Notizen und Bücher mit ausgeschaltetem „Auf der Website zeigen“ bleiben nur im Panel.

## Bedienung

- **ISBN**: eintippen oder mit einem USB-/Bluetooth-Barcodescanner einlesen (Enter schickt ab).
  In Browsern mit Barcode-Erkennung (z. B. Chrome auf Android) gibt es zusätzlich den Knopf „Kamera“.
- **Suchen**: Titel und/oder Autor; die Trefferliste zeigt Ausgaben mit Jahr, Verlag und ISBN.
- **Von Hand**: für Bücher, die nirgends verzeichnet sind.
- **Sterne**: in der Liste 1–5 Sterne anklicken, derselbe Stern noch einmal = keine Bewertung.
  Die Seite zeigt die Sterne nicht an, in `buecher.json` stehen sie aber weiterhin.
- **Ausleihe**: beim Bearbeiten „Verliehen an …“ oder „Geliehen von …“ mit Person und Datum.
  In der Liste steht dann ein Hinweis mit „zurück“-Knopf; Filter „Verliehen“/„Geliehen“.
  Auf der Website steht bei geliehenen Büchern nur „geliehen“, Namen bleiben im Panel.

Das Panel ist nur über Home Assistant (Ingress) erreichbar, die App öffnet keinen Port nach außen.

## Platten

Zweite Seite im Panel („Platten“ oben). Platten kommen per Barcode, Suche (Künstler, Titel,
Katalognummer vom Label) oder von Hand hinein; Pressungsdaten, Genre und Cover liefert MusicBrainz
bzw. das Cover Art Archive (ohne Schlüssel, höchstens eine Anfrage pro Sekunde, bei Überlastung
bis zu drei Wiederholungen). Fehlt dort ein Cover, nimmt die App eins von Deezer oder iTunes (nur wenn
Künstler und Titel passen); „Cover suchen“ beim Bearbeiten zeigt alle Vorschläge zum Auswählen. Je Platte: Ausgabe, Label, Katalognummer, Jahr und Land der Pressung,
Format, Zustand von Platte und Hülle (Goldmine: M … P), geschätzter Wert in Euro mit Spanne,
Begründung und Datum, Kaufpreis, Bewertung, Notiz. Oben steht der geschätzte Gesamtwert.

Sortierung „für den Schrank“ = Einräumreihenfolge: Genre-Blöcke (Klassik & Oper, Jazz, Rock/Folk/Blues,
Pop/Disco/Elektro, Schlager/Mundart/Weihnachten, Studentenlieder & Parodie, zuletzt ohne passendes Genre), darin nach Künstler ohne
Artikel und Jahr, Klassik nach Komponist („Smetana: …“ im Titel). Platten, deren Notiz mit „Von Papa“
beginnt, stehen getrennt dahinter (eigene Blöcke „Von Papa · …“). Platten mit Standort (Feld „Standort“,
z. B. „Clubraum“; leer = im Schrank) kommen als eigener Abschnitt ans Ende und werden dort neu gezählt. Jede Platte zeigt ihren Platz; die Blöcke
stehen in `SCHRANK_BLOECKE` (platten.py). Auch über MCP (`sortierung: schrank`).

Gespeichert in `/data/platten.json`, Cover in `/data/cover/` (IDs mit „p“). Platten kommen
nicht auf die Website.

## Claude (MCP)

Mit gesetzter Option `hub_token` bietet die App unter `/mcp` (Port 8099, nur im Add-on-Netz) einen
MCP-Server an, den der Sammel-Connector „Claude Server (MCP)“ mit diesem Token anfragt. Tools:
`buecher_auflisten`, `buch_details`, `katalog_suchen`, `buch_per_isbn`, `buch_hinzufuegen`,
`buch_aendern`, für Platten `platten_auflisten`, `platte_details`, `platten_katalog_suchen`,
`platte_hinzufuegen` (verlangt eine Preisschätzung mit Spanne und Begründung), `platte_aendern`
und `platte_cover_setzen` / `buch_cover_setzen` (Bild als https-Adresse oder Base64, z. B. ein
Foto; Claude gibt den Ausschnitt in Prozent mit, die App dreht nach EXIF, schneidet zu und verkleinert
mit Pillow auf 600 px). Außerdem `buch_cover_suchen`, `platte_cover_vorschlaege`, `buch_loeschen`, `platte_loeschen` und
`website_aktualisieren` – MCP kann damit alles, was das Panel kann. Bildadressen, die das Programm
abweisen (Discogs, Wikimedia), werden ein zweites Mal mit Browser-Kennung geholt; Fehler stehen im Log. Ohne Token ist `/mcp` aus.

## Lokal testen

```sh
BIBLIOTHEK_DATA=./data BIBLIOTHEK_MEDIA=./media BIBLIOTHEK_PORT=8199 python3 bibliothek.py
# Panel: http://127.0.0.1:8199/
```
