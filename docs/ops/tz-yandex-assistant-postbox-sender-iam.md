# ТЗ: доступ ассистента к каталогу Postbox + роль postbox.sender

Скопируйте блок ниже в чат Яндекс Cloud AI **после** того, как владелец
выдал ассистенту права на каталог (или выполняйте команды владельцем сами).

```text
## Техническое задание для Яндекс Cloud AI-ассистента

### Цель
1) Подтвердить доступ к каталогу Postbox.
2) Выдать SA `sfrfr-postbox` роль `postbox.sender` на этом каталоге.
3) Вернуть отчёт без секретов.

### Контекст
- Облако Postbox: `b1gkscu5sqpjtf5d5rbi` (sfrfr-ai).
- Каталог: `b1g0mhpm9tr4lrurk1bu`.
- SA: `sfrfr-postbox`, id `ajeg79ih39jvnsvcnins`.
- Domain identity: `proverkastaza.ru`.
- Ранее сессия ассистента была только в `b1gv0ltmj1v9cne0qntm` /
  `b1grtprgfugidt9u073i` → PERMISSION_DENIED на Postbox-каталог.
- Владелец должен был выдать ассистенту доступ к `b1g0mhpm9tr4lrurk1bu`
  (минимум: `viewer` + право менять access bindings, либо `admin` на folder).

### Шаги
1. `yc config set folder-id b1g0mhpm9tr4lrurk1bu` (или эквивалент в консоли).
2. `yc iam service-account get ajeg79ih39jvnsvcnins` — убедиться, что SA виден.
3. `yc resource-manager folder list-access-bindings b1g0mhpm9tr4lrurk1bu` —
   зафиксировать роли SA до правки.
4. Если нет `postbox.sender` / `postbox.admin` у `ajeg79ih39jvnsvcnins`:
   `yc resource-manager folder add-access-binding b1g0mhpm9tr4lrurk1bu \
     --role postbox.sender --service-account-id ajeg79ih39jvnsvcnins`
5. Снова `list-access-bindings` — подтвердить роль.
6. Не печатать static access key secrets. Key id перечислить только если
   инструмент доступен и владелец просил.
7. Smoke send ассистенту не делать с секретом из чата — написать
   «готово к smoke на VPS владельцем».

### Ограничения
- Не ротировать ключи, не трогать DNS, CF, YDS, другие каталоги.
- Не выводить секреты.

### Критерии готовности
- В ответе: роли SA после правки; факт add-access-binding да/нет;
  «можно smoke на App-VPS».

---
Это техническое задание для выполнения Яндекс-ассистентом.
```
