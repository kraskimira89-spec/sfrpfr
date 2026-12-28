#!/usr/bin/env bash
# Отключить полные Apache vhosts taxi-doroga-dobra.*; оставить только 301 → proverkastaza.ru.
#   sudo bash /opt/sfrfr/scripts/vps_disable_taxi_apache_redirect_only.sh
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/sfrfr}"

install -m 644 "$APP_DIR/docs/apache-vhost-redirect-taxi-legacy.conf" \
  /etc/apache2/sites-available/redirect-taxi-legacy.conf
install -m 644 "$APP_DIR/docs/apache-vhost-redirect-taxi-legacy-le-ssl.conf" \
  /etc/apache2/sites-available/redirect-taxi-legacy-le-ssl.conf

a2enmod rewrite ssl >/dev/null
a2ensite redirect-taxi-legacy.conf redirect-taxi-legacy-le-ssl.conf >/dev/null

for f in \
  taxi-doroga-dobra.ru.conf \
  taxi-doroga-dobra.ru-le-ssl.conf \
  api.taxi-doroga-dobra.ru.conf \
  api.taxi-doroga-dobra.ru-le-ssl.conf \
  cabinet.taxi-doroga-dobra.ru.conf \
  cabinet.taxi-doroga-dobra.ru-le-ssl.conf \
  admin.taxi-doroga-dobra.ru.conf \
  admin.taxi-doroga-dobra.ru-le-ssl.conf; do
  a2dissite "$f" 2>/dev/null || true
done

apache2ctl configtest
systemctl reload apache2

echo "==> smoke (ожидаем 301 Location на proverkastaza*)"
check() {
  local url="$1"
  local want="$2"
  local loc
  loc="$(curl -sSI --max-time 15 "$url" | awk -F': ' '/^[Ll]ocation:/ {print $2}' | tr -d '\r')"
  if [[ "$loc" == "$want"* ]] || [[ "$loc" == "$want" ]]; then
    echo "  OK  $url → $loc"
  else
    echo "  WARN $url → $loc (ожидали $want)"
  fi
}

check "https://taxi-doroga-dobra.ru/" "https://proverkastaza.ru/"
check "https://api.taxi-doroga-dobra.ru/health" "https://api.proverkastaza.ru/"
check "http://taxi-doroga-dobra.ru/" "https://proverkastaza.ru/"

echo "OK: taxi vhosts — только редиректы"