#!/usr/bin/env bash
# =============================================================================
#  🧪 WildWacht – Mock-Harness
#  Testet install/wildwacht.sh End-to-End gegen eine gemockte Proxmox-Umgebung:
#   - `unshare -rm` mappt den Harness-User auf root (EUID-Prüfung des Scripts)
#   - pct/qm/pveam/pvesm/pvesh/curl/sleep als Mocks (Fakebin), echte Binaries
#     per Symlink
#   - Getestet: --help, Argument-Validierung, Install (Happy Path, Storage-Wahl,
#     Template-Auswahl, KI/--no-ai, In-Container-Setup-Aufruf, Frontend-/
#     Health-Verifikation, Summary), Idempotenz, --force, --update (inkl. Port-/
#     KI-/Länder-Erhalt), --status, --uninstall, DNS-Fallback, Fehlerkette,
#     explizite Optionen/Env-Overrides.
#  Usage: bash harness/run.sh [-v]   (Exit 0 = alle Cases grün)
# =============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
INSTALLER="$REPO_ROOT/install/wildwacht.sh"
[[ -f "$INSTALLER" ]] || { echo "✘ Installer fehlt: $INSTALLER"; exit 1; }

WORK_DIR="$(mktemp -d /tmp/wildwacht-harness.XXXXXX)"
KEEP="${HARNESS_KEEP:-0}"
cleanup() {
  if [[ "$KEEP" == "1" ]]; then echo "(Behalten: $WORK_DIR)"; else rm -rf "$WORK_DIR"; fi
}
trap cleanup EXIT

STATE="$WORK_DIR/state"
HOSTBIN="$WORK_DIR/bin-host"
mkdir -p "$STATE" "$HOSTBIN"
export MOCK_STATE_DIR="$STATE"
export REPO_ROOT

PASS=0; FAIL=0; CUR=""; OUT=""; RC=0; CASE_DIR=""

pass() { PASS=$((PASS+1)); echo "  ✔ $CUR – $1"; }
fail() { FAIL=$((FAIL+1)); echo "  ✘ $CUR – $1"; if [[ -n "${2:-}" ]]; then echo "      ↳ $2"; fi; }
t() { CUR="$1"; CASE_DIR=$(mktemp -d "$WORK_DIR/case.XXXXXX"); echo "→ $CUR"; }

# ── Echte Binaries in die Fakebin verlinken ─────────────────────────────────
realbin() { env -i /bin/sh -c "command -v $1" || { echo "✘ real binary fehlt: $1" >&2; exit 1; }; }
link_real() {
  local dest="$1"; shift
  local b
  for b in "$@"; do ln -sf "$(realbin "$b")" "$dest/$b"; done
}
link_real "$HOSTBIN" bash sh env awk sed grep cut head tail tr od mktemp tee openssl \
  seq cat mv cp rm mkdir chmod dirname basename sort uniq readlink date printf ls touch stat wc install id

# ── Mock-Binaries ───────────────────────────────────────────────────────────
cat > "$WORK_DIR/mock-sleep" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$WORK_DIR/mock-sleep"
ln -sf "$WORK_DIR/mock-sleep" "$HOSTBIN/sleep"

cat > "$WORK_DIR/mock-pct" <<'MOCK'
#!/usr/bin/env bash
set -u
STATE="${MOCK_STATE_DIR:?}"
mkdir -p "$STATE"
cmd="${1:-}"; shift || true
printf 'pct %s %s\n' "$cmd" "$*" >> "$STATE/calls.log"

is_active_file() {
  local id="$1" svc="$2"
  case "$svc" in
    wildwacht) [[ -f "$STATE/$id.service-active" ]] ;;
    *) return 1 ;;
  esac
}

