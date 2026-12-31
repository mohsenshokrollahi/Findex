#!/usr/bin/env bash
# Creates Findex's internal certificates: one key per service, readable by that service only. The authority's own key
# never enters a container.   certs.sh HOST [IP]        (called by install.sh and `findex renew-certs`)
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
umask 077
HOST="${1:?host name or IP address}"; IP="${2:-}"
T="$PRIVATE/tls"
CA="$KEYS/ca"
mkdir -p "$T" "$CA"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT

if [ ! -f "$CA/ca.key" ]; then
  cat > "$WORK/ca.cnf" <<C
[req]
distinguished_name = dn
x509_extensions = v3
prompt = no
[dn]
CN = Findex internal CA $(openssl rand -hex 4)
[v3]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
C
  openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 3650 -config "$WORK/ca.cnf" -keyout "$CA/ca.key" -out "$CA/ca.crt" 2>/dev/null
fi

is_ip() { [[ "$1" =~ ^[0-9]+(\.[0-9]+){3}$ || "$1" == *:* ]]; }

issue() {  # issue NAME UID:GID SUBJECT_ALT_NAMES
  local d="$T/$1"
  mkdir -p "$d"
  openssl req -newkey rsa:2048 -nodes -sha256 -subj "/CN=$1" -keyout "$WORK/$1.key" -out "$WORK/$1.csr" 2>/dev/null
  printf 'basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=%s\n' "$3" > "$WORK/$1.ext"
  openssl x509 -req -sha256 -in "$WORK/$1.csr" -CA "$CA/ca.crt" -CAkey "$CA/ca.key" -set_serial "0x$(openssl rand -hex 16)" -days 820 \
    -extfile "$WORK/$1.ext" -out "$WORK/$1.crt" 2>/dev/null
  cp "$WORK/$1.crt" "$d/tls.crt"; cp "$WORK/$1.key" "$d/tls.key"; cp "$CA/ca.crt" "$d/ca.crt"
  [ "$1" != proxy ] || cp "$CA/ca.crt" "$d/trust.crt"  # what `findex status` trusts
  chmod 500 "$d"; chmod 400 "$d"/*
  chown -R "$2" "$d"
}

for s in "$T"/*/; do [ ! -d "$s" ] || chmod -R u+w "$s"; done
issue postgres 70:70 DNS:postgres
issue qdrant 1000:1000 DNS:qdrant
issue rabbitmq 100:101 DNS:rabbitmq
issue valkey 999:1000 DNS:valkey,IP:127.0.0.1
if [ ! -f "$PRIVATE/own-certificate" ]; then
  if is_ip "$HOST"; then SAN="IP:$HOST"; else SAN="DNS:$HOST"; fi
  if [ -n "$IP" ] && [ "$IP" != "$HOST" ]; then SAN="$SAN,IP:$IP"; fi
  issue proxy 65532:65532 "$SAN,DNS:localhost,IP:127.0.0.1"
fi
mkdir -p "$T/ca"; cp "$CA/ca.crt" "$T/ca/ca.crt"
chmod 755 "$T/ca"; chmod 444 "$T/ca/ca.crt"
