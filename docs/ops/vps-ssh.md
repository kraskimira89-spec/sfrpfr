# SSH на VPS «Проверка стажа»

Хост: **195.208.119.183** (`proverkastaza.ru`, App-VPS). Пользователь: `root`. Порт: `22`.

Пароли и приватные ключи в этот файл **не** пишем. Ключи только на диске ПК и в GitHub Secrets `VPS_*`.

Старый IP `91.229.11.147` — архив (до переноса 2026-12).

## Быстрый вход с ПК владельца

После записи в `~/.ssh/config`:

```powershell
ssh sfrfr-vps
```

Алиас `proverkastaza` — то же самое.

Конфиг (локально, не в git):

```text
Host sfrfr-vps proverkastaza
  HostName 195.208.119.183
  User root
  IdentityFile ~/.ssh/id_ed25519
  IdentityFile ~/.ssh/sfrfr-deploy/id_ed25519_sfrfr_deploy
  IdentitiesOnly yes
```

Без алиаса:

```powershell
ssh -i $HOME\.ssh\id_ed25519 root@195.208.119.183
# запасной ключ деплоя:
ssh -i $HOME\.ssh\sfrfr-deploy\id_ed25519_sfrfr_deploy root@195.208.119.183
```

## DB-VPS (supabase2 SoT)

```powershell
ssh -i $HOME\.ssh\id_ed25519 root@195.208.2.187
```

Публичный URL БД: `https://supabase2.proverkastaza.ru`. Postgres снаружи `:5433` — только с App-VPS (UFW).

## Какие ключи должны быть в `authorized_keys`

На сервере у `root` должны быть **публичные** ключи:

- личный ПК (`id_ed25519.pub`, комментарий вроде `user.kraskimira89@gmail.com`);
- ключ GitHub Actions / деплоя (`sfrfr-deploy/id_ed25519_sfrfr_deploy.pub`).

Добавить новый ключ (подставьте содержимое `.pub`):

```bash
umask 077
mkdir -p ~/.ssh
# echo 'ssh-ed25519 AAAA... comment' >> ~/.ssh/authorized_keys
chmod 700 ~/.ssh
chmod 600 ~/.ssh/authorized_keys
```

Не класть приватный ключ на VPS и не коммитить его в репозиторий.

## Что смотреть на сервере

| Путь | Назначение |
|------|------------|
| `/opt/sfrfr` | код API / скрипты деплоя |
| `/opt/sfrfr/.env` | секреты приложения |
| `/var/log/sfrfr/api.log` | access/uvicorn |
| `systemctl status sfrfr-api` | API на `127.0.0.1:8011` |

GitHub Secret `VPS_HOST` должен быть **`195.208.119.183`** (не старый IP).