case "$cmd" in
  list)
    echo "VMID       Status     Lock Name"
    echo "--------------------------------------"
    cat "$STATE/list.txt" 2>/dev/null || true
    ;;
  status)
    id="${1:-}"
    if [[ -f "$STATE/$id.status" ]]; then
      printf 'status: %s\n' "$(cat "$STATE/$id.status")"
      exit 0
    fi
    exit 255
    ;;
  create)
    id="${1:-}"; shift || true
    hostname="wildwacht"; rootfs=""
    args=("$@")
    for ((i = 0; i < ${#args[@]}; i++)); do
      case "${args[$i]}" in
        --hostname) hostname="${args[$((i + 1))]:-}" ;;
        --rootfs)   rootfs="${args[$((i + 1))]:-}" ;;
      esac
    done
    if [[ -f "$STATE/create_fail" ]]; then echo "mock: pct create absichtlich fehlgeschlagen" >&2; exit 1; fi
    tmpl="${1:-}"
    base="${tmpl##*/}"
    if [[ -n "$tmpl" && ! -f "$STATE/templates/$base" ]]; then
      echo "mock: Template $tmpl fehlt" >&2
      exit 2
    fi
    echo "running" > "$STATE/$id.status"
    echo "10.120.5.$((id % 250 + 1))" > "$STATE/$id.ip"
    echo "$id running - $hostname" >> "$STATE/list.txt"
    printf '%s\n' "$rootfs" > "$STATE/$id.rootfs"
    { echo "TEMPLATE=$tmpl"; echo "HOSTNAME=$hostname"; echo "ARGS=$*"; } > "$STATE/$id.create"
    ;;
  start)
    id="${1:-}"
    [[ -f "$STATE/$id.status" ]] || exit 2
    echo "running" > "$STATE/$id.status"
    sed -i "s/^\($id\) stopped /\1 running /" "$STATE/list.txt" 2>/dev/null || true
    ;;
  stop)
    id="${1:-}"
    [[ -f "$STATE/$id.status" ]] || exit 2
    echo "stopped" > "$STATE/$id.status"
    sed -i "s/^\($id\) running /\1 stopped /" "$STATE/list.txt" 2>/dev/null || true
    ;;
  destroy)
    id="${1:-}"
    if [[ -f "$STATE/destroy_fail" ]]; then exit 1; fi
    sed -i "/^$id /d" "$STATE/list.txt" 2>/dev/null || true
    rm -f "$STATE/$id.status" "$STATE/$id.ip" "$STATE/$id.env" "$STATE/$id.versions" \
          "$STATE/$id.setup-env" "$STATE/$id.service-active" "$STATE/$id.create" "$STATE/$id.rootfs"
    ;;
  push)
    src="${2:-}"; dst="${3:-}"
    mkdir -p "$STATE/pushed"
    cp "$src" "$STATE/pushed/$(basename "$dst")"
    ;;
  config)
    echo "rootfs: local-lvm:16"
    ;;
  exec)
    id="${1:-}"; shift || true
    if [[ "${1:-}" == "--" ]]; then shift; fi
    if [[ "${1:-}" == "env" ]]; then
      shift
      while [[ $# -gt 0 && "$1" == *=* ]]; do export "$1"; shift; done
    fi
    cmd2="${1:-}"; shift || true
    case "$cmd2" in
      hostname)
        cat "$STATE/$id.ip" 2>/dev/null || echo "10.120.5.$((id % 250 + 1))"
        ;;
      getent)
        if [[ -f "$STATE/dns-broken" && ! -f "$STATE/dns-fixed" ]]; then exit 2; fi
        exit 0
        ;;
      ip)
        cat "$STATE/$id.ip" 2>/dev/null || true
        ;;
      sh)
        script="${2:-}"
        if [[ "$script" == *".env.runtime"* ]]; then
          if [[ -f "$STATE/$id.env" ]]; then
            case "$script" in
              *WILDWACHT_PORT*) grep '^WILDWACHT_PORT=' "$STATE/$id.env" | cut -d= -f2- ;;
              *WILDWACHT_AI_ENABLED*) grep '^WILDWACHT_AI_ENABLED=' "$STATE/$id.env" | cut -d= -f2- ;;
              *WILDWACHT_COUNTRY*) grep '^WILDWACHT_COUNTRY=' "$STATE/$id.env" | cut -d= -f2- ;;
              *WILDWACHT_AUTH_USER*) grep '^WILDWACHT_AUTH_USER=' "$STATE/$id.env" | cut -d= -f2- ;;
              *WILDWACHT_AUTH_PASSWORD*) grep '^WILDWACHT_AUTH_PASSWORD=' "$STATE/$id.env" | cut -d= -f2- ;;
              *) cat "$STATE/$id.env" ;;
            esac
          fi
          exit 0
        fi
        if [[ "$script" == *".versions"* ]]; then
          cat "$STATE/$id.versions" 2>/dev/null || true
          exit 0
        fi
        if [[ "$script" == *"nameserver"* && "$script" == *"resolv.conf"* ]]; then
          touch "$STATE/dns-fixed"
          exit 0
        fi
        if [[ "$script" == *"journalctl"* || "$script" == *"ss -tlnp"* ]]; then
          echo "mock: keine Listener/Logs"
          exit 0
        fi
        echo "mock sh"
        ;;
      bash)
        script="${2:-}"
        if [[ "$script" == *"setup-inner.sh"* ]]; then
          if [[ -f "$STATE/setup_fail" ]]; then echo "mock: setup-inner.sh fehlgeschlagen" >&2; exit 1; fi
          mkdir -p "$STATE/$id.opt"
          echo "<html>mock</html>" > "$STATE/$id.opt/index.html"
          printf 'PYTHON_VERSION=3.11.2\nONNXRUNTIME_VERSION=%s\nAI_ENABLED=%s\nCOUNTRY=%s\n' \
            "$([[ "${AI_ENABLED:-1}" == "1" ]] && echo 1.32.0 || echo "nicht installiert")" \
            "${AI_ENABLED:-1}" "${COUNTRY:-DEU}" > "$STATE/$id.versions"
          cat > "$STATE/$id.env" <<ENV
