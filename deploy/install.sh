#!/usr/bin/env bash
# Katya server installer for Ubuntu 22.04/24.04 (Oracle Cloud Always Free).
# Usage: sudo bash install.sh <public-ip>.sslip.io
# Files server.py, .env and requirements-server.txt must be next to this script.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root: sudo bash install.sh <public-ip>.sslip.io"
  exit 1
fi

DOMAIN="${1:-}"
if [ -z "$DOMAIN" ]; then
  echo "Usage: sudo bash install.sh <public-ip>.sslip.io"
  exit 1
fi

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
for f in server.py .env requirements-server.txt; do
  if [ ! -f "$SRC_DIR/$f" ]; then
    echo "Missing $f next to install.sh"
    exit 1
  fi
done

export DEBIAN_FRONTEND=noninteractive

# 1 GB swap (helps on 1 GB RAM Always Free instances)
if ! swapon --show 2>/dev/null | grep -q .; then
  fallocate -l 1G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=1024
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

apt-get update
apt-get install -y python3 python3-venv python3-pip curl gnupg \
  debian-keyring debian-archive-keyring apt-transport-https iptables-persistent

# Caddy from the official repository (automatic HTTPS)
if ! command -v caddy >/dev/null 2>&1; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
    | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
    > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update
  apt-get install -y caddy
fi

id -u katya >/dev/null 2>&1 || \
  useradd --system --user-group --home /opt/katya --shell /usr/sbin/nologin katya

mkdir -p /opt/katya
install -o katya -g katya -m 640 "$SRC_DIR/server.py" /opt/katya/server.py
install -o katya -g katya -m 600 "$SRC_DIR/.env" /opt/katya/.env
install -o katya -g katya -m 644 "$SRC_DIR/requirements-server.txt" /opt/katya/requirements-server.txt

python3 -m venv /opt/katya/venv
/opt/katya/venv/bin/pip install --upgrade pip
/opt/katya/venv/bin/pip install -r /opt/katya/requirements-server.txt
chown -R katya:katya /opt/katya

install -o root -g root -m 644 "$SRC_DIR/katya.service" /etc/systemd/system/katya.service
systemctl daemon-reload
systemctl enable --now katya

cat > /etc/caddy/Caddyfile <<EOF
$DOMAIN {
    encode gzip
    reverse_proxy 127.0.0.1:8000
}
EOF

systemctl enable caddy
systemctl restart caddy

# Open 80/443 in the OS firewall (VCN Security List is configured separately)
iptables -I INPUT -p tcp --dport 80 -j ACCEPT || true
iptables -I INPUT -p tcp --dport 443 -j ACCEPT || true
netfilter-persistent save || true

sleep 3
systemctl --no-pager --full status katya | head -n 12 || true
systemctl --no-pager --full status caddy | head -n 12 || true

echo
echo "Done. Test:"
echo "  curl http://127.0.0.1:8000/"
echo "  curl https://$DOMAIN/"
