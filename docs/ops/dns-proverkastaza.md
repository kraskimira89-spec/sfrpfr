# DNS: переход на proverkastaza.ru (reg.ru)

**Канон App-VPS (приложение):** **`195.208.119.183`** (`cv8444811`, с 2026-12).
Старый IP `91.229.11.147` — архив, не использовать в новых настройках.
**Канон SoT БД:** `supabase2.proverkastaza.ru` → **`195.208.2.187`**.
NS: `ns1.reg.ru` / `ns2.reg.ru`.

## Основной домен `proverkastaza.ru`

| Тип | Имя (хост) | Значение |
|-----|------------|----------|
| A | `@` | `195.208.119.183` |
| A | `www` | `195.208.119.183` |
| A | `api` | `195.208.119.183` |
| A | `cabinet` | `195.208.119.183` |
| A | `admin` | `195.208.119.183` |
| A | `supabase` | `51.250.69.237` |
| A | `supabase2` | `195.208.2.187` |

## Supabase (self-host)

| Тип | Имя (хост) | Значение | Зачем |
|-----|------------|----------|--------|
| A | `supabase` | `51.250.69.237` | Яндекс `sfrfr-supabase-db-01` — **холодный резерв / DR**, не cutover |
| A | `supabase2` | `195.208.2.187` | **рабочий** reg.ru DB-VPS (замена `194.67.116.168`, 2026-12-09) |

### Как добавить / сменить IP (выберите один способ)

**A. Панель reg.ru (вручную)**
DNS-зона `proverkastaza.ru` → A `supabase2` → **`195.208.2.187`** (рабочий).
Старую A на `194.67.116.168` **удалить**, иначе будут два ответа.
A `supabase` → Яндекс IP **не менять** (резервная копия).

**B. REG.API 2 (скрипт)**
1. В кабинете: API-пароль + allowlist IP.
2. `docs/ops/regru.env.example` → `secrets/regru.env` (`REGRU_SUBDOMAIN=supabase2`, `REGRU_IP=195.208.2.187`).
3. `python scripts/regru_add_supabase_a.py`
4. Убедиться, что старая A `194.67…` снята в панели (скрипт только добавляет).
5. `.\scripts\wait_supabase_dns_and_tls.ps1 -HostName supabase2.proverkastaza.ru -ExpectIp 195.208.2.187`

Проверка:

```powershell
nslookup supabase2.proverkastaza.ru 8.8.8.8
```

Ожидание: `Address: 195.208.2.187`. Caddy на ВМ уже поднят; после DNS — Let's Encrypt.

Studio наружу не открываем: в Caddy Studio за basic_auth; Postgres `5433` только с App-VPS `195.208.119.183` (UFW; правило со старого `91.229.11.147` пока сохранено).

## Почта Яндекс 360 (MX + DKIM)

Официальные инструкции: [MX](https://yandex.ru/support/yandex-360/business/admin/ru/domains/dns/mx.html) · [DKIM](https://yandex.ru/support/yandex-360/business/admin/ru/domains/dns/dkim.html).

DNS у **reg.ru** (`ns1.reg.ru` / `ns2.reg.ru`).

### MX (сделано, если nslookup показывает mx.yandex.net)

| Тип | Subdomain / хост | Mail Server / значение | Priority |
|-----|------------------|------------------------|----------|
| MX | `@` | `mx.yandex.net.` (точка в конце) | `10` |

### SPF (TXT на `@`)

| Тип | Хост | Значение |
|-----|------|----------|
| TXT | `@` | `v=spf1 redirect=_spf.yandex.net` |

### DKIM (нужно сейчас — «письма попадут в спам»)

1. В [admin.yandex.ru/domains](https://admin.yandex.ru/domains) → **Настроить DKIM** → скопировать **публичный ключ** (строка `v=DKIM1; k=rsa; … p=…`).
2. В reg.ru → DNS-зона `proverkastaza.ru` → добавить **TXT**:

| Тип | Subdomain / хост | Text / значение |
|-----|------------------|-----------------|
| TXT | `mail._domainkey` | *вставить ключ целиком из кабинета Яндекса* |

3. Подождать 5–30 мин → в кабинете **Проверить**.
4. **Не трогать** A-записи сайта (`@` / `www` / `api` … → `195.208.119.183`), кроме планового переноса App-VPS.

Проверка MX:

```powershell
nslookup -type=MX proverkastaza.ru 8.8.8.8
```

Проверка DKIM:

```powershell
nslookup -type=TXT mail._domainkey.proverkastaza.ru 8.8.8.8
```

После зелёного статуса DNS: сотрудник `info@proverkastaza.ru` (или аналог) → OAuth Телемост этим ящиком.

## Защитные домены (только редирект)

### `proverka-staza.ru`

| Тип | Имя | Значение |
|-----|-----|----------|
| A | `@` | `195.208.119.183` |
| A | `www` | `195.208.119.183` |

### `prostaz.ru`

| Тип | Имя | Значение |
|-----|-----|----------|
| A | `@` | `195.208.119.183` |
| A | `www` | `195.208.119.183` |

## Бывший apex (если ещё в DNS)

Оставить A `@` / `www` / `api` / `cabinet` / `admin` на тот же IP — Apache отдаёт **301** на `proverkastaza.ru` (поддомены — на `api`/`cabinet`/`admin.proverkastaza.ru`). Повторный cutover: `OLD_ROOT=<бывший-apex>`.

## После DNS

Проверка с ПК:

```powershell
nslookup proverkastaza.ru
nslookup api.proverkastaza.ru
```

Должен быть `195.208.119.183`. Затем на VPS:

```bash
sudo bash /opt/sfrfr/scripts/vps_cutover_proverkastaza.sh
```

Или с ПК (если код ещё не на VPS): после `git push` дождаться deploy и выполнить скрипт по SSH.

## Ручные шаги после cutover

1. **MAX** → Чат-боты → «Стаж и пенсия» → URL мини-приложения может быть `https://proverkastaza.ru/app/` (технический; с 2026-08-26 это **заглушка**, не ЛК). Клиентский кабинет — `cabinet.proverkastaza.ru`.
2. **Supabase Auth** → Site URL / Redirect URLs: `https://cabinet.proverkastaza.ru/**` (см. `docs/ops/supabase-auth-redirects.md`)
3. Webhook: `sfrfr max-subscribe` (если `PUBLIC_BASE_URL` сменился)
