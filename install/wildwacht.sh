#!/usr/bin/env bash
# =============================================================================
#  🦌 WildWacht – One-Click-Installer (Proxmox VE)
#  https://github.com/HatchetMan111/WildWachtServer
#
#  Erstellt einen unprivilegierten LXC-Container und installiert darin eine
#  eigenständige Wildkamera-/Tierbeobachtungs-App für RTSP-Streams:
#    - FastAPI-Backend + SQLite: RTSP-Capture (OpenCV), Bewegungsmelder,
#      Snapshots, optionale H.264-Clips (ffmpeg)
#    - KI: SpeciesNet v4.0.3b (ONNX Runtime, Geofencing DEU) –
#      erkennt Reh, Hase, Fuchs, Waschbär, Dachs, Wildschwein usw.
#    - React/Vite-Web-UI mit Reitern: Übersicht, Live, Ereignisse, Arten,
#      Kameras, Einstellungen (kein Frigate/NVR nötig)
#    - systemd-Unit: wildwacht (Port 8786)
#
#  Installation (auf dem Proxmox-Host als root):
#    bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/WildWachtServer/main/install/wildwacht.sh)"
#
#  Mit Optionen (direkt hinter dem schließenden Anführungszeichen):
#    ... " --id 250 --port 8786 --memory 4096 --rootfs 16 --ip 192.168.1.60/24 --gateway 192.168.1.1
#    ... " --no-ai       (ohne KI-Abhängigkeiten, spart RAM/Disk)
#
#  Update / Status / Deinstall / Debug:
#    ... " --update   |   ... " --status   |   ... " --uninstall   |   ... " --debug
# =============================================================================

# shellcheck disable=SC1111  # deutsche Anführungszeichen („…“) sind Absicht
set -Eeuo pipefail

# ── Defaults / Metadaten ────────────────────────────────────────────────────
INSTALLER_VERSION="1.1.0"
APP_NAME="WildWacht"
APP_SLUG="wildwacht"
CT_HOSTNAME_DEFAULT="wildwacht"
SERVICE_NAME="wildwacht"
INSTALL_DIR="/opt/wildwacht"
DATA_DIR="/var/lib/wildwacht"
HEALTH_PATH="/health"
APP_PORT="${PORT:-8786}"
PORT_SET="false"
AI_ENABLED="${AI_ENABLED:-1}"
AI_SET="false"
COUNTRY="${COUNTRY:-DEU}"
COUNTRY_SET="false"
AUTH_USER="${AUTH_USER:-}"
AUTH_PASSWORD="${AUTH_PASSWORD:-}"
AUTH_SET="false"
UPSTREAM_OWNER="HatchetMan111"
UPSTREAM_REPO="WildWachtServer"
UPSTREAM_BRANCH="main"
UPSTREAM_TARBALL_URL="https://codeload.github.com/${UPSTREAM_OWNER}/${UPSTREAM_REPO}/tar.gz/refs/heads/${UPSTREAM_BRANCH}"

# shellcheck disable=SC2016  # Absicht: Literal für Ausgabe/Hinweise
ONE_LINER='bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/WildWachtServer/main/install/wildwacht.sh)"'

# Container-Defaults: Python + KI (ONNX Runtime) + einmaliger Node-Build
CT_ID="${CTID:-}"
CT_HOSTNAME="${HOSTNAME_CT:-${CT_HOSTNAME:-wildwacht}}"
CT_STORAGE="${STORAGE:-}"
CT_ROOTFS="${DISK:-16}"                  # GB – Debian + venv + ONNX-Modell + Medien
CT_CORES="${CPU:-2}"                     # vCPU – Build + RTSP-Decode + KI-Inferenz
CT_MEMORY="${RAM:-4096}"                 # MB – ONNX Runtime + Modell + Web (~1 GB)
CT_SWAP="${SWAP:-1024}"                  # MB – Puffer für Modell/Inferenz
CT_BRIDGE="${BRIDGE:-vmbr0}"
CT_IP="${STATIC_IP:-}"
CT_GATEWAY="${GATEWAY:-}"
CT_PASSWORD="${CT_PASSWORD:-}"
CT_UNPRIV="${UNPRIV:-1}"
EXISTING_CT_ID=""

# Aktionen
UPDATE="false"
UNINSTALL="false"
STATUS_CHECK="false"
FORCE_RECREATE="false"
ASSUME_YES="false"
NON_INTERACTIVE=0

# Laufzeit-Zustand
TMP_DIR=""
CT_IP_ADDR=""
TEMPLATE_VOLID=""
CURRENT_STAGE="Initialisierung"
ERROR_REPORTED="0"

# ── Farben & Logging ────────────────────────────────────────────────────────
if [[ -t 1 ]]; then
  GN=$'\033[1;32m'; YW=$'\033[1;33m'; RD=$'\033[1;31m'
  BL=$'\033[1;34m'; CY=$'\033[1;36m'; BOLD=$'\033[1m'; CL=$'\033[0m'
else
  GN=""; YW=""; RD=""; BL=""; CY=""; BOLD=""; CL=""
fi
info()  { printf '%s[INFO]%s %s\n' "$BL" "$CL" "$*"; }
ok()    { printf '%s[ OK ]%s %s\n' "$GN" "$CL" "$*"; }
warn()  { printf '%s[WARN]%s %s\n' "$YW" "$CL" "$*" >&2; }
err()   { printf '%s[FAIL]%s %s\n' "$RD" "$CL" "$*" >&2; }
header(){ printf '\n%s━━━ %s ━━━%s\n' "$CY" "$*" "$CL"; }
die() {
  local line="${BASH_LINENO[0]:-$LINENO}"
  err "$*"
  if [[ "${ERROR_REPORTED:-0}" != "1" ]]; then
    on_error 1 "$line" "die: $*"
  fi
  exit 1
}

# ── Aufräumen & vollständige Fehlerkette ────────────────────────────────────
cleanup() {
  if [[ -n "${TMP_DIR:-}" && -d "${TMP_DIR:-}" ]]; then
    rm -rf "$TMP_DIR"
  fi
}

on_error() {
  local exit_code=$1 line=$2 cmd=$3
  ERROR_REPORTED="1"
  trap - ERR
  {
    printf '\n==================== FEHLER ====================\n'
    printf 'Exit-Code : %s\n' "$exit_code"
    printf 'Zeile     : %s\n' "$line"
    printf 'Befehl    : %s\n' "$cmd"
    printf 'Phase     : %s\n' "$CURRENT_STAGE"
    printf 'CTID      : %s\n' "${CT_ID:-<noch nicht gesetzt>}"
    printf '================================================\n'
    if [[ -n "${CT_ID:-}" ]] && command -v pct >/dev/null 2>&1; then
      if pct status "$CT_ID" &>/dev/null; then
        printf '\n--- Container-Diagnose (%s) ---\n' "$CT_ID"
        pct status "$CT_ID" 2>&1 || true
        if pct status "$CT_ID" 2>/dev/null | grep -q running; then
          pct exec "$CT_ID" -- systemctl status "$SERVICE_NAME" --no-pager -l 2>&1 || true
          pct exec "$CT_ID" -- journalctl -u "$SERVICE_NAME" -n 30 --no-pager 2>&1 || true
        fi
      fi
    fi
    printf 'Komplette Ausgabe steht oben. Container bleibt zur Inspektion bestehen:\n'
    printf '  pct enter %s\n' "${CT_ID:-<id>}"
    printf 'Für den vollen bash -x-Trace erneut mit --debug starten.\n'
  } >&2
}

on_exit() {
  local ec=$?
  if (( ec != 0 )) && [[ "${ERROR_REPORTED:-0}" != "1" ]]; then
    on_error "$ec" "${BASH_LINENO[0]:-$LINENO}" "(Exit ohne ERR-Trap)"
  fi
  cleanup
}
trap on_exit EXIT
trap 'on_error "$?" "$LINENO" "$BASH_COMMAND"' ERR