WILDWACHT_PORT=${PORT:-8786}
WILDWACHT_DATA_DIR=/var/lib/wildwacht
WILDWACHT_AI_ENABLED=${AI_ENABLED:-1}
WILDWACHT_AI_BACKEND=$([[ "${AI_ENABLED:-1}" == "1" ]] && echo onnx || echo none)
WILDWACHT_COUNTRY=${COUNTRY:-DEU}
WILDWACHT_AUTH_USER=${AUTH_USER:-}
WILDWACHT_AUTH_PASSWORD=${AUTH_PASSWORD:-}
ENV
          {
            echo "PORT=${PORT:-}"
            echo "AI_ENABLED=${AI_ENABLED:-}"
            echo "COUNTRY=${COUNTRY:-}"
            echo "AUTH_USER=${AUTH_USER:-}"
            echo "AUTH_PASSWORD=${AUTH_PASSWORD:-}"
            echo "UPSTREAM_TARBALL_URL=${UPSTREAM_TARBALL_URL:-}"
          } > "$STATE/$id.setup-env"
          if [[ ! -f "$STATE/service_inactive" ]]; then
            touch "$STATE/$id.service-active"
          fi
          echo "mock: setup-inner.sh ausgeführt (Port ${PORT:-?})"
          exit 0
        fi
        if [[ "$script" == *"dhclient-enter-hooks"* ]]; then exit 0; fi
        exit 0
        ;;
      systemctl)
        sub="${1:-}"; shift || true
        quiet=0; svc=""
        for a in "$@"; do
          if [[ "$a" == "--quiet" ]]; then quiet=1
          elif [[ "$a" == -* ]]; then :
          else svc="$a"; fi
        done
        if [[ "$sub" == "is-active" ]]; then
          if is_active_file "$id" "$svc"; then
            [[ "$quiet" == "0" ]] && echo "active"
            exit 0
          fi
          [[ "$quiet" == "0" ]] && echo "inactive"
          exit 3
        fi
        if [[ "$sub" == "status" ]]; then
          echo "mock systemctl status $svc"
          exit 0
        fi
        echo "mock systemctl $*"
        ;;
      test)
        if [[ "$*" == *"static/index.html"* || "$*" == *"opt/wildwacht"* ]]; then
          if [[ -f "$STATE/no_static" ]]; then exit 1; fi
          exit 0
        fi
        exit 0
        ;;
      curl)
        if [[ "$*" == *"%{http_code}"* ]]; then
          if [[ -f "$STATE/health_fail" ]]; then echo "000"; else echo "200"; fi
          exit 0
        fi
        exit 0
        ;;
      journalctl)
        echo "mock journalctl: keine Einträge"
        ;;
      *)
        echo "mock pct exec($id): $cmd2 $*"
        ;;
    esac
    ;;
  *)
    echo "mock pct: $cmd $*"
    ;;
esac
exit 0
MOCK
chmod +x "$WORK_DIR/mock-pct"
ln -sf "$WORK_DIR/mock-pct" "$HOSTBIN/pct"

cat > "$WORK_DIR/mock-qm" <<'MOCK'
#!/usr/bin/env bash
set -u
STATE="${MOCK_STATE_DIR:?}"
cmd="${1:-}"; shift || true
printf 'qm %s %s\n' "$cmd" "$*" >> "$STATE/calls.log"
case "$cmd" in
  status)
    id="${1:-}"
    if grep -q "^$id " "$STATE/qm-list.txt" 2>/dev/null; then echo "status: stopped"; exit 0; fi
    exit 255
    ;;
  list)
    echo "      VMID NAME                 STATUS     MEM(MB)    BOOTDISK(GB) PID"
    cat "$STATE/qm-list.txt" 2>/dev/null || true
    ;;
esac
exit 0
MOCK
chmod +x "$WORK_DIR/mock-qm"
ln -sf "$WORK_DIR/mock-qm" "$HOSTBIN/qm"

