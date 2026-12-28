#!/usr/bin/env bash
# Smoke: ABBYY Hot Folder IN→OUT и fallback Tesseract (App-VPS).
# Запуск: sudo bash /opt/sfrfr/scripts/vps_abbyy_hotfolder_smoke.sh
set -euo pipefail

SFRFR_ROOT="${SFRFR_ROOT:-/opt/sfrfr}"
VENV_PY="$SFRFR_ROOT/.venv/bin/python"
RUN_AS="${RUN_AS:-sfrfr}"

if [[ ! -x "$VENV_PY" ]]; then
  echo "FAIL: нет $VENV_PY"
  exit 1
fi

echo "== OCR env (safe keys only) =="
grep -E '^(OCR_ENGINE|ABBYY_|INGEST_OCR_ENGINE|TESSERACT_LANG)=' "$SFRFR_ROOT/.env" 2>/dev/null || true

IN_DIR="$(grep '^ABBYY_HOTFOLDER_IN=' "$SFRFR_ROOT/.env" | head -1 | cut -d= -f2-)"
OUT_DIR="$(grep '^ABBYY_HOTFOLDER_OUT=' "$SFRFR_ROOT/.env" | head -1 | cut -d= -f2-)"
echo "== IN/OUT =="
ls -ld "${IN_DIR:-MISSING}" "${OUT_DIR:-MISSING}" 2>/dev/null || true

if pgrep -a -i abbyy >/dev/null 2>&1; then
  echo "== ABBYY process: да =="
  pgrep -a -i abbyy
else
  echo "WARN: процесс ABBYY не найден — Hot Folder не обработает IN (ожидается fallback Tesseract)."
fi

echo "== Python smoke (как пользователь $RUN_AS) =="
sudo -u "$RUN_AS" env SFRFR_ROOT="$SFRFR_ROOT" \
  ABBYY_HOTFOLDER_TIMEOUT_SEC=8 \
  ABBYY_HOTFOLDER_POLL_SEC=1 \
  "$VENV_PY" <<'PY'
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

root = Path(os.environ["SFRFR_ROOT"])
os.chdir(root)
sys.path.insert(0, str(root / "src"))

from PIL import Image, ImageDraw

from sfrfr.core.config import get_settings
from sfrfr.ocr.adapters import abbyy_hotfolder as abbyy
from sfrfr.ocr.engine import extract_text

get_settings.cache_clear()
settings = get_settings()
print("config", "ocr_engine=", settings.ocr_engine, "abbyy_configured=", abbyy.is_configured())

tmpdir = Path("/tmp/sfrfr-abbyy-smoke")
tmpdir.mkdir(mode=0o700, exist_ok=True)
img = tmpdir / "smoke-test.png"
im = Image.new("RGB", (520, 100), "white")
draw = ImageDraw.Draw(im)
draw.text((12, 30), "SFRFR OCR smoke — стаж пенсия 2026", fill="black")
im.save(img)

if abbyy.is_configured():
    in_d = Path(settings.abbyy_hotfolder_in)
    out_d = Path(settings.abbyy_hotfolder_out)
    smoke_timeout = min(8.0, float(settings.abbyy_hotfolder_timeout_sec))
    smoke_poll = max(0.5, float(settings.abbyy_hotfolder_poll_sec))
    t0 = time.monotonic()
    abbyy_text = abbyy.recognize_file(
        img,
        in_dir=in_d,
        out_dir=out_d,
        timeout_sec=smoke_timeout,
        poll_sec=smoke_poll,
    )
    elapsed = time.monotonic() - t0
    if abbyy_text and abbyy_text.strip():
        print("PASS abbyy_hotfolder", f"len={len(abbyy_text)}", f"sec={elapsed:.1f}")
    else:
        print(
            "WARN abbyy_hotfolder: нет текста за таймаут",
            f"sec={elapsed:.1f}",
            "(проверьте службу Hot Folder и права IN/OUT)",
        )

full = extract_text(img)
if full.startswith("[ocr_error]"):
    print("FAIL extract_text", full[:120])
    raise SystemExit(1)
if "[ocr_empty]" in full:
    print("WARN extract_text empty-ish", full[:120])
else:
    print("PASS extract_text", f"len={len(full)}", "preview=", repr(full[:60]))
PY

echo "== done =="