# 2026-12-28 — smoke ABBYY Hot Folder на App-VPS

## Команда

`sudo bash /opt/sfrfr/scripts/vps_abbyy_hotfolder_smoke.sh` (скрипт также в репо).

## Факт

- `OCR_ENGINE=abbyy_hotfolder`, каталоги `/var/lib/sfrfr/abbyy/{in,out}` — OK, владелец `sfrfr`.
- **Процесс / unit ABBYY на VPS не найден** — Hot Folder пока не обрабатывает IN.
- Smoke: `WARN abbyy_hotfolder` (таймаут 8 с), **`PASS extract_text`** — fallback **Tesseract** даёт текст (без `[ocr_error]`).
- Загрузка через MAX в этой сессии не гонялась; при отсутствии ABBYY прод использует Tesseract после ожидания Hot Folder.

## Следующий шаг владельца

Установить и настроить ABBYY Hot Folder на те же IN/OUT, перезапустить smoke до `PASS abbyy_hotfolder`, затем один реальный файл в MAX.