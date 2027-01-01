#!/usr/bin/env bash
# Creates a private lab CA, a server cert for the Pi and a client cert for Prometheus.
# Usage: ./scripts/gen-certs.sh <pi-lan-ip> [dns-name]
# Output: ./certs/ (gitignored). Never commit the .key files.
set -euo pipefail

PI_IP="${1:?usage: $0 <pi-lan-ip> [dns-name]}"
DNS_NAME="${2:-sensehat-exporter}"
OUT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/certs"

mkdir -p "$OUT"
chmod 700 "$OUT"
cd "$OUT"
umask 077

EC=(-newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes)

openssl req -x509 "${EC[@]}" -days 825 -subj "/CN=sensehat-lab-ca" \
  -keyout ca.key -out ca.crt \
  -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,keyCertSign,cRLSign"

openssl req "${EC[@]}" -subj "/CN=${DNS_NAME}" -keyout server.key -out server.csr
cat > server.ext <<EOF
basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
subjectAltName=DNS:${DNS_NAME},IP:${PI_IP}
EOF
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -days 397 -extfile server.ext -out server.crt

openssl req "${EC[@]}" -subj "/CN=prometheus-scraper" -keyout client.key -out client.csr
printf 'basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth\n' > client.ext
openssl x509 -req -in client.csr -CA ca.crt -CAkey ca.key -CAserial ca.srl \
  -days 397 -extfile client.ext -out client.crt

rm -f server.csr client.csr server.ext client.ext
chmod 644 ca.crt server.crt client.crt

echo "Done in $OUT:"
echo "  Pi:         ca.crt server.crt server.key"
echo "  Kubernetes: ca.crt client.crt client.key (Secret sensehat-scrape-tls)"
echo "  Keep ca.key offline."
