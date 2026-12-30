import assert from "node:assert/strict";
import test from "node:test";

import { humanizeStaffApiError } from "./staff-api-errors.ts";

test("max_send_* in CODE_MESSAGES prefers payload detail when present", () => {
  const detail = "MAX: чат недоступен для бота";
  assert.equal(
    humanizeStaffApiError("ignored", {
      code: "max_send_forbidden",
      detail,
    }),
    detail,
  );
  assert.equal(
    humanizeStaffApiError("ignored", {
      code: "max_send_failed",
      detail,
    }),
    detail,
  );
});

test("unknown max_send_* code still uses payload detail", () => {
  const detail = "Новая ошибка MAX";
  assert.equal(
    humanizeStaffApiError("x", { code: "max_send_rate_limited", detail }),
    detail,
  );
});

test("max_send_* without detail falls back to CODE_MESSAGES", () => {
  assert.equal(
    humanizeStaffApiError("x", { code: "max_send_forbidden" }),
    "MAX не даёт писать этому клиенту (403). Пусть напишет боту в MAX первым — затем один повтор из ленты.",
  );
});