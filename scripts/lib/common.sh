# Shared by install.sh and the findex command. Source it; don't run it.
# shellcheck shell=bash
HOME_DIR="${FINDEX_HOME:-/opt/findex}"
DEPLOY="$HOME_DIR/deploy"
ENV_FILE="$DEPLOY/.env"
PRIVATE="$DEPLOY/private"
# shellcheck disable=SC2034  # used by the scripts that source this file
KEYS="${FINDEX_KEYS:-/etc/findex}"

if [ -t 1 ]; then B=$'\e[1m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; N=$'\e[0m'; else B=; G=; Y=; R=; N=; fi
step() { printf '\n%s%s%s\n' "$B" "$*" "$N"; }
ok() { printf '  %sOK%s  %s\n' "$G" "$N" "$*"; }
warn() { printf '  %sNote%s  %s\n' "$Y" "$N" "$*"; }
die() { printf '\n%sStopped:%s %s\n' "$R" "$N" "$*" >&2; exit 1; }

need_root() { [ "$(id -u)" = 0 ] || die "run this with sudo"; }
ask() {  # ask "question": yes only for y or yes
  local a
  read -r -p "$1 [y/N] " a </dev/tty || return 1
  [[ "$a" =~ ^([yY]|[yY][eE][sS])$ ]]
}

env_get() { [ -f "$ENV_FILE" ] && sed -n "s/^$1=//p" "$ENV_FILE" | tail -1 || true; }
env_set() {  # env_set NAME VALUE: replace or add one line, keeping the file private
  local tmp
  tmp="$(mktemp "$DEPLOY/.env.XXXXXX")"
  { [ ! -f "$ENV_FILE" ] || grep -v "^$1=" "$ENV_FILE" || true; printf '%s=%s\n' "$1" "$2"; } > "$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$ENV_FILE"
}
env_default() { grep -q "^$1=" "$ENV_FILE" 2>/dev/null || env_set "$1" "$2"; }

dc() {
  local files=(-f "$DEPLOY/compose.yml" -f "$DEPLOY/compose.extras.yml") profiles
  if [ "$(env_get FINDEX_GPU)" = true ]; then files+=(-f "$DEPLOY/compose.gpu.yml"); fi
  profiles="$(env_get FINDEX_PROFILES)"
  COMPOSE_PROFILES="$profiles" docker compose --project-directory "$DEPLOY" --env-file "$ENV_FILE" "${files[@]}" "$@"
}

url() {
  local port; port="$(env_get FINDEX_HTTPS_PORT)"
  printf 'https://%s%s/' "$(env_get FINDEX_HOST)" "$([ "${port:-443}" = 443 ] || printf ':%s' "$port")"
}

ready() {  # asks the running app, through the proxy, whether every part works
  local port; port="$(env_get FINDEX_HTTPS_PORT)"; port="${port:-443}"
  curl -fsS -o /dev/null --max-time 10 --noproxy '*' --cacert "$PRIVATE/tls/proxy/trust.crt" \
    --resolve "$(env_get FINDEX_HOST):$port:127.0.0.1" "https://$(env_get FINDEX_HOST):$port/ready" 2>/dev/null
}

wait_ready() {  # wait_ready SECONDS
  local end=$((SECONDS + $1))
  until ready; do [ "$SECONDS" -lt "$end" ] || return 1; sleep 3; done
}

start_all() {
  dc up -d --remove-orphans
  wait_ready "${1:-300}" || { dc ps; die "Findex did not become ready. See what went wrong with: sudo findex logs"; }
}
