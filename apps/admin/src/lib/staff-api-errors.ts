/** Человекочитаемые ошибки staff API (вместо max_send_failed:HTTPStatusError). */

const CODE_MESSAGES: Record<string, string> = {
  max_send_failed:
    "Не удалось отправить сообщение в MAX. Проверьте связь клиента с ботом и повторите.",
  max_send_forbidden:
    "MAX не даёт писать этому клиенту (403). Пусть напишет боту в MAX первым — затем один повтор из ленты.",
  max_send_no_token:
    "На сервере не настроен токен MAX-бота. Обратитесь к администратору (MAX_BOT_TOKEN).",
  max_send_unauthorized:
    "Токен MAX-бота отклонён (401). Нужно обновить токен в кабинете MAX и на сервере.",
  duplicate_message_rapid:
    "Такое же сообщение только что отправлялось. Подождите или измените текст.",
  client_has_no_max_user_id:
    "У клиента нет привязки MAX — отправка недоступна.",
  empty_message: "Введите текст сообщения перед отправкой.",
  duplicate_message: "Это сообщение уже отправлялось. Отправка отменена.",
  duplicate_message_limit:
    "Одинаковое сообщение уже отправлялось слишком часто. Измените текст или подтвердите повтор.",
  "document blocked by antivirus":
    "Файл заблокирован антивирусом — открытие недоступно.",
  "document not available yet":
    "Файл ещё недоступен для открытия. Дождитесь проверки или перезагрузки.",
  "local file missing":
    "Локальная копия файла не найдена на сервере. Нужна повторная загрузка.",
};

export function humanizeStaffApiError(
  raw: string,
  payload?: Record<string, unknown> | null,
): string {
  const text = (raw || "").trim();
  if (!text) return "Произошла ошибка. Повторите действие.";

  const payloadCode =
    payload && typeof payload.code === "string" ? String(payload.code).trim() : "";
  const payloadDetail =
    payload && typeof payload.detail === "string" ? String(payload.detail).trim() : "";
  if (payloadCode && CODE_MESSAGES[payloadCode]) {
    if (payloadDetail && payloadCode === "max_send_failed") {
      return payloadDetail;
    }
    return CODE_MESSAGES[payloadCode];
  }
  if (payloadDetail && payloadCode.startsWith("max_send_")) {
    return payloadDetail;
  }

  const codeOnly = text.split(":")[0]?.trim() || text;
  if (CODE_MESSAGES[codeOnly]) {
    const suffix = text.includes(":") ? text.slice(text.indexOf(":") + 1).trim() : "";
    // Технические имена исключений (HTTPStatusError) не показываем сотруднику.
    if (!suffix || /^[A-Za-z][A-Za-z0-9_.]*Error$/.test(suffix) || suffix === "Exception") {
      return CODE_MESSAGES[codeOnly];
    }
    return `${CODE_MESSAGES[codeOnly]} (${suffix})`;
  }

  if (/max_send_failed/i.test(text)) {
    return CODE_MESSAGES.max_send_failed;
  }
  if (/HTTPStatusError/i.test(text) && /max/i.test(text)) {
    return CODE_MESSAGES.max_send_failed;
  }

  return text;
}