cat > "$WORK_DIR/mock-pveam" <<'MOCK'
#!/usr/bin/env bash
set -u
STATE="${MOCK_STATE_DIR:?}"
printf 'pveam %s\n' "$*" >> "$STATE/calls.log"
case "${1:-}" in
  list)
    cat "$STATE/templates.list" 2>/dev/null || true
    ;;
  available)
    if [[ -f "$STATE/templates.avail" ]]; then
      while IFS= read -r tpl; do
        [[ -n "$tpl" ]] && printf 'system  %s\n' "$tpl"
      done < "$STATE/templates.avail"
    fi
    ;;
  update)
    exit 0
    ;;
  download)
    tpl="${3:-}"
    if [[ -n "$tpl" ]]; then
      echo "local:vztmpl/$tpl" >> "$STATE/templates.list"
      mkdir -p "$STATE/templates"
      touch "$STATE/templates/$tpl"
    fi
    ;;
esac
exit 0
MOCK
chmod +x "$WORK_DIR/mock-pveam"
ln -sf "$WORK_DIR/mock-pveam" "$HOSTBIN/pveam"

cat > "$WORK_DIR/mock-pvesm" <<'MOCK'
#!/usr/bin/env bash
set -u
STATE="${MOCK_STATE_DIR:?}"
printf 'pvesm %s\n' "$*" >> "$STATE/calls.log"
if [[ "${1:-}" == "status" ]]; then
  echo "Name             Type     Status           Total            Used       Available        %"
  if [[ -f "$STATE/storage.txt" ]]; then
    while read -r n t avail _rest; do
      [[ -n "$n" ]] || continue
      avail="${avail:-50000000}"
      total=$((avail + 10000000))
      used=10000000
      echo "$n $t active $total $used $avail 25%"
    done < "$STATE/storage.txt"
  fi
fi
exit 0
MOCK
chmod +x "$WORK_DIR/mock-pvesm"
ln -sf "$WORK_DIR/mock-pvesm" "$HOSTBIN/pvesm"

cat > "$WORK_DIR/mock-pvesh" <<'MOCK'
#!/usr/bin/env bash
set -u
STATE="${MOCK_STATE_DIR:?}"
printf 'pvesh %s\n' "$*" >> "$STATE/calls.log"
if [[ "$*" == *"nextid"* ]]; then printf '"200"\n'; fi
exit 0
MOCK
chmod +x "$WORK_DIR/mock-pvesh"
ln -sf "$WORK_DIR/mock-pvesh" "$HOSTBIN/pvesh"

cat > "$WORK_DIR/mock-curl" <<'MOCK'
#!/usr/bin/env bash
set -u
STATE="${MOCK_STATE_DIR:?}"
printf 'curl %s\n' "$*" >> "$STATE/calls.log"
if [[ "$*" == *"%{http_code}"* ]]; then
  if [[ -f "$STATE/host_curl_fail" || -f "$STATE/health_fail" ]]; then echo "000"; else echo "200"; fi
  exit 0
fi
out=""; prev=""
for a in "$@"; do
  if [[ "$prev" == "-o" ]]; then out="$a"; fi
  prev="$a"
done
if [[ -n "$out" && "$out" != "/dev/null" ]]; then
  echo "dummy" > "$out"
fi
exit 0
MOCK
chmod +x "$WORK_DIR/mock-curl"
ln -sf "$WORK_DIR/mock-curl" "$HOSTBIN/curl"

export PATH="$HOSTBIN:$PATH"
if [[ "$(id -u)" -ne 0 ]] && command -v unshare >/dev/null 2>&1 && unshare -rm true 2>/dev/null; then
  RUN_PREFIX=(unshare -rm bash "$INSTALLER")
else
  RUN_PREFIX=(bash "$INSTALLER")
fi

# ── Zustand & Assertions ────────────────────────────────────────────────────
reset_state() {
  rm -rf "$STATE"
  mkdir -p "$STATE/templates"
  : > "$STATE/list.txt"
  : > "$STATE/qm-list.txt"
  : > "$STATE/calls.log"
  : > "$STATE/templates.list"
  printf 'debian-12-standard_12.12-1_amd64.tar.zst\ndebian-13-standard_13.2-1_amd64.tar.zst\n' > "$STATE/templates.avail"
  printf 'local dir\nlocal-lvm lvmthin\n' > "$STATE/storage.txt"
}

seed_templates() {
  local tpl
  while IFS= read -r tpl; do
    [[ -n "$tpl" ]] || continue
    echo "local:vztmpl/$tpl" >> "$STATE/templates.list"
    touch "$STATE/templates/$tpl"
  done <<'TPL'
debian-12-standard_12.12-1_amd64.tar.zst
debian-13-standard_13.2-1_amd64.tar.zst
TPL
}

seed_ct() { # <id> <hostname> [state]
  local id="$1" hn="$2" st="${3:-running}"
  echo "$st" > "$STATE/$id.status"
  echo "10.120.5.$((id % 250 + 1))" > "$STATE/$id.ip"
  echo "$id $st - $hn" >> "$STATE/list.txt"
}

