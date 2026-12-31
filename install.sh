#!/usr/bin/env bash
# Installs or updates Findex on an Ubuntu server.
#
#   sudo ./install.sh                                      asks nothing; uses the server's IP address
#   sudo ./install.sh --host findex.example.com            the name people type in the browser
#
# Options:
#   --host NAME        host name or IP address people use (default: this server's IP address)
#   --documents DIR    folder with the documents (default: /srv/findex/documents)
#   --port NUMBER      HTTPS port (default: 443)
#   --cert FILE --key FILE   your organisation's certificate (with its chain) and key, instead of a self-made one
#   --yes              don't stop for warnings
#
# Running it again from a newer package updates Findex and keeps all data and settings.
set -euo pipefail
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$SRC/scripts/lib/common.sh"
umask 022

HOST='' DOCS='' PORT='' CERT='' KEY='' YES=''
while [ $# -gt 0 ]; do
  case "$1" in
    --host) HOST="${2:?}"; shift 2 ;;
    --documents) DOCS="${2:?}"; shift 2 ;;
    --port) PORT="${2:?}"; shift 2 ;;
    --cert) CERT="$(realpath "${2:?}")"; shift 2 ;;
    --key) KEY="$(realpath "${2:?}")"; shift 2 ;;
    --yes) YES=1; shift ;;
    -h|--help) sed -n '2,/^set /p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option $1 (see --help)" ;;
  esac
done
need_root
# "new" until the first accounts exist, so an installation that stopped halfway can simply be run again
NEW=1; [ ! -f "$PRIVATE/bootstrapped" ] || NEW=
problem() { warn "$*"; [ -n "$YES" ] || ask "  Continue anyway?" || die "nothing was changed"; }

# ---------------------------------------------------------------------------------------------------------------------
step "1/8  Checking this server"
. /etc/os-release
if [ "${ID:-}" != ubuntu ]; then problem "this is ${PRETTY_NAME:-not Ubuntu}; Findex is made for Ubuntu 22.04 or newer"; else ok "$PRETTY_NAME"; fi
case "$(uname -m)" in
  x86_64) TEI=ghcr.io/huggingface/text-embeddings-inference:cpu-1.9@sha256:2538ea1c9640d3763b15af668039d24172d063b42337b0c27796fc2be180c78d ;;
  aarch64) TEI=ghcr.io/huggingface/text-embeddings-inference:cpu-arm64-1.9@sha256:798cd7615e060a72ccbdf19aa0ada52289c6a0147490195bafaece6ce04d70f1 ;;
  *) die "Findex needs a 64-bit Intel, AMD or ARM processor" ;;
esac
MEM=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
if [ "$MEM" -lt 5500 ]; then problem "the server has $MEM MB of memory; Findex needs 6 GB, and 8 GB or more is better"; else ok "$MEM MB of memory"; fi
mkdir -p "$HOME_DIR"
FREE=$(df -Pm "$HOME_DIR" | awk 'NR==2 {print $4}')
if [ "$FREE" -lt 20000 ]; then problem "only $FREE MB of disk space is free; Findex needs 20 GB plus room for models and documents"; else ok "$((FREE / 1024)) GB of free disk space"; fi

