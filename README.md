# 🦌 WildWacht – RTSP-Wildkamera mit Web-UI für Proxmox

Eigenständige Open-Source-Anwendung zur Tierbeobachtung über **RTSP-Streams** –
ohne Frigate, ohne NVR-Pflicht. WildWacht nimmt Kamerastreams direkt entgegen,
erkennt Bewegungen, speichert Snapshots (optional kurze H.264-Clips), bestimmt
Tierarten per KI und zeigt alles in einer **Web-UI mit sechs Reitern**.

Zusätzlich zu Bewegungserkennung, Clips und KI bringt WildWacht mit:
**Bewegungszonen** und **Tag/Nacht-Profile** pro Kamera, **Burst-Aufnahmen mit
Best-Frame-Auswahl**, **Clip-Pre-Roll**, automatisches Löschen von
„Leer“-Ereignissen und **Speicherkontingent**, **Benachrichtigungen per ntfy,
Webhook und MQTT/Home-Assistant-Discovery**, **manuelle Art-Korrektur** mit
**Arten-Steckbrief/Galerie**, **Bewegungs-Bounding-Box** pro Ereignis,
**Benachrichtigungsstatus mit manuellem Erneut-Senden**, **PWA-Installation**
(Manifest, Icons, Service-Worker) sowie optionalen **HTTP-Basic-Schutz**.

