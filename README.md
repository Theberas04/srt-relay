# SRT-relay / livestream-hub

Eén relay in je eigen netwerk waar elke feed naartoe kan uitzenden en waar alles
vanaf kan kijken — via SRT, RTMP, HLS of gewoon in de browser en op de telefoon.
Daarnaast een **uitzendbord**: een webpagina waarmee je bestanden kiest, een titel
en crawl klaarzet, het formaat en de tijdcode instelt en de uitzending start.

De relay is **eigen code**, geen kant-en-klare streamserver: de SRT-koppeling, het
ontleden van de MPEG-TS-stroom, het knippen in HLS-segmenten, de HLS-, TS- en
kijkroutes en de API staan allemaal in `hub/`. ffmpeg doet het rekenwerk (beeld en
geluid) en libsrt is de protocolbibliotheek — verder niets.

![het uitzendbord](docs/img/uitzendbord.png)

## Installeren (Proxmox)

Draai dit op je Proxmox-host als root. Het script maakt een Debian-container,
installeert de relay erin en **toetst hem ter plaatse** (uitzenden, terugkijken,
segmenten, momentopname, bord):

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/Theberas04/srt-relay/main/srt-relay.sh)
```

Aan het eind krijg je de adressen, de poorten en het publiceerwachtwoord. Zonder
Proxmox kan het ook: zet de bestanden uit deze repo in een container of machine en
draai `bash guest-setup.sh` als root.

Instellingen (als omgevingsvariabele vóór het commando):

| Variabele | Standaard | Wat het doet |
|---|---|---|
| `CTID` | eerste vrije 130-199 | container-ID |
| `CTNAME` | `srt-relay` | hostnaam van de container |
| `SRT_PORT` | `8890` | UDP-poort voor SRT (uitzenden én kijken) |
| `HTTP_PORT` | `8080` | HTTP-poort: HLS, live TS, kijkpagina, momentopname, API |
| `RTMP_PORT` | `1935` | RTMP-poort (voor OBS) |
| `BORD_POORT` | `8095` | poort van het uitzendbord |
| `CORES` `RAM` `DISK` | `1` `512` `3` | afmetingen van de container |
| `DEBIAN` | `13` | gastversie |
| `FETCH_ONLY=1` | | alleen controleren of alle bestanden er zijn |

## Uitzenden

Vervang `192.168.1.50` door het adres dat de installer je gaf, en `<wachtwoord>`
door het publiceerwachtwoord.

```bash
# ffmpeg: een bestand naar de relay
ffmpeg -re -i film.mp4 -map 0:v -map 0:a -c copy -f mpegts \
  "srt://192.168.1.50:8890?streamid=publish:mijnstream:tom:<wachtwoord>"