# ── Hilfe ───────────────────────────────────────────────────────────────────
usage() {
  cat <<EOF
${APP_NAME} – Proxmox-VE-Installer (v${INSTALLER_VERSION})

  bash wildwacht.sh [Optionen]

Aktion (ohne Angabe = Installation):
  --update             Vorhandene Installation aktualisieren (Code/Frontend, Daten bleiben)
  --uninstall          Container stoppen und löschen (ALLE Daten gehen verloren!)
  --status             Status der Installation anzeigen
  --debug              Bash-Trace (set -x) für vollständige Fehlersuche
  --non-interactive    Keine Rückfragen, Defaults + Umgebungsvariablen verwenden
  --yes, -y            Rückfragen überspringen (z. B. bei --uninstall)

Container:
  --id ID              Container-ID (Default: nächste freie ID ab pvesh nextid)
  --hostname NAME      Container-Hostname (Default: ${CT_HOSTNAME_DEFAULT})
  --storage NAME       Storage fürs rootfs (Default: automatisch, Thin-Pool bevorzugt)
  --rootfs GB          Disk-Größe in GB (Default: ${CT_ROOTFS})
  --cores N            vCPUs (Default: ${CT_CORES})
  --memory MB          RAM in MB (Default: ${CT_MEMORY})
  --swap MB            Swap in MB (Default: ${CT_SWAP})
  --bridge BR          Netzwerk-Bridge (Default: ${CT_BRIDGE})
  --ip CIDR            Statt DHCP, z. B. 192.168.1.60/24 (+ --gateway 192.168.1.1)
  --gateway GW         Gateway für statische IP
  --password PW        Root-Passwort des CTs (Default: automatisch generiert)
  --privileged         Privileged Container (nicht empfohlen)
  --unprivileged       Unprivileged Container (Default)
  --force              Vorhandenen CT gleichen Hostnamens löschen und neu anlegen

App:
  --port PORT          Web-UI/API-Port im Container (Default: ${APP_PORT}, min. 1024)
  --no-ai              KI (SpeciesNet ONNX) NICHT installieren – spart RAM/Disk,
                       Ereignisse werden dann ohne Artbestimmung aufgezeichnet
  --ai                 KI installieren (Default)
  --country CODE       ISO-3166-1-alpha-3 für KI-Geofencing (Default: ${COUNTRY}, z. B. DEU)
  --auth-user USER     Optionaler HTTP-Basic-Schutz für die Web-UI aktivieren
  --auth-password PW   Passwort dazu (beide Optionen gemeinsam angeben)
  --no-auth            HTTP-Basic-Schutz deaktivieren (bei --update)

Umgebungsvariablen: CTID CPU RAM DISK SWAP UNPRIV BRIDGE STATIC_IP GATEWAY
                    STORAGE CT_PASSWORD PORT AI_ENABLED COUNTRY AUTH_USER AUTH_PASSWORD
EOF
}

# ── Argumente ───────────────────────────────────────────────────────────────
need_val() {
  if (( $2 < 2 )); then
    err "Option $1 braucht einen Wert."
    usage >&2
    exit 1
  fi
}

parse_args() {
  if [[ "${0:-}" == --* ]]; then
    set -- "$0" "$@"
  fi
  local -a norm=()
  local a
  for a in "$@"; do
    if [[ "$a" == --*=* ]]; then
      norm+=("${a%%=*}" "${a#*=}")
    else
      norm+=("$a")
    fi
  done
  set -- ${norm[@]+"${norm[@]}"}

  while (($#)); do
    case "$1" in
      --id|--ctid)       need_val "$1" "$#"; CT_ID="$2"; shift 2 ;;
      --hostname)        need_val "$1" "$#"; CT_HOSTNAME="$2"; shift 2 ;;
      --storage)         need_val "$1" "$#"; CT_STORAGE="$2"; shift 2 ;;
      --rootfs)          need_val "$1" "$#"; CT_ROOTFS="$2"; shift 2 ;;
      --cores)           need_val "$1" "$#"; CT_CORES="$2"; shift 2 ;;
      --memory)          need_val "$1" "$#"; CT_MEMORY="$2"; shift 2 ;;
      --swap)            need_val "$1" "$#"; CT_SWAP="$2"; shift 2 ;;
      --bridge)          need_val "$1" "$#"; CT_BRIDGE="$2"; shift 2 ;;
      --ip)              need_val "$1" "$#"; CT_IP="$2"; shift 2 ;;
      --gateway)         need_val "$1" "$#"; CT_GATEWAY="$2"; shift 2 ;;
      --password)        need_val "$1" "$#"; CT_PASSWORD="$2"; shift 2 ;;
      --port)            need_val "$1" "$#"; APP_PORT="$2"; PORT_SET="true"; shift 2 ;;
      --country)         need_val "$1" "$#"; COUNTRY="$2"; COUNTRY_SET="true"; shift 2 ;;
      --auth-user)       need_val "$1" "$#"; AUTH_USER="$2"; AUTH_SET="true"; shift 2 ;;
      --auth-password)   need_val "$1" "$#"; AUTH_PASSWORD="$2"; AUTH_SET="true"; shift 2 ;;
      --no-auth)         AUTH_USER=""; AUTH_PASSWORD=""; AUTH_SET="true"; shift ;;
      --no-ai)           AI_ENABLED="0"; AI_SET="true"; shift ;;
      --ai)              AI_ENABLED="1"; AI_SET="true"; shift ;;
      --privileged)      CT_UNPRIV="0"; shift ;;
      --unprivileged)    CT_UNPRIV="1"; shift ;;
      --force)           FORCE_RECREATE="true"; shift ;;
      --yes|-y)          ASSUME_YES="true"; shift ;;
      --non-interactive) NON_INTERACTIVE=1; ASSUME_YES="true"; shift ;;
      --update)          UPDATE="true"; shift ;;
      --uninstall)       UNINSTALL="true"; shift ;;
      --status)          STATUS_CHECK="true"; shift ;;
      --debug|-x)        set -x; shift ;;
      -h|--help)         usage; exit 0 ;;
      -*)                err "Unbekannte Option: $1"; usage >&2; exit 1 ;;
      *)                 err "Unerwartetes Argument: $1"; usage >&2; exit 1 ;;
    esac
  done
}

