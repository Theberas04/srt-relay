#!/usr/bin/env python3
"""Testbank voor de streammanager (dashboard/streambeheer.py) en de web-UI.

    python3 tests/test-streammanager.py

Nagerekend:
  1. script-syntax: de Python van bord en streammanager compileert, en de
     shell-scripts zijn syntactisch in orde (bash -n)
  2. het dashboard bevat de nieuwe knoppen en beheerpaden
  3. de streammanager leest en schrijft zijn configuratie (streams.json)
  4. het dashboard bevat geen enkele externe CDN-verwijzing
  5. (eromheen) de beheerpaden van het bord doen het echt: toevoegen, lijst,
     starten, stoppen en verwijderen via HTTP
"""

from __future__ import annotations

import base64
import glob
import json
import os
import py_compile
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HIER = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HIER)
DASH = os.path.join(REPO, "dashboard")
sys.path.insert(0, DASH)
import streambeheer  # noqa: E402

GOED = 0
FOUT = 0


def ok(tekst: str) -> None:
    global GOED
    GOED += 1
    print(f"  ok   {tekst}")


def mis(tekst: str) -> None:
    global FOUT
    FOUT += 1
    print(f"  FOUT {tekst}")


def eis(waar: bool, tekst: str) -> None:
    ok(tekst) if waar else mis(tekst)


def vrij_poort() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def haal(url: str, methode: str = "GET", lichaam=None, wachtwoord: str = ""):
    gegevens = None
    koppen = {}
    if lichaam is not None:
        gegevens = json.dumps(lichaam).encode()
        koppen["Content-Type"] = "application/json"
    if wachtwoord:
        koppen["Authorization"] = "Basic " + base64.b64encode(
            f"tom:{wachtwoord}".encode()).decode()
    verzoek = urllib.request.Request(url, data=gegevens, headers=koppen, method=methode)

    def uit(antwoord):
        try:
            return antwoord.status, json.loads(antwoord.read() or b"{}")
        except ValueError:
            return antwoord.status, {}

    try:
        with urllib.request.urlopen(verzoek, timeout=30) as a:
            return uit(a)
    except urllib.error.HTTPError as fout:
        return uit(fout)


# 1 ------------------------------------------------------------------ syntax --
def test_syntax() -> None:
    print("\n== 1. script-syntax")
    for bestand in ("dashboard/uitzendbord.py", "dashboard/streambeheer.py",
                    "dashboard/streams.py", "hub/hub.py"):
        pad = os.path.join(REPO, bestand)
        try:
            py_compile.compile(pad, doraise=True)
            ok(f"python compileert: {bestand}")
        except py_compile.PyCompileError as fout:
            mis(f"python compileert niet: {bestand}: {fout}")
    if shutil.which("bash"):
        for bestand in ("srt-relay.sh", "guest-setup.sh", "tests/test-installer.sh"):
            pad = os.path.join(REPO, bestand)
            uit = subprocess.run(["bash", "-n", pad], capture_output=True, text=True)
            eis(uit.returncode == 0, f"bash -n {bestand}"
                + ("" if uit.returncode == 0 else f": {uit.stderr.strip()[:120]}"))
    else:
        ok("bash niet aanwezig — syntaxcontrole overgeslagen")


# 2 -------------------------------------------------------- dashboard-inhoud --
def test_dashboard_inhoud() -> None:
    print("\n== 2. het dashboard bevat de nieuwe bediening")
    bord = os.path.join(DASH, "bord.html")
    eis(os.path.exists(bord), "dashboard/bord.html bestaat")
    tekst = open(bord, encoding="utf-8").read()
    for nodig, waarom in [
        ('id="beheerlijst"', "de lijst met streams"),
        ('id="knToevoegen"', "de knop om een stream toe te voegen"),
        ('id="beheerNaam"', "het naamveld"),
        ('id="beheerBron"', "het bronveld"),
        ('id="beheerPoort"', "het poortveld"),
        ('Streams beheren', "de kop van de streammanager"),
        ('/api/beheer/', "de beheerpaden van de API"),
        ("tekenBeheer", "de tekentekst voor het beheer"),
        ("Controleer", "de knop om de SRT-poort te controleren"),
    ]:
        eis(nodig in tekst, f"bord.html bevat {waarom} ('{nodig}')")
    # de serverkant moet de beheerpaden ook echt kennen
    bord_py = open(os.path.join(DASH, "uitzendbord.py"), encoding="utf-8").read()
    for pad in ("/api/beheer/toevoegen", "/api/beheer/start", "/api/beheer/stop",
                "/api/beheer/verwijder", "/api/beheer/controleer"):
        eis(pad in bord_py, f"uitzendbord.py kent {pad}")


