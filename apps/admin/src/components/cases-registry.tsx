"use client";

import {
  situationBadges,
  slaTone,
  slaToneLabel,
  type SlaTone,
} from "@/lib/case-indicators";
import { humanCaseStage, labelB2c, labelPipeline } from "@/lib/ui-labels";
import { SALES_BOARD_COLUMNS, salesBoardColumn } from "@/lib/sales-board";
import { useMemo, useState, type ReactNode } from "react";

export type RegistryCase = {
  id: string;
  pipeline_status: string;
  b2c_status: string;
  client_name: string | null;
  client_phone: string | null;
  expert_user_id: string | null;
  preferred_channel: string;
  max_linked: boolean;
  web_linked: boolean;
  next_action?: string | null;
  next_action_at?: string | null;
  waiting_on?: string | null;
  priority?: string | null;
  deadline_status?: string | null;
  is_test?: boolean;
  last_event?: string | null;
  last_interaction_at?: string | null;
  silent_days?: number;
  finance_attention?: "awaiting_invoice" | "payable" | null;
  loss_reason?: string | null;
  sales_board_column?: string | null;
  active_tariff?: string | null;
  order_summary?: {
    tariff?: string;
    amount_rub?: number;
    status?: string;
    invoice_status?: string;
  } | null;
};

const QUEUES: Array<{ id: string; label: string }> = [
  { id: "active", label: "Все активные" },
  { id: "mine", label: "Мои" },
  { id: "new", label: "Новые" },
  { id: "reply", label: "Требуют ответа" },
  { id: "today", label: "На сегодня" },
  { id: "overdue", label: "Просроченные" },
  { id: "docs", label: "Ждём документы" },
  { id: "payment", label: "Ждём оплату" },
  { id: "noconsent", label: "Без согласия" },
  { id: "conflicts", label: "Конфликты" },
  { id: "test", label: "Тестовые" },
];

const PAGE_SIZE = 40;

type SortKey =
  | "urgency"
  | "client"
  | "stage"
  | "channels"
  | "next_action"
  | "deadline"
  | "assignee"
  | "last_contact";

const URGENCY_RANK: Record<SlaTone, number> = {
  overdue: 0,
  soon: 1,
  today: 2,
  calm: 3,
  ok: 4,
  muted: 5,
};

