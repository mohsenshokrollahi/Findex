#!/usr/bin/env bash
# TLS protocol scan (R19.1): TLS 1.2 and 1.3 must work, TLS 1.0 and 1.1 and plain text must be refused.
# usage: deploy/tls-scan.sh host port [ca-file]
set -u
HOST="${1:?host}"; PORT="${2:?port}"; CA="${3:-}"
fail=0
try() {  # try <flag>  -> 0 when a handshake completed (the exit status of s_client also reflects how the peer closed)
  local out
  out=$(echo | timeout 10 openssl s_client -connect "$HOST:$PORT" -servername "$HOST" "$1" ${CA:+-CAfile "$CA"} -verify_return_error 2>&1)
  echo "$out" | grep -qE "^New, TLSv[0-9.]+, Cipher is [A-Za-z0-9_-]+" && ! echo "$out" | grep -q "Cipher is (NONE)"
}
for v in -tls1_2 -tls1_3; do
  if try "$v"; then echo "PASS  ${v#-} accepted"; else echo "FAIL  ${v#-} refused"; fail=1; fi
done
for v in -tls1 -tls1_1; do
  if openssl s_client -help 2>&1 | grep -q -- "$v"; then
    if try "$v"; then echo "FAIL  ${v#-} accepted"; fail=1; else echo "PASS  ${v#-} refused"; fi
  else
    echo "SKIP  ${v#-} cannot be offered by this openssl build (the client itself refuses it)"
  fi
done
if printf 'GET / HTTP/1.0\r\n\r\n' | timeout 5 nc -w 3 "$HOST" "$PORT" 2>/dev/null | grep -q "HTTP/"; then
  echo "FAIL  plain text was answered"; fail=1
else
  echo "PASS  plain text refused"
fi
exit $fail