# vanaf de machine met de relay zelf (de bron mag ook een camera-URL zijn)
srt-feed mijnstream /pad/film.mp4
```

- **OBS**: server `rtmp://192.168.1.50:1935/live`, sleutel
  `mijnstream?user=tom&pass=<wachtwoord>` (inloggegevens horen in de sleutel, niet
  als `user:pass@` in de server-URL — dat negeert ffmpeg's RTMP).
- **Telefoon**: een SRT-app met dezelfde URL; de naam `mijnstream` kies je zelf.
- Geef je meerdere audiosporen mee, doe dat dan met `-map 0:v -map 0:a`; zonder
  `-map` schrijft ffmpeg stil één videospoor en één audiospoor weg.

## Kijken

| Manier | Adres | Waar |
|---|---|---|
| kijkpagina | `http://192.168.1.50:8080/kijk/mijnstream` | elke browser, ook op de telefoon |
| live TS | `http://192.168.1.50:8080/ts/mijnstream` | VLC, mpv |
| HLS | `http://192.168.1.50:8080/hls/mijnstream/index.m3u8` | browsers, iPhone, spelers |
| SRT | `srt://192.168.1.50:8890` | SRT-spelers (VLC 3 kan het) |
| SRT met naam | `srt://192.168.1.50:8890?streamid=read:mijnstream` | spelers die de query meenemen |

De kijkpagina stuurt losse beelden achter elkaar (een paar per seconde). Dat is
geen luiheid: **telefoons kunnen MPEG-TS niet afspelen en Android-Chrome ook geen
HLS**, dus dit is de enige route die overal werkt zonder app. Voor vloeiend beeld
op de telefoon gebruik je de VLC-app met de TS-link of de HLS-link (iPhone).

Twee eigenaardigheden waar je tegenaan loopt:

- **VLC gooit de query uit een SRT-URL weg.** `srt://host:8890?streamid=read:naam`
  wordt in VLC gewoon `srt://host:8890`. De relay geeft een kijker zonder streamid
  daarom de lopende uitzending; daarom werkt de kale link hier wél.
- **Kijken kan zonder wachtwoord** (dat is de bedoeling: je deelt één link).
  Publiceren vraagt altijd het wachtwoord.

## Het uitzendbord

Op `http://192.168.1.50:8095` (gebruiker `tom`, het bordwachtwoord uit de
installatie). Je sleept bestanden in de bibliotheek of zet ze in
`/srv/streams/bronnen/` in de container, zet ze in de afspeellijst, en kiest:

- **formaat**: 720p of 1080p, 25 of 50 beelden per seconde, progressief of
  **interlaced** (echte 50i via veldfrequentie, voor oude decoders);
- **tijdcode**: van de serverklok (aanbevolen), meelopen met de uitzending, of uit;
- **titel en crawl** onder in beeld, en of het logo mag stuiteren;
- **bitrate en preset** (trager = minder bits of mooier beeld).

De klok van de server wordt tijdens het uitzenden in het beeld getekend; die stand
kost dus rekenkracht (ongeveer twee derde van één kern bij 1080p). De lus zelf
wordt één keer gebouwd en daarna met `-c copy` uitgezonden.

**De uitzending moet de klok bijhouden.** Een kanaal met een klok in beeld hoort in
echte tijd te lopen; een machine die het formaat niet bijhoudt loopt anders uren
achter en dan zie je in het beeld een tijd van lang geleden. Het bord meet daarom de
snelheid van de uitzender en toont die naast de status (bijvoorbeeld `0,98x
(24,4)`). Komt het beeld meer dan 15 s achter, dan meldt het bord dat; boven de 30 s
zet het de uitzending opnieuw in om weer bij de tijd te komen. Richtlijn:

| Formaat | Nodig |
|---|---|
| 720p25 met een live klok | ongeveer 1 kern (de standaard) |
| 1080p25 met een live klok | 2 tot 3 kernen |
| 1080p50 of 50i met een live klok | 4 kernen |

Daarom maakt de installer standaard een container met 2 cores. Meer mag:
`CORES=4 bash <(curl …)`.

**Een nieuwe lus overschrijft nooit het bestand dat loopt.** Het bord bouwt naar een
nieuw bestand (`lus-<tijdstip>.mp4`) en zet de uitzending pas over als het klaar is.
Schrijf je over het bestand heen dat een lopende uitzending leest, dan struikelt
ffmpeg halverwege over de nieuwe inhoud (decodeerfouten) en valt de uitzending stil.

![kijkpagina op de telefoon](docs/img/kijkpagina-telefoon.png)

## Streammanager

Het bord heeft ook een eigen **streammanager**: op kaart *5 · Streams beheren*
voeg je streams toe en bedien je ze — starten, stoppen, verwijderen en de
SRT-poort controleren — zonder terminal. Per stream zie je of hij **loopt**, het
**SRT-adres**, de **gebruikte poort** en de **laatste foutmelding**.

- **Toevoegen**: een naam (de SRT-streamid), een bron (een bestand uit de
  bibliotheek of een camera-URL) en desgewenst een eigen SRT-poort (standaard die
  van de relay, `8890`).
- **Starten**: het bord laat ffmpeg de bron naar de relay uitzenden — met `-re
  -stream_loop -1` in echte tijd voor een bestand, met `-c copy`. Elke stream
  houdt zijn eigen proces; stoppen beëindigt het netjes.
- **Controleren**: een korte `ffprobe`-poging op het SRT-leesadres vertelt of de
  poort de stream doorlaat (met een UDP-sonde als terugval), en het resultaat
  staat meteen in de lijst.
- De streams staan in `/srv/streams/werk/streams.json` en blijven na een
  herstart van het bord bewaard.

Zonder browser kan het ook, met dezelfde module op de opdrachtregel:

```bash
python3 dashboard/streambeheer.py --lijst
python3 dashboard/streambeheer.py --toevoegen camera1 rtsp://192.168.1.10:554/beeld
python3 dashboard/streambeheer.py --start camera1
python3 dashboard/streambeheer.py --controleer camera1
python3 dashboard/streambeheer.py --stop camera1
python3 dashboard/streambeheer.py --verwijder camera1
```

**Waarom dit eigen werk is.** De streammanager is zelf geschreven op dezelfde
bouwstenen als de rest van het bord: ffmpeg zendt uit, de relay-instellingen
komen uit de eigen hub, en er wordt geen enkel pakket van buiten aangeroepen.
Alleen de indeling — een web-UI waarin je streams beheert — is vergeleken met wat
datarhei/restreamer doet; er is geen regel code, tekst of asset daaruit
overgenomen.

## Beheer in de container

```bash
srt-streams                       # wat staat er online, met sporen en kijkers
srt-feed <naam> <url of bestand>  # een bron naar de relay duwen
systemctl status srt-relay srt-relay-bord
journalctl -u srt-relay -n 50     # log van de hub
```

Instellingen staan in `/etc/srt-relay/relay.env` (hub) en
`/etc/srt-relay/uitzendbord.env` (bord); na wijzigen
`systemctl restart srt-relay srt-relay-bord`. De wachtwoorden staan daar ook in
(bestand met rechten 600) en blijven bij een herinstallatie bewaard.

## De relay-API

Alles wat het bord doet, kan ook met `curl`:

```bash
curl -s http://192.168.1.50:8080/api/streams            # wat staat er online
curl -s -o beeld.jpg http://192.168.1.50:8080/beeld/mijnstream.jpg
curl -N   http://192.168.1.50:8080/beeldstroom/mijnstream   # beeldstroom (MJPEG)
```

Het bord gebruikt dezelfde API (`/api/staat`, `/api/bouw`, `/api/start`,
`/api/stop`, `/api/instellingen`, `/api/upload`) met HTTP Basic-authenticatie.

De streammanager heeft daar zijn eigen paden bij: `/api/beheer` (de lijst),
`/api/beheer/toevoegen`, `/api/beheer/start`, `/api/beheer/stop`,
`/api/beheer/verwijder` en `/api/beheer/controleer` (de SRT-poort testen).

## Hoe het in elkaar zit

```
hub/hub.py         de relaydienst: SRT-poort (uitzenden + kijken), RTMP-opvang,
                   fan-out naar kijkers, HLS, live TS, momentopname, beeldstroom,
                   kijkpagina en API
hub/srtkanaal.py   de SRT-koppeling: ctypes op de systeem-libsrt (geen pip nodig)
hub/tssplit.py     eigen MPEG-TS-ontleder + HLS-segmentering op keyframes
dashboard/streams.py      de ffmpeg-opdracht: bibliotheek, formaat, titel, tijdcode
dashboard/uitzendbord.py  het bord zelf (alleen de standaardbibliotheek)
dashboard/streambeheer.py de streammanager: streams toevoegen, starten, stoppen,
                          verwijderen en de SRT-poort controleren
dashboard/bord.html       de pagina
```

Eén SRT-poort doet alles: de `streamid` bepaalt of je publiceert of kijkt en onder
welke naam. Kijkers komen en gaan over dezelfde verbinding; over HTTP krijgt elke
kijker zijn eigen wachtrij en verzendthread, zodat een trage kijker de stroom niet
beschadigt.

## Wat er nog niet is

- **WebRTC** (beeld in de browser met heel weinig vertraging in plaats van een paar
  beelden per seconde) staat op de planning; de kijkpagina is de tussenstap.
- De relay is bedoeld voor je eigen netwerk. Van buitenaf: zet UDP `SRT_PORT` door
  naar de container. Is er CGNAT (vergelijk het WAN-adres in de router met je
  publieke IP), dan is een VPN zoals Tailscale de route.

## Testen

```bash
bash tests/test-installer.sh     # hostscript met nep-pct/pveam: 6 scenario's
python3 tests/test-dashboard.py  # het bord: opdrachtbouw, uploads, veilige paden
python3 tests/test-streammanager.py  # de streammanager: config, API-paden en
                                     # een test die faalt bij een externe CDN-link
```

CI doet daar `bash -n`, shellcheck én een `py_compile` overheen, en haalt in een
aparte stap alle bestanden écht van `raw.githubusercontent.com` op — anders merk je
pas bij de gebruiker dat de downloadlijst niet compleet is.

## Gerelateerde projecten

De relay draait op MediaMTX. Dit zijn de projecten eromheen, als inspiratie en als alternatief; er is geen code van buiten overgenomen behalve de gebruikte bibliotheken.

- [bluenviron/mediamtx](https://github.com/bluenviron/mediamtx) — de mediaserver onder deze relay (SRT, RTSP, WebRTC, RTMP). **MIT**.
- [datarhei/restreamer](https://github.com/datarhei/restreamer) — compleet zelf-gehost streamingpakket met web-UI; het alternatief als je een kant-en-klare doos wilt.
- [Haivision/srt](https://github.com/Haivision/srt) — de referentie-implementatie van SRT (libsrt) die hieronder ligt. **MPL-2.0**.

## Herkomst

Deze relay bouwt op vrij beschikbare bouwstenen en vergelijkt zich met bestaande
pakketten, zonder er iets van over te nemen:

- **MediaMTX** ([bluenviron/mediamtx](https://github.com/bluenviron/mediamtx), MIT)
  is de motor: de mediaserver die SRT, RTSP, WebRTC en RTMP in één binary doet.
- **libsrt** ([Haivision/srt](https://github.com/Haivision/srt), MPL-2.0) is de
  onderliggende SRT-implementatie — de protocolbibliotheek onder de relay.
- **ffmpeg** (LGPL/GPL) is het rekenwerk voor beeld en geluid.
- De **streammanager** (zie het hoofdstuk *Streammanager*) is **eigen code**. Het
  idee is vergeleken met [datarhei/restreamer](https://github.com/datarhei/restreamer);
  er is geen regel code, tekst of asset daaruit overgenomen.

Verder is er geen code, tekst of asset van een ander project overgenomen.

## Rechten

Alle rechten voorbehouden. Wat van derden is blijft van derden: ffmpeg (LGPL/GPL)
en libsrt (MPL-2.0) vallen onder hun eigen licentie.