**KI-Grundlage:** [SpeciesNet](https://github.com/google/cameratrapai) v4.0.3b
(Whole-Image-Artenklassifikator, Apache-2.0, 65 Mio. Kamerafallen-Bilder,
2.498 Taxa) – als **ONNX-Modell mit ONNX Runtime** eingebunden, inklusive
**Geofencing auf Deutschland (`DEU`)**. Erkennt u. a. **Reh, Hase, Fuchs,
Waschbär, Dachs, Wildschwein, Rot-/Damwild, Igel, Eichhörnchen,
Stein-/Baummarder, Iltis, Hermelin, Mauswiesel, Marderhund, Nutria, Bisam,
Luchs, Wolf** sowie Menschen, Fahrzeuge und Vögel. Durch ONNX statt
PyTorch/MegaDetector braucht die Analyse **nur wenige Sekunden auf CPU** –
auch auf schwachen Servern ohne AVX2 (z. B. Celeron J4105: ca. 3–4 s).

> Die KI-Einordnung ist eine Vorschlags- und Filterhilfe, keine Garantie.
> Ereignisse können in der UI bestätigt, als Fehlalarm markiert oder gelöscht
> werden. Ohne `--no-ai` werden Ereignisse trotzdem immer gespeichert, auch
> wenn das Modell noch lädt oder nicht verfügbar ist.

## Community-Scripts-Check

`community-scripts/ProxmoxVE` hat **kein** Wildkamera-/Wildtier-Script
(Stand 17.12.2026: nur `ct/frigate.sh` und `ct/camera-ui.sh` – andere Themen).
Deshalb dieses eigene Projekt im Community-Scripts-Stil. **Kein Docker** –
Backend (Python-venv) und Frontend (React/Vite-Build) laufen nativ im LXC.

## Schnellstart (auf dem Proxmox-Host als root)

```bash
bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/WildWachtServer/main/install/wildwacht.sh)"
```

Mit Optionen direkt hinter dem schließenden Anführungszeichen:

```bash
bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/WildWachtServer/main/install/wildwacht.sh)" \
  --id 250 --port 8786 --memory 4096 --rootfs 16 --ip 10.120.1.250/24 --gateway 10.120.1.1
```

Ohne KI (spart RAM und Disk, zeichnet Ereignisse nur ohne Artbestimmung auf):

```bash
bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/WildWachtServer/main/install/wildwacht.sh)" --no-ai
```

Optionaler Passwortschutz (HTTP Basic) für die Web-UI:

```bash
bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/WildWachtServer/main/install/wildwacht.sh)" \
  --auth-user admin --auth-password 'SicheresPasswort'
```

Später entfernen: gleicher Befehl mit `--update --id <CTID> --no-auth`.
`/health` bleibt für Healthchecks immer ohne Login erreichbar.

**Was das Script tut:**

1. wählt automatisch die nächste freie CT-ID (`pvesh nextid`, prüft `pct` **und**
   `qm`), ein Debian-12/13-Template und den Storage (**Thin-Pools bevorzugt**).
2. erstellt einen **unprivilegierten** LXC (Standard: 2 vCPU, 4096 MB RAM,
   1024 MB Swap, 16 GB Disk, `onboot=1`, `nesting=1,keyctl=1`).
3. installiert im Container Python-venv + Abhängigkeiten (FastAPI, OpenCV
   headless, **ONNX Runtime für SpeciesNet** – außer bei `--no-ai`), `ffmpeg`
   und baut das React/Vite-Frontend einmalig mit `npm ci && npm run build`.
4. richtet den Systemuser `wildwacht`, `/var/lib/wildwacht` (SQLite + Medien +
   `models/`) und die systemd-Unit `wildwacht.service` ein.
5. prüft `/health` (HTTP 200) im Container und vom Host, aktiviert Autostart und
   gibt URL, CT-ID, Ressourcen und nächste Schritte aus.

**Schritt für Schritt nach dem Paste:** Abfragen (Enter = Standard) → Template →
CT-Erstellung → Pakete/venv/KI/Frontend-Build im CT (dauert einige Minuten,
ONNX Runtime/Modell-Download je nach Leitung) → Dienst starten → Verifikation →
Zusammenfassung. Danach: UI öffnen, Tab **Kameras**, RTSP-URL eintragen,
Verbindung testen, speichern. Der erste KI-Lauf lädt das ONNX-Modell
(~215 MB) einmalig von HuggingFace (WildWacht zeigt den Status unter
**Einstellungen → KI-Erkennung**).

## Ressourcen

| Lastprofil | vCPU | RAM | Disk (CT) |
|---|---|---|---|
| Standard (WildWacht + SpeciesNet ONNX, 1–3 Kameras) | 2 | 4096 MB | 16 GB |
| Knapp / ohne KI (`--no-ai --memory 2048 --rootfs 8`) | 2 | 2048 MB | 8 GB |
| Viele Kameras / längere Aufbewahrung | 2–4 | 4096–8192 MB | 20–32 GB |

Swap-Default: 1024 MB (Puffer für den einmaligen npm-Build). KI läuft auf
CPU (kein GPU-Passthrough in LXC) über ONNX Runtime – **ohne AVX2-Zwang**:
auf einem Celeron J4105 (2 vCPU) ca. 3–4 s pro Ereignis, auf modernerer CPU
unter 1 s. Empfohlen sind 2 vCPU und 4 GB RAM; das ONNX-Modell belegt
~215 MB Disk (Download beim ersten Start) und ~0,8 GB RAM. Für die Erkennung
reicht bei den Kameras ein **Substream** mit geringerer Auflösung.
Speicherplatz wächst mit Ereignissen/Clips – `retention_days` (Standard
30 Tage) räumt automatisch auf.

## Optionen

```bash
bash -c "$(wget -qLO - .../install/wildwacht.sh)" --id 250 --port 8786 --no-ai --country DEU
```

| Option | Default | Bedeutung |
|---|---|---|
| `--id ID` | nächste freie ID | Container-ID (prüft `pct` **und** `qm`) |
| `--hostname NAME` | `wildwacht` | CT-Hostname |
| `--storage NAME` | automatisch (Thin-Pool zuerst) | Rootfs-Storage; Host-Root vermeiden |
| `--rootfs GB` | 16 | Disk-Größe |
| `--cores N` | 2 | vCPUs |
| `--memory MB` | 4096 | RAM |
| `--swap MB` | 1024 | Swap |
| `--bridge BR` | `vmbr0` | Linux-Bridge |
| `--ip CIDR` | DHCP | statische IP, z. B. `--ip 10.120.1.250/24` |
| `--gateway GW` | – | Gateway (nur mit `--ip`) |
| `--password PW` | generiert | Root-Passwort des CTs |
| `--privileged` | unprivileged | Privileged Container (nicht empfohlen) |
| `--force` | – | vorhandenen CT gleichen Hostnamens löschen + neu anlegen |
| `--port PORT` | 8786 | Web-UI/API-Port (≥ 1024) |
| `--no-ai` / `--ai` | KI an | ONNX Runtime nicht installieren / installieren |
| `--country CODE` | `DEU` | ISO-3166-1-alpha-3 für SpeciesNet-Geofencing |
| `--auth-user NAME` | – | HTTP-Basic-Benutzer für die Web-UI (nur mit Passwort) |
| `--auth-password PW` | – | HTTP-Basic-Passwort (4–200 Zeichen, ohne Leerzeichen/Anführungszeichen) |
| `--no-auth` | – | Basic-Schutz entfernen (bei `--update`) |
| `--update` | – | Code + Frontend neu bauen, **Daten bleiben** (Auth-Optionen bleiben erhalten, sofern nicht überschrieben) |
| `--uninstall` | – | CT stoppen + löschen (**Daten gehen verloren**) |
| `--status` | – | CT-/Service-/Version-/HTTP-Status |
| `--non-interactive`, `--yes` | – | keine Rückfragen (Defaults + Env-Vars) |
| `--debug` | – | vollständiges `bash -x`-Trace |

Umgebungsvariablen: `CTID CPU RAM DISK SWAP UNPRIV BRIDGE STATIC_IP GATEWAY
STORAGE CT_PASSWORD PORT AI_ENABLED COUNTRY HOSTNAME_CT AUTH_USER AUTH_PASSWORD`.

## Was im Container läuft

| Komponente | Aufgabe | Ports |
|---|---|---|
| **WildWacht** (FastAPI + SQLite + React-UI) | RTSP-Capture (OpenCV), Bewegungsmelder mit Zonen + Tag/Nacht-Profil, Burst/Best-Frame, Snapshots, H.264-Clips mit Pre-Roll (`ffmpeg`), KI-Worker, Benachrichtigungs-Worker (ntfy/Webhook/MQTT), REST-API, PWA-Web-UI | 8786 (nur LAN/VPN!) |
| **SpeciesNet ONNX** (ONNX Runtime im venv, User `wildwacht`) | Whole-Image-Artenklassifikator v4.0.3b, Geofencing nach Ländercode | ausgehend (erster Modell-Download von HuggingFace) |
| **MQTT-Client** (`paho-mqtt`, optional) | Event-/State-Publish + Home-Assistant-Discovery, nur wenn in der UI aktiviert | ausgehend zu Broker (Port 1883 o. ä.) |

Dateien im Container:

- App/Code: `/opt/wildwacht` (bleibt bei `--update` erhalten)
- Daten: `/var/lib/wildwacht` (SQLite `wildwacht.sqlite3`, `media/events/…`,
  ONNX-Modell unter `models/`)
- Runtime-Env: `/opt/wildwacht/.env.runtime` (Modus `640`, enthält Port,
  KI-/Länder-Einstellungen sowie ggf. `WILDWACHT_AUTH_USER`/`_PASSWORD`;
  Kamera-Zugangsdaten und Benachrichtigungs-Einstellungen stehen in der SQLite-DB)
- Unit: `/etc/systemd/system/wildwacht.service`

### Web-UI – Reiter

- **Übersicht:** Kameras online, Ereignisse heute/gesamt, Arten heute,
  ungeprüfte Ereignisse, letzte Beobachtungen, Aktivität der letzten 7 Tage,
  Top-Arten, Kamera- und KI-Status.
- **Live:** Kacheln aller Kameras mit Livebild (MJPEG, ~5 Bilder/s),
  Status/FPS/letztes Bild, Großansicht.
- **Ereignisse:** Filter nach Kamera, Kategorie, Art, Zeitraum, „nur ungeprüft"
  und Suche; Galerie mit Snapshot/Clip und Hinweis auf Burst-Bilder;
  Detailansicht mit **Burst-Filmstreifen** (alle Frames + Clip durchschaltbar),
  **Bewegungsrahmen** (Bounding-Box der auslösenden Bewegung, ein-/ausblendbar),
  KI-Kandidaten, Konfidenz, **Benachrichtigungsstatus** (gesendet/gefiltert/
  Fehler) mit **„Erneut benachrichtigen“**, **Art manuell korrigieren**
  (häufige Arten als Auswahl oder Freitext, Kategorie, englischer/
  wissenschaftlicher Name), **Bestätigen**, **Fehlalarm**, **Löschen**;
  CSV-Export.
- **Arten:** erkannte Arten mit Häufigkeit, Kategorie, erstem/letztem Besuch;
  Filter Tiere/Menschen/Fahrzeuge; Klick öffnet **Steckbrief mit Galerie**
  (Häufigkeit, Ø-Konfidenz, Erst-/Letztbeobachtung, bester Snapshot, alle
  Ereignisse der Art).
- **Kameras:** RTSP-Streams anlegen/bearbeiten/löschen, Verbindung testen,
  Bewegungsempfindlichkeit, Cooldown, **Tag/Nacht-Profil** (eigene Empfindlichkeit
  + Cooldown für Nacht/IR, automatisch über Bildhelligkeit/Farbigkeit erkannt),
  **Bewegungszonen-Editor** (Rechtecke direkt auf dem Livebild aufziehen),
  aktiv/inaktiv.
- **Einstellungen:** Aufbewahrungstage, Clip an/aus + Länge + **Pre-Roll**,
  **Burst-Frames/Intervall**, **„Leer“-Ereignisse automatisch löschen**,
  **Speicherkontingent (MB)**, Ländercode, **Benachrichtigungen** (ntfy-URL/
  Topic/Token, Webhook-URL/Secret, MQTT-Broker inkl. Zugangsdaten, Präfixe,
  HA-Discovery, Filter nach Kategorien/Arten/Mindestkonfidenz, öffentliche
  Basis-URL, Status und **Testnachricht**), KI-Status (inkl. „Modell erneut
  laden“), System- und Speicherstatus.

### Features im Detail

- **Bewegungszonen:** normierte Rechtecke pro Kamera (`motion_zones`); die
  Bewegungsstärke wird relativ zur Zonenfläche berechnet. Ohne Zonen gilt die
  ganze Bildfläche. Bis zu 20 Zonen pro Kamera.
- **Tag/Nacht-Profil:** `is_night_frame` erkennt dunkle/farblose IR-Bilder;
  nachts gelten optional `night_sensitivity` und `night_cooldown_seconds`
  (z. B. weniger empfindlich + längerer Cooldown gegen Nachtrauschen).
- **Burst & Best-Frame:** 1–5 Frames im Abstand `burst_interval_ms`; die KI
  klassifiziert bis zu 5 Frames, bewertet Tier > Mensch/Fahrzeug > unbekannt >
  Leer und setzt den besten Frame als Snapshot (`frames`, `frame_urls`).
- **Clip-Pre-Roll:** Ringpuffer der Vorschau-Frames (`clip_preroll_seconds`,
  0–10 s) wird vor dem auslösenden Frame an ffmpeg geschrieben.
- **Leer-Autolöschung & Kontingent:** `drop_blank_events` löscht „Leer“-Events
  nach einer Schonfrist (Clip + Pre-Roll + 15 s, sonst 5 s);
  `storage_quota_mb` löscht bei Überschreitung die ältesten Ereignisse inkl.
  Dateien.
- **Benachrichtigungen:** `NotificationWorker` prüft neue Ereignisse im
  Sekundentakt, filtert nach `notify_categories`, `notify_species`
  (Kommateilstrings) und `notify_min_confidence`. Kanäle:
  - **ntfy:** JSON-POST an `{server}` mit `topic`, `title`, `message`,
    `priority`; optional Bearer-Token.
  - **Webhook:** JSON `{app, version, event, title, message}` mit Header
    `X-WildWacht-Secret`.
  - **MQTT/Home Assistant:** Event (nicht retained) auf `{prefix}/event`,
    Zustand (retained) auf `{prefix}/state`, Availability + LWT auf
    `{prefix}/availability`, sechs Discovery-Sensoren unter
    `{discovery_prefix}/sensor/wildwacht/{id}/config` (letzte Art, letztes
    Ereignis, Konfidenz, Ereignisse heute/gesamt, Kameras online).
  - `/api/notify/test` schickt eine Testnachricht mit den übergebenen
    Einstellungen (überschreibt die gespeicherten nur für den Test).
  - **Status & Erneut senden:** Nach dem Versand speichert `notify_info` das
    Ergebnis (`ntfy:ok; webhook:ok; mqtt:ok`), bei Filter-Ausschluss
    `gefiltert`, ohne aktive Kanäle `kein Kanal konfiguriert`, bei Fehlern
    `FEHLER:…`. Die Ereignis-Detailansicht zeigt dies an und bietet
    **„Erneut benachrichtigen“** (`POST /api/events/{id}/notify`), das das
    Ereignis unabhängig von den Filtern über alle aktivierten Kanäle sendet.
- **Bewegungs-Bounding-Box:** Bei jedem ausgelösten Ereignis wird die
  Bounding-Box der geänderten Pixel (innerhalb der Zonen) auf 160×120
  berechnet, normiert als `motion_bbox {x,y,w,h}` gespeichert und in der
  Ereignis-Detailansicht als gelber Rahmen über dem Snapshot angezeigt
  (abschaltbar).
- **Art-Korrektur:** `PATCH /api/events/{id}` mit `species_de`/`species_en`/
  `scientific_name`/`category` setzt automatisch `manual_override`; die UI
  bietet 29 häufige Arten (Reh, Rothirsch, Damhirsch, Wildschwein, Feldhase,
  Wildkaninchen, Rotfuchs, Waschbär, Dachs, Stein-/Baummarder, Iltis, Hermelin,
  Mauswiesel, Marderhund, Fischotter, Luchs, Wolf, Igel, Eichhörnchen, Nutria,
  Bisamratte, Biber, Wildkatze, Hauskatze, Haushund, Mensch, Fahrzeug, Leer).
- **PWA:** Manifest (`/manifest.webmanifest`), Service-Worker (`/sw.js`,
  registriert nur in sicheren Kontexten), Icons (`/icons/*`) und
  `/favicon.ico`; auf Smartphones zum Homescreen hinzufügbar (HTTPS nötig).
- **HTTP Basic (optional):** `WILDWACHT_AUTH_USER`/`WILDWACHT_AUTH_PASSWORD`
  aktivieren eine Middleware für alle Routen außer `/health`; die UI zeigt
  „Passwortschutz aktiv“ in der Seitenleiste.

### API (Auszug)

- `GET /health` – Healthcheck (`200`, JSON mit App-Version/KI-Status, immer ohne Login)
- `GET /api/overview`, `GET /api/species`, `GET /api/system`, `GET /api/ai/status`
- `GET /api/species/options`, `GET /api/species/detail?name=…&category=…`
- `GET/POST /api/cameras`, `PATCH/DELETE /api/cameras/{id}` (inkl.
  `night_sensitivity`, `night_cooldown_seconds`, `motion_zones`),
  `POST /api/cameras/test`, `POST /api/cameras/{id}/test`
- `GET /api/cameras/{id}/snapshot.jpg`, `GET /api/cameras/{id}/stream.mjpg`
- `GET /api/events` (Filter: `camera_id`, `category`, `species`, `reviewed`,
  `false_positive`, `q`, `since`, `until`, `limit`, `offset`),
  `GET/PATCH/DELETE /api/events/{id}`, `GET /api/events/export.csv`,
  `GET /api/events/{id}/snapshot.jpg`, `GET /api/events/{id}/clip.mp4`,
  `GET /api/events/{id}/frame/{index}.jpg`,
  `POST /api/events/{id}/notify` (erneut benachrichtigen, ignoriert Filter)
- `GET/PUT /api/settings`, `POST /api/ai/retry`
- `GET /api/notify/status`, `POST /api/notify/test`
- PWA/Assets: `GET /manifest.webmanifest`, `GET /sw.js`, `GET /icons/{file}`,
  `GET /favicon.ico`, `GET /favicon.svg`

## KI & deutsche Arten

- Standard-Backend ist **SpeciesNet v4.0.3b (ONNX)** über `onnxruntime`
  (kein PyTorch, kein MegaDetector). Beim ersten Start lädt WildWacht die
  Modellgewichte (`speciesnet-v4.0.3b-full_image.onnx`, ~215 MB) von
  HuggingFace nach `/var/lib/wildwacht/models/`; **einmalige
  Internetverbindung nötig**, danach offline nutzbar. Labels, Taxonomie und
  Geofencing-Regeln (Release 20260609, Apache-2.0) sind im Repo unter
  `app/data/` enthalten.
- Threads: `WILDWACHT_ONNX_THREADS` (Default 2). Modell manuell vorab
  ablegen: `WILDWACHT_AI_ONNX_FILE=/pfad/modell.onnx` oder eigene URL via
  `WILDWACHT_AI_ONNX_URL`.
- Optionales Alt-Backend: `WILDWACHT_AI_BACKEND=speciesnet` nutzt das
  PyTorch-Paket `speciesnet` (MegaDetector + always_crop-Klassifikator) – nur
  für leistungsfähige CPUs mit AVX2 und manueller Installation von
  `torch`/`speciesnet`; der Installer richtet es nicht mehr ein.
- `--country DEU` aktiviert das Geofencing: unplausible Arten anderer Kontinente
  werden herausgefiltert. Ländercode später in der UI änderbar (z. B. `AUT`,
  `CHE`).
- Die deutschen Anzeigenamen werden in `app/species.py` auf die englischen
  SpeciesNet-Namen gemappt; unbekannte Arten erscheinen mit englischem Namen.
- Menschen/Fahrzeuge werden als eigene Kategorien gespeichert, aber getrennt
  von Tieren angezeigt/filterbar.
- `--no-ai`: keine KI-Abhängigkeiten; Ereignisse werden mit `ai_status =
  disabled` gespeichert. Ein Nachtrag der KI-Installation ist über
  Installer-Updates nicht vorgesehen – dafür ggf. neu aufsetzen (oder
  `onnxruntime` im venv nachinstallieren und `WILDWACHT_AI_ENABLED=1` setzen).
- Modell-Fehler (z. B. kein Download möglich) sieht man in der UI; die
  Ereignisse bleiben mit `ai_status = pending` erhalten und werden nachgeladen,
  sobald das Modell bereit ist. „Modell erneut laden“ setzt einen Fehler zurück
  und startet den Download erneut.

## Update / Status / Deinstall

```bash
# Update (Code + Frontend neu bauen, Kameras/Ereignisse/Einstellungen bleiben)
bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/WildWachtServer/main/install/wildwacht.sh)" --update --id <CTID>

# Status
... --status --id <CTID>

# Deinstallation (Container + alle Daten werden gelöscht!)
... --uninstall --id <CTID> --yes
```

## Sicherheit & Betrieb

- **Standardmäßig kein Login** (bewusst, nur LAN/VPN betreiben – niemals direkt
  ins Internet exponieren). Optional lässt sich per Installer ein
  **HTTP-Basic-Schutz** setzen (`--auth-user` + `--auth-password`; `/health`
  bleibt frei); die UI kann Kameras anlegen und RTSP-Zugangsdaten
  anzeigen/bearbeiten. HTTP Basic schützt nur bei HTTPS/vertrauenswürdigem
  Netz ausreichend – für Exposition zusätzlich Reverse-Proxy mit TLS setzen.
- RTSP-URLs mit Zugangsdaten sowie ggf. ntfy-/Webhook-/MQTT-Geheimnisse werden
  in `/var/lib/wildwacht/wildwacht.sqlite3` gespeichert (Dateirechte durch
  `wildwacht`-User begrenzt). In der UI werden Passwörter in der Kameraliste
  maskiert; API-Antworten maskieren keine Secrets – UI/API nur im LAN/VPN
  erreichbar halten.
- App läuft als eigener Systemuser `wildwacht`, nicht als root; systemd-Unit
  mit `NoNewPrivileges`, `ProtectSystem=full`, `ProtectHome`, `ReadWritePaths`.
- Vorher **Backup/Snapshot** der bestehenden CTs/VMs bzw. PVE-Konfiguration
  machen.
- Kamera-Netzwerk: Der Container muss die RTSP-Kameras über `vmbr0` erreichen
  können (Port 554/8554 o. ä.); ggf. Firewall-Regeln auf dem Host prüfen.
- ffmpeg-Clips sind optional; ohne `ffmpeg` (oder bei Fehlern) bleiben
  Snapshots erhalten.
- Benachrichtigungen senden nur nach außen, wenn in der UI konfiguriert und
  aktiviert; der MQTT-Client verbindet sich nur bei `notify_mqtt_enabled`.
  `POST /api/notify/test` prüft die Kanäle mit den Formularwerten, ohne sie
  dauerhaft zu speichern.

## Bekannte Stolpersteine (LXC)

| Thema | Hinweis |
|---|---|
| KI auf CPU | SpeciesNet läuft als ONNX-Modell über ONNX Runtime ohne GPU und ohne AVX2-Pflicht; auf einem Celeron J4105 ca. 3–4 s pro Ereignis. Threads in `WILDWACHT_ONNX_THREADS` (Default 2) steuerbar. |
| Modell-Download | Erster Start braucht Internet zu `huggingface.co` (~215 MB); Modell wird in `/var/lib/wildwacht/models/` gecacht. Bei blockiertem Egress Modell vorab ablegen (`WILDWACHT_AI_ONNX_FILE`). |
| Disk | ONNX Runtime (~20 MB) + Modell (~215 MB); Default 16 GB reicht komfortabel. Medien wachsen mit Aufbewahrung. |
| DNS | Installer prüft DNS im CT und setzt bei Bedarf einen Fallback in `/etc/resolv.conf` (wie Community-Scripts). |
| RTSP-URL | Zugangsdaten mit Sonderzeichen URL-encoden (`@`, `:`, `/`); Substream nutzen. `POST /api/cameras/test` prüft die Verbindung. |
| Kein Login | Standardmäßig offen – UI nur im LAN/VPN betreiben; optional HTTP Basic via `--auth-user`/`--auth-password` (für Exposition zusätzlich TLS-Proxy). Beschreibung der HTTP-Basic-Absicherung: `curl -u admin:PW http://IP:8786/api/overview`. |

## Entwicklung & Tests

```bash
# Backend-Tests (lokal; ggf. PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 bei alten Plugins)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -m pytest -q

# Installer-Syntax + Shellcheck + Mock-Harness (200 Checks)
bash -n install/wildwacht.sh
shellcheck -S warning install/wildwacht.sh
bash harness/run.sh

# Frontend bauen
cd web && npm ci && npm run build
```

Teststatus (18.12.2026):

- **pytest:** 86/86 grün (Bewegung inkl. Zonen + Tag/Nacht-Heuristik +
  Bounding-Box, Burst/Best-Frame, Clip-Pre-Roll, Leer-Autolöschung,
  Speicherkontingent, Benachrichtigungen inkl. ntfy/Webhook/MQTT/HA-Discovery,
  Filter + „gefiltert“-Status, CONNACK-Wait, manuelles Erneut-Senden,
  Art-Korrektur/Steckbrief, PWA/Static, Auth-Middleware, KI-Worker inkl.
  Stop/Join-Regression, ONNX-Backend/Geofencing, Retention, Kamera-Trigger,
  API-CRUD/Filter/CSV, Settings)
- **Mock-Harness:** 200/200 Checks grün (Installer-Optionen inkl. Auth
  `--auth-user/--auth-password/--no-auth`, Install-Happy-Path,
  Storage-/Template-Wahl, KI/`--no-ai`, Update inkl. Auth-Erhalt, Status,
  Uninstall, DNS-Fallback, Autostart, Fehlerkette)
- **Frontend:** Vite-Build erfolgreich; Browser-Smoke-Test (Playwright,
  Chromium) über alle sechs Reiter inkl. Ereignis-Modal mit Burst-Filmstreifen
  und Art-Korrektur, Arten-Steckbrief/Galerie, Bewegungszonen-Editor
  (Rechteck auf Livebild aufziehen + speichern), Benachrichtigungs-Panel mit
  Testnachricht – ohne Konsolen-/Seitenfehler.
- **Echter Proxmox-Lauf (Proxmox VE 9.1.1, Host mit Intel Celeron J4105,
  CT 112 `wildwacht` @ 10.120.1.59:8786):**
  - Frischer One-Liner-Lauf (2 vCPU, 4096 MB, 16 GB `local-lvm`, `onboot=1`):
    Installation ✅, Frontend-Build im CT ✅, ONNX Runtime 1.32.0 statt Torch
    installiert (nur **2,6 GB** belegt), Modell-Download von HuggingFace
    (~215 MB) und Laden ✅.
  - Echte RTSP-Kamera (Sonoff B1P mit thingino, `rtsp://…@192.168.178.34:554/ch0`):
    Verbindungstest ✅ (1920×1080), Livebild ~18–33 fps, Snapshot und
    MJPEG-Stream ✅.
  - **Update 17.12.2026 → 18.12.2026** per veröffentlichtem One-Liner
    (`--update --id 112 --non-interactive`): DB-Migration erfolgreich,
    bestehendes Reh-Ereignis (57 %, *Capreolus capreolus*) und Einstellungen
    erhalten, `paho-mqtt 2.2.0` im venv, ONNX-Modell `ready` nach wenigen
    Sekunden.
  - **Bewegungszonen + Tag/Nacht live:** PATCH mit Zonen/`night_sensitivity`
    wird gespeichert; im UI-Editor Rechteck auf dem Livebild aufgezogen und
    gespeichert ✅; Nachtstatus (`night: false` tagsüber) im Kamerastatus ✅.
  - **Ereignisaufnahme live:** Beim kurzzeitigen Aktivieren der Kamera
    entstand ein echtes Ereignis mit **3 Burst-Frames** (Basis + `-f2` + `-f3`),
    H.264-**Clip (9 s, ~0,9 MB, inkl. Pre-Roll)** und ONNX-Klassifikation
    „Leer“ (97,9 %). Blank-Filter hat die Benachrichtigung korrekt
    unterdrückt; Test-Event danach gelöscht.
  - **Benachrichtigungen live:** lokaler Capture-Server im CT empfing
    ntfy-POST (`Bearer tk_livetest`, Topic, Titel, Nachricht) und
    Webhook-POST mit `X-Wildwacht-Secret` ✅; temporärer Mosquitto-Broker im CT
    empfing Event, State, Availability und **6 HA-Discovery-Sensoren** unter
    `homeassistant/sensor/wildwacht/…/config` ✅. Der `NotificationWorker` hat
    ein eingespieltes Ereignis real zugestellt (`notify_info: ntfy:ok;
    webhook:ok; mqtt:ok`), Filter (Kategorie, Mindestkonfidenz, Art) haben
    Ereignisse korrekt ohne Versand übersprungen ✅. Test-Broker/Capture-Server
    danach entfernt, Einstellungen zurückgesetzt.
  - **Art-Korrektur + Steckbrief live:** manuelle Korrektur auf „Luchs“ setzte
    `manual_override=true`, `reviewed=true`; `/api/species/options` lieferte 29
    Arten; `/api/species/detail` lieferte Steckbrief + Galerie; UI-Korrektur
    und Steckbrief-Modal funktionierten ✅.
  - **PWA live:** `/manifest.webmanifest`, `/sw.js`, `/favicon.ico`,
    `/favicon.svg` und `/icons/icon-192.png` liefern HTTP 200 mit korrektem
    Content-Type ✅.
  - **HTTP Basic live:** Update mit `--auth-user admin --auth-password …`:
    `/health` 200 ohne Login, `/api/overview` + `/` 401 mit
    `WWW-Authenticate: Basic realm="WildWacht"` ohne Login, 200 mit
    Zugangsdaten, 401 bei falschem Passwort; UI zeigte „Passwortschutz aktiv“
    ✅; `--status` meldete „HTTP Basic aktiv (Benutzer: admin)“ ✅. Danach mit
    `--no-auth` zurückgesetzt (`auth_enabled: false`, API wieder offen) ✅.
  - **Reboot-Test:** `pct reboot 112` → `/health` nach 6 s, onboot weiter 1,
    KI `ready` aus Cache, Ereignis 2, Einstellungen und Kamera-Zustand
    erhalten ✅.
  - **v1.2 (Bounding-Box + Benachrichtigungsstatus) live:** Update auf 1.2.0
    (DB-Migration `motion_bbox`), Test-Ereignis mit Bounding-Box eingespielt:
    Filter `person` bei Tier-Ereignis → Worker markiert `notify_info:
    "gefiltert"` ohne Versand; UI zeigt „gefiltert – nicht gesendet“,
    gelben Bewegungsrahmen (ein-/ausblendbar) und sendet per **„Erneut
    benachrichtigen“** trotz Filter an den lokalen Webhook (`notify_info:
    "webhook:ok"`, Header `X-Wildwacht-Secret`, 0 Konsolenfehler) ✅;
    Test-Event + Capture-Server entfernt, Einstellungen zurückgesetzt;
    erneuter Reboot-Test ✅.
  - Hinweis: Der Test wird mit einer echten B1P-Kamera durchgeführt; das
    Reh-Testbild wurde für die KI-Verifikation als Ereignis eingespielt. Die
    Testkamera ist nach dem Test deaktiviert (Nachtrauschen erzeugt sonst viele
    „Leer“-Ereignisse); mit Zonen + Nachtprofil lässt sich das künftig
    eindämmen.

## Lizenz

MIT – siehe [`LICENSE`](LICENSE). SpeciesNet steht unter Apache-2.0 (Google).
Das ONNX-Modell stammt vom HuggingFace-Export
[`sasakiuri/speciesnet-v4.0.3b-onnx`](https://huggingface.co/sasakiuri/speciesnet-v4.0.3b-onnx)
(Apache-2.0); Labels, Taxonomie und Geofencing-Regeln (Release 20260609)
liegen unter `app/data/` (siehe [`app/data/README.md`](app/data/README.md)).
