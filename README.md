# 🦌 WildWacht – RTSP-Wildkamera mit Web-UI für Proxmox

Eigenständige Open-Source-Anwendung zur Tierbeobachtung über **RTSP-Streams** –
ohne Frigate, ohne NVR-Pflicht. WildWacht nimmt Kamerastreams direkt entgegen,
erkennt Bewegungen, speichert Snapshots (optional kurze H.264-Clips), bestimmt
Tierarten per KI und zeigt alles in einer **Web-UI mit sechs Reitern**.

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
| **SpeciesNet ONNX** (ONNX Runtime im venv, User `wildwacht`) | Whole-Image-Artenklassifikator v4.0.3b, Geofencing nach Ländercode | ausgehend (erster Modell-Download von HuggingFace) |

Dateien im Container:

- App/Code: `/opt/wildwacht` (bleibt bei `--update` erhalten)
- Daten: `/var/lib/wildwacht` (SQLite `wildwacht.sqlite3`, `media/events/…`,
  ONNX-Modell unter `models/`)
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
| KI auf CPU | SpeciesNet läuft als ONNX-Modell über ONNX Runtime ohne GPU und ohne AVX2-Pflicht; auf einem Celeron J4105 ca. 3–4 s pro Ereignis. Threads in `WILDWACHT_ONNX_THREADS` (Default 2) steuerbar. |
| Modell-Download | Erster Start braucht Internet zu `huggingface.co` (~215 MB); Modell wird in `/var/lib/wildwacht/models/` gecacht. Bei blockiertem Egress Modell vorab ablegen (`WILDWACHT_AI_ONNX_FILE`). |
| Disk | ONNX Runtime (~20 MB) + Modell (~215 MB); Default 16 GB reicht komfortabel. Medien wachsen mit Aufbewahrung. |
| DNS | Installer prüft DNS im CT und setzt bei Bedarf einen Fallback in `/etc/resolv.conf` (wie Community-Scripts). |
| RTSP-URL | Zugangsdaten mit Sonderzeichen URL-encoden (`@`, `:`, `/`); Substream nutzen. `POST /api/cameras/test` prüft die Verbindung. |
| Kein Login | UI nur im LAN/VPN betreiben; keine Portfreigabe nach außen. |

## Entwicklung & Tests

```bash
# Backend-Tests (lokal; ggf. PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 bei alten Plugins)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -m pytest -q

# Installer-Syntax + Shellcheck + Mock-Harness (179 Checks)
bash -n install/wildwacht.sh
shellcheck -S warning install/wildwacht.sh
bash harness/run.sh

# Frontend bauen
cd web && npm ci && npm run build
```

Teststatus (17.12.2026):

- **pytest:** 62/62 grün (Bewegung, Arten-Mapping/Parsing, KI-Worker inkl.
  Stop/Join-Regression, ONNX-Backend/Geofencing, Retention,
  Kamera-Motion-Trigger, API-CRUD/Filter/CSV, Settings, Static-Fallback)
- **Mock-Harness:** 179/179 Checks grün (Installer-Optionen, Install-Happy-Path,
  Storage-/Template-Wahl, KI/`--no-ai`, Update, Status, Uninstall, DNS-Fallback,
  Autostart, Fehlerkette)
- **Frontend:** Vite-Build erfolgreich; Browser-Smoke-Test (Playwright,
  Chromium) über alle sechs Reiter inkl. Ereignis-Modal, Kamera-Test und
  Mobilansicht ohne Konsolen-/Seitenfehler.
- **Echter Proxmox-Lauf (Proxmox VE 9.1.1, Host mit Intel Celeron J4105):**
  - Frischer One-Liner-Lauf (CT 112, 2 vCPU, 4096 MB, 16 GB `local-lvm`,
    Default `onboot=1`): Installation ✅, Frontend-Build im CT ✅,
    ONNX-Runtime 1.32.0 statt Torch installiert (nur **2,6 GB** belegt),
    Modell-Download von HuggingFace (~215 MB, 214 MB Datei) und Laden ✅.
  - Echte RTSP-Kamera (Sonoff B1P mit thingino, `rtsp://…@192.168.178.34:554/ch0`):
    Verbindungstest ✅ (1920×1080), Livebild online ~25–36 fps, Snapshot
    (1280×720) und MJPEG-Stream ✅, Ereignis mit H264-Clip ✅.
  - KI-Klassifikation: Testereignis mit Reh-Foto → **Reh** (57 %,
    *Capreolus capreolus*) nach wenigen Sekunden; Nachtaufnahmen der B1P
    korrekt als **Leer** (86–99 %) bzw. niedrig-konfident eingeordnet.
    Reale Inferenzzeit auf dem Celeron J4105: **ca. 3–4 s** pro Ereignis
    (ONNX-Backend; das PyTorch/MegaDetector-Backend brauchte hier >10 min
    und ist deshalb nicht mehr Standard).
  - Update (`--update --id 112 --non-interactive`) ✅, Status (`--status`)
    ✅, Uninstall (`--uninstall --id 112 --yes`) ✅, Reboot-Test
    (`pct reboot 112`, gleiche Boot-ID-Prüfung, `/health` nach 2 s, Dienst
    `active`/`enabled`, KI `ready` aus Cache, Ereignisse erhalten) ✅.
  - Browser-E2E gegen die laufende Instanz: alle sechs Reiter, Ereignis-Modal
    („Reh“), Kamera-Verbindungstest und Livebild ohne Konsolenfehler ✅.
  - Hinweis: Der Test wird mit einer echten B1P-Kamera durchgeführt; das
    Reh-Testbild wurde für die KI-Verifikation als Ereignis eingespielt, da
    die Kamera nachts auf den Himmel zeigt. Die Testkamera ist nach dem Test
    deaktiviert (Nachtrauschen erzeugt sonst viele „Leer“-Ereignisse).

## Lizenz

MIT – siehe [`LICENSE`](LICENSE). SpeciesNet steht unter Apache-2.0 (Google).
Das ONNX-Modell stammt vom HuggingFace-Export
[`sasakiuri/speciesnet-v4.0.3b-onnx`](https://huggingface.co/sasakiuri/speciesnet-v4.0.3b-onnx)
(Apache-2.0); Labels, Taxonomie und Geofencing-Regeln (Release 20260609)
liegen unter `app/data/` (siehe [`app/data/README.md`](app/data/README.md)).
