# ABBYY FineReader / Hot Folder на App-VPS

Локальные сканы и PDF без текстового слоя на проде распознаём через **ABBYY Hot Folder**:
файл кладём в каталог **IN**, служба ABBYY забирает его, результат появляется в **OUT**
(`.txt`, `.xml` или PDF с текстовым слоем). Код ждёт результат с таймаутом; при сбое —
**Tesseract** (если `OCR_ENGINE=abbyy_hotfolder` и Hot Folder недоступен).

Секреты и лицензии ABBYY в git не храним.

## Переменные окружения (`/opt/sfrfr/.env`)

| Переменная | Назначение |
|------------|------------|
| `OCR_ENGINE` | `abbyy_hotfolder` на проде при запущенном Hot Folder; `tesseract` — только fallback/стейдж |
| `ABBYY_HOTFOLDER_IN` | Watch folder IN (запись для пользователя `sfrfr`) |
| `ABBYY_HOTFOLDER_OUT` | Каталог OUT (чтение для `sfrfr`) |
| `ABBYY_HOTFOLDER_TIMEOUT_SEC` | Ожидание результата, по умолчанию `120` |
| `ABBYY_HOTFOLDER_POLL_SEC` | Интервал опроса OUT, по умолчанию `2` |
| `INGEST_OCR_ENGINE` | Опционально; если пусто — берётся `OCR_ENGINE` (ingest worker) |
| `TESSERACT_LANG` | Fallback (`rus+eng`) |

## Установка на VPS (ручной шаг владельца)

1. **Лицензия и ПО** — ABBYY FineReader Server или станция с **Hot Folder**
   (Windows GUI или Linux, по вашей поставке). На App-VPS часто ставят Windows-агент
   или отдельную VM; каталоги IN/OUT должны быть видны процессу API (`sfrfr`).

2. **Каталоги** (пример для Linux, пути подставьте свои):

   ```bash
   sudo mkdir -p /var/lib/sfrfr/abbyy/{in,out}
   sudo chown -R sfrfr:sfrfr /var/lib/sfrfr/abbyy
   sudo chmod 750 /var/lib/sfrfr/abbyy/in /var/lib/sfrfr/abbyy/out
   ```

3. **Hot Folder** в консоли ABBYY (вариант **A**, Windows-агент на диске `S:`):
   - Input: `S:\in` → в API `ABBYY_HOTFOLDER_IN` (тот же путь через монтирование).
   - Output: `ABBYY_HOTFOLDER_OUT` (каталог OUT).
   - **Processed**: `S:\processed` — сюда ABBYY переносит исходник после распознавания.
   - Код **не удаляет** файл в IN после успешного OCR (иначе гонка с переносом ABBYY).
     При **таймауте** без результата в OUT входной файл в IN удаляется, как раньше.
   - Формат вывода: **Plain text** (`.txt`) предпочтительно; допустимы XML/PDF с текстом.
   - Имя выходного файла: тот же **stem**, что у входного (код ищет `{stem}.*` в OUT).

4. **Права**: пользователь systemd `sfrfr` (`sfrfr-api.service`, `sfrfr-document-ingest.service`)
   должен **писать** в IN и **читать** OUT. Служба ABBYY — под своим пользователем с доступом
   к тем же каталогам (группа `sfrfr` или ACL).

5. **Включение в API**:

   ```env
   OCR_ENGINE=abbyy_hotfolder
   ABBYY_HOTFOLDER_IN=/var/lib/sfrfr/abbyy/in
   ABBYY_HOTFOLDER_OUT=/var/lib/sfrfr/abbyy/out
   ```

   Перезапуск: `sudo systemctl restart sfrfr-api sfrfr-document-ingest`

6. **Проверка** (на App-VPS после настройки Hot Folder):

   ```bash
   sudo bash /opt/sfrfr/scripts/vps_abbyy_hotfolder_smoke.sh
   ```

   Ожидание: `PASS abbyy_hotfolder` (если служба ABBYY смотрит на те же IN/OUT); иначе
   `WARN abbyy_hotfolder` + `PASS extract_text` через **Tesseract** (fallback).

   Ручной контроль: положить `scan.png` в IN — в OUT должен появиться `.txt` с тем же stem.
   Затем загрузка в MAX — в деле `content_preview` без префикса `[ocr_error]`.

## Где используется в коде

- `sfrfr/ocr/engine.py` — превью при приёме в MAX (`document_background`)
- `sfrfr/services/document_ingest_v2.py` — постраничный ingest worker
- Адаптер: `sfrfr/ocr/adapters/abbyy_hotfolder.py`

