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

## Позже: staff email OTP (admin/cabinet)

Симптом: precheck `staff/email-otp/request` = allowed, письма нет.

Причины:
1. `apps/admin/.env` и `apps/cabinet/.env` ещё указывали на
   `https://supabase.proverkastaza.ru` (YC, timeout). OTP из браузера
   не доходил до supabase2.
2. После переключения URL хук вызывался, но Postbox отвечал **403 Forbidden**
   (~5 с) → GoTrue `hook_timeout`; `send_mail` не падал на Workspace SMTP.

Сделано на App-VPS (без git-секретов):
- `NEXT_PUBLIC_SUPABASE_URL=https://supabase2.proverkastaza.ru` в admin/cabinet
  `.env` → `npm run build` → restart `sfrfr-admin` / `sfrfr-cabinet`.
- `YANDEX_POSTBOX_ENABLED=false` → отправка Auth-писем через Workspace SMTP
  (~0.4 с).
- Smoke: `/auth/v1/otp` 200, GoTrue `Hook ran successfully`, API `smtp_ok`.

## Postbox 403 (разбор)

- GET `/v2/email/identities` и configuration-sets — **200** (домен
  `proverkastaza.ru`, `SendingEnabled=true`, `VerificationStatus=SUCCESS`).
- POST `/v2/email/outbound-emails` — **403 Forbidden** (plain text).
- Вывод: у static key SA нет роли **`postbox.sender`** (viewer/list есть,
  send — нет). Чинится в YC: роль `postbox.sender` на SA ключа в том же folder,
  что и адрес Postbox.
- В коде: `send_mail` при ошибке Postbox → fallback Workspace SMTP; таймаут
  Postbox 2.5 с (лимит хука GoTrue 5 с).

## Не трогали

- DNS `supabase.proverkastaza.ru` (YC холодный резерв)