seed_installed() { # <id> [port] [ai] [country]
  local id="$1" port="${2:-8786}" ai="${3:-1}" country="${4:-DEU}"
  seed_ct "$id" wildwacht
  cat > "$STATE/$id.env" <<ENV
WILDWACHT_PORT=${port}
WILDWACHT_DATA_DIR=/var/lib/wildwacht
WILDWACHT_AI_ENABLED=${ai}
WILDWACHT_AI_BACKEND=$([[ "$ai" == "1" ]] && echo onnx || echo none)
WILDWACHT_COUNTRY=${country}
ENV
  printf 'PYTHON_VERSION=3.11.2\nONNXRUNTIME_VERSION=%s\nAI_ENABLED=%s\nCOUNTRY=%s\n' \
    "$([[ "$ai" == "1" ]] && echo 1.32.0 || echo "nicht installiert")" "$ai" "$country" > "$STATE/$id.versions"
  touch "$STATE/$id.service-active"
}

run() {
  OUT="$CASE_DIR/out-$RANDOM.log"
  set +e
  "${RUN_PREFIX[@]}" "$@" >"$OUT" 2>&1 </dev/null
  RC=$?
  set -e
}

assert_exit() {
  if [[ "$RC" == "$1" ]]; then pass "exit=$RC"; else fail "exit=$RC (erwartet $1)"; fi
}
assert_nonzero() {
  if [[ "$RC" != "0" ]]; then pass "exit=$RC (≠0)"; else fail "exit=0 (Fehler erwartet)"; fi
}
assert_out() {
  if grep -qF -- "$1" "$OUT" 2>/dev/null; then pass "Ausgabe enthält: $1"; else fail "Ausgabe enthält NICHT: $1"; fi
}
assert_no_out() {
  if grep -qF -- "$1" "$OUT" 2>/dev/null; then fail "Ausgabe enthält (sollte nicht): $1"; else pass "Ausgabe enthält nicht: $1"; fi
}
assert_calls() {
  local want="$1" needle="$2" got
  got=$(grep -cF -- "$needle" "$STATE/calls.log" 2>/dev/null || true)
  if [[ "$got" -ge "$want" ]]; then pass "Calls ≥$want: $needle (ist $got)"; else fail "Calls <$want: $needle (ist $got)"; fi
}
assert_no_calls() {
  local needle="$1" got
  got=$(grep -cF -- "$needle" "$STATE/calls.log" 2>/dev/null || true)
  if [[ "$got" -eq 0 ]]; then pass "Keine Calls: $needle"; else fail "Calls vorhanden (sollte 0): $needle (ist $got)"; fi
}
assert_file() {
  if [[ -f "$1" ]]; then pass "Datei: ${1#"$STATE"/}"; else fail "Datei fehlt: ${1#"$STATE"/}"; fi
}
assert_fcontains() {
  if [[ -f "$1" ]] && grep -qF -- "$2" "$1"; then pass "$(basename "$1") enthält: $2"; else fail "$(basename "$1") enthält NICHT: $2"; fi
}
assert_fnotcontains() {
  if [[ -f "$1" ]] && grep -qF -- "$2" "$1"; then fail "$(basename "$1") enthält (sollte nicht): $2"; else pass "$(basename "$1") enthält nicht: $2"; fi
}

# ── Cases ───────────────────────────────────────────────────────────────────
reset_state
t "help"
run --help
assert_exit 0
assert_out "WildWacht – Proxmox-VE-Installer"
assert_out "--update"
assert_out "--no-ai"
assert_out "--country CODE"
assert_out "--non-interactive"

t "invalid port"
run --non-interactive --port 80
assert_nonzero
assert_out "Ungültiger Port"

t "invalid ctid"
run --non-interactive --id abc
assert_nonzero
assert_out "muss numerisch"

t "invalid static ip"
run --non-interactive --ip 10.0.0.50
assert_nonzero
assert_out "Ungültige statische IP"

t "gateway without ip"
run --non-interactive --gateway 10.0.0.1
assert_nonzero
assert_out "erfordert eine statische IP"

t "invalid hostname"
run --non-interactive --hostname "Bad Name"
assert_nonzero
assert_out "Ungültiger Hostname"

t "invalid country"
run --non-interactive --country DE
assert_nonzero
assert_out "Ungültiger Ländercode"

t "unknown option"
run --nope
assert_nonzero
assert_out "Unbekannte Option"

t "status without container"
reset_state
run --status
assert_exit 0
assert_out "Kein Container mit Hostname"
assert_out "Installieren:"

t "uninstall without container"
run --uninstall
assert_exit 0
assert_out "nichts zu tun"