validate_args() {
  local pair name val
  if ! [[ "$APP_PORT" =~ ^[0-9]+$ ]] || (( APP_PORT < 1024 || APP_PORT > 65535 )); then
    die "Ungültiger Port: '$APP_PORT' (1024–65535 erwartet; der Dienst läuft als non-root)."
  fi
  for pair in "CPU:$CT_CORES" "RAM:$CT_MEMORY" "Disk:$CT_ROOTFS" "Swap:$CT_SWAP"; do
    name="${pair%%:*}"
    val="${pair#*:}"
    if ! [[ "$val" =~ ^[0-9]+$ ]] || (( val < 1 )); then
      die "Ungültiger Wert für ${name}: '${val}' (positive Zahl erwartet)."
    fi
  done
  if [[ "$CT_UNPRIV" != "0" && "$CT_UNPRIV" != "1" ]]; then
    die "UNPRIV muss 0 oder 1 sein (ist: '$CT_UNPRIV')."
  fi
  if [[ "$AI_ENABLED" != "0" && "$AI_ENABLED" != "1" ]]; then
    die "AI_ENABLED muss 0 oder 1 sein (ist: '$AI_ENABLED')."
  fi
  if ! [[ "$COUNTRY" =~ ^[A-Za-z]{3}$ ]]; then
    die "Ungültiger Ländercode '$COUNTRY' (ISO-3166-1-alpha-3 erwartet, z. B. DEU)."
  fi
  COUNTRY="${COUNTRY^^}"
  if [[ -n "$AUTH_USER" || -n "$AUTH_PASSWORD" ]]; then
    if [[ -z "$AUTH_USER" || -z "$AUTH_PASSWORD" ]]; then
      die "Bitte --auth-user und --auth-password gemeinsam angeben (oder --no-auth)."
    fi
    if ! [[ "$AUTH_USER" =~ ^[A-Za-z0-9._-]{1,64}$ ]]; then
      die "Ungültiger Auth-Benutzer '$AUTH_USER' (a–z, A–Z, 0–9, . _ -; max. 64 Zeichen)."
    fi
    if (( ${#AUTH_PASSWORD} < 4 || ${#AUTH_PASSWORD} > 200 )) || [[ "$AUTH_PASSWORD" =~ [[:space:]\"\'] ]]; then
      die "Ungültiges Auth-Passwort (4–200 Zeichen, keine Leerzeichen/Anführungszeichen)."
    fi
  fi
  if ! [[ "$CT_HOSTNAME" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]]; then
    die "Ungültiger Hostname '$CT_HOSTNAME' (nur a–z, 0–9 und -; max. 63 Zeichen)."
  fi
  if ! [[ "$CT_BRIDGE" =~ ^[A-Za-z0-9._-]+$ ]]; then
    die "Ungültige Bridge '$CT_BRIDGE'."
  fi
  if [[ -n "$CT_IP" ]]; then
    if ! [[ "$CT_IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}/[0-9]{1,2}$ ]]; then
      die "Ungültige statische IP '$CT_IP' (CIDR erwartet, z. B. 192.168.1.60/24)."
    fi
    if [[ -n "$CT_GATEWAY" ]] && ! [[ "$CT_GATEWAY" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
      die "Ungültiges Gateway '$CT_GATEWAY' (IPv4 erwartet)."
    fi
  elif [[ -n "$CT_GATEWAY" ]]; then
    die "--gateway erfordert eine statische IP (--ip CIDR)."
  fi
  if [[ -n "$CT_ID" ]] && ! [[ "$CT_ID" =~ ^[0-9]+$ ]]; then
    die "CT-ID muss numerisch sein (ist: '$CT_ID')."
  fi
}

require_root() {
  if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    die "Bitte als root ausführen (Proxmox-Shell oder sudo -i)."
  fi
}

require_pct() {
  if ! command -v pct >/dev/null 2>&1; then
    die "pct nicht gefunden – das Script muss auf einem Proxmox-VE-Host laufen."
  fi
}

# ── Proxmox-Helfer ──────────────────────────────────────────────────────────
id_in_use() {
  local id="$1"
  if pct status "$id" &>/dev/null; then return 0; fi
  if qm status "$id" &>/dev/null; then return 0; fi
  if pct list 2>/dev/null | awk -v id="$id" 'NR>1 && $1==id {found=1} END {exit !found}'; then return 0; fi
  if qm list 2>/dev/null | awk -v id="$id" '$1==id {found=1} END {exit !found}'; then return 0; fi
  return 1
}

find_ct_id_by_hostname() {
  pct list 2>/dev/null \
    | awk -v h="$CT_HOSTNAME" 'NR>1 && $1 ~ /^[0-9]+$/ && $0 ~ ("(^|[[:space:]])" h "([[:space:]]|$)") {print $1; exit}'
}

find_free_id() {
  local id=""
  id=$(pvesh get /cluster/nextid --output-format json 2>/dev/null | tr -d '"[:space:]' || true)
  if ! [[ "$id" =~ ^[0-9]+$ ]] || (( id < 100 )); then id=200; fi
  while id_in_use "$id"; do id=$((id + 1)); done
  printf '%s\n' "$id"
}

ctid_problem() {
  local id="$1"
  if ! [[ "$id" =~ ^[0-9]+$ ]]; then echo "muss numerisch sein"; return 0; fi
  if (( id < 100 || id > 999999999 )); then echo "muss zwischen 100 und 999999999 liegen"; return 0; fi
  if [[ -n "${EXISTING_CT_ID:-}" && "$id" == "$EXISTING_CT_ID" && "$FORCE_RECREATE" == "true" ]]; then
    return 0
  fi
  if id_in_use "$id"; then echo "ist bereits belegt (CT oder VM)"; return 0; fi
  return 0
}

validate_ctid_for_install() {
  local id="$1" problem=""
  problem=$(ctid_problem "$id")
  if [[ -n "$problem" ]]; then
    die "Ungültige CT-ID '${id}': ${problem}."
  fi
}

get_ct_ip() {
  local id="$1"
  if [[ -n "${CT_IP_ADDR:-}" ]]; then echo "$CT_IP_ADDR"; return 0; fi
  if [[ -n "$CT_IP" ]]; then echo "${CT_IP%%/*}"; return 0; fi
  pct exec "$id" -- hostname -I 2>/dev/null | awk '{print $1}' || true
}

get_ct_env() {
  local id="$1" key="$2"
  pct exec "$id" -- sh -c "sed -n 's/^${key}=//p' /opt/wildwacht/.env.runtime 2>/dev/null" 2>/dev/null \
    | head -n1 | tr -d '[:space:]' || true
}

wait_for_ct_ip() {
  CURRENT_STAGE="Container-Start"
  local id="$1" i ip=""
  for ((i = 1; i <= 60; i++)); do
    if pct status "$id" 2>/dev/null | grep -q running; then
      if [[ -n "$CT_IP" ]]; then
        ip="${CT_IP%%/*}"
        break
      fi
      ip=$(pct exec "$id" -- hostname -I 2>/dev/null | awk '{print $1}' || true)
      if [[ -n "$ip" ]]; then break; fi
    fi
    sleep 1
  done
  if [[ -z "$ip" ]]; then
    pct status "$id" 2>&1 || true
    pct exec "$id" -- ip addr 2>&1 || true
    die "Container ${id} läuft nicht oder hat keine IPv4-Adresse erhalten."
  fi
  CT_IP_ADDR="$ip"
  ok "Container-IP: ${ip}"
}

verify_ct_dns() {
  CURRENT_STAGE="DNS-Prüfung"
  local id="$1" ok_count=0 tries=0 host_ns="" ns_list=""
  info "Prüfe DNS im Container (3x hintereinander) ..."
  while true; do
    if pct exec "$id" -- getent hosts codeload.github.com >/dev/null 2>&1; then
      ok_count=$((ok_count + 1))
      if (( ok_count >= 3 )); then
        ok "DNS im Container funktioniert (3x bestätigt)"
        return 0
      fi
    else
      ok_count=0
    fi
    tries=$((tries + 1))
    if (( tries >= 10 )); then break; fi
    sleep 2
  done

  host_ns=$(grep -h '^nameserver' /etc/resolv.conf 2>/dev/null | awk '{print $2}' | grep -v '^127\.' | head -n1 || true)
  ns_list="1.1.1.1 8.8.8.8 9.9.9.9"
  if [[ -n "$host_ns" ]]; then ns_list="${host_ns} ${ns_list}"; fi
  warn "DNS im Container gestört – schreibe Fallback-Nameserver (${ns_list}) nach /etc/resolv.conf"
  # shellcheck disable=SC2086  # ns_list ist eine bewusst leerzeichengetrennte Liste
  pct exec "$id" -- sh -c "printf 'nameserver %s\n' ${ns_list} > /etc/resolv.conf"
  pct exec "$id" -- bash -c 'mkdir -p /etc/dhcp/dhclient-enter-hooks.d && printf "make_resolv_conf() { :; }\n" > /etc/dhcp/dhclient-enter-hooks.d/no-dns'
  if pct exec "$id" -- getent hosts codeload.github.com >/dev/null 2>&1; then
    ok "DNS-Fallback aktiv und gegen DHCP-Überschreiben geschützt – Auflösung funktioniert"
    return 0
  fi
  die "DNS im Container weiterhin ohne Funktion (auch mit Fallback).
  Prüfe: pct exec ${id} -- cat /etc/resolv.conf && pct exec ${id} -- ping -c2 1.1.1.1
  Firewall/Router: ausgehende DNS-Anfragen (Port 53) am Bridge-Netz erlauben."
}

ensure_ct_running() {
  local id="$1" state=""
  state=$(pct status "$id" 2>/dev/null || echo "unknown")
  if [[ "$state" == *running* ]]; then return 0; fi
  warn "Container ${id} läuft nicht (Status: ${state}) – starte ihn ..."
  if ! pct start "$id"; then
    die "Container ${id} konnte nicht gestartet werden. Manuell prüfen: pct start ${id}"
  fi
  CT_IP_ADDR=""
  wait_for_ct_ip "$id"
}

resolve_ct_id_or_die() {
  if [[ -n "$CT_ID" ]]; then
    if ! [[ "$CT_ID" =~ ^[0-9]+$ ]]; then
      die "CT-ID '${CT_ID}' ist nicht numerisch."
    fi
    if ! id_in_use "$CT_ID"; then
      die "Container ${CT_ID} existiert nicht."
    fi
  else
    CT_ID=$(find_ct_id_by_hostname || true)
    if [[ -z "$CT_ID" ]]; then
      die "Kein Container mit Hostname '${CT_HOSTNAME}' gefunden.
  Installieren: ${ONE_LINER}"
    fi
  fi
}

# ── Storage: Thin-Pools zuerst, Host-Root vermeiden ─────────────────────────
select_storage() {
  CURRENT_STAGE="Storage-Auswahl"
  local listing="" name="" type=""
  listing=$(pvesm status --content rootdir 2>/dev/null || true)
  if [[ -z "$listing" ]]; then
    die "pvesm status --content rootdir lieferte keine Storage-Liste. Läuft das Script auf einem Proxmox-Host?"
  fi

  if [[ -n "$CT_STORAGE" ]]; then
    if ! awk 'NR>1 {print $1}' <<< "$listing" | grep -qx "$CT_STORAGE"; then
      die "Storage '${CT_STORAGE}' existiert nicht oder unterstützt kein rootdir (pvesm status --content rootdir)."
    fi
    ok "Storage (explizit): ${CT_STORAGE}"
    return 0
  fi

  local -a thin=() other=()
  while read -r name type; do
    [[ -n "$name" ]] || continue
    case "$type" in
      lvmthin|zfspool|btrfs) thin+=("$name") ;;
      dir|lvm)               other+=("$name") ;;
    esac
  done < <(awk 'NR>1 {print $1, $2}' <<< "$listing")

  if (( ${#thin[@]} > 0 )); then
    CT_STORAGE="${thin[0]}"
    info "Storage automatisch gewählt: ${CT_STORAGE} (Thin-Pool)"
  elif (( ${#other[@]} > 0 )); then
    for name in "${other[@]}"; do
      if [[ "$name" == "local-lvm" ]]; then CT_STORAGE="$name"; break; fi
    done
    if [[ -z "$CT_STORAGE" ]]; then CT_STORAGE="${other[0]}"; fi
    warn "Kein Thin-Pool verfügbar – nutze '${CT_STORAGE}' (${other[*]}). Prüfe den freien Platz!"
  else
    die "Kein Storage mit rootdir-Unterstützung gefunden (pvesm status --content rootdir)."
  fi
}

# ── Template ────────────────────────────────────────────────────────────────
select_template() {
  CURRENT_STAGE="Template"
  local existing="" avail="" tpl=""

  existing=$(pveam list local 2>/dev/null | awk '{print $1}' | grep -E 'debian-12[^ /]*standard' | sort -V | tail -n1 || true)
  if [[ -z "$existing" ]]; then
    existing=$(pveam list local 2>/dev/null | awk '{print $1}' | grep -E 'debian-13[^ /]*standard' | sort -V | tail -n1 || true)
  fi
  if [[ -n "$existing" ]]; then
    TEMPLATE_VOLID="$existing"
    ok "Template (vorhanden): ${TEMPLATE_VOLID}"
    return 0
  fi

  info "Aktualisiere Template-Liste (pveam update)"
  pveam update >/dev/null 2>&1 || true
  avail=$(pveam available --section system 2>/dev/null || true)
  if [[ -z "$avail" ]]; then
    avail=$(pveam available 2>/dev/null || true)
  fi

  tpl=$(awk '{print $2}' <<< "$avail" | grep -E '^debian-12[^ ]*standard' | sort -V | tail -n1 || true)
  if [[ -z "$tpl" ]]; then
    tpl=$(awk '{print $2}' <<< "$avail" | grep -E '^debian-13[^ ]*standard' | sort -V | tail -n1 || true)
  fi
  if [[ -z "$tpl" ]]; then
    die "Kein Debian-12/13-Template in pveam available gefunden. Prüfe: pveam available --section system | grep debian"
  fi

  info "Lade Template ${tpl} nach local ..."
  pveam download local "$tpl" >/dev/null 2>&1 || true
  TEMPLATE_VOLID=$(pveam list local 2>/dev/null | awk '{print $1}' | grep -F "$tpl" | head -n1 || true)
  if [[ -z "$TEMPLATE_VOLID" ]]; then
    die "Template ${tpl} wurde nach dem Download nicht in 'local' gefunden (pveam list local)."
  fi
  ok "Template geladen: ${TEMPLATE_VOLID}"
}

# ── Interaktive Abfragen ────────────────────────────────────────────────────
ask_text() {
  local prompt="$1" default="$2" __var="$3" answer=""
  if [[ -n "$default" ]]; then
    read -r -p "${prompt} [${default}]: " answer || answer=""
  else
    read -r -p "${prompt}: " answer || answer=""
  fi
  printf -v "$__var" '%s' "${answer:-$default}"
}

ask_positive_int() {
  local prompt="$1" default="$2" __var="$3" min="$4" max="$5" answer=""
  while true; do
    read -r -p "${prompt} [${default}]: " answer || answer=""
    answer="${answer:-$default}"
    if [[ "$answer" =~ ^[0-9]+$ ]] && (( answer >= min && answer <= max )); then
      printf -v "$__var" '%s' "$answer"
      return 0
    fi
    warn "Bitte eine Zahl zwischen ${min} und ${max} eingeben."
  done
}

ask_yes_no() {
  local prompt="$1" default="${2:-y}" answer=""
  while true; do
    read -r -p "${prompt} [j/N, Standard: ${default}]: " answer || answer=""
    answer="${answer:-$default}"
    case "${answer,,}" in
      j|ja|y|yes) return 0 ;;
      n|nein|no) return 1 ;;
      *) warn "Bitte j oder n eingeben." ;;
    esac
  done
}

prompt_install_options() {
  if (( NON_INTERACTIVE > 0 )) || [[ "$ASSUME_YES" == "true" ]] || [[ ! -t 0 ]]; then
    return 0
  fi
  header "⚙️  Einstellungen (Enter = Standardwert)"
  local input="" problem=""

  ask_text "Container-ID" "$CT_ID" input
  while true; do
    problem=$(ctid_problem "$input")
    if [[ -z "$problem" ]]; then CT_ID="$input"; break; fi
    warn "CT-ID '${input}': ${problem}"
    ask_text "Container-ID" "$CT_ID" input
  done

  ask_positive_int "CPU-Kerne" "$CT_CORES" CT_CORES 1 64
  ask_positive_int "RAM in MB" "$CT_MEMORY" CT_MEMORY 512 65536
  ask_positive_int "Disk in GB" "$CT_ROOTFS" CT_ROOTFS 4 512

  if ask_yes_no "Unprivileged Container (empfohlen)?" "j"; then
    CT_UNPRIV="1"
  else
    CT_UNPRIV="0"
    warn "Privileged Container: mehr Rechte im Host-Kernel. Nur wenn die App es zwingend braucht."
  fi

  ask_text "Statische IP in CIDR (leer = DHCP)" "${CT_IP:-}" CT_IP
  if [[ -n "$CT_IP" ]]; then
    ask_text "Gateway" "${CT_GATEWAY:-}" CT_GATEWAY
  fi

  ask_text "Root-Passwort für den Container (leer = generieren)" "" input
  if [[ -n "$input" ]]; then CT_PASSWORD="$input"; fi

  if ask_yes_no "KI (SpeciesNet ONNX) installieren? (Modell ~215 MB Download)" "j"; then
    AI_ENABLED="1"
  else
    AI_ENABLED="0"
  fi
  ask_text "Ländercode für KI-Geofencing (ISO alpha-3)" "$COUNTRY" COUNTRY
  validate_args
}

# ── Container ───────────────────────────────────────────────────────────────
create_container() {
  CURRENT_STAGE="Container-Erstellung"
  local ip_opt="dhcp" net="" desc=""
  if [[ -n "$CT_IP" ]]; then
    ip_opt="$CT_IP"
    if [[ -n "$CT_GATEWAY" ]]; then ip_opt+=",gw=${CT_GATEWAY}"; fi
  fi
  net="name=eth0,bridge=${CT_BRIDGE},ip=${ip_opt}"
  desc="${APP_NAME} (${APP_SLUG}) – RTSP-Wildkamera – ${UPSTREAM_OWNER}/${UPSTREAM_REPO}"

  local -a args=(
    "$CT_ID" "$TEMPLATE_VOLID"
    --hostname "$CT_HOSTNAME"
    --cores "$CT_CORES"
    --memory "$CT_MEMORY"
    --swap "$CT_SWAP"
    --rootfs "${CT_STORAGE}:${CT_ROOTFS}"
    --net0 "$net"
    --unprivileged "$CT_UNPRIV"
    --features "nesting=1,keyctl=1"
    --onboot 1
    --start 1
    --password "$CT_PASSWORD"
    --description "$desc"
  )
  info "Erstelle Container ${CT_ID}: ${CT_CORES} vCPU, ${CT_MEMORY} MB RAM, ${CT_ROOTFS} GB Disk auf ${CT_STORAGE}, unprivileged=${CT_UNPRIV}"
  if ! pct create "${args[@]}"; then
    die "pct create ${CT_ID} fehlgeschlagen."
  fi
  # Autostart explizit setzen (bei PVE 9 blieb --onboot 1 in Kombination mit --start 1 aus)
  if ! pct set "$CT_ID" --onboot 1 >/dev/null 2>&1; then
    warn "Autostart konnte nicht gesetzt werden – bitte manuell: pct set ${CT_ID} --onboot 1"
  fi
  ok "Container ${CT_ID} erstellt und gestartet (Autostart aktiv)"
}

# ── In-Container-Setup-Script (idempotent) ─────────────────────────────────
# ACHTUNG: QUOTETER Heredoc ('INNEREOF') – nichts wird vom HOST-Script expandiert.
# Alle dynamischen Werte kommen als Umgebungsvariablen via `pct exec -- env …`.
write_inner_script() {
  cat > "$TMP_DIR/setup-inner.sh" <<'INNEREOF'
#!/usr/bin/env bash
# =============================================================================
# WildWacht – In-Container-Setup (idempotent, safe für Update & Re-Run)
# Variablen via env: PORT, HOST_DNS, AI_ENABLED, COUNTRY, UPSTREAM_TARBALL_URL
# =============================================================================
set -Eeuo pipefail
trap 'echo "✘ Setup-Fehler: exit $? in Zeile $LINENO: $BASH_COMMAND" >&2' ERR
export DEBIAN_FRONTEND=noninteractive
export LC_ALL=C

err()  { echo "✘ $1" >&2; }
die()  { err "$1"; exit 1; }

: "${PORT:?PORT fehlt (env)}"
: "${UPSTREAM_TARBALL_URL:?UPSTREAM_TARBALL_URL fehlt (env)}"
: "${HOST_DNS:=1.1.1.1}"
: "${AI_ENABLED:=1}"
: "${COUNTRY:=DEU}"
: "${AUTH_USER:=}"
: "${AUTH_PASSWORD:=}"
AI_ENABLED="${AI_ENABLED,,}"
echo ">>> Pakete installieren (python3, venv, ffmpeg, curl, Build-Tools – ohne Recommends) ..."
apt-get update -qq
apt-get install -y -qq --no-install-recommends python3 python3-venv python3-pip curl ca-certificates \
  ffmpeg openssl build-essential libssl-dev libffi-dev libpython3-dev iproute2 tzdata >/dev/null

timedatectl set-timezone Europe/Berlin >/dev/null 2>&1 || true

echo ">>> Python-Version prüfen (>= 3.10) ..."
python3 -c 'import sys; assert sys.version_info >= (3, 10), "Python >= 3.10 nötig (Debian 12/13)"' \
  || die "Python zu alt – Debian 12/13 erforderlich."
echo "    Python $(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"

node_major() {
  local v=""
  v=$(node -v 2>/dev/null || true)
  v="${v#v}"
  echo "${v%%.*}"
}
NODE_MAJOR="$(node_major)"
if ! [[ "$NODE_MAJOR" =~ ^[0-9]+$ ]] || (( NODE_MAJOR < 18 )); then
  echo ">>> Installiere Node.js 22 von NodeSource (für den React/Vite-Build) ..."
  curl -fsSL --retry 3 "https://deb.nodesource.com/setup_22.x" -o /tmp/nodesource-setup.sh
  bash /tmp/nodesource-setup.sh >/dev/null
  apt-get install -y -qq --no-install-recommends nodejs >/dev/null
  rm -f /tmp/nodesource-setup.sh
  NODE_MAJOR="$(node_major)"
  if ! [[ "$NODE_MAJOR" =~ ^[0-9]+$ ]] || (( NODE_MAJOR < 18 )); then
    die "Node.js >= 18 konnte nicht installiert werden."
  fi
fi
echo "    node: $(node -v 2>/dev/null || echo unbekannt)  npm: $(npm -v 2>/dev/null || echo unbekannt)"

echo ">>> DNS festschreiben (DHCP-DNS ggf. unzuverlässig) ..."
mkdir -p /etc/dhcp/dhclient-enter-hooks.d
printf '# WildWacht: resolv.conf nicht von DHCP überschreiben lassen\nmake_resolv_conf() { :; }\n' > /etc/dhcp/dhclient-enter-hooks.d/no-dns
printf 'domain home.arpa\nsearch home.arpa\nnameserver %s\nnameserver 1.1.1.1\nnameserver 8.8.8.8\nnameserver 9.9.9.9\n' "${HOST_DNS}" > /etc/resolv.conf

echo ">>> WildWacht-Quellcode von GitHub laden ..."
curl -fSL --retry 3 "${UPSTREAM_TARBALL_URL}" -o /tmp/wildwacht.tar.gz
rm -rf /tmp/wildwacht-src && mkdir -p /tmp/wildwacht-src
tar -xzf /tmp/wildwacht.tar.gz -C /tmp/wildwacht-src --strip-components=1
for f in app/main.py app/requirements.txt app/requirements-ai.txt web/package.json \
         deploy/wildwacht.service; do
  [[ -f "/tmp/wildwacht-src/$f" ]] || die "Unerwartete Repo-Struktur: $f fehlt im Tarball."
done

echo ">>> Systemuser + Verzeichnisse ..."
if ! id -u wildwacht &>/dev/null; then
  useradd --system --home-dir /var/lib/wildwacht --no-create-home --shell /usr/sbin/nologin wildwacht
fi
mkdir -p /opt/wildwacht /var/lib/wildwacht/media/events /var/lib/wildwacht/.cache

echo ">>> Quellcode nach /opt/wildwacht kopieren ..."
rm -rf /opt/wildwacht/app /opt/wildwacht/web
mkdir -p /opt/wildwacht/app /opt/wildwacht/web
cp -a /tmp/wildwacht-src/app/. /opt/wildwacht/app/
cp -a /tmp/wildwacht-src/web/. /opt/wildwacht/web/
if [[ -f /tmp/wildwacht-src/README.md ]]; then cp -a /tmp/wildwacht-src/README.md /opt/wildwacht/README.md; fi

echo ">>> Backend-venv + Python-Abhängigkeiten ..."
python3 -m venv /opt/wildwacht/.venv
/opt/wildwacht/.venv/bin/pip install --quiet --upgrade pip wheel
/opt/wildwacht/.venv/bin/pip install --quiet -r /opt/wildwacht/app/requirements.txt

ONNXRUNTIME_VERSION="nicht installiert"
if [[ "$AI_ENABLED" == "1" ]]; then
  echo ">>> KI-Abhängigkeiten (ONNX Runtime; klein & schnell) ..."
  /opt/wildwacht/.venv/bin/pip install --quiet -r /opt/wildwacht/app/requirements-ai.txt
  ONNXRUNTIME_VERSION=$(/opt/wildwacht/.venv/bin/pip show onnxruntime 2>/dev/null \
    | awk '/^Version:/ {print $2; exit}' || true)
  echo "    ONNX Runtime: ${ONNXRUNTIME_VERSION:-unbekannt}"
  # Alte PyTorch/SpeciesNet-Pakete früherer Versionen entfernen (nicht mehr benötigt)
  /opt/wildwacht/.venv/bin/pip uninstall -y torch torchvision speciesnet timm kagglehub yolov5 ultralytics >/dev/null 2>&1 || true
else
  echo ">>> KI übersprungen (--no-ai): Ereignisse werden ohne Artbestimmung gespeichert."
fi

echo ">>> Frontend bauen (npm ci + vite build) ..."
cd /opt/wildwacht/web
if [[ -f package-lock.json ]]; then
  if ! npm ci --no-audit --no-fund --loglevel=error; then
    echo "    npm ci fehlgeschlagen – versuche npm install ..."
    npm install --no-audit --no-fund --loglevel=error
  fi
else
  npm install --no-audit --no-fund --loglevel=error
fi
npm run build
if [[ ! -f /opt/wildwacht/app/static/index.html ]]; then
  die "Frontend-Build fehlgeschlagen: /opt/wildwacht/app/static/index.html fehlt."
fi
rm -rf /opt/wildwacht/web/node_modules
echo "    Frontend gebaut."

{
  echo "PYTHON_VERSION=$(python3 -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')"
  echo "ONNXRUNTIME_VERSION=${ONNXRUNTIME_VERSION}"
  echo "AI_ENABLED=${AI_ENABLED}"
  echo "COUNTRY=${COUNTRY}"
} > /opt/wildwacht/.versions

echo ">>> systemd-Unit installieren ..."
install -m 0644 /tmp/wildwacht-src/deploy/wildwacht.service /etc/systemd/system/wildwacht.service

echo ">>> Laufzeit-Konfiguration schreiben ..."
cat > /opt/wildwacht/.env.runtime <<ENVEOF
WILDWACHT_PORT=${PORT}
WILDWACHT_DATA_DIR=/var/lib/wildwacht
WILDWACHT_AI_ENABLED=${AI_ENABLED}
WILDWACHT_AI_BACKEND=$([[ "$AI_ENABLED" == "1" ]] && echo "onnx" || echo "none")
WILDWACHT_COUNTRY=${COUNTRY}
WILDWACHT_CLIP_ENABLED=true
WILDWACHT_ONNX_THREADS=2
WILDWACHT_AUTH_USER=${AUTH_USER}
WILDWACHT_AUTH_PASSWORD=${AUTH_PASSWORD}
HOME=/var/lib/wildwacht
XDG_CACHE_HOME=/var/lib/wildwacht/.cache
PYTHONUNBUFFERED=1
ENVEOF

chown -R wildwacht:wildwacht /opt/wildwacht /var/lib/wildwacht
chmod 0640 /opt/wildwacht/.env.runtime
chown root:wildwacht /opt/wildwacht/.env.runtime

echo ">>> Dienst aktivieren + starten ..."
systemctl daemon-reload
systemctl enable wildwacht >/dev/null 2>&1 || true
systemctl restart wildwacht || true

echo ">>> Healthcheck im Container (Port ${PORT}) ..."
PORT_OK=""
for _ in $(seq 1 40); do
  if curl -fs -o /dev/null --max-time 2 "http://127.0.0.1:${PORT}/health"; then
    PORT_OK=1
    break
  fi
  sleep 1
done
if [[ -z "$PORT_OK" ]]; then
  echo "--- journalctl -u wildwacht ---" >&2
  journalctl -u wildwacht -n 50 --no-pager >&2 || true
  die "wildwacht lauscht nach Start nicht auf Port ${PORT}."
fi
if ! systemctl is-active --quiet wildwacht; then
  echo "--- wildwacht Zustand ---" >&2
  systemctl status wildwacht --no-pager -l >&2 || true
  journalctl -u wildwacht -n 40 --no-pager >&2 || true
  die "Dienst wildwacht läuft nicht."
fi
echo ">>> Healthcheck OK (HTTP 200 auf /health, Dienst aktiv)."

rm -rf /tmp/wildwacht-src /tmp/wildwacht.tar.gz /tmp/nodesource-setup.sh
echo ">>> Setup abgeschlossen."
INNEREOF
}

run_inner_setup() {
  CURRENT_STAGE="App-Installation"
  local ct_id="$1" host_dns=""
  header "⚙️  Installiere WildWacht im Container ${ct_id}"
  host_dns=$(grep -h '^nameserver' /etc/resolv.conf 2>/dev/null \
             | awk '{print $2}' | grep -v '^127\.' | head -n1 || true)
  if [[ -z "$host_dns" ]]; then host_dns="1.1.1.1"; fi
  write_inner_script
  pct push "$ct_id" "$TMP_DIR/setup-inner.sh" /root/setup-inner.sh
  pct exec "$ct_id" -- env PORT="$APP_PORT" HOST_DNS="$host_dns" \
      AI_ENABLED="$AI_ENABLED" COUNTRY="$COUNTRY" \
      AUTH_USER="$AUTH_USER" AUTH_PASSWORD="$AUTH_PASSWORD" \
      UPSTREAM_TARBALL_URL="$UPSTREAM_TARBALL_URL" \
      bash -c 'set -o pipefail; bash /root/setup-inner.sh 2>&1 | tee /var/log/wildwacht-setup.log'
}

get_installed_versions() {
  pct exec "$1" -- sh -c 'cat /opt/wildwacht/.versions 2>/dev/null' 2>/dev/null || true
}

# ── Verifikation ───────────────────────────────────────────────────────────
verify_installation() {
  CURRENT_STAGE="Verifikation"
  local ct_id="$1" tries=0 code="" ct_ip="" host_code="" diag=""

  header "✅ Verifikation"

  tries=0
  while ! pct exec "$ct_id" -- systemctl is-active --quiet "$SERVICE_NAME" 2>/dev/null; do
    tries=$((tries + 1))
    if (( tries >= 30 )); then
      diag=$(pct exec "$ct_id" -- sh -c "
          systemctl status ${SERVICE_NAME} --no-pager -l 2>/dev/null | head -n 20
          journalctl -u ${SERVICE_NAME} -n 20 --no-pager 2>/dev/null" 2>/dev/null || true)
      die "Service ${SERVICE_NAME} läuft nicht.
${diag}
  Debug: pct exec ${ct_id} -- journalctl -u ${SERVICE_NAME} -e"
    fi
    sleep 1
  done
  ok "Service läuft: ${SERVICE_NAME}"

  if pct exec "$ct_id" -- test -f /opt/wildwacht/app/static/index.html 2>/dev/null; then
    ok "Frontend-Build vorhanden (/opt/wildwacht/app/static/index.html)"
  else
    die "static/index.html fehlt im Container – Build fehlgeschlagen.
  Debug: pct exec ${ct_id} -- tail -n 50 /var/log/wildwacht-setup.log"
  fi

  tries=0
  while true; do
    code=$(pct exec "$ct_id" -- curl -s -o /dev/null --max-time 3 -w '%{http_code}' \
           "http://127.0.0.1:${APP_PORT}${HEALTH_PATH}" 2>/dev/null || true)
    if [[ "$code" == "200" ]]; then
      ok "Web-UI/API antwortet im Container (HTTP 200 auf ${HEALTH_PATH})"
      break
    fi
    tries=$((tries + 1))
    if (( tries >= 30 )); then
      diag=$(pct exec "$ct_id" -- sh -c "
          echo '--- Listener auf Port ${APP_PORT} (ss -tlnp) ---'
          ss -tlnp 2>/dev/null | grep -E '[:.]${APP_PORT}' || echo '  (KEIN Listener auf Port ${APP_PORT})'
          echo '--- journalctl -u ${SERVICE_NAME} (letzte Zeilen) ---'
          journalctl -u ${SERVICE_NAME} --no-pager 2>/dev/null | tail -n 15 || true" 2>/dev/null || true)
      die "Web-UI/API antwortet nicht (letzter HTTP-Code: ${code:-unbekannt}) auf Port ${APP_PORT}.

${diag}
  Debug: pct exec ${ct_id} -- journalctl -u ${SERVICE_NAME} -e"
    fi
    sleep 1
  done

  ct_ip=$(get_ct_ip "$ct_id")
  if [[ -n "$ct_ip" ]]; then
    host_code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 \
                "http://${ct_ip}:${APP_PORT}${HEALTH_PATH}" || true)
    if [[ "$host_code" == "200" ]]; then
      ok "Vom Host erreichbar: http://${ct_ip}:${APP_PORT} (HTTP 200)"
    else
      warn "Im Container OK, aber vom Proxmox-Host nicht erreichbar (HTTP ${host_code:-000} über http://${ct_ip}:${APP_PORT})."
      info "Prüfe CT-Firewall/Bridge: pct config ${ct_id} | grep -E 'net0|firewall'"
    fi
  fi
}

# ── Zusammenfassung ────────────────────────────────────────────────────────
print_summary() {
  header "🦌 WildWacht ist bereit!"
  local ct_ip="" storage_info="" versions="" py_ver="?" onnx_ver="nicht installiert" ai_ver="?"
  ct_ip=$(get_ct_ip "$CT_ID")
  if [[ -z "$ct_ip" ]]; then ct_ip="<IP-ADRESSE>"; fi
  storage_info=$(pct config "$CT_ID" 2>/dev/null \
    | awk -F': ' '/^rootfs/ {split($2, a, ":"); print a[1]; exit}' || true)
  if [[ -z "$storage_info" ]]; then storage_info="$CT_STORAGE"; fi
  versions=$(get_installed_versions "$CT_ID" || true)
  py_ver=$(printf '%s\n' "$versions" | sed -n 's/^PYTHON_VERSION=//p' | head -n1)
  onnx_ver=$(printf '%s\n' "$versions" | sed -n 's/^ONNXRUNTIME_VERSION=//p' | head -n1)
  ai_ver=$(printf '%s\n' "$versions" | sed -n 's/^AI_ENABLED=//p' | head -n1)
  local auth_user=""
  auth_user=$(get_ct_env "$CT_ID" WILDWACHT_AUTH_USER || true)

  echo ""
  echo -e "  ${GN}${BOLD}════════════════════════════════════════════════════════════${CL}"
  echo -e "  ${GN}  🌐 Web-UI:        http://${ct_ip}:${APP_PORT}${CL}"
  echo -e "  ${GN}  🔌 API-Health:    http://${ct_ip}:${APP_PORT}${HEALTH_PATH}${CL}"
  echo -e "  ${GN}  🐚 Terminal:      pct enter ${CT_ID}${CL}"
  if [[ -n "$CT_PASSWORD" ]]; then
    echo -e "  ${GN}  🔑 Root-PW (CT):  ${CT_PASSWORD}${CL}"
  fi
  if [[ "$ai_ver" == "1" ]]; then
    echo -e "  ${GN}  🧠 KI:            SpeciesNet v4.0.3b · ONNX Runtime ${onnx_ver:-?} · Geofencing ${COUNTRY}${CL}"
  else
    echo -e "  ${GN}  🧠 KI:            deaktiviert (--no-ai) – Ereignisse ohne Artbestimmung${CL}"
  fi
  if [[ -n "$auth_user" ]]; then
    echo -e "  ${GN}  🔐 Zugriff:       HTTP Basic aktiv (Benutzer: ${auth_user})${CL}"
  else
    echo -e "  ${GN}  🔐 Zugriff:       kein Login (nur LAN/VPN)${CL}"
  fi
  echo -e "  ${GN}  🐍 Python:        ${py_ver:-?} · Node-Build im CT${CL}"
  echo -e "  ${GN}  📊 Ressourcen:    ${CT_CORES} vCPU, ${CT_MEMORY} MB RAM, ${CT_ROOTFS} GB Disk (${storage_info})${CL}"
  echo -e "  ${GN}  📁 App:           ${INSTALL_DIR}${CL}"
  echo -e "  ${GN}  💾 Daten:         ${DATA_DIR} (SQLite, Medien; bleibt bei --update)${CL}"
  echo -e "  ${GN}  🔧 Installer:     v${INSTALLER_VERSION}${CL}"
  echo -e "  ${GN}${BOLD}════════════════════════════════════════════════════════════${CL}"
  echo ""
  echo -e "  ${CY}Nächste Schritte:${CL}"
  if [[ -n "$auth_user" ]]; then
    echo "  1. Web-UI öffnen: http://${ct_ip}:${APP_PORT} (HTTP-Basic-Login: Benutzer ${auth_user})"
  else
    echo "  1. Web-UI öffnen: http://${ct_ip}:${APP_PORT} (nur LAN/VPN – kein Login!)"
  fi
  echo "  2. Tab „Kameras“ → RTSP-Stream einpflegen (z. B. rtsp://benutzer:passwort@IP:554/pfad),"
  echo "     Verbindung testen und speichern."
  echo "  3. Tab „Live“ und „Ereignisse“ prüfen – Bewegung löst Aufnahme + KI-Analyse aus."
  if [[ "$ai_ver" == "1" ]]; then
    echo "  4. Erster KI-Lauf lädt das SpeciesNet-ONNX-Modell (~215 MB) einmalig von HuggingFace"
    echo "     nach /var/lib/wildwacht/models; Fortschritt unter Tab „Einstellungen“ → KI-Status."
  fi
  echo ""
  echo -e "  ${CY}Nützliche Befehle (exakt kopierbar):${CL}"
  echo "  Status:    ${ONE_LINER} --status"
  echo "  Update:    ${ONE_LINER} --update"
  echo "  Deinstall: ${ONE_LINER} --uninstall"
  echo "  Logs:      pct exec ${CT_ID} -- journalctl -u ${SERVICE_NAME} -f"
}

# ── Install ────────────────────────────────────────────────────────────────
do_install() {
  header "🦌 Installiere WildWacht (LXC)"
  info "Installer-Version: v${INSTALLER_VERSION}"
  require_root
  require_pct
  validate_args

  local existing=""
  existing=$(find_ct_id_by_hostname || true)
  if [[ -n "$existing" ]]; then
    if [[ "$FORCE_RECREATE" == "true" ]]; then
      warn "Container ${existing} (${CT_HOSTNAME}) existiert – --force: wird vor der Neuinstallation gelöscht."
      EXISTING_CT_ID="$existing"
      if [[ -z "$CT_ID" ]]; then CT_ID="$existing"; fi
    else
      die "Container ${existing} mit Hostname '${CT_HOSTNAME}' existiert bereits.
  Update:         ${ONE_LINER} --update
  Neu aufsetzen:  ${ONE_LINER} --force"
    fi
  fi

  if [[ -z "$CT_ID" ]]; then
    CT_ID=$(find_free_id)
    info "Nächste freie CT-ID: ${CT_ID}"
  fi

  prompt_install_options
  validate_ctid_for_install "$CT_ID"

  if [[ -z "$CT_PASSWORD" ]]; then
    CT_PASSWORD=$(openssl rand -base64 12 2>/dev/null | tr -d '/+=' | cut -c1-16 || true)
    if [[ -z "$CT_PASSWORD" ]]; then CT_PASSWORD="wildwacht-$(date +%s)"; fi
  fi

  if [[ -n "$EXISTING_CT_ID" && "$FORCE_RECREATE" == "true" ]]; then
    if id_in_use "$EXISTING_CT_ID"; then
      warn "Lösche vorhandenen Container ${EXISTING_CT_ID} (--force) ..."
      pct stop "$EXISTING_CT_ID" >/dev/null 2>&1 || true
      pct destroy "$EXISTING_CT_ID" --purge || die "Vorhandener Container ${EXISTING_CT_ID} konnte nicht gelöscht werden."
    fi
    if [[ "$CT_ID" != "$EXISTING_CT_ID" ]]; then
      validate_ctid_for_install "$CT_ID"
    fi
  fi

  select_storage
  select_template
  create_container
  wait_for_ct_ip "$CT_ID"
  verify_ct_dns "$CT_ID"
  run_inner_setup "$CT_ID"
  verify_installation "$CT_ID"
  print_summary
}

# ── Update ─────────────────────────────────────────────────────────────────
do_update() {
  CURRENT_STAGE="Update"
  header "🔄 Update WildWacht"
  require_root
  require_pct
  validate_args
  resolve_ct_id_or_die
  ensure_ct_running "$CT_ID"

  if [[ "$PORT_SET" != "true" ]]; then
    local detected=""
    detected=$(get_ct_env "$CT_ID" WILDWACHT_PORT)
    if [[ -n "$detected" ]]; then APP_PORT="$detected"; fi
  fi
  if ! [[ "$APP_PORT" =~ ^[0-9]+$ ]] || (( APP_PORT < 1024 || APP_PORT > 65535 )); then
    APP_PORT="8786"
  fi
  if [[ "$AI_SET" != "true" ]]; then
    local detected_ai=""
    detected_ai=$(get_ct_env "$CT_ID" WILDWACHT_AI_ENABLED)
    if [[ "$detected_ai" == "0" || "$detected_ai" == "1" ]]; then AI_ENABLED="$detected_ai"; fi
  fi
  if [[ "$COUNTRY_SET" != "true" ]]; then
    local detected_country=""
    detected_country=$(get_ct_env "$CT_ID" WILDWACHT_COUNTRY)
    if [[ "$detected_country" =~ ^[A-Za-z]{3}$ ]]; then COUNTRY="$detected_country"; fi
  fi
  if [[ "$AUTH_SET" != "true" ]]; then
    local detected_auth_user="" detected_auth_password=""
    detected_auth_user=$(get_ct_env "$CT_ID" WILDWACHT_AUTH_USER)
    detected_auth_password=$(get_ct_env "$CT_ID" WILDWACHT_AUTH_PASSWORD)
    if [[ -n "$detected_auth_user" && -n "$detected_auth_password" ]]; then
      AUTH_USER="$detected_auth_user"
      AUTH_PASSWORD="$detected_auth_password"
    fi
  fi
  validate_args

  verify_ct_dns "$CT_ID"
  run_inner_setup "$CT_ID"
  verify_installation "$CT_ID"
  ok "Update abgeschlossen – Kameras, Ereignisse, Einstellungen unter ${DATA_DIR} blieben erhalten."
  print_summary
}

# ── Uninstall ──────────────────────────────────────────────────────────────
do_uninstall() {
  CURRENT_STAGE="Deinstallation"
  header "🗑️  Deinstalliere WildWacht"
  require_root
  require_pct

  if [[ -n "$CT_ID" ]]; then
    if ! [[ "$CT_ID" =~ ^[0-9]+$ ]]; then
      die "CT-ID '${CT_ID}' ist nicht numerisch."
    fi
    if ! id_in_use "$CT_ID"; then
      warn "Container ${CT_ID} existiert nicht – nichts zu tun."
      return 0
    fi
  else
    CT_ID=$(find_ct_id_by_hostname || true)
    if [[ -z "$CT_ID" ]]; then
      warn "Kein Container mit Hostname '${CT_HOSTNAME}' gefunden – nichts zu tun."
      return 0
    fi
  fi

  warn "Container ${CT_ID} (${CT_HOSTNAME}) wird GESTOPPT und GELÖSCHT."
  warn "Kameras, Ereignisse, Fotos, Clips und Einstellungen liegen im Container – sie gehen dabei verloren."
  if [[ "$ASSUME_YES" != "true" ]]; then
    local answer=""
    if ! read -r -t 60 -p "Wirklich löschen? (ja/NEIN): " answer; then
      die "Keine Bestätigung erhalten (nicht-interaktiv?) – nichts gelöscht.
  Erzwingen: ${ONE_LINER} --uninstall --yes"
    fi
    if [[ "${answer,,}" != "ja" && "${answer,,}" != "j" ]]; then
      info "Abgebrochen – nichts gelöscht."
      return 0
    fi
  fi

  pct stop "$CT_ID" >/dev/null 2>&1 || true
  if ! pct destroy "$CT_ID" --purge; then
    die "Container ${CT_ID} konnte nicht gelöscht werden."
  fi
  ok "Container ${CT_ID} gelöscht."
}

# ── Status ─────────────────────────────────────────────────────────────────
do_status() {
  CURRENT_STAGE="Status"
  header "📊 Status WildWacht"
  info "Installer-Version: v${INSTALLER_VERSION}"
  require_root
  require_pct

  local ct_id=""
  if [[ -n "$CT_ID" ]]; then
    if ! [[ "$CT_ID" =~ ^[0-9]+$ ]]; then
      die "CT-ID '${CT_ID}' ist nicht numerisch."
    fi
    if ! id_in_use "$CT_ID"; then
      warn "Container ${CT_ID} existiert nicht."
      return 0
    fi
    ct_id="$CT_ID"
  else
    ct_id=$(find_ct_id_by_hostname || true)
    if [[ -z "$ct_id" ]]; then
      warn "Kein Container mit Hostname '$CT_HOSTNAME' gefunden."
      info "Installieren: ${ONE_LINER}"
      return 0
    fi
  fi
  CT_ID="$ct_id"

  local state=""
  state=$(pct status "$ct_id" 2>/dev/null | awk '{print $2}' || true)
  pct list 2>/dev/null | awk -v id="$ct_id" -v st="$state" -v hn="$CT_HOSTNAME" \
    '$1==id {print "Container:  " $1 " (" hn ") – " st}' || true

  if [[ "$state" != "running" ]]; then
    warn "Container ${ct_id} ist nicht gestartet (${state:-unbekannt}) – Service/Version/Web-UI ohne Start nicht prüfbar."
    info "Starten:    pct start ${ct_id}"
    return 0
  fi

  local port=""
  port=$(get_ct_env "$ct_id" WILDWACHT_PORT)
  if [[ -z "$port" ]]; then port="$APP_PORT"; fi

  if pct exec "$ct_id" -- systemctl is-active --quiet "$SERVICE_NAME" 2>/dev/null; then
    ok "Service:    ${SERVICE_NAME} läuft"
  else
    err "Service:    ${SERVICE_NAME} läuft NICHT"
    info "Logs:       pct exec ${ct_id} -- journalctl -u ${SERVICE_NAME} -e"
  fi

  local versions="" py_ver="" onnx_ver="" ai_ver=""
  versions=$(get_installed_versions "$ct_id" || true)
  py_ver=$(printf '%s\n' "$versions" | sed -n 's/^PYTHON_VERSION=//p' | head -n1)
  onnx_ver=$(printf '%s\n' "$versions" | sed -n 's/^ONNXRUNTIME_VERSION=//p' | head -n1)
  ai_ver=$(printf '%s\n' "$versions" | sed -n 's/^AI_ENABLED=//p' | head -n1)
  if [[ -n "$py_ver" || -n "$onnx_ver" ]]; then
    info "Version:    Python ${py_ver:-?} · ONNX Runtime ${onnx_ver:-?} · KI ${ai_ver:-?}"
  else
    warn "Version:    nicht ermittelbar (App installiert?)"
  fi
  local status_auth_user=""
  status_auth_user=$(get_ct_env "$ct_id" WILDWACHT_AUTH_USER || true)
  if [[ -n "$status_auth_user" ]]; then
    info "Zugriff:    HTTP Basic aktiv (Benutzer: ${status_auth_user})"
  else
    info "Zugriff:    kein Login (LAN/VPN)"
  fi

  local ip="" code=""
  ip=$(get_ct_ip "$ct_id")
  if [[ -n "$ip" ]]; then
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://${ip}:${port}${HEALTH_PATH}" || true)
    if [[ "$code" == "200" ]]; then
      ok "Web-UI:     http://${ip}:${port}  (HTTP 200)"
    else
      warn "Web-UI:     HTTP-Code ${code:-unbekannt} von http://${ip}:${port}"
    fi
  else
    warn "Container hat keine IP (läuft er?)."
  fi
}

# ── Main ───────────────────────────────────────────────────────────────────
parse_args "$@"
TMP_DIR=$(mktemp -d)

if [[ "$UNINSTALL" == "true" ]]; then
  do_uninstall
elif [[ "$UPDATE" == "true" ]]; then
  do_update
elif [[ "$STATUS_CHECK" == "true" ]]; then
  do_status
else
  do_install
fi
