# 2026-12-16 — App-VPS переключён на supabase2

## Симптом

Уведомления в каналы MAX не приходили: webhook’и `api.proverkastaza.ru` отдавали **502**, `sfrfr-api` «active», но не отвечал (воркеры залипали).

## Причина

На App-VPS `195.208.119.183` в `/opt/sfrfr/.env` оставались недоступные хосты:

- `SUPABASE_URL=https://supabase.proverkastaza.ru` → `51.250.69.237` (таймаут)
- `DATABASE_URL` → `51.250.13.240:5433` (таймаут)

Рабочий SoT: **supabase2** на `195.208.2.187` (`supabase2.proverkastaza.ru`).

## Сделано

1. Проверен стек на `195.208.2.187` — контейнеры healthy, `:443`/`:5433` открыты с App-VPS.
2. Бэкап `.env` → `/opt/sfrfr/.env.bak.pre-supabase2.*`
3. Переключено:
   - `SUPABASE_URL=https://supabase2.proverkastaza.ru`
   - `DATABASE_URL` → `195.208.2.187:5433`
   - `SUPABASE_ANON_KEY` / `SUPABASE_SERVICE_ROLE_KEY` с docker `.env` supabase2
4. `systemctl restart sfrfr-api`
5. Проверки: `/health` 200, `/api/integrations/max/health` ok, SQL/REST ok, тестовый пост в канал команды — ok.

## Позже в тот же день (канон на ПК + доки)

- Локальный `.env`: `SUPABASE_URL`/ключи = supabase2; `DATABASE_URL` остаётся через туннель `127.0.0.1:15433` (пароль SoT).
- `secrets/supabase-selfhost-mcp.env` → `SSH_HOST=195.208.2.187`.
- `~/.ssh/config` Host `sfrfr-vps` → `195.208.119.183`.
- GitHub Secret `VPS_HOST` → `195.208.119.183`.
- Доки: `dns-proverkastaza.md`, `vps-ssh.md`, `deploy-vps.md`, inventory, MCP.

## Не трогали

- DNS `supabase.proverkastaza.ru` (YC холодный резерв)