t "install happy path"
reset_state
run --non-interactive
assert_exit 0
assert_out "Container 200 erstellt"
assert_out "WildWacht ist bereit!"
assert_out "Web-UI:        http://10.120.5.201:8786"
assert_out "SpeciesNet v4.0.3b"
assert_out "ONNX Runtime 1.32.0"
assert_out "Geofencing DEU"
assert_out "Python:        3.11.2"
assert_calls 1 "pct create 200 local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst"
assert_calls 1 "--hostname wildwacht"
assert_calls 1 "--cores 2"
assert_calls 1 "--memory 4096"
assert_calls 1 "--swap 1024"
assert_calls 1 "--rootfs local-lvm:16"
assert_calls 1 "--unprivileged 1"
assert_calls 1 "--features nesting=1,keyctl=1"
assert_calls 1 "--onboot 1"
assert_calls 1 "pct set 200 --onboot 1"
assert_calls 1 "--net0 name=eth0,bridge=vmbr0,ip=dhcp"
assert_calls 1 "pveam download local debian-12-standard_12.12-1_amd64.tar.zst"
assert_file "$STATE/pushed/setup-inner.sh"
assert_fcontains "$STATE/pushed/setup-inner.sh" "python3 -m venv /opt/wildwacht/.venv"
assert_fcontains "$STATE/pushed/setup-inner.sh" "--no-install-recommends"
assert_fcontains "$STATE/pushed/setup-inner.sh" "deb.nodesource.com/setup_22.x"
assert_fcontains "$STATE/pushed/setup-inner.sh" "onnxruntime"
assert_fcontains "$STATE/pushed/setup-inner.sh" "requirements-ai.txt"
assert_fcontains "$STATE/pushed/setup-inner.sh" "ONNX Runtime"
assert_fcontains "$STATE/pushed/setup-inner.sh" "npm ci --no-audit --no-fund"
assert_fcontains "$STATE/pushed/setup-inner.sh" "npm run build"
assert_fcontains "$STATE/pushed/setup-inner.sh" "ffmpeg"
assert_fcontains "$STATE/pushed/setup-inner.sh" "useradd --system"
assert_fcontains "$STATE/pushed/setup-inner.sh" "UPSTREAM_TARBALL_URL"
assert_fcontains "$STATE/pushed/setup-inner.sh" "Healthcheck"
assert_fcontains "$STATE/pushed/setup-inner.sh" "WILDWACHT_PORT"
assert_fcontains "$STATE/pushed/setup-inner.sh" "WILDWACHT_AI_BACKEND"
assert_fcontains "$STATE/pushed/setup-inner.sh" "systemctl enable wildwacht"
assert_calls 1 "pct exec 200 -- env PORT=8786"
assert_calls 1 "AI_ENABLED=1"
assert_calls 1 "COUNTRY=DEU"
assert_file "$STATE/200.env"
assert_fcontains "$STATE/200.env" "WILDWACHT_PORT=8786"
assert_fcontains "$STATE/200.env" "WILDWACHT_AI_ENABLED=1"
assert_fcontains "$STATE/200.env" "WILDWACHT_AI_BACKEND=onnx"
assert_fcontains "$STATE/200.env" "WILDWACHT_COUNTRY=DEU"
assert_calls 1 "pct exec 200 -- systemctl is-active --quiet wildwacht"

t "explicit options + --no-ai + country"
reset_state
run --non-interactive --id 250 --hostname ww-test --port 9000 --rootfs 20 --cores 4 \
  --memory 6144 --swap 512 --ip 10.0.0.50/24 --gateway 10.0.0.1 --password secretpw \
  --no-ai --country aut
assert_exit 0
assert_out "Container 250 erstellt"
assert_out "http://10.0.0.50:9000"
assert_out "Root-PW (CT):  secretpw"
assert_out "deaktiviert (--no-ai)"
assert_calls 1 "--hostname ww-test"
assert_calls 1 "--cores 4"
assert_calls 1 "--memory 6144"
assert_calls 1 "--swap 512"
assert_calls 1 "--rootfs local-lvm:20"
assert_calls 1 "--net0 name=eth0,bridge=vmbr0,ip=10.0.0.50/24,gw=10.0.0.1"
assert_calls 1 "AI_ENABLED=0"
assert_calls 1 "COUNTRY=AUT"
assert_fcontains "$STATE/250.setup-env" "PORT=9000"
assert_fcontains "$STATE/250.setup-env" "AI_ENABLED=0"
assert_fcontains "$STATE/250.setup-env" "COUNTRY=AUT"
assert_fcontains "$STATE/250.env" "WILDWACHT_PORT=9000"
assert_fcontains "$STATE/250.env" "WILDWACHT_AI_ENABLED=0"
assert_fcontains "$STATE/250.env" "WILDWACHT_AI_BACKEND=none"
assert_fcontains "$STATE/250.env" "WILDWACHT_COUNTRY=AUT"

