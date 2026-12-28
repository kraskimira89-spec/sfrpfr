#!/usr/bin/env bash
# Один раз: перенос живого WP из /var/www/taxi-doroga-dobra → /var/www/proverkastaza.
# Статика из старого proverkastaza (PDF, /app/) накладывается поверх, wp-content не затираем.
# Apache proverkastaza.ru*: DocumentRoot → /var/www/proverkastaza.
set -euo pipefail

TAXI="/var/www/taxi-doroga-dobra"
TARGET="/var/www/proverkastaza"
STAMP="$(date +%Y%m%d-%H%M%S)"
OVERLAY="/var/www/proverkastaza.overlay.${STAMP}"

if [[ ! -f "${TAXI}/wp-config.php" ]]; then
  echo "FAIL: нет WP в ${TAXI}" >&2
  exit 1
fi

if [[ -f "${TARGET}/wp-config.php" && -d "${TARGET}/wp-admin" ]]; then
  echo "OK already: WP в ${TARGET}"
  exit 0
fi

echo "==> overlay ${TARGET} → ${OVERLAY}"
if [[ -d "${TARGET}" ]]; then
  mv "${TARGET}" "${OVERLAY}"
fi

echo "==> move ${TAXI} → ${TARGET}"
mv "${TAXI}" "${TARGET}"

if [[ -d "${OVERLAY}" ]]; then
  echo "==> merge static from overlay (без wp-content)"
  rsync -a "${OVERLAY}/" "${TARGET}/" --exclude 'wp-content/' --exclude 'wp-content'
fi

chown -R www-data:www-data "${TARGET}"

echo "==> Apache DocumentRoot"
for f in /etc/apache2/sites-enabled/proverkastaza.ru.conf \
  /etc/apache2/sites-enabled/proverkastaza.ru-le-ssl.conf; do
  if [[ -f "$f" ]]; then
    sed -i 's|/var/www/taxi-doroga-dobra|/var/www/proverkastaza|g' "$f"
    sed -i 's|taxi-doroga-dobra|proverkastaza|g' "$f" || true
  fi
done

apache2ctl configtest
systemctl reload apache2

echo "==> smoke"
curl -fsS -o /dev/null -w "home=%{http_code}\n" https://proverkastaza.ru/ || true
curl -fsS -o /dev/null -w "app=%{http_code}\n" https://proverkastaza.ru/app/ || true

echo "OK migrated. overlay backup: ${OVERLAY}"