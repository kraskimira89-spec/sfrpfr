# MCP: self-host Supabase (YC) через DBHub + OpenSSH -L

**Дата:** 2026-12-16 (канон SoT — supabase2)
**Прод БД (SoT):** `supabase2.proverkastaza.ru` / ВМ **`195.208.2.187`** (Postgres **`:5433`**, снаружи только App-VPS)
**Холодный резерв:** `supabase.proverkastaza.ru` / YC (не для повседневной работы)
**Не путать с:** официальным `https://mcp.supabase.com/mcp?project_ref=…` — это только **Supabase Cloud**.

## Почему не `@supabase/mcp-server-supabase`

Пакет и `mcp.supabase.com` требуют **cloud** `project_ref` + PAT. Self-host на YC туда не подключается.

## Почему не встроенный SSH DBHub / jump через app-VPS

- AdGuard VPN: трафик Node/Go SSH идёт с IP VPN → SG `:22` его режет.
- Исключение AdGuard для `ssh.exe` работает; для Cursor/node — нет.
- Jump через App-VPS (`195.208.119.183`) с VPN тоже может timeout.

Поэтому лаунчер поднимает **OpenSSH LocalForward** (`ssh.exe`), а DBHub ходит только на `127.0.0.1:15433`.

## Что в репо

| Файл | Роль |
|------|------|
| `scripts/mcp-supabase-selfhost.cmd` | stdio-лаунчер: `ssh -L` + DBHub |
| `scripts/dbhub-supabase-selfhost.toml` | source + `execute_sql` **readonly** (без `ssh_*`) |
| `scripts/bootstrap_supabase_selfhost_mcp.ps1` | пишет `secrets/…env` с паролем с ВМ |
| `secrets/supabase-selfhost-mcp.env.example` | шаблон |
| `scripts/mcp-supabase.cmd` | **legacy Cloud** — только drain/rollback |

## Схема

```text
Cursor ──stdio──► mcp-supabase-selfhost.cmd
                       │
          ┌────────────┴────────────┐
          ▼                         ▼
   OpenSSH ssh.exe              DBHub readonly
   (исключение AdGuard)         → 127.0.0.1:15433
          │
          ▼
   root@195.208.2.187  (supabase2)
          │  LocalForward → :5433
          ▼
   Postgres на DB-VPS
```

## Установка на этой машине

1. AdGuard VPN → исключения приложений → `C:\Windows\System32\OpenSSH\ssh.exe`.
2. На DB-VPS `195.208.2.187` SSH с вашего ключа `root` (App-VPS `195.208.119.183` — для сайта/API).
3. Bootstrap:

```powershell
$env:SFRFR_SUPABASE_SSH_HOST='195.208.2.187'
$env:SFRFR_SUPABASE_SSH_USER='root'
.\scripts\bootstrap_supabase_selfhost_mcp.ps1
```

4. В `%USERPROFILE%\.cursor\mcp.json` сервер `supabase-selfhost` → этот `.cmd`.
5. Cursor → Settings → MCP → **Reload**.
6. Smoke: «покажи имена таблиц в public (лимит 20)».

**Не** класть пароль в `mcp.json`. **Не** открывать `:5433` в `0.0.0.0/0`.

## Локальный `DATABASE_URL` / dbt через туннель 15433

- В корневом `.env`: `SUPABASE_URL=https://supabase2.proverkastaza.ru`, `DATABASE_URL=…@127.0.0.1:15433/…` (пароль — из `secrets/supabase-selfhost-mcp.env`), `DBT_HOST=127.0.0.1`, `DBT_PORT=15433`, `DBT_SSLMODE=disable`.
- Туннель: `ssh.exe -N -o ExitOnForwardFailure=yes -L 127.0.0.1:15433:127.0.0.1:5433 root@195.208.2.187` (если порт уже слушает MCP — второй не нужен).
- Проверка 2026-12-16: App cutover на supabase2; локальный `.env` на те же ключи.

## Ошибки

| Симптом | Действие |
|---------|----------|
| MCP discovery failed / tools unavailable | нет `.cmd` в ветке / не Reload; проверьте файл на диске |
| `OpenSSH tunnel failed` | исключение `ssh.exe`; SG `:22`; ключ `…UaTm` |
| `Missing secrets/…env` | `bootstrap_supabase_selfhost_mcp.ps1` |
| `Connection refused` на 15433 | туннель не поднялся; вручную: `ssh -L 15433:127.0.0.1:5433 sfrfr@51.250.69.237` |
| Агент ходит в Cloud `frualvycous…` | убрать URL из mcp.json |

## Не делать

- Коммитить `secrets/supabase-selfhost-mcp.env`.
- Открывать 5432/5433/8000 в интернет.
- Писать DDL/DML через MCP без явного подтверждения (readonly, но пароль — `postgres`).