[[ -z "$HOST" || "$HOST" =~ ^[A-Za-z0-9.:-]+$ ]] || die "--host is not a valid name or address"
[[ -z "$PORT" || ( "$PORT" =~ ^[0-9]{1,5}$ && "$PORT" -le 65535 ) ]] || die "--port is not a valid number"
[[ -z "$DOCS" || "$DOCS" =~ ^/[^:\"\$\`]*$ ]] || die "--documents must be a full path without special characters"
{ [ -z "$CERT" ] && [ -z "$KEY" ]; } || { [ -f "$CERT" ] && [ -f "$KEY" ]; } || die "give both --cert and --key"
IP="$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')"
[ -n "$IP" ] || IP="$(hostname -I | awk '{print $1}')"
if [ -n "$NEW" ]; then
  HOST="${HOST:-$(env_get FINDEX_HOST)}"; HOST="${HOST:-$IP}"
  [ -n "$HOST" ] || die "could not find this server's address; use --host"
  if [ ! -f "$ENV_FILE" ] && [ -n "$(ss -Hltn "sport = :${PORT:-443}")" ]; then die "port ${PORT:-443} is already used by another program; stop it or choose --port"; fi
fi

# ---------------------------------------------------------------------------------------------------------------------
step "2/8  Docker"
PKGS=()
for p in curl openssl gnupg; do command -v "${p/gnupg/gpg}" >/dev/null || PKGS+=("$p"); done
command -v docker >/dev/null || PKGS+=(docker.io)
if ! docker compose version >/dev/null 2>&1; then PKGS+=(docker-compose-v2); fi
if ! docker buildx version >/dev/null 2>&1; then PKGS+=(docker-buildx); fi
if [ "${#PKGS[@]}" -gt 0 ]; then
  printf '  Installing %s\n' "${PKGS[*]}"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq "${PKGS[@]}" >/dev/null
fi
systemctl enable --now docker >/dev/null 2>&1 || true
docker info >/dev/null 2>&1 || die "Docker is installed but not running"
docker compose version >/dev/null 2>&1 || die "the Docker Compose plugin is missing"
ok "$(docker --version)"

# ---------------------------------------------------------------------------------------------------------------------
step "3/8  Copying the program to $HOME_DIR"
if [ -z "$NEW" ]; then
  printf '  Updating from version %s to %s. Making a backup of the data first (without models).\n' "$(cat "$HOME_DIR/VERSION" 2>/dev/null || echo unknown)" "$(cat "$SRC/VERSION")"
  FINDEX_HOME="$HOME_DIR" "$HOME_DIR/scripts/findex" backup --without-models || die "the backup failed, so nothing was updated"
fi
if [ "$SRC" != "$HOME_DIR" ]; then
  # clear old program files first, so that files removed in a newer version don't stay behind
  rm -rf "${HOME_DIR:?}/src" "$HOME_DIR/web" "$HOME_DIR/alembic" "$HOME_DIR/scripts" "$HOME_DIR/docs"
  tar -C "$SRC" --exclude=./deploy/.env --exclude=./deploy/private --exclude=./deploy/models --exclude=./dist --exclude=./.venv \
    --exclude=./web/node_modules --exclude=./web/.next -cf - . | tar -C "$HOME_DIR" --no-same-owner -xf -
fi
chown -R root:root "$HOME_DIR"/{src,web,alembic,scripts,docs,install.sh,VERSION}
chmod 755 "$HOME_DIR" "$HOME_DIR/install.sh" "$HOME_DIR"/scripts/{findex,certs.sh}
ln -sf "$HOME_DIR/scripts/findex" "${FINDEX_BIN:-/usr/local/bin}/findex"
ok "version $(cat "$HOME_DIR/VERSION")"

# ---------------------------------------------------------------------------------------------------------------------
step "4/8  Passwords and keys"
mkdir -p "$PRIVATE" "$KEYS"
chmod 700 "$PRIVATE" "$KEYS"
( umask 077; [ -f "$ENV_FILE" ] || printf '# Findex settings. Private: contains passwords.\n' > "$ENV_FILE" )
for n in POSTGRES_PASSWORD ES_APP_DB_PASSWORD ES_MAINTENANCE_DB_PASSWORD VALKEY_PASSWORD QDRANT_API_KEY RABBITMQ_PASSWORD GRAFANA_PASSWORD; do
  env_default "$n" "$(openssl rand -hex 24)"
done
OLD_HOST="$(env_get FINDEX_HOST)"
if [ -n "$HOST" ]; then env_set FINDEX_HOST "$HOST"; else HOST="$OLD_HOST"; fi
if [ -n "$PORT" ]; then env_set FINDEX_HTTPS_PORT "$PORT"; fi
if [ -n "$DOCS" ]; then env_set FINDEX_DOCUMENTS "$DOCS"; fi
env_default FINDEX_DOCUMENTS /srv/findex/documents
[ "$(env_get FINDEX_GPU)" = true ] || env_set FINDEX_TEI_IMAGE "$TEI"
env_set FINDEX_VERSION "$(cat "$HOME_DIR/VERSION")"
if [ ! -f "$PRIVATE/kek.key" ]; then ( umask 077; openssl rand -out "$PRIVATE/kek.key" 32 ); fi
chown 10001:10001 "$PRIVATE/kek.key"; chmod 400 "$PRIVATE/kek.key"
if [ ! -f "$KEYS/backup.key" ]; then ( umask 077; openssl rand -hex 32 > "$KEYS/backup.key" ); fi
rm -f "$PRIVATE/valkey.conf"
( umask 077; cat > "$PRIVATE/valkey.conf" <<C
port 0
tls-port 6379
tls-cert-file /certs/tls.crt
tls-key-file /certs/tls.key
tls-ca-cert-file /certs/ca.crt
tls-protocols "TLSv1.2 TLSv1.3"
tls-auth-clients no
maxmemory 64mb
maxmemory-policy noeviction
requirepass $(env_get VALKEY_PASSWORD)
C
)
chown 999:1000 "$PRIVATE/valkey.conf"; chmod 400 "$PRIVATE/valkey.conf"
D="$(env_get FINDEX_DOCUMENTS)"
[ -d "$D" ] || install -d -m 755 "$D"
ok "stored in $ENV_FILE, readable by root only"

# ---------------------------------------------------------------------------------------------------------------------
step "5/8  Certificates"
if [ -n "$CERT" ]; then
  [ "$(openssl x509 -in "$CERT" -noout -pubkey)" = "$(openssl pkey -in "$KEY" -pubout)" ] || die "the certificate and the key don't belong together"
  openssl x509 -in "$CERT" -noout -checkend 86400 >/dev/null || die "the certificate has expired"
  rm -rf "$PRIVATE/tls/proxy"; mkdir -p "$PRIVATE/tls/proxy"
  cp "$CERT" "$PRIVATE/tls/proxy/tls.crt"; cp "$KEY" "$PRIVATE/tls/proxy/tls.key"
  cat "$CERT" /etc/ssl/certs/ca-certificates.crt > "$PRIVATE/tls/proxy/trust.crt"
  chmod 500 "$PRIVATE/tls/proxy"; chmod 400 "$PRIVATE/tls/proxy"/*; chown -R 65532:65532 "$PRIVATE/tls/proxy"
  touch "$PRIVATE/own-certificate"
fi
if [ ! -f "$PRIVATE/tls/ca/ca.crt" ] || [ "$HOST" != "$OLD_HOST" ]; then "$HOME_DIR/scripts/certs.sh" "$HOST" "$IP"; fi
if [ -n "$CERT" ] || [ "$HOST" != "$OLD_HOST" ]; then RECREATE=1; else RECREATE=; fi
ok "one certificate for each service"

# ---------------------------------------------------------------------------------------------------------------------
step "6/8  Model that finds matching text (about 270 MB)"
M="$DEPLOY/models/embedding"
if [ "$(env_get FINDEX_GPU)" = true ]; then ok "using your own model in $M"; else
  BASE=https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a
  while read -r sum file; do
    if ! echo "$sum  $M/$file" | sha256sum -c --status 2>/dev/null; then
      mkdir -p "$(dirname "$M/$file")"
      curl -fsSL --retry 5 --retry-delay 3 -o "$M/$file.part" "$BASE/$file" || die "could not download the model; check the internet connection and run this again"
      echo "$sum  $M/$file.part" | sha256sum -c --status || die "the downloaded file $file is damaged; run this again"
      mv "$M/$file.part" "$M/$file"
    fi
  done < "$HOME_DIR/deploy/embedding-model.sha256"
  chmod -R a+rX "$DEPLOY/models"
  ok "downloaded and checked"
fi

# ---------------------------------------------------------------------------------------------------------------------
step "7/8  Building and downloading (5 to 15 minutes the first time)"
V="$(env_get FINDEX_VERSION)"
docker build -q -f "$DEPLOY/Dockerfile.app" -t "findex/app:$V" "$HOME_DIR" >/dev/null || die "building the application failed"
ok "application"
docker build -q -f "$DEPLOY/Dockerfile.web" -t "findex/web:$V" "$HOME_DIR" >/dev/null || die "building the web page failed"
ok "web page"
mapfile -t SERVICES < <(dc config --services | grep -vxE 'api|worker|scheduler|extractor|web|migrate|bootstrap')
dc pull -q "${SERVICES[@]}" || die "downloading the services failed"
ok "services"

# ---------------------------------------------------------------------------------------------------------------------
step "8/8  Starting"
[ -n "$NEW" ] || dc stop proxy api worker scheduler >/dev/null 2>&1 || true
dc run --rm -T migrate </dev/null || die "preparing the database failed"
ok "database"
if [ ! -f "$PRIVATE/bootstrapped" ]; then
  # the first passwords exist only here and in the one-time file below
  ADMIN_PW="$(openssl rand -hex 12)"; SEC_PW="$(openssl rand -hex 12)"
  ES_BOOTSTRAP_ADMIN_PASSWORD="$ADMIN_PW" ES_BOOTSTRAP_SECURITY_PASSWORD="$SEC_PW" dc run --rm -T bootstrap </dev/null || die "creating the first accounts failed"
  ( umask 077; cat > /root/findex-first-passwords.txt <<C
Findex: $(url)
Administrator:  admin     $ADMIN_PW
Data security:  security  $SEC_PW
Backup password (store it somewhere else, too):  $(cat "$KEYS/backup.key")
Delete this file after you have stored these: sudo rm /root/findex-first-passwords.txt
C
  )
  touch "$PRIVATE/bootstrapped"
else
  dc run --rm -T bootstrap </dev/null || die "registering the models failed"
fi
if [ -n "$RECREATE" ]; then dc up -d --force-recreate; fi
start_all 300
ok "Findex is running"

printf '\n%sFindex is ready:%s %s\n' "$G$B" "$N" "$(url)"
if [ -f /root/findex-first-passwords.txt ]; then
  cat <<C

  First sign-in names and passwords:   sudo cat /root/findex-first-passwords.txt
  Each of the two accounts sets up an authenticator app at its first sign-in.

  Next steps
    1. Sign in as admin and upload an answer model (Models page).
    2. Copy documents to $(env_get FINDEX_DOCUMENTS) and add them (Data sources page).
    3. Sign in as security and share them with a group (Access page).
C
fi
if [ ! -f "$PRIVATE/own-certificate" ]; then
  printf '\n  Browsers show a warning until %s is installed on your computers.\n' "$KEYS/ca/ca.crt"
fi
printf '  Everyday commands:  sudo findex help\n'
