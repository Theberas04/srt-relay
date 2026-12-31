#!/usr/bin/env python3
"""streambeheer — de streammanager van het uitzendbord.

Een eigen, kleine streammanager: streams toevoegen, starten, stoppen,
verwijderen en de SRT-poort controleren. Er is niets uit een kant-en-klaar
streampakket overgenomen; de opdrachten komen uit dezelfde bouwstenen als het
bord zelf (ffmpeg zendt uit, de relay-instellingen komen uit de eigen hub).

De bediening loopt via de web-UI van het bord (`uitzendbord.py`) én via de
opdrachtregel, zodat een stream ook zonder browser te bedienen is:

    python3 streambeheer.py --lijst
    python3 streambeheer.py --toevoegen camera1 rtsp://192.168.1.10:554/beeld
    python3 streambeheer.py --start camera1
    python3 streambeheer.py --controleer camera1
    python3 streambeheer.py --stop camera1
    python3 streambeheer.py --verwijder camera1

Welke streams er zijn staat in `<werk_dir>/streams.json` en blijft na een
herstart van het bord bewaard. Alleen de standaardbibliotheek van Python plus
ffmpeg; geen pip-pakketten.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

STANDAARD_POORT = 8890

# Een regel met een van deze woorden uit de uitvoer van ffmpeg bewaren we als
# "laatste foutmelding" van de stream, zodat de UI vertelt wat er mis ging.
FOUTWOORDEN = ("error", "fout", "failed", "refused", "unable", "invalid",
               "no such", "not found", "timed out", "broken pipe", "could not")


def veilige_naam(naam: str) -> str:
    """Maak van een naam een veilige, kleine stroomnaam (SRT-streamid)."""
    naam = (naam or "").strip().lower()
    naam = re.sub(r"[^a-z0-9._-]+", "-", naam).strip("-.")
    if not naam:
        raise ValueError("geen geldige streamnaam (letters, cijfers en koppeltekens)")
    return naam[:64]


def is_bestand(bron: str) -> bool:
    """Een bron met een protocol (rtsp://, http://) is een live-bron, geen bestand."""
    return "://" not in (bron or "")


class StreamBeheer:
    """De streammanager: houdt per stream de configuratie en het lopende proces bij."""

    def __init__(self, werk_dir: str, relay: dict | None = None,
                 api: str | None = None):
        self.werk_dir = werk_dir
        self.pad = os.path.join(werk_dir, "streams.json")
        self.relay = {"host": "127.0.0.1", "poort": STANDAARD_POORT,
                      "gebruiker": "tom", "wachtwoord": ""}
        for sleutel, waarde in (relay or {}).items():
            if waarde not in (None, ""):
                self.relay[sleutel] = waarde
        self.api = api
        self.streams: dict[str, dict] = {}
        self.slot = threading.RLock()
        self.laad()

    # ------------------------------------------------------------- opslag ---
    def laad(self) -> None:
        if not os.path.exists(self.pad):
            return
        try:
            with open(self.pad, encoding="utf-8") as f:
                gegevens = json.load(f)
        except (OSError, ValueError):
            return
        for item in gegevens.get("streams", []):
            try:
                naam = veilige_naam(item.get("naam"))
            except ValueError:
                continue
            bron = str(item.get("bron") or "").strip()
            try:
                poort = int(item.get("poort") or self.relay["poort"])
            except (TypeError, ValueError):
                poort = int(self.relay["poort"])
            self.streams[naam] = {"naam": naam, "bron": bron, "poort": poort,
                                  "proc": None, "fout": None, "gestart": None,
                                  "gestopt": None, "controle": None}

    def bewaar(self) -> None:
        os.makedirs(self.werk_dir, exist_ok=True)
        gegevens = {"streams": [
            {"naam": s["naam"], "bron": s["bron"], "poort": s["poort"]}
            for s in self.streams.values()]}
        tijdelijk = self.pad + ".nieuw"
        with open(tijdelijk, "w", encoding="utf-8") as f:
            json.dump(gegevens, f, ensure_ascii=False, indent=1)
        os.replace(tijdelijk, self.pad)

    # -------------------------------------------------------- toevoegen/weg -
    def voeg_toe(self, naam: str, bron: str, poort=None) -> dict:
        naam = veilige_naam(naam)
        bron = (bron or "").strip()
        if not bron:
            raise ValueError("geen bron opgegeven (een bestand of een camera-URL)")
        try:
            poort = int(poort or self.relay["poort"])
        except (TypeError, ValueError):
            raise ValueError("de poort moet een getal zijn")
        if not 1 <= poort <= 65535:
            raise ValueError("de poort moet tussen 1 en 65535 liggen")
        with self.slot:
            if naam in self.streams:
                raise ValueError(f"een stream '{naam}' bestaat al")
            self.streams[naam] = {"naam": naam, "bron": bron, "poort": poort,
                                  "proc": None, "fout": None, "gestart": None,
                                  "gestopt": None, "controle": None}
            self.bewaar()
            return self._een(naam)

    def verwijder(self, naam: str) -> bool:
        naam = veilige_naam(naam)
        with self.slot:
            if naam not in self.streams:
                raise ValueError("onbekende stream")
        self.stop(naam)
        with self.slot:
            self.streams.pop(naam, None)
            self.bewaar()
        return True

    # ------------------------------------------------------------ starten ---
    def _uitzend_opdracht(self, bron: str, poort: int, naam: str) -> list[str]:
        r = self.relay
        doel = (f"srt://{r.get('host') or '127.0.0.1'}:{poort}"
                f"?streamid=publish:{naam}:{r.get('gebruiker') or 'tom'}"
                f":{r.get('wachtwoord') or ''}")
        # Een bestand hoort in echte tijd en eindeloos te lopen; een live-bron
        # (camera-URL) heeft -re en -stream_loop niet nodig.
        opdracht = ["ffmpeg", "-hide_banner", "-loglevel", "warning"]
        if is_bestand(bron):
            opdracht += ["-re", "-stream_loop", "-1"]
        opdracht += ["-i", bron, "-map", "0:v?", "-map", "0:a?",
                     "-c", "copy", "-f", "mpegts", doel]
        return opdracht

    def start(self, naam: str) -> dict:
        naam = veilige_naam(naam)
        with self.slot:
            stroom = self.streams.get(naam)
            if stroom is None:
                raise ValueError("onbekende stream")
            if stroom["proc"] and stroom["proc"].poll() is None:
                raise ValueError(f"stream '{naam}' loopt al")
            if not stroom["bron"]:
                raise ValueError("deze stream heeft geen bron")
            if not self.relay.get("wachtwoord"):
                raise ValueError("geen publiceerwachtwoord gevonden; zet SRT_PUB_PASS "
                                 "in uitzendbord.env")
            opdracht = self._uitzend_opdracht(stroom["bron"], stroom["poort"], naam)
            stroom["fout"] = None
            proces = subprocess.Popen(opdracht, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, bufsize=1)
            stroom["proc"] = proces
            stroom["gestart"] = time.time()
            stroom["gestopt"] = None
        threading.Thread(target=self._bewaak, args=(naam, proces), daemon=True,
                         name=f"beheer-{naam}").start()
        return self._een(naam)

    def _bewaak(self, naam: str, proces: subprocess.Popen) -> None:
        """Lees de uitvoer van de uitzender: de laatste foutregel bewaren."""
        laatste: list[str] = []
        try:
            for regel in (proces.stdout or ()):
                regel = regel.strip()
                if not regel:
                    continue
                laatste.append(regel)
                if len(laatste) > 20:
                    del laatste[0]
                laag = regel.lower()
                if any(w in laag for w in FOUTWOORDEN):
                    with self.slot:
                        s = self.streams.get(naam)
                        if s and s["proc"] is proces:
                            s["fout"] = regel[:300]
        except Exception:                                       # noqa: BLE001
            pass
        code = proces.wait()
        with self.slot:
            s = self.streams.get(naam)
            if s and s["proc"] is proces:
                # Alleen opruimen als dit nog de lopende uitzending is; een
                # oude bewaker mag de toestand van een nieuwe niet wissen.
                if code not in (0, -15, -9) and not s["fout"]:
                    s["fout"] = ("de uitzender stopte met code " + str(code) +
                                 (" — " + laatste[-1][:200] if laatste else ""))
                s["proc"] = None
                s["gestopt"] = time.time()

    def stop(self, naam: str) -> bool:
        naam = veilige_naam(naam)
        with self.slot:
            stroom = self.streams.get(naam)
            if stroom is None:
                raise ValueError("onbekende stream")
            proces = stroom["proc"]
        if proces and proces.poll() is None:
            proces.terminate()
            try:
                proces.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proces.kill()
        with self.slot:
            if stroom.get("proc") is proces:
                stroom["proc"] = None
        return True

    # ---------------------------------------------------------- controleren --
    def controleer(self, naam: str) -> dict:
        """Probeer de SRT-poort te lezen en bewaar het resultaat bij de stream."""
        naam = veilige_naam(naam)
        with self.slot:
            stroom = self.streams.get(naam)
            if stroom is None:
                raise ValueError("onbekende stream")
            poort = int(stroom["poort"])
        host = self.relay.get("host") or "127.0.0.1"
        adres = f"srt://{host}:{poort}?streamid=read:{naam}"

        if shutil.which("ffprobe"):
            try:
                uit = subprocess.run(
                    ["ffprobe", "-v", "error", "-rw_timeout", "6000000",
                     "-show_entries", "stream=codec_name", "-of", "csv=p=0", adres],
                    capture_output=True, text=True, timeout=12)
            except subprocess.TimeoutExpired:
                uitkomst = {"ok": False,
                            "tekst": f"SRT-poort {poort} antwoordde niet binnen 12 s",
                            "detail": "ffprobe liep in zijn tijdslimiet"}
            else:
                sporen = [r for r in uit.stdout.strip().splitlines() if r]
                if uit.returncode == 0 and sporen:
                    uitkomst = {"ok": True,
                                "tekst": (f"SRT-poort {poort} bereikbaar — "
                                          f"{len(sporen)} spoor(en): "
                                          + ", ".join(sporen)),
                                "detail": uit.stderr.strip()[:200]}
                else:
                    regels = (uit.stderr or "").strip().splitlines()
                    reden = (regels[-1][:200] if regels
                             else f"ffprobe gaf code {uit.returncode}")
                    uitkomst = {"ok": False,
                                "tekst": f"SRT-poort {poort} levert geen leesbare stream",
                                "detail": reden}
        else:
            uitkomst = self._udp_probe(host, poort)

        uitkomst.update({"poort": poort, "adres": adres, "tijd": time.time()})
        with self.slot:
            stroom = self.streams.get(naam)
            if stroom is not None:
                stroom["controle"] = uitkomst
        return uitkomst

    def _udp_probe(self, host: str, poort: int) -> dict:
        """Terugval als ffprobe ontbreekt: alleen kijken of de UDP-poort opengaat."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(2)
                s.connect((host, poort))
                s.send(b"\x00")
        except OSError as fout:
            return {"ok": False,
                    "tekst": f"UDP-poort {poort} niet bereikbaar",
                    "detail": str(fout)[:200]}
        return {"ok": True,
                "tekst": (f"UDP-poort {poort} verzendt (SRT is UDP; installeer "
                          "ffprobe voor een echte leesproef)"),
                "detail": ""}

    # --------------------------------------------------------------- staat --
    def _een(self, naam: str) -> dict:
        s = self.streams[naam]
        loopt = bool(s["proc"] and s["proc"].poll() is None)
        host = self.relay.get("host") or "127.0.0.1"
        return {"naam": s["naam"], "bron": s["bron"], "poort": int(s["poort"]),
                "loopt": loopt, "gestart": s.get("gestart"),
                "gestopt": s.get("gestopt"), "fout": s.get("fout"),
                "controle": s.get("controle"),
                "srt": f"srt://{host}:{s['poort']}?streamid=read:{s['naam']}",
                "srt_uitzenden": (f"srt://{host}:{s['poort']}"
                                  f"?streamid=publish:{s['naam']}:<gebruiker>:<wachtwoord>")}

    def alles(self) -> list[dict]:
        with self.slot:
            namen = list(self.streams)
        return [self._een(n) for n in sorted(namen)]

    def sluit(self) -> None:
        with self.slot:
            namen = list(self.streams)
        for naam in namen:
            try:
                self.stop(naam)
            except ValueError:
                pass


# ------------------------------------------------------------- opdrachtregel --


def _lees_env(pad: str) -> dict:
    """Kleine lezer voor de installatiebestanden (sleutel=waarde per regel)."""
    uit: dict[str, str] = {}
    if not os.path.exists(pad):
        return uit
    for regel in open(pad, encoding="utf-8", errors="replace"):
        regel = regel.strip()
        if not regel or regel.startswith("#") or "=" not in regel:
            continue
        sleutel, waarde = regel.split("=", 1)
        uit[sleutel.strip()] = waarde.strip().strip('"').strip("'")
    return uit


def _print(gegevens) -> None:
    print(json.dumps(gegevens, ensure_ascii=False, indent=1))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Streammanager van het uitzendbord")
    p.add_argument("--werk-dir", default=os.environ.get("SRT_WERK_DIR",
                                                        "/srv/streams/werk"))
    p.add_argument("--env", default=os.environ.get("SRT_UITZENDBORD_ENV",
                                                   "/opt/srt-relay/uitzendbord.env"))
    p.add_argument("--lijst", action="store_true", help="toon alle streams")
    p.add_argument("--toevoegen", nargs="+", metavar=("NAAM", "BRON"),
                   help="een stream toevoegen")
    p.add_argument("--poort", type=int, default=None,
                   help="SRT-poort bij --toevoegen (standaard: relay-poort)")
    p.add_argument("--start", metavar="NAAM")
    p.add_argument("--stop", metavar="NAAM")
    p.add_argument("--verwijder", metavar="NAAM")
    p.add_argument("--controleer", metavar="NAAM")
    args = p.parse_args(argv)

    env = _lees_env(args.env)
    relay = {"host": env.get("SRT_PUB_HOST", "127.0.0.1"),
             "poort": int(env.get("SRT_PORT") or STANDAARD_POORT),
             "gebruiker": env.get("PUB_USER", "tom"),
             "wachtwoord": env.get("SRT_PUB_PASS", "")}
    beheer = StreamBeheer(args.werk_dir, relay=relay, api=env.get("SRT_API"))

    try:
        if args.toevoegen:
            naam = args.toevoegen[0]
            bron = " ".join(args.toevoegen[1:])
            _print({"toegevoegd": beheer.voeg_toe(naam, bron, args.poort)})
        elif args.start:
            _print({"gestart": beheer.start(args.start)})
        elif args.stop:
            _print({"gestopt": beheer.stop(args.stop), "naam": args.stop})
        elif args.verwijder:
            _print({"verwijderd": beheer.verwijder(args.verwijder)})
        elif args.controleer:
            _print(beheer.controleer(args.controleer))
        else:
            _print({"streams": beheer.alles()})
    except ValueError as fout:
        print(f"fout: {fout}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
