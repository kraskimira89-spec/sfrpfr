# MAX channel_review HTTP 400 (06-four-checks)

## Симптом

С 2026-09-22 `sfrfr-max-channel-daily.timer` падает на `06-four-checks`:
`channel_draft_review_send_failed` и `channel_draft_review_dm_failed` — HTTP 400
на `POST platform-api2.max.ru/messages` (канал специалистов и личка ops).

Очередь застряла: последний `sent_id` — `05-invite`.

## Причина

Тело review дублирует пост дважды: текст сообщения + payload кнопки `clipboard`.

Для `06-four-checks`:

- clipboard payload **~1137** символов (лимит API **1024**, `proto.payload`);
- превью сообщения **~3135** байт (успешный `05-invite` — **~2186**).

## Патч

`channel_drafts.py`: обрезка clipboard до **1024** символов; превью review до 3000 байт
с пометкой «полный текст — Скопировать».

## Возобновление без гонки

1. Деплой кода на VPS.
2. Один запуск: `sfrfr max-channel-daily-tick` (не `--direct`, не массовый publish).
3. Ops — «Опубликовать» для `06-four-checks`.
4. Дальше timer 10:00 МСК, 1 пост/день.

Если черновик уже ушёл вручную: `sfrfr max-channel-daily-tick --mark-sent 06-four-checks`.