t "country is uppercased"
reset_state
run --non-interactive --id 251 --country deu
assert_exit 0
assert_fcontains "$STATE/251.env" "WILDWACHT_COUNTRY=DEU"

t "storage thin preferred over dir"
reset_state
run --non-interactive
assert_exit 0
assert_calls 1 "--rootfs local-lvm:16"
assert_no_calls "--rootfs local:16"

t "storage explicit dir"
reset_state
run --non-interactive --storage local
assert_exit 0
assert_calls 1 "--rootfs local:16"
assert_no_calls "--rootfs local-lvm:16"

t "storage explicit missing fails"
reset_state
run --non-interactive --storage gibtsnicht
assert_nonzero
assert_out "existiert nicht"

t "template debian-13 fallback when 12 missing"
reset_state
: > "$STATE/templates.avail"
echo "debian-13-standard_13.2-1_amd64.tar.zst" > "$STATE/templates.avail"
run --non-interactive
assert_exit 0
assert_calls 1 "pveam download local debian-13-standard_13.2-1_amd64.tar.zst"
assert_calls 1 "--rootfs local-lvm:16"

t "existing template reused without download"
reset_state
seed_templates
run --non-interactive
assert_exit 0
assert_out "Template (vorhanden): local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst"
assert_no_calls "pveam download"

t "existing hostname blocks install"
reset_state
seed_ct 205 wildwacht
run --non-interactive
assert_nonzero
assert_out "existiert bereits"
assert_out "--update"
assert_no_calls "pct create"

t "force recreates existing container"
reset_state
seed_ct 200 wildwacht
run --non-interactive --force
assert_exit 0
assert_calls 1 "pct destroy 200 --purge"
assert_calls 1 "pct create 200"

t "env overrides (CTID, CPU, RAM, DISK, PORT, AI, COUNTRY)"
reset_state
OUT="$CASE_DIR/out-$RANDOM.log"
set +e
CTID=221 CPU=1 RAM=1024 DISK=6 PORT=8899 AI_ENABLED=0 COUNTRY=SUI HOSTNAME_CT=ww-env \
  "${RUN_PREFIX[@]}" --non-interactive >"$OUT" 2>&1 </dev/null
RC=$?
set -e
assert_exit 0
assert_calls 1 "pct create 221"
assert_calls 1 "--hostname ww-env"
assert_calls 1 "--cores 1"
assert_calls 1 "--memory 1024"
assert_calls 1 "--rootfs local-lvm:6"
assert_calls 1 "pct exec 221 -- env PORT=8899"
assert_fcontains "$STATE/221.env" "WILDWACHT_PORT=8899"
assert_fcontains "$STATE/221.env" "WILDWACHT_AI_ENABLED=0"
assert_fcontains "$STATE/221.env" "WILDWACHT_COUNTRY=SUI"

t "update existing installation keeps port + ai + country"
reset_state
seed_installed 200 8786 1 DEU
run --update --id 200
assert_exit 0
assert_out "Update abgeschlossen"
assert_out "http://10.120.5.201:8786"
assert_no_calls "pct create"
assert_calls 1 "pct exec 200 -- env PORT=8786"
assert_fcontains "$STATE/200.env" "WILDWACHT_PORT=8786"
assert_fcontains "$STATE/200.env" "WILDWACHT_AI_ENABLED=1"
assert_fcontains "$STATE/200.env" "WILDWACHT_COUNTRY=DEU"
assert_fcontains "$STATE/200.setup-env" "AI_ENABLED=1"

t "update resolves by hostname"
reset_state
seed_installed 204 8787 1 DEU
run --update
assert_exit 0
assert_calls 1 "pct exec 204 -- env PORT=8787"
assert_fcontains "$STATE/204.env" "WILDWACHT_PORT=8787"

t "update with explicit new port and --no-ai"
reset_state
seed_installed 204 8787 1 DEU
run --update --id 204 --port 9100 --no-ai
assert_exit 0
assert_calls 1 "pct exec 204 -- env PORT=9100"
assert_fcontains "$STATE/204.env" "WILDWACHT_PORT=9100"
assert_fcontains "$STATE/204.env" "WILDWACHT_AI_ENABLED=0"
assert_fcontains "$STATE/204.env" "WILDWACHT_AI_BACKEND=none"

t "auth options activate basic auth"
reset_state
run --non-interactive --id 204 --auth-user admin --auth-password geheim123
assert_exit 0
assert_out "HTTP Basic aktiv (Benutzer: admin)"
assert_fcontains "$STATE/pushed/setup-inner.sh" "WILDWACHT_AUTH_USER"
assert_fcontains "$STATE/204.env" "WILDWACHT_AUTH_USER=admin"
assert_fcontains "$STATE/204.env" "WILDWACHT_AUTH_PASSWORD=geheim123"
assert_calls 1 "AUTH_USER=admin"
assert_calls 1 "AUTH_PASSWORD=geheim123"