# 3 ---------------------------------------------------- configuratie lezen/schrijven
def test_configuratie() -> None:
    print("\n== 3. de configuratie wordt gelezen en geschreven")
    werk = tempfile.mkdtemp(prefix="beheertest-")
    try:
        beheer = streambeheer.StreamBeheer(
            werk, relay={"host": "127.0.0.1", "poort": 8890,
                         "gebruiker": "tom", "wachtwoord": "geheim"})
        eis(beheer.alles() == [], "een verse streammanager is leeg")

        beheer.voeg_toe("Camera Voordeur", "/srv/streams/bronnen/proef.mp4")
        eis(beheer.alles()[0]["naam"] == "camera-voordeur",
            "de naam wordt schoon gemaakt (kleine letters, streepjes)")
        eis(os.path.exists(os.path.join(werk, "streams.json")),
            "het configuratiebestand streams.json staat op schijf")

        # het bestand moet een echte, leesbare inhoud hebben
        with open(os.path.join(werk, "streams.json"), encoding="utf-8") as f:
            inhoud = json.load(f)
        eis(inhoud["streams"][0]["bron"] == "/srv/streams/bronnen/proef.mp4",
            "de bron staat in het configuratiebestand")

        # een nieuwe manager leest dezelfde configuratie terug
        tweede = streambeheer.StreamBeheer(werk, relay={"wachtwoord": "geheim"})
        eis([s["naam"] for s in tweede.alles()] == ["camera-voordeur"],
            "een nieuwe streammanager leest de stream terug")
        eis(tweede.alles()[0]["poort"] == 8890,
            "de standaard SRT-poort wordt overgenomen")

        # poort-beheer
        tweede.voeg_toe("camera2", "rtsp://192.168.1.10:554/beeld", poort=8891)
        eis(tweede.alles()[1]["poort"] == 8891, "een eigen SRT-poort wordt bewaard")
        eis(tweede.alles()[1]["srt"].startswith("srt://"),
            "elke stream krijgt een SRT-adres")

        # dubbel toevoegen mag niet
        dubbel = False
        try:
            tweede.voeg_toe("camera2", "rtsp://x/y")
        except ValueError:
            dubbel = True
        eis(dubbel, "een dubbele naam wordt geweigerd")

        # verwijderen wist het ook uit het bestand
        tweede.verwijder("camera2")
        eis([s["naam"] for s in tweede.alles()] == ["camera-voordeur"],
            "verwijderen haalt de stream weg")
        derde = streambeheer.StreamBeheer(werk, relay={"wachtwoord": "geheim"})
        eis(len(derde.alles()) == 1, "de verwijdering is bewaard op schijf")

        # onbekende namen horen netjes te falen
        for aktie, fn in (("start", lambda: tweede.start("bestaat-niet")),
                          ("verwijder", lambda: tweede.verwijder("bestaat-niet"))):
            viel = False
            try:
                fn()
            except ValueError:
                viel = True
            eis(viel, f"{aktie} van een onbekende stream geeft een nette fout")
    finally:
        shutil.rmtree(werk, ignore_errors=True)


# 4 -------------------------------------------------------- geen CDN-verwijzing
def test_geen_cdn() -> None:
    print("\n== 4. geen enkele externe CDN-verwijzing in het dashboard")
    verboden_attr = re.compile(r'(?:src|href)\s*=\s*["\']https?://', re.I)
    verboden_import = re.compile(r'@import\s+(?:url\()?["\']?https?://', re.I)
    verboden_naam = re.compile(r'cdn\.|googleapis|gstatic|unpkg|jsdelivr|cloudflare|'
                               r'ajax\.|bootstrapcdn|cdnjs|fonts\.google', re.I)
    gevonden = []
    for pad in sorted(glob.glob(os.path.join(DASH, "*.html"))):
        for nr, regel in enumerate(open(pad, encoding="utf-8"), 1):
            if (verboden_attr.search(regel) or verboden_import.search(regel)
                    or verboden_naam.search(regel)):
                gevonden.append(f"{os.path.basename(pad)}:{nr}: {regel.strip()[:90]}")
    eis(os.path.exists(os.path.join(DASH, "bord.html")),
        "er is een dashboardpagina gevonden om te controleren")
    eis(not gevonden,
        "het dashboard laadt niets van buiten"
        + ("" if not gevonden else f" — gevonden: {gevonden}"))