function formatLastContact(value: string | null | undefined): string {
  if (!value) return "—";
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return "—";
  return dt.toLocaleString("ru-RU", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function compareCases(
  a: RegistryCase,
  b: RegistryCase,
  key: SortKey,
  dir: "asc" | "desc",
): number {
  const sign = dir === "asc" ? 1 : -1;
  const clientLabel = (c: RegistryCase) =>
    `${c.client_name ?? "Клиент"} ${caseCatalogLabel(c.id)}`.toLowerCase();
  const ts = (v: string | null | undefined) => {
    if (!v) return 0;
    const n = Date.parse(v);
    return Number.isNaN(n) ? 0 : n;
  };
  let cmp = 0;
  switch (key) {
    case "urgency":
      cmp = URGENCY_RANK[rowTone(a)] - URGENCY_RANK[rowTone(b)];
      break;
    case "client":
      cmp = clientLabel(a).localeCompare(clientLabel(b), "ru");
      break;
    case "stage":
      cmp = humanCaseStage(a.pipeline_status, a.b2c_status).localeCompare(
        humanCaseStage(b.pipeline_status, b.b2c_status),
        "ru",
      );
      break;
    case "channels":
      cmp =
        Number(b.max_linked) + Number(b.web_linked) - (Number(a.max_linked) + Number(a.web_linked));
      break;
    case "next_action":
      cmp = (a.next_action || "").localeCompare(b.next_action || "", "ru");
      break;
    case "deadline":
      cmp = ts(a.next_action_at) - ts(b.next_action_at);
      break;
    case "assignee":
      cmp = (a.expert_user_id || "zzz").localeCompare(b.expert_user_id || "zzz");
      break;
    case "last_contact":
      cmp = ts(a.last_interaction_at) - ts(b.last_interaction_at);
      break;
    default:
      cmp = 0;
  }
  if (cmp === 0) cmp = a.id.localeCompare(b.id);
  return cmp * sign;
}

function SortableTh({
  label,
  sortKey,
  activeKey,
  dir,
  onSort,
  filter,
}: {
  label: string;
  sortKey: SortKey;
  activeKey: SortKey;
  dir: "asc" | "desc";
  onSort: (k: SortKey) => void;
  filter?: ReactNode;
}) {
  const active = activeKey === sortKey;
  return (
    <th scope="col">
      <div className="registry-th">
        <button
          type="button"
          className={`registry-th__sort ${active ? "active" : ""}`}
          onClick={() => onSort(sortKey)}
          aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : "none"}
        >
          {label}
          {active ? (dir === "asc" ? " ▲" : " ▼") : ""}
        </button>
        {filter}
      </div>
    </th>
  );
}

function caseCatalogLabel(caseId: string): string {
  const hex = String(caseId || "").replace(/-/g, "").slice(-5);
  const n = Number.parseInt(hex, 16);
  if (!Number.isFinite(n) || n <= 0) return "—";
  return `ПС-${String(n).padStart(6, "0")}`;
}

function formatRelative(value: string | null | undefined): string {
  if (!value) return "Нет срока";
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return "Нет срока";
  const now = Date.now();
  const diff = dt.getTime() - now;
  const abs = Math.abs(diff);
  const mins = Math.round(abs / 60000);
  if (mins < 60) {
    return diff < 0 ? `${mins} мин назад` : `через ${mins} мин`;
  }
  const hours = Math.round(mins / 60);
  if (hours < 36) {
    return diff < 0 ? `${hours} ч назад` : `сегодня, ${dt.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}`;
  }
  return dt.toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
}

function rowTone(item: RegistryCase): SlaTone {
  return slaTone({
    waiting_on: item.waiting_on,
    priority: item.priority,
    deadline_status: item.deadline_status,
    is_test: item.is_test,
    pipeline_status: item.pipeline_status,
    b2c_status: item.b2c_status,
  });
}

function rowBadges(item: RegistryCase, meUserId: string) {
  return situationBadges(
    {
      waiting_on: item.waiting_on,
      priority: item.priority,
      deadline_status: item.deadline_status,
      is_test: item.is_test,
      pipeline_status: item.pipeline_status,
      b2c_status: item.b2c_status,
      expert_user_id: item.expert_user_id,
      max_linked: item.max_linked,
      web_linked: item.web_linked,
      silent_days: item.silent_days,
      consent_accepted: item.b2c_status === "lead" ? false : undefined,
      finance_attention: item.finance_attention,
    },
    { meUserId },
  );
}

export function CasesRegistry({
  cases,
  meUserId,
  meRole,
  q,
  onQ,
  filterPipeline,
  onFilterPipeline,
  filterChannel,
  onFilterChannel,
  filterPackage,
  onFilterPackage,
  packageOptions,
  pipelineOptions,
  queue,
  onQueue,
  busy,
  loading,
  onSearch,
  onOpen,
  onWriteMax,
  onTake,
  onSuggest,
  onRequestDocs,
  onMarkTest,
  onOpenFinance,
}: {
  cases: RegistryCase[];
  meUserId: string;
  meRole: string | null;
  q: string;
  onQ: (v: string) => void;
  filterPipeline: string;
  onFilterPipeline: (v: string) => void;
  filterChannel: string;
  onFilterChannel: (v: string) => void;
  filterPackage: string;
  onFilterPackage: (v: string) => void;
  packageOptions: Array<{ value: string; label: string }>;
  pipelineOptions: Array<{ value: string; label: string }>;
  queue: string;
  onQueue: (v: string) => void;
  busy: boolean;
  loading: boolean;
  onSearch: () => void;
  onOpen: (id: string) => void;
  onWriteMax: (id: string) => void;
  onTake: (id: string) => void;
  onSuggest: (id: string) => void;
  onRequestDocs: (id: string) => void;
  onMarkTest: (id: string, isTest: boolean) => void;
  /** Переход на вкладку Финансы (счета, не этап сделки). */
  onOpenFinance?: (opts?: { caseId?: string; queue?: string }) => void;
}) {
  const [page, setPage] = useState(0);
  const [menuId, setMenuId] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<"table" | "board">("table");
  const [sortKey, setSortKey] = useState<SortKey>("last_contact");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [colFilterStage, setColFilterStage] = useState("");
  const [colFilterChannel, setColFilterChannel] = useState<"" | "max" | "web" | "both">("");

  const toggleSort = (key: SortKey) => {
    setPage(0);
    if (sortKey === key) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir(key === "client" || key === "stage" ? "asc" : "desc");
    }
  };

  function financeQueueFor(item: RegistryCase): string {
    if (item.finance_attention === "awaiting_invoice") return "awaiting_invoice";
    if (item.waiting_on === "payment" || item.finance_attention === "payable") return "payable";
    return "all";
  }

  const tableRows = useMemo(() => {
    let rows = [...cases];
    if (colFilterStage) {
      rows = rows.filter((c) => c.pipeline_status === colFilterStage);
    }
    if (colFilterChannel === "max") {
      rows = rows.filter((c) => c.max_linked);
    } else if (colFilterChannel === "web") {
      rows = rows.filter((c) => c.web_linked);
    } else if (colFilterChannel === "both") {
      rows = rows.filter((c) => c.max_linked && c.web_linked);
    }
    rows.sort((a, b) => compareCases(a, b, sortKey, sortDir));
    return rows;
  }, [cases, colFilterStage, colFilterChannel, sortKey, sortDir]);

  const visible = tableRows.slice(0, (page + 1) * PAGE_SIZE);

  const boardColumns = useMemo(() => {
    const grouped: Record<string, RegistryCase[]> = {};
    for (const col of SALES_BOARD_COLUMNS) grouped[col.id] = [];
    for (const item of cases) {
      if (queue !== "test" && item.is_test) continue;
      const key = salesBoardColumn(item);
      if (!grouped[key]) grouped[key] = [];
      grouped[key].push(item);
    }
    return SALES_BOARD_COLUMNS.map((col) => ({
      ...col,
      items: grouped[col.id] || [],
    }));
  }, [cases, queue]);

  return (
    <section className="stack registry">
      <div className="registry-head">
        <h1>Реестр дел</h1>
        <div className="chip-row" role="group" aria-label="Вид реестра">
          <button
            type="button"
            className={viewMode === "table" ? "chip active" : "chip"}
            onClick={() => setViewMode("table")}
          >
            Таблица
          </button>
          <button
            type="button"
            className={viewMode === "board" ? "chip active" : "chip"}
            onClick={() => setViewMode("board")}
          >
            Канбан
          </button>
        </div>
      </div>
      <form
        className="filters registry-filters"
        onSubmit={(e) => {
          e.preventDefault();
          setPage(0);
          onSearch();
        }}
      >
        <input
          placeholder="Поиск клиента, ID, телефона"
          value={q}
          onChange={(e) => onQ(e.target.value)}
        />
        <select value={filterPipeline} onChange={(e) => onFilterPipeline(e.target.value)}>
          <option value="">Все этапы</option>
          {pipelineOptions.map((opt) => (
            <option key={opt.value} value={opt.value}>{opt.label}</option>
          ))}
        </select>
        <select value={filterChannel} onChange={(e) => onFilterChannel(e.target.value)}>
          <option value="">Все каналы</option>
          <option value="max_miniapp">MAX</option>
          <option value="web_cabinet">Веб</option>
          <option value="unset">Не выбран</option>
        </select>
        <select value={filterPackage} onChange={(e) => onFilterPackage(e.target.value)}>
          <option value="">Все услуги</option>
          {packageOptions.map((opt) => (
            <option key={opt.value} value={opt.value}>{opt.label}</option>
          ))}
        </select>
        <button type="submit">Найти</button>
      </form>

      <div className="chip-row registry-queues">
        {QUEUES.map((item) => (
          <button
            key={item.id}
            type="button"
            className={queue === item.id ? "chip active" : "chip"}
            onClick={() => {
              setPage(0);
              onQueue(item.id);
            }}
          >
            {item.label}
          </button>
        ))}
      </div>

      <div className="registry-layout registry-layout--full">
        <div className="registry-main">
          {loading ? (
            <div className="skeleton-stack" aria-busy="true">
              <div className="skeleton" />
              <div className="skeleton" />
              <div className="skeleton" />
            </div>
          ) : viewMode === "board" ? (
            <div className="sales-board" aria-label="Канбан сделок">
              {boardColumns.map((col) => (
                <div key={col.id} className="sales-board__col">
                  <header className="sales-board__head">
                    <strong>{col.label}</strong>
                    <span className="hint">{col.items.length}</span>
                  </header>
                  <div className="sales-board__cards">
                    {col.items.length === 0 ? (
                      <p className="hint sales-board__empty">Пусто</p>
                    ) : (
                      col.items.map((item) => {
                        const t = rowTone(item);
                        return (
                          <button
                            key={item.id}
                            type="button"
                            className={`sales-board__card sla-stripe sla-stripe--${t}`}
                            onClick={() => onOpen(item.id)}
                          >
                            <span className={`prio-dot prio-dot--${t}`} />
                            <strong>
                              {item.client_name ?? "Клиент"} · {caseCatalogLabel(item.id)}
                            </strong>
                            <span className="hint">
                              {item.next_action || humanCaseStage(item.pipeline_status, item.b2c_status)}
                            </span>
                            {item.active_tariff ? (
                              <span className="badge badge--muted">{item.active_tariff}</span>
                            ) : null}
                            {item.order_summary && item.sales_board_column?.startsWith("pay_") ? (
                              <span className="hint">
                                {Math.round(item.order_summary.amount_rub || 0)} ₽
                                {item.order_summary.invoice_status
                                  ? ` · ${item.order_summary.invoice_status}`
                                  : ""}
                              </span>
                            ) : null}
                            {item.loss_reason ? (
                              <span className="badge badge--muted">{item.loss_reason}</span>
                            ) : null}
                          </button>
                        );
                      })
                    )}
                  </div>
                </div>
              ))}
            </div>
          ) : tableRows.length === 0 ? (
            <p className="panel hint">В этой очереди дел нет. Смените фильтр или откройте «Тестовые».</p>
          ) : (
            <>
              <div className="queue-wrap registry-table-wrap">
                <table className="queue-table registry-table">
                  <thead>
                    <tr>
                      <SortableTh
                        label="Срочность"
                        sortKey="urgency"
                        activeKey={sortKey}
                        dir={sortDir}
                        onSort={toggleSort}
                      />
                      <SortableTh
                        label="Клиент / дело"
                        sortKey="client"
                        activeKey={sortKey}
                        dir={sortDir}
                        onSort={toggleSort}
                      />
                      <SortableTh
                        label="Этап"
                        sortKey="stage"
                        activeKey={sortKey}
                        dir={sortDir}
                        onSort={toggleSort}
                        filter={
                          <select
                            className="registry-th__filter"
                            value={colFilterStage}
                            aria-label="Фильтр по этапу"
                            onChange={(e) => {
                              setPage(0);
                              setColFilterStage(e.target.value);
                            }}
                            onClick={(e) => e.stopPropagation()}
                          >
                            <option value="">Все</option>
                            {pipelineOptions.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        }
                      />
                      <SortableTh
                        label="Каналы"
                        sortKey="channels"
                        activeKey={sortKey}
                        dir={sortDir}
                        onSort={toggleSort}
                        filter={
                          <select
                            className="registry-th__filter"
                            value={colFilterChannel}
                            aria-label="Фильтр по каналу"
                            onChange={(e) => {
                              setPage(0);
                              setColFilterChannel(e.target.value as "" | "max" | "web" | "both");
                            }}
                            onClick={(e) => e.stopPropagation()}
                          >
                            <option value="">Все</option>
                            <option value="max">MAX</option>
                            <option value="web">Сайт</option>
                            <option value="both">MAX и сайт</option>
                          </select>
                        }
                      />
                      <SortableTh
                        label="Следующий шаг"
                        sortKey="next_action"
                        activeKey={sortKey}
                        dir={sortDir}
                        onSort={toggleSort}
                      />
                      <SortableTh
                        label="Срок"
                        sortKey="deadline"
                        activeKey={sortKey}
                        dir={sortDir}
                        onSort={toggleSort}
                      />
                      <SortableTh
                        label="Последний контакт"
                        sortKey="last_contact"
                        activeKey={sortKey}
                        dir={sortDir}
                        onSort={toggleSort}
                      />
                      <SortableTh
                        label="Ответственный"
                        sortKey="assignee"
                        activeKey={sortKey}
                        dir={sortDir}
                        onSort={toggleSort}
                      />
                      <th scope="col">Действия</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visible.map((item) => {
                      const t = rowTone(item);
                      const badges = rowBadges(item, meUserId).filter(
                        (b) => b.kind !== "max" && b.kind !== "web",
                      );
                      return (
                      <tr
                        key={item.id}
                        className={`sla-stripe sla-stripe--${t}`}
                        onClick={() => onOpen(item.id)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            onOpen(item.id);
                          }
                        }}
                        tabIndex={0}
                        role="link"
                        title="Открыть дело"
                        style={{ cursor: "pointer" }}
                      >
                        <td>
                          <span className={`prio-dot prio-dot--${t}`} title={slaToneLabel(t)} />
                          <span className="prio-text">{slaToneLabel(t)}</span>
                        </td>
                        <td>
                          <strong>{item.client_name ?? "Клиент"} · {caseCatalogLabel(item.id)}</strong>
                          {badges.length > 0 ? (
                            <div className="situation-badges" style={{ marginTop: 4 }}>
                              {badges.map((b) =>
                                b.kind === "payment" && onOpenFinance ? (
                                  <button
                                    key={b.id}
                                    type="button"
                                    className={`badge badge--${b.kind} badge--clickable`}
                                    title={`${b.title} · открыть Финансы`}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      onOpenFinance({ caseId: item.id, queue: financeQueueFor(item) });
                                    }}
                                  >
                                    {b.label}
                                  </button>
                                ) : (
                                  <span key={b.id} className={`badge badge--${b.kind}`} title={b.title}>
                                    {b.label}
                                  </span>
                                ),
                              )}
                            </div>
                          ) : null}
                        </td>
                        <td>{humanCaseStage(item.pipeline_status, item.b2c_status)}</td>
                        <td>
                          <span className="channel-badges">
                            <span className={item.max_linked ? "badge on" : "badge"} title={item.max_linked ? "MAX привязан" : "MAX нет"}>MAX</span>
                            <span className={item.web_linked ? "badge on" : "badge"} title={item.web_linked ? "Веб-кабинет есть" : "Веб-кабинета нет"}>сайт</span>
                          </span>
                        </td>
                        <td>{item.next_action || "Уточнить ситуацию"}</td>
                        <td>
                          <span className={`deadline deadline--${item.deadline_status || "ok"}`}>
                            {formatRelative(item.next_action_at)}
                          </span>
                        </td>
                        <td className="registry-last-contact">
                          <time dateTime={item.last_interaction_at ?? undefined}>
                            {formatLastContact(item.last_interaction_at)}
                          </time>
                        </td>
                        <td>
                          {item.expert_user_id === meUserId
                            ? "Я"
                            : item.expert_user_id
                              ? "Назначен"
                              : "Не назначен"}
                        </td>
                        <td>
                          <div className="row-actions" onClick={(e) => e.stopPropagation()}>
                            <button type="button" className="ghost" onClick={() => onOpen(item.id)}>Открыть</button>
                            {onOpenFinance &&
                              (item.waiting_on === "payment" ||
                                item.finance_attention === "payable" ||
                                item.finance_attention === "awaiting_invoice") && (
                              <button
                                type="button"
                                className="ghost"
                                onClick={() =>
                                  onOpenFinance({ caseId: item.id, queue: financeQueueFor(item) })
                                }
                              >
                                Финансы
                              </button>
                            )}
                            {item.max_linked && (
                              <button type="button" className="ghost" onClick={() => onWriteMax(item.id)}>Написать</button>
                            )}
                            {item.expert_user_id !== meUserId && (
                              <button type="button" className="ghost" disabled={busy} onClick={() => onTake(item.id)}>В работу</button>
                            )}
                            <button
                              type="button"
                              className="ghost"
                              aria-label="Ещё"
                              onClick={() => setMenuId(menuId === item.id ? null : item.id)}
                            >
                              ⋮
                            </button>
                          </div>
                          {menuId === item.id && (
                            <div className="row-menu" onClick={(e) => e.stopPropagation()}>
                              <button type="button" className="linkish" onClick={() => { onSuggest(item.id); setMenuId(null); }}>
                                Подсказать шаг (DeepSeek)
                              </button>
                              <button type="button" className="linkish" onClick={() => { onRequestDocs(item.id); setMenuId(null); }}>
                                Запросить документы
                              </button>
                              {onOpenFinance && (
                                <button
                                  type="button"
                                  className="linkish"
                                  onClick={() => {
                                    onOpenFinance({ caseId: item.id, queue: financeQueueFor(item) });
                                    setMenuId(null);
                                  }}
                                >
                                  Открыть в Финансах
                                </button>
                              )}
                              {meRole === "admin" && (
                                <button type="button" className="linkish" onClick={() => { onMarkTest(item.id, !item.is_test); setMenuId(null); }}>
                                  {item.is_test ? "Убрать из тестовых" : "Пометить тестовым"}
                                </button>
                              )}
                            </div>
                          )}
                        </td>
                      </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <ul className="registry-cards">
                {visible.map((item) => {
                  const t = rowTone(item);
                  const badges = rowBadges(item, meUserId).filter(
                    (b) => b.kind !== "max" && b.kind !== "web",
                  );
                  return (
                  <li
                    key={item.id}
                    className={`registry-card sla-stripe sla-stripe--${t}`}
                    onClick={() => onOpen(item.id)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onOpen(item.id);
                      }
                    }}
                    tabIndex={0}
                    role="link"
                    title="Открыть дело"
                    style={{ cursor: "pointer" }}
                  >
                    <div className="registry-card__top">
                      <span className={`prio-dot prio-dot--${t}`} />
                      <strong>{slaToneLabel(t)}</strong>
                    </div>
                    <button type="button" className="linkish" onClick={() => onOpen(item.id)}>
                      {item.client_name ?? "Клиент"} · {caseCatalogLabel(item.id)}
                    </button>
                    {badges.length > 0 ? (
                      <div className="situation-badges" style={{ marginTop: 6 }}>
                        {badges.map((b) => (
                          <span key={b.id} className={`badge badge--${b.kind}`} title={b.title}>
                            {b.label}
                          </span>
                        ))}
                      </div>
                    ) : null}
                    <p>{humanCaseStage(item.pipeline_status, item.b2c_status)}</p>
                    <p>Следующий шаг: {item.next_action || "Уточнить ситуацию"}</p>
                    <p>Срок: {formatRelative(item.next_action_at)}</p>
                    <p>Последний контакт: {formatLastContact(item.last_interaction_at)}</p>
                    <p>
                      Ответственный:{" "}
                      {item.expert_user_id === meUserId
                        ? "я"
                        : item.expert_user_id
                          ? "назначен"
                          : "не назначен"}
                    </p>
                    <div className="row-actions" onClick={(e) => e.stopPropagation()}>
                      <button type="button" onClick={() => onOpen(item.id)}>Открыть дело</button>
                      {onOpenFinance &&
                        (item.waiting_on === "payment" ||
                          item.finance_attention === "payable" ||
                          item.finance_attention === "awaiting_invoice") && (
                        <button
                          type="button"
                          className="ghost"
                          onClick={() =>
                            onOpenFinance({ caseId: item.id, queue: financeQueueFor(item) })
                          }
                        >
                          Финансы
                        </button>
                      )}
                      {item.max_linked && (
                        <button type="button" className="ghost" onClick={() => onWriteMax(item.id)}>Написать</button>
                      )}
                    </div>
                  </li>
                  );
                })}
              </ul>

              {visible.length < tableRows.length && (
                <button type="button" className="ghost" onClick={() => setPage((n) => n + 1)}>
                  Показать ещё ({tableRows.length - visible.length})
                </button>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
}

export function buildPreviewFromSummary(item: RegistryCase): {
  id: string;
  stage: string;
  next_action?: string | null;
  next_action_at?: string | null;
  waiting_on?: string | null;
  last_event?: string | null;
  max_linked?: boolean;
  consent?: boolean;
  docs: Array<{ label: string; done: boolean }>;
} {
  return {
    id: item.id,
    stage: humanCaseStage(item.pipeline_status, item.b2c_status),
    next_action: item.next_action,
    next_action_at: item.next_action_at,
    waiting_on: item.waiting_on,
    last_event: item.last_event,
    max_linked: item.max_linked,
    consent: item.b2c_status !== "lead",
    docs: [
      { label: "Согласие ПДн", done: item.b2c_status !== "lead" },
      { label: "Выписка ИЛС", done: false },
      { label: "Трудовая / сведения о работе", done: false },
      { label: "Справки", done: item.waiting_on !== "archive" },
    ],
  };
}

export { caseCatalogLabel, labelB2c, labelPipeline };
