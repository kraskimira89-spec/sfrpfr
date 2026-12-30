from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "local"
    app_debug: bool = True
    app_secret_key: str = "change-me"
    app_name: str = "SFRFR"
    public_base_url: str = "https://api.proverkastaza.ru"
    cors_allowed_origins: str = (
        "https://proverkastaza.ru,"
        "https://www.proverkastaza.ru,"
        "https://cabinet.proverkastaza.ru,"
        "https://admin.proverkastaza.ru"
    )

    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    # Auth Send Email Hook (Standard Webhooks): v1,whsec_...
    supabase_send_email_hook_secret: str = ""
    database_url: str = "postgresql+psycopg://sfrfr:sfrfr@localhost:5432/sfrfr"

    storage_backend: str = "local"
    storage_local_path: str = "./storage/uploads"
    supabase_storage_bucket: str = "pension-docs"

    ocr_engine: str = "tesseract"
    tesseract_lang: str = "rus+eng"
    # ABBYY Hot Folder (App-VPS): watch IN → OUT; см. docs/ocr-abbyy-hotfolder.md
    abbyy_hotfolder_in: str = ""
    abbyy_hotfolder_out: str = ""
    abbyy_hotfolder_timeout_sec: float = 120.0
    abbyy_hotfolder_poll_sec: float = 2.0
    document_ingest_async: bool = True
    document_av_mode: str = "auto"
    document_worker_poll_seconds: float = 3.0
    # Staff «Проверить документы»: OCR сканов (Tesseract). Выключить: STAFF_DOCS_CHECK_ALLOW_OCR=0.
    staff_docs_check_allow_ocr: bool = True
    # OCR-read из Supabase Storage: default True на переход, пока local/disk paths
    # не заполнены (Phase 2). Resolver предпочитает local → Disk при наличии.
    # Алиас env: SUPABASE_STORAGE_OCR_FALLBACK (см. ocr_source_resolver).
    ingest_ocr_storage_fallback: bool = True
    case_chat_outbox_poll_seconds: float = 5.0

    ai_provider: str = "yandex"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    yandex_api_key: str = ""
    yandex_folder_id: str = ""
    yandex_model: str = "deepseek-v4-flash"
    # Роли LLM в Yandex AI Studio: канон — DeepSeek (не YandexGPT)
    yandex_model_classify: str = "deepseek-v4-flash"
    yandex_model_analyze: str = "deepseek-v4-flash"
    yandex_model_draft: str = "deepseek-v4-flash"
    yandex_base_url: str = "https://llm.api.cloud.yandex.net/v1"
    # DeepSeek platform API — только для локальных экспериментов, не для production-ПДн
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    deepseek_fallback_enabled: bool = False
    # Production: резерв DeepSeek (вне РФ) только для обезличенных запросов сотрудника
    # и только по эту дату включительно (YYYY-MM-DD). Пусто — в production запрещён.
    deepseek_fallback_prod_until: str = ""
    # Яндекс Workspace OAuth (ТЗ-14) — отдельно от Cloud AI
    yandex_oauth_client_id: str = ""
    yandex_oauth_client_secret: str = ""
    yandex_oauth_access_token: str = ""
    yandex_oauth_refresh_token: str = ""
    yandex_workspace_email: str = "proverkastaza@yandex.ru"
    # Отдельное OAuth-приложение только для Телемост (часто нужно 360)
    yandex_telemost_oauth_client_id: str = ""
    yandex_telemost_oauth_client_secret: str = ""
    yandex_telemost_oauth_access_token: str = ""
    yandex_telemost_enabled: bool = True
    yandex_mail_enabled: bool = True
    yandex_mail_imap_enabled: bool = False
    # ТЗ-31: Postmark webhooks (Basic Auth). Резерв; канон исходящего — Postbox / Yandex SMTP.
    postmark_webhook_user: str = ""
    postmark_webhook_password: str = ""
    postmark_server_token: str = ""  # опционально
    # ТЗ-31b: Mailgun HMAC signing key; SendGrid Event Webhook public key (base64/PEM)
    mailgun_webhook_signing_key: str = ""
    sendgrid_event_webhook_public_key: str = ""
    email_delivery_hash_salt: str = ""  # пусто = app_secret_key
    # Yandex Cloud Postbox (канон РФ/YC): отправка + webhook через CF→HTTPS
    yandex_postbox_enabled: bool = False
    yandex_postbox_from_email: str = ""
    yandex_postbox_configuration_set: str = ""
    yandex_postbox_access_key_id: str = ""
    yandex_postbox_secret_access_key: str = ""
    yandex_postbox_endpoint: str = "https://postbox.cloud.yandex.net"
    postbox_webhook_user: str = ""
    postbox_webhook_password: str = ""
    yandex_calendar_enabled: bool = True
    yandex_disk_enabled: bool = False
    # Алиасы из раздела «Аналитика» / docs (часто заполнены вместо YANDEX_*)
    llm_api_key: str = ""
    llm_folder_id: str = ""
    llm_model: str = ""
    llm_base_url: str = ""
    embedding_model: str = "text-embedding-3-small"

    max_bot_token: str = ""
    max_api_base: str = "https://platform-api2.max.ru"
    max_webhook_secret: str = ""
    # ТЗ-25: служебный бот (лиды, approve staff); пусто = fallback на MAX_BOT_TOKEN
    max_ops_bot_token: str = ""
    max_ops_webhook_secret: str = ""
    max_ops_chat_url: str = ""
    # Веб-кабинет MAX Business → диалоги бота (ручной поиск по user_id)
    max_business_dialogs_url: str = "https://business.max.ru/self"
    # ТЗ-27: AI-ответы специалистам в ops / канале команды
    max_ops_llm_enabled: bool = True
    max_ops_llm_max_chars: int = 3500
    # Модель в Yandex AI Studio (канон: DeepSeek V4 Flash), не platform.deepseek.com
    max_ops_llm_model: str = "deepseek-v4-flash"
    # ТЗ-26: LLM-ответ на свободный текст в MAX (DeepSeek via YC)
    max_llm_chat_enabled: bool = True
    max_llm_chat_max_turns: int = 5
    max_llm_typing_pulse_enabled: bool = True
    max_llm_typing_pulse_seconds: float = 3.0
    max_llm_stream_edit_enabled: bool = False
    max_llm_stream_edit_min_interval_seconds: float = 0.6
    # До «Позвать специалиста»: бот ведёт воронку без ops-пинга на каждый файл
    max_bot_owned_enabled: bool = True
    # После оферты в bot_owned — точечная отправка pay link в MAX (не MAX_PAY_LINK_AUTO_SEND)
    max_bot_owned_pay_link: bool = True
    # Пауза между частями приветствия в MAX (секунды); 0 = сразу все части
    max_welcome_part_delay_seconds: int = 0
    # ТЗ-35 B1: анкета нового клиента после «Начать»; 0 = прежнее приветствие с кнопками
    max_questionnaire_enabled: bool = False
    # Клиент вернулся в чат после паузы (часы) — напомнить, на чём остановились; 0 = выкл.
    max_return_reminder_hours: int = 72
    # ТЗ-35: оффер диагностики 3 000 ₽ после краткого разбора + согласия
    # (не открывает пакеты 5 000/8 000). 0 = kill-switch.
    max_diag_offer_ef_open: bool = True
    # Внутренний канал команды («Проверка стажа — команда»); не на сайт
    max_specialists_channel_url: str = "https://max.ru/id8905998693_biz"
    max_specialists_channel_chat_id: str = ""

    pii_encryption_key: str = ""
    data_retention_days: int = 90
    require_consent: bool = True

    default_diagnostic_price_rub: int = 3000
    success_fee_percent: int = 10
    # amoCRM API v4 — код сохранён, по умолчанию ВЫКЛ (резерв; кабинет staff = CRM)
    amocrm_enabled: bool = False
    amo_subdomain: str = ""
    amo_access_token: str = ""
    amo_pipeline_id: str = ""
    amo_status_id: str = ""
    amo_case_url_template: str = "https://{subdomain}.amocrm.ru/leads/detail/{id}"
    # Google Sheets: API (service account) предпочтительно; webhook — fallback
    google_sheets_spreadsheet_id: str = ""
    google_sheets_worksheet: str = "Analytics"
    # Путь к JSON ключу SA или сам JSON одной строкой
    google_sheets_credentials_json: str = ""
    google_sheets_webhook_url: str = ""
    # Google Drive (отдельный SA JSON; папки шарить на client_email)
    google_drive_credentials_json: str = ""
    google_drive_folder_id: str = ""
    # Google Calendar (SA; календарь расшарить на client_email, события только case_id)
    google_calendar_credentials_json: str = ""
    google_calendar_id: str = ""
    # reCAPTCHA Enterprise (защита публичных лидов; MVP)
    recaptcha_credentials_json: str = ""
    recaptcha_project_id: str = ""
    recaptcha_site_key: str = ""
    recaptcha_min_score: float = 0.5
    # Yandex SmartCaptcha (ТЗ-15; пилот staging / целевой prod)
    # captcha_provider: auto | google | yandex
    captcha_provider: str = "auto"
    smartcaptcha_server_key: str = ""
    smartcaptcha_client_key: str = ""
    # Search Console (ops / SEO)
    google_search_console_credentials_json: str = ""
    # ЮKassa
    yookassa_shop_id: str = ""
    yookassa_secret_key: str = ""
    yookassa_api_base: str = "https://api.yookassa.ru/v3"
    yookassa_return_url: str = ""
    yookassa_send_receipt: bool = False
    # vat_code ЮKassa: 1=НДС20, 6=без НДС (УСН). Сверьте с карточкой магазина/Evotor.
    yookassa_vat_code: int = 1
    # Тестовые оплаты: при секрете test_… (или PAYMENT_TEST_AMOUNT_ENABLED=1)
    # в create payment/invoice уходит эта сумма; PUBLIC_TARIFFS / order не трогаем.
    payment_test_amount_rub: float = 1.0
    payment_test_amount_enabled: bool = False
    public_lead_token: str = ""
    # Куда слать уведомления о новых заявках (email)
    ops_notify_email: str = "proverkastaza@yandex.ru"
    cabinet_public_url: str = "https://cabinet.proverkastaza.ru"
    admin_public_url: str = "https://admin.proverkastaza.ru"
    # UUID сотрудника Supabase Auth — expert_user_id для новых дел (STAFF_DEFAULT_EXPERT_USER_ID)
    staff_default_expert_user_id: str | None = None
    # MAX user_id руководителей (через запятую) — подтверждение входа сотрудников
    staff_login_approver_max_user_ids: str = ""
    # chat_id диалогов руководителей (через запятую); доп. к личкам, не вместо них
    staff_login_approver_max_chat_ids: str = ""
    # Единственный специалист (пока): личка ops-бота. Телефон — для справки в docs/ops.
    max_default_specialist_max_user_id: str = ""
    max_default_specialist_phone: str = "+79091950408"
    # Диалог с ботом (вход / «написать боту») — без ?startapp
    max_chat_url: str = "https://max.ru/id8905998693_1_bot"
    # Deep-link на mini-app (?startapp) — открытие из бота после диагностики
    max_public_bot_url: str = "https://max.ru/id8905998693_1_bot?startapp"
    max_miniapp_url: str = "https://proverkastaza.ru/app/"
    # Канал MAX (информирование) — не первичный CTA сайта
    max_channel_url: str = "https://max.ru/channel_proverkastaza"
    # chat_id канала для POST /messages (не публиковать на сайте)
    # channel_proverkastaza; переопределяется .env / VPS
    max_channel_chat_id: str = "-77580376877720"
    # Форма отзыва Яндекс Бизнес (ТЗ-19): ведущая короткая ссылка → Sprav
    yandex_business_review_url: str = "https://proverkastaza.ru/otzyv/"

    # MAX-first + secure action links (Sprint 1; default OFF — prod UX без изменений)
    max_first_funnel_enabled: bool = False
    secure_action_links_enabled: bool = False
    secure_upload_enabled: bool = False
    secure_result_view_enabled: bool = False
    max_secure_link_buttons_enabled: bool = False
    # Pepper для HMAC token_hash; пусто = fallback на app_secret_key
    secure_link_pepper: str = ""
    # После черновика счёта: ЮKassa invoice + кнопка/QR в MAX (нужен max_user_id)
    max_pay_link_auto_send: bool = False
    # Pay-link из чата бота при готовом счёте и вопросе об оплате
    case_chat_pay_link_enabled: bool = True

    # Эксплуатация / мониторинг (ТЗ-05)
    ops_monitor_token: str = ""
    ops_failed_alert_threshold: int = 1

    # SFRFR-93: fiscal reconcile (ЮKassa receipts). Default OFF / dry-run.
    fiscal_reconcile_enabled: bool = False
    fiscal_reconcile_dry_run: bool = True
    # timestamptz ISO; обязателен при ENABLED=1 (cutover алертов 48ч)
    fiscal_reconcile_alert_since: str = ""

    # Яндекс Трекер — внутренние задачи качества (очередь STAZH)
    tracker_enabled: bool = True
    tracker_token: str = ""  # TRACKER_TOKEN
    tracker_oauth_token: str = ""  # YANDEX_TRACKER_OAUTH_TOKEN (alias)
    tracker_org_id: str = ""  # TRACKER_ORG_ID / YANDEX_TRACKER_ORG_ID
    tracker_cloud_org_id: str = ""
    tracker_queue: str = "STAZH"
    tracker_case_ref_secret: str = ""  # TRACKER_CASE_REF_SECRET
    # Проекция карточки дела (outbox/inbox). По умолчанию выкл.
    tracker_case_sync_enabled: bool = False
    tracker_case_queue: str = "CASE"  # TRACKER_CASE_QUEUE — диспетчерская очередь
    # CSV uuid дел для пилота (enqueue/tick только для них; глобальный sync отдельно).
    tracker_case_sync_allowlist: str = ""  # TRACKER_CASE_SYNC_ALLOWLIST
    # JSON: {"current_stage":"<localFieldId>", "case_revision":"...", ...}
    tracker_case_field_ids_json: str = "{}"
    # Bearer-секрет webhook Трекера (отдельный от OAuth API).
    tracker_webhook_secret: str = ""  # TRACKER_WEBHOOK_SECRET
    # Org id, ожидаемый в envelope (не доверять одному JSON без сверки с credential).
    tracker_webhook_organization_id: str = ""  # TRACKER_WEBHOOK_ORGANIZATION_ID


@lru_cache
def get_settings() -> Settings:
    return Settings()
