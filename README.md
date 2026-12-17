# 🦌 WildWacht – RTSP-Wildkamera mit Web-UI für Proxmox

Eigenständige Open-Source-Anwendung zur Tierbeobachtung über **RTSP-Streams** –
ohne Frigate, ohne NVR-Pflicht. WildWacht nimmt Kamerastreams direkt entgegen,
erkennt Bewegungen, speichert Snapshots (optional kurze H.264-Clips), bestimmt
Tierarten per KI und zeigt alles in einer **Web-UI mit sechs Reitern**.

**KI-Grundlage:** [SpeciesNet](https://github.com/google/cameratrapai)
(MegaDetector + Artenklassifikator, Apache-2.0, 65 Mio. Kamerafallen-Bilder,
2.498 Taxa) mit **Geofencing auf Deutschland (`DEU`)** – erkennt u. a.
**Reh, Hase, Fuchs, Waschbär, Dachs, Wildschwein, Rot-/Damwild, Igel,
Eichhörnchen, Stein-/Baummarder, Iltis, Hermelin, Mauswiesel, Marderhund,
Nutria, Bisam, Luchs, Wolf** sowie Menschen, Fahrzeuge und Vögel.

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

**Was das Script tut:**

1. wählt automatisch die nächste freie CT-ID (`pvesh nextid`, prüft `pct` **und**
   `qm`), ein Debian-12/13-Template und den Storage (**Thin-Pools bevorzugt**).
2. erstellt einen **unprivilegierten** LXC (Standard: 2 vCPU, 4096 MB RAM,
   1024 MB Swap, 16 GB Disk, `onboot=1`, `nesting=1,keyctl=1`).
3. installiert im Container Python-venv + Abhängigkeiten (FastAPI, OpenCV
   headless, **CPU-Torch + SpeciesNet** – außer bei `--no-ai`), `ffmpeg` und
   baut das React/Vite-Frontend einmalig mit `npm ci && npm run build`.
4. richtet den Systemuser `wildwacht`, `/var/lib/wildwacht` (SQLite + Medien +
   Modell-Cache) und die systemd-Unit `wildwacht.service` ein.
5. prüft `/health` (HTTP 200) im Container und vom Host, aktiviert Autostart und
   gibt URL, CT-ID, Ressourcen und nächste Schritte aus.

**Schritt für Schritt nach dem Paste:** Abfragen (Enter = Standard) → Template →
CT-Erstellung → Pakete/venv/KI/Frontend-Build im CT (dauert einige Minuten,
Torch/SpeciesNet je nach Leitung) → Dienst starten → Verifikation →
Zusammenfassung. Danach: UI öffnen, Tab **Kameras**, RTSP-URL eintragen,
Verbindung testen, speichern. Der erste KI-Lauf lädt die Modellgewichte
(WildWacht zeigt den Fortschritt unter **Einstellungen → KI-Erkennung**).

## Ressourcen

| Lastprofil | vCPU | RAM | Disk (CT) |
|---|---|---|---|
| Standard (WildWacht + SpeciesNet/Torch, 1–3 Kameras) | 2 | 4096 MB | 16 GB |
| Knapp / ohne KI (`--no-ai --memory 2048 --rootfs 8`) | 2 | 2048 MB | 8 GB |
| Viele Kameras / längere Aufbewahrung | 2–4 | 4096–8192 MB | 20–32 GB |

Swap-Default: 1024 MB (Puffer für Modellinferenz und den einmaligen
npm-Build). KI läuft auf CPU (kein GPU-Passthrough in LXC); die Analyse eines
Bewegungsereignisses dauert je nach CPU einige Sekunden. Für schnelle
Erkennung empfiehlt sich bei den Kameras ein **Substream** mit geringerer
Auflösung. Speicherplatz wächst mit Ereignissen/Clips – `retention_days`
(Standard 30 Tage) räumt automatisch auf.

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
| `--no-ai` / `--ai` | KI an | KI-Abhängigkeiten nicht installieren / installieren |
| `--country CODE` | `DEU` | ISO-3166-1-alpha-3 für SpeciesNet-Geofencing |
| `--update` | – | Code + Frontend neu bauen, **Daten bleiben** |
| `--uninstall` | – | CT stoppen + löschen (**Daten gehen verloren**) |
| `--status` | – | CT-/Service-/Version-/HTTP-Status |
| `--non-interactive`, `--yes` | – | keine Rückfragen (Defaults + Env-Vars) |
| `--debug` | – | vollständiges `bash -x`-Trace |

Umgebungsvariablen: `CTID CPU RAM DISK SWAP UNPRIV BRIDGE STATIC_IP GATEWAY
STORAGE CT_PASSWORD PORT AI_ENABLED COUNTRY HOSTNAME_CT`.

## Was im Container läuft

| Komponente | Aufgabe | Ports |
|---|---|---|
| **WildWacht** (FastAPI + SQLite + React-UI) | RTSP-Capture (OpenCV), Bewegungsmelder, Snapshots, optionale H.264-Clips (`ffmpeg`), KI-Worker, REST-API, Web-UI | 8786 (nur LAN/VPN!) |
| **SpeciesNet** (im venv, User `wildwacht`) | MegaDetector + Artenklassifikator, Geofencing nach Ländercode | ausgehend (erster Modell-Download) |

Dateien im Container:

- App/Code: `/opt/wildwacht` (bleibt bei `--update` erhalten)
- Daten: `/var/lib/wildwacht` (SQLite `wildwacht.sqlite3`, `media/events/…`,
  Modell-Cache `.cache/`)
- Runtime-Env: `/opt/wildwacht/.env.runtime` (Modus `640`, enthält Port,
  KI-/Länder-Einstellungen; Kamera-Zugangsdaten stehen in der SQLite-DB)
- Unit: `/etc/systemd/system/wildwacht.service`

### Web-UI – Reiter

- **Übersicht:** Kameras online, Ereignisse heute/gesamt, Arten heute,
  ungeprüfte Ereignisse, letzte Beobachtungen, Aktivität der letzten 7 Tage,
  Top-Arten, Kamera- und KI-Status.
- **Live:** Kacheln aller Kameras mit Livebild (MJPEG, ~5 Bilder/s),
  Status/FPS/letztes Bild, Großansicht.
- **Ereignisse:** Filter nach Kamera, Kategorie, Art, Zeitraum, „nur ungeprüft"
  und Suche; Galerie mit Snapshot/Clip; Detailansicht mit KI-Kandidaten,
  Konfidenz, **Bestätigen**, **Fehlalarm**, **Löschen**; CSV-Export.
- **Arten:** erkannte Arten mit Häufigkeit, Kategorie, erstem/letztem Besuch;
  Filter Tiere/Menschen/Fahrzeuge.
- **Kameras:** RTSP-Streams anlegen/bearbeiten/löschen, Verbindung testen,
  Bewegungsempfindlichkeit (Anteil der Bildfläche), Cooldown, aktiv/inaktiv.
- **Einstellungen:** Aufbewahrungstage, Clip an/aus + Länge, Ländercode für
  Geofencing, KI-Status (inkl. „Modell erneut laden" bei Fehlern), System- und
  Speicherstatus.

### API (Auszug)

- `GET /health` – Healthcheck (`200`, JSON mit App-Version/KI-Status)
- `GET /api/overview`, `GET /api/species`, `GET /api/system`, `GET /api/ai/status`
- `GET/POST /api/cameras`, `PATCH/DELETE /api/cameras/{id}`,
  `POST /api/cameras/test`, `POST /api/cameras/{id}/test`
- `GET /api/cameras/{id}/snapshot.jpg`, `GET /api/cameras/{id}/stream.mjpg`
- `GET /api/events` (Filter: `camera_id`, `category`, `species`, `reviewed`,
  `false_positive`, `q`, `since`, `until`, `limit`, `offset`),
  `GET/PATCH/DELETE /api/events/{id}`, `GET /api/events/export.csv`,
  `GET /api/events/{id}/snapshot.jpg`, `GET /api/events/{id}/clip.mp4`
- `GET/PUT /api/settings`, `POST /api/ai/retry`

## KI & deutsche Arten

- Standard-Backend ist **SpeciesNet** (`speciesnet`-Paket, `torch` CPU). Beim
  ersten Start lädt es Modellgewichte (Detector + Klassifikator, ~215 MB +
  Detector) von Kaggle/HuggingFace in den Cache; **einmalige Internetverbindung
  nötig**, danach offline nutzbar.
- `--country DEU` aktiviert das Geofencing: unplausible Arten anderer Kontinente
  werden herausgefiltert. Ländercode später in der UI änderbar (z. B. `AUT`,
  `CHE`).
- Die deutschen Anzeigenamen werden in `app/species.py` auf die englischen
  SpeciesNet-Namen gemappt; unbekannte Arten erscheinen mit englischem Namen.
- Menschen/Fahrzeuge werden als eigene Kategorien gespeichert, aber getrennt
  von Tieren angezeigt/filterbar.
- `--no-ai`: keine KI-Abhängigkeiten; Ereignisse werden mit `ai_status =
  disabled` gespeichert. Ein Nachtrag der KI-Installation ist über
  Installer-Updates nicht vorgesehen – dafür ggf. neu aufsetzen.
- Modell-Fehler (z. B. kein Download möglich) sieht man in der UI; die
  Ereignisse bleiben mit `ai_status = pending` erhalten und werden nachgeladen,
  sobald das Modell bereit ist.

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

- **Kein Login in der UI** (bewusst, nur LAN/VPN betreiben – niemals direkt ins
  Internet exponieren). Die UI kann Kameras anlegen und RTSP-Zugangsdaten
  anzeigen/bearbeiten.
- RTSP-URLs mit Zugangsdaten werden in `/var/lib/wildwacht/wildwacht.sqlite3`
  gespeichert (Dateirechte durch `wildwacht`-User begrenzt). In der UI werden
  Passwörter in der Kameraliste maskiert.
- App läuft als eigener Systemuser `wildwacht`, nicht als root; systemd-Unit
  mit `NoNewPrivileges`, `ProtectSystem=full`, `ProtectHome`, `ReadWritePaths`.
- Vorher **Backup/Snapshot** der bestehenden CTs/VMs bzw. PVE-Konfiguration
  machen.
- Kamera-Netzwerk: Der Container muss die RTSP-Kameras über `vmbr0` erreichen
  können (Port 554/8554 o. ä.); ggf. Firewall-Regeln auf dem Host prüfen.
- ffmpeg-Clips sind optional; ohne `ffmpeg` (oder bei Fehlern) bleiben
  Snapshots erhalten.

## Bekannte Stolpersteine (LXC)

| Thema | Hinweis |
|---|---|
| KI auf CPU | Torch/SpeciesNet laufen ohne GPU; erste Inferenz nach Modellstart dauert einige Sekunden. CPU-Kerne/Threads in `WILDWACHT_TORCH_THREADS` (Default 2) steuerbar. |
| Modell-Download | Erster Start braucht Internet (Kaggle/HuggingFace); Modell-Cache in `/var/lib/wildwacht/.cache`. Bei blockiertem Egress vorab klären. |
| Disk | Torch + SpeciesNet + Modelle belegen mehrere GB; Default 16 GB. Medien wachsen mit Aufbewahrung. |
| DNS | Installer prüft DNS im CT und setzt bei Bedarf einen Fallback in `/etc/resolv.conf` (wie Community-Scripts). |
| RTSP-URL | Zugangsdaten mit Sonderzeichen URL-encoden (`@`, `:`, `/`); Substream nutzen. `POST /api/cameras/test` prüft die Verbindung. |
| Kein Login | UI nur im LAN/VPN betreiben; keine Portfreigabe nach außen. |

## Entwicklung & Tests

```bash
# Backend-Tests (lokal; ggf. PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 bei alten Plugins)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -m pytest -q

# Installer-Syntax + Shellcheck + Mock-Harness (178 Checks)
bash -n install/wildwacht.sh
shellcheck -S warning install/wildwacht.sh
bash harness/run.sh

# Frontend bauen
cd web && npm ci && npm run build
```

Teststatus (17.12.2026, Entwicklungsumgebung):

- **pytest:** 52/52 grün (Bewegung, Arten-Mapping/Parsing, KI-Worker, Retention,
  Kamera-Motion-Trigger, API-CRUD/Filter/CSV, Settings, Static-Fallback)
- **Mock-Harness:** 178/178 Checks grün (Installer-Optionen, Install-Happy-Path,
  Storage-/Template-Wahl, KI/`--no-ai`, Update, Status, Uninstall, DNS-Fallback,
  Fehlerkette)
- **Frontend:** Vite-Build erfolgreich; Browser-Smoke-Test (Playwright,
  Chromium) über alle sechs Reiter inkl. Ereignis-Modal und Mobilansicht ohne
  Konsolen-/Seitenfehler.
- **Nicht geprüft:** echter Proxmox-Durchlauf mit Torch/SpeciesNet-Installation
  und echter RTSP-Kamera (auf dem Entwicklungsrechner nicht verfügbar). Vor
  Produktivnutzung einmal `install/wildwacht.sh --debug` auf dem PVE-Host
  laufen lassen und Reboot-Test (`pct reboot <CTID>` + `/health`) durchführen.

## Lizenz

MIT – siehe [`LICENSE`](LICENSE). SpeciesNet steht unter Apache-2.0 (Google);
die Nutzung der Modellgewichte erfolgt über das `speciesnet`-Paket.
