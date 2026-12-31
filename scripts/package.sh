#!/usr/bin/env bash
# Packs Findex into one file to copy to a server:  scripts/package.sh   ->  dist/findex-<version>.tar.gz
# Only the listed program files go in: no passwords, keys, certificates, documents, models or caches.
set -euo pipefail
cd "$(dirname "$0")/.."
V="$(cat VERSION)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
D="$WORK/findex-$V"
mkdir -p "$D" dist
export COPYFILE_DISABLE=1  # no macOS extras
tar -cf - --exclude .DS_Store --exclude __pycache__ --exclude '*.pyc' --exclude node_modules --exclude .next --exclude tsconfig.tsbuildinfo \
  --exclude deploy/.env --exclude deploy/private --exclude deploy/models \
  README.md VERSION install.sh pyproject.toml uv.lock alembic.ini alembic src web deploy scripts docs tests .dockerignore .gitignore .github | tar -xf - -C "$D"
if find "$D" \( -name '.env' -o -name '*.key' -o -name '*.pem' -o -name '*.crt' -o -name '*.p12' \) | grep .; then
  echo "Stopped: the files above look like secrets." >&2; exit 1
fi
if grep -rIlE -e '-----BEGIN [A-Z ]*PRIVATE KEY-----' "$D"; then echo "Stopped: a private key is in the files above." >&2; exit 1; fi
chmod 755 "$D/install.sh" "$D"/scripts/{findex,certs.sh,package.sh}
OPTS=(); if [[ "$(tar --version)" == *bsdtar* ]]; then OPTS=(--no-xattrs --no-mac-metadata --uid 0 --gid 0 --uname root --gname root); else OPTS=(--owner=0 --group=0); fi
tar "${OPTS[@]}" -czf "dist/findex-$V.tar.gz" -C "$WORK" "findex-$V"
(cd dist && if command -v sha256sum >/dev/null; then sha256sum "findex-$V.tar.gz"; else shasum -a 256 "findex-$V.tar.gz"; fi > "findex-$V.tar.gz.sha256")
echo "Created dist/findex-$V.tar.gz ($(du -h "dist/findex-$V.tar.gz" | cut -f1 | tr -d ' '))"
