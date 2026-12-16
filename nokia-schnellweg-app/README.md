# Nokia-SchnellWeg

Home-Assistant-App, über die ein altes Nokia (getestet für 6303i classic, J2ME) SchnellWeg nutzt:
Verbindungen (ÖPNV und zu Fuß, mit Echtzeit), Details, Abfahrten an einer Haltestelle und eine Karte
als Bild mit eingezeichneter Route. Das Handy hat kein GPS; Start und Ziel kommen aus der Suche oder
den Favoriten.

Die App fragt `routing-core` direkt im App-Netz (`http://91c9b2fc-routing-core:8090`, über IPv4).
Die Favoriten (`GET /v1/favoriten`) gehören dem Zertifikatsnamen aus der Option `nutzer`; die App
setzt dafür den Kopf `X-SchnellWeg-Nutzer`, den routing-core nur aus dem App-Netz annimmt
(`nutzer_von`, wie beim NPM). Ohne `nutzer` gibt es keine Favoriten.

Die Karte liefert routing-core unter `GET /v1/karte/bild?w=&h=&bbox=&linie=&punkte=&f=jpg`; solange es
den Endpunkt nicht gibt, meldet das Handy „Karte am Server noch nicht verfügbar“.

## Sicherheit

Das Nokia kann kein modernes TLS, daher läuft die Verbindung über reines HTTP, aber **jede Anfrage
und jede Antwort ist verschlüsselt** (ChaCha20, HMAC-SHA256) mit einem Schlüssel, den nur App und
Handy kennen. Gleiches Verfahren wie bei Nokia-Signal: ohne Schlüssel nur `403`, nach mehr als 5
Fehlversuchen pro Minute 5 s Verzögerung, keine Wiederholung mitgeschnittener Anfragen.

## Einrichtung

1. Option `schluessel` setzen (leer: die App erzeugt einen und schreibt ihn ins Protokoll),
   `nutzer` auf den Zertifikatsnamen, dessen Favoriten das Handy zeigen soll.
2. Im Reverse Proxy einen Host anlegen, z. B. `nokiaweg.example.org` → `91c9b2fc-nokia-schnellweg:8080`,
   **ohne** „Force SSL“ (das Handy spricht nur HTTP).
3. Handy-App `schnellweg/` aus [`nokia-s40-apps`](https://github.com/Lord3n20/nokia-s40-apps) mit
   `private/schnellweg-url.txt` (`http://nokiaweg.example.org`) und `private/schnellweg-key.txt` bauen.

## Protokoll

Rahmen, Schlüsselableitung und Zeitabgleich wie bei Nokia-Signal (`POST /x`). Befehle (Tab-getrennt),
Antwort nach `OK\n` als Text, Zeilen Tab-getrennt:

| Befehl | Antwort |
|---|---|
| `ping` | `SchnellWeg, version` |
| `fav` | je Favorit: `name, detail, lat, lon` |
| `suche<TAB>text` | je Treffer: `name, art, lat, lon` |
| `halte<TAB>text` | je Haltestelle (ohne Steig): `name` |
| `nah<TAB>lat<TAB>lon` | Haltestellen im Umkreis von 600 m: `name, entfernung` |
| `abf<TAB>name` | `name, echtzeit`; dann je Abfahrt `plan, linie, ziel, verspätung, zustand` |
| `route<TAB>lat<TAB>lon<TAB>lat<TAB>lon<TAB>hh:mm<TAB>an` | `R, id, echtzeit`; je Verbindung `J, ab, an, minuten, linien, umstiege, verspätung, erste_abfahrt, warnung`, danach je Abschnitt `S, zeit, F/W, text` |
| `spaeter<TAB>id`, `neu<TAB>id` | wie `route`: spätere Verbindungen bzw. neu mit frischer Echtzeit |
| `karte<TAB>w<TAB>h<TAB>lat<TAB>lon<TAB>zoom<TAB>dx<TAB>dy<TAB>id<TAB>nr<TAB>mlat<TAB>mlon` | `lat, lon, zoom` + Zeilenumbruch + JPEG; ohne lat/lon passt die Karte die Route `id`/`nr` ein, dx/dy verschieben in Pixeln |

Die Handy-App liegt in [Lord3n20/nokia-s40-apps](https://github.com/Lord3n20/nokia-s40-apps) (`schnellweg/`).