## Ограничения

- ПДн остаются на VPS; в облачный OCR не уходят.
- Не обещаем клиенту сумму пенсии; OCR-текст целиком в чат MAX не выводим.

## Вариант A: Windows-агент (SSHFS-Win + планировщик)

На рабочей станции с ABBYY Hot Folder каталоги VPS монтируются как **S:** (IN) и **T:** (OUT).
Ключ SSH и пароли в git и в этой инструкции не дублируем — только локальные пути на ПК.

### Локальные скрипты (шаблон)

| Назначение | Путь |
|------------|------|
| Монтирование IN → `S:` | `%LOCALAPPDATA%\SSHFS-Win\Mount-S.ps1` |
| Монтирование OUT → `T:` | `%LOCALAPPDATA%\SSHFS-Win\Mount-T.ps1` |
| Монтирование + перезапуск Hot Folder | `%LOCALAPPDATA%\ABBYY\FineReader\16\Start-HotFolderAfterMount.ps1` |

`Start-HotFolderAfterMount.ps1` **сначала** вызывает `Mount-S.ps1` и `Mount-T.ps1`, ждёт **8 секунд**,
затем до **60 секунд** проверяет готовность `S:` и `T:` и один раз перезапускает `HotFolder.exe /AutoRun`,
чтобы задания Hot Folder увидели сетевые папки. Лог:  
`%LOCALAPPDATA%\ABBYY\FineReader\16\HotFolder\Autostart-after-mount.log`.

Логи монтирования: `%LOCALAPPDATA%\SSHFS-Win\Mount-S.log`, `Mount-T.log`.

### Планировщик заданий (рекомендация)

**Одна основная задача** (удобнее, чем три разрозненных):

- **Имя:** `ABBYY HotFolder after SSHFS`
- **Действие:**  
  `powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "C:\Users\<ваш_пользователь>\AppData\Local\ABBYY\FineReader\16\Start-HotFolderAfterMount.ps1"`
- **Триггеры:**
  1. **При входе в систему** — задержка **15 секунд** (чтобы WinFsp/сеть успели подняться).
  2. **По расписанию** — каждые **5 минут** (восстановление после обрыва SSHFS без перелогина).
- **Параметры:** выполнять только при входе пользователя в систему; не останавливать при питании от батареи;
  «если задача уже выполняется» — **не запускать новый экземпляр** (Parallel = Stop/New Instance = IgnoreNew).
- **Ограничение по времени:** остановить через **5 минут** (как у текущей задачи — достаточно для монтирования и рестарта).

**Задачи `SSHFS-Win Mount S` / `SSHFS-Win Mount T` (только при входе):**

- **Вариант 1 (проще):** **отключить** — монтирование уже делает `Start-HotFolderAfterMount.ps1` при входе и каждые 5 минут.
- **Вариант 2 (страховка):** оставить **только** триггер «при входе» с задержкой **0–5 с**; периодический триггер на них **не** вешать, чтобы не дублировать `sshfs-win`.

Автозапуск ABBYY Hot Folder в реестре/автозагрузке можно оставить: скрипт после появления дисков **перезапустит** Hot Folder один раз.

### Добавить триггер «каждые 5 минут» (PowerShell, от администратора не требуется)

```powershell
$taskName = 'ABBYY HotFolder after SSHFS'
$task = Get-ScheduledTask -TaskName $taskName
$every5 = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration ([TimeSpan]::MaxValue)
$triggers = @($task.Triggers) + $every5
Set-ScheduledTask -TaskName $taskName -Trigger $triggers
```

Проверка: `schtasks /Query /TN "\ABBYY HotFolder after SSHFS" /V /FO LIST`

### Ручное восстановление S: и T:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\SSHFS-Win\Mount-S.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\SSHFS-Win\Mount-T.ps1"
```

Если `T:` не поднимается за 20 с, сверьте в `Mount-T.ps1` хост с `Mount-S.ps1` (один и тот же SSH-алиас, например `sfrfr-vps`, а не IP).

### Проверка после настройки

1. В проводнике открываются `S:\` и `T:\`.
2. В диспетчере задач есть процесс(ы) `sshfs-win.exe`.
3. `HotFolder.exe` запущен; в консоли ABBYY задания смотрят на `S:\…` и `T:\…`.
4. В логе `Autostart-after-mount.log` — строка `HotFolder started after mount`.