# 5 ------------------------------------------------ de beheerpaden via HTTP -----
def test_beheerpaden(werk: str) -> None:
    print("\n== 5. de beheerpaden van het bord (via HTTP)")
    bronnen = os.path.join(werk, "bronnen")
    bordwerk = os.path.join(werk, "bordwerk")
    os.makedirs(bronnen, exist_ok=True)
    os.makedirs(bordwerk, exist_ok=True)
    # een klein proefbestand zodat 'starten' een echte bron heeft
    proef = os.path.join(bronnen, "proef.mp4")
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", "testsrc2=size=320x180:rate=25", "-t", "3", "-c:v", "libx264",
         "-preset", "ultrafast", "-pix_fmt", "yuv420p", proef],
        check=False, capture_output=True)

    env = os.path.join(werk, "bord.env")
    with open(env, "w") as f:
        f.write(f"BORD_WACHTWOORD=geheim123\nSRT_MEDIA_DIR={bronnen}\n"
                f"SRT_WERK_DIR={bordwerk}\nSRT_PUB_PASS=nepwachtwoord\n"
                f"SRT_PUB_HOST=127.0.0.1\nSRT_PORT=18890\n")

    poort = vrij_poort()
    logpad = os.path.join(werk, "bord.log")
    log = open(logpad, "w")
    proces = subprocess.Popen(
        [sys.executable, os.path.join(DASH, "uitzendbord.py"), "--env", env,
         "--poort", str(poort)],
        stdout=log, stderr=subprocess.STDOUT, text=True)
    basis = f"http://127.0.0.1:{poort}"
    try:
        klaar = False
        for _ in range(30):
            time.sleep(0.5)
            if proces.poll() is not None:
                break
            try:
                code, _ = haal(f"{basis}/", wachtwoord="geheim123")
                if code == 200:
                    klaar = True
                    break
            except Exception:                                    # noqa: BLE001
                pass
        if not klaar:
            mis("het bord start niet")
            log.flush()
            with open(logpad) as f:
                for r in f.read().splitlines()[-10:]:
                    print(f"    {r}")
            return
        ok("het bord start en antwoordt")

        code, staat = haal(f"{basis}/api/staat", wachtwoord="geheim123")
        eis(code == 200 and "beheer" in staat,
            "de staat van het bord bevat de streammanager")

        code, antwoord = haal(f"{basis}/api/beheer/toevoegen", "POST",
                              {"naam": "Proefkanaal", "bron": proef}, "geheim123")
        eis(code == 200 and antwoord["stream"]["naam"] == "proefkanaal",
            f"een stream toevoegen lukt ({antwoord.get('stream', {}).get('naam')})")

        code, gegevens = haal(f"{basis}/api/beheer", wachtwoord="geheim123")
        namen = [s["naam"] for s in gegevens.get("streams", [])]
        eis(namen == ["proefkanaal"], f"de stream staat in de beheerlijst ({namen})")
        eis("srt" in gegevens["streams"][0] and "poort" in gegevens["streams"][0],
            "de beheerlijst toont het SRT-adres en de poort")

        code, _ = haal(f"{basis}/api/beheer/start", "POST",
                       {"naam": "proefkanaal"}, "geheim123")
        eis(code == 200, "een stream starten lukt")
        time.sleep(2)
        code, gegevens = haal(f"{basis}/api/beheer", wachtwoord="geheim123")
        eis(any(s["naam"] == "proefkanaal" for s in gegevens["streams"]),
            "de gestarte stream is terug te vinden")

        code, _ = haal(f"{basis}/api/beheer/stop", "POST",
                       {"naam": "proefkanaal"}, "geheim123")
        eis(code == 200, "een stream stoppen lukt")

        code, _ = haal(f"{basis}/api/beheer/controleer", "POST",
                       {"naam": "proefkanaal"}, "geheim123")
        eis(code == 200, "de SRT-poort controleren lukt (resultaat in de UI)")

        code, _ = haal(f"{basis}/api/beheer/verwijder", "POST",
                       {"naam": "proefkanaal"}, "geheim123")
        eis(code == 200, "een stream verwijderen lukt")
        code, gegevens = haal(f"{basis}/api/beheer", wachtwoord="geheim123")
        eis(gegevens["streams"] == [], "de beheerlijst is weer leeg")

        code, _ = haal(f"{basis}/api/beheer/onbekend", "POST", {}, "geheim123")
        eis(code == 404, f"een onbekende beheeractie geeft 404 (kreeg {code})")
    finally:
        proces.terminate()
        try:
            proces.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proces.kill()
        log.close()


def main() -> int:
    werk = tempfile.mkdtemp(prefix="beheertest-")
    try:
        test_syntax()
        test_dashboard_inhoud()
        test_configuratie()
        test_geen_cdn()
        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            test_beheerpaden(werk)
        else:
            print("\n== 5. overgeslagen (ffmpeg/ffprobe niet aanwezig)")
    finally:
        shutil.rmtree(werk, ignore_errors=True)
    print(f"\n{GOED} controle(s) geslaagd, {FOUT} mislukt.")
    return 1 if FOUT else 0


if __name__ == "__main__":
    sys.exit(main())
