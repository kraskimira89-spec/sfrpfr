#!/usr/bin/env python3
"""Проверка токена MAX-бота (GET /subscriptions). Без отправки сообщений клиентам."""

from __future__ import annotations

import json
import sys

from sfrfr.integrations.max.client import MaxBotClient


def main() -> int:
    client = MaxBotClient()
    result = client.probe_api()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())