t "auth option validation requires both values"
reset_state
run --non-interactive --id 204 --auth-user admin
assert_nonzero
assert_out "gemeinsam angeben"
run --non-interactive --id 204 --auth-user "bad user" --auth-password geheim123
assert_nonzero
assert_out "Ungültiger Auth-Benutzer"
run --non-interactive --id 204 --auth-user admin --auth-password "mit leer"
assert_nonzero
assert_out "Ungültiges Auth-Passwort"

t "update preserves auth and --no-auth clears it"
reset_state
seed_installed 204 8786 1 DEU
printf 'WILDWACHT_AUTH_USER=admin\nWILDWACHT_AUTH_PASSWORD=geheim123\n' >> "$STATE/204.env"
run --update --id 204 --non-interactive
assert_exit 0
assert_out "HTTP Basic aktiv (Benutzer: admin)"
assert_fcontains "$STATE/204.env" "WILDWACHT_AUTH_USER=admin"
assert_fcontains "$STATE/204.env" "WILDWACHT_AUTH_PASSWORD=geheim123"
run --update --id 204 --non-interactive --no-auth
assert_exit 0
assert_out "kein Login"
assert_fcontains "$STATE/204.env" "WILDWACHT_AUTH_USER="
assert_fcontains "$STATE/204.env" "WILDWACHT_AUTH_PASSWORD="

t "status running"
reset_state
seed_installed 200 8786 1 DEU
run --status
assert_exit 0
assert_out "Container:  200 (wildwacht) – running"
assert_out "Service:    wildwacht läuft"
assert_out "Python 3.11.2 · ONNX Runtime 1.32.0 · KI 1"
assert_out "Web-UI:     http://10.120.5.201:8786  (HTTP 200)"

t "status stopped"
reset_state
seed_ct 200 wildwacht stopped
run --status
assert_exit 0
assert_out "ist nicht gestartet"
assert_no_calls "systemctl"

t "uninstall needs confirmation"
reset_state
seed_installed 200 8786 1 DEU
run --uninstall --id 200
assert_nonzero
assert_out "Keine Bestätigung"
assert_no_calls "pct destroy"

t "uninstall --yes deletes"
reset_state
seed_installed 200 8786 1 DEU
run --uninstall --id 200 --yes
assert_exit 0
assert_out "gelöscht"
assert_calls 1 "pct stop 200"
assert_calls 1 "pct destroy 200 --purge"

t "DNS fallback"
reset_state
touch "$STATE/dns-broken"
run --non-interactive
assert_exit 0
assert_out "DNS-Fallback aktiv"
assert_calls 1 "resolv.conf"

t "setup failure shows error chain"
reset_state
touch "$STATE/setup_fail"
run --non-interactive
assert_nonzero
assert_out "FEHLER"
assert_out "Phase     : App-Installation"
assert_out "setup-inner.sh fehlgeschlagen"

t "create failure shows error chain"
reset_state
touch "$STATE/create_fail"
run --non-interactive
assert_nonzero
assert_out "pct create"
assert_out "Phase     : Container-Erstellung"

t "health failure detected"
reset_state
touch "$STATE/health_fail"
run --non-interactive
assert_nonzero
assert_out "Web-UI/API antwortet nicht"

t "inactive service detected"
reset_state
touch "$STATE/service_inactive"
run --non-interactive
assert_nonzero
assert_out "Service wildwacht läuft nicht."

t "non-interactive does not prompt"
reset_state
run --non-interactive
assert_exit 0
assert_no_out "Einstellungen (Enter = Standardwert)"

t "host not reachable only warns"
reset_state
touch "$STATE/host_curl_fail"
run --non-interactive
assert_exit 0
assert_out "Im Container OK, aber vom Proxmox-Host nicht erreichbar"

t "no-ai install skips AI branch hint in script"
reset_state
run --non-interactive --no-ai
assert_exit 0
assert_out "deaktiviert (--no-ai)"
assert_fcontains "$STATE/pushed/setup-inner.sh" "KI übersprungen (--no-ai)"
assert_fcontains "$STATE/pushed/setup-inner.sh" 'if [[ "$AI_ENABLED" == "1" ]]'
assert_fcontains "$STATE/200.env" "WILDWACHT_AI_ENABLED=0"
assert_fcontains "$STATE/200.env" "WILDWACHT_AI_BACKEND=none"

echo
echo "════════════════════════════════════════════════════════════"
if (( FAIL == 0 )); then
  echo "✅ Harness: ${PASS}/${PASS} Checks grün"
  exit 0
else
  echo "❌ Harness: ${PASS} grün, ${FAIL} rot"
  exit 1
fi
