import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api";
import { categoryLabel, useCategories } from "./categories";
import CategorySelect from "./CategorySelect";
import { formatCents, formatDate } from "./format";

type Tx = {
  id: number;
  booking_date: string;
  account_id: number;
  account: string;
  counterparty: string | null;
  purpose: string | null;
  raw_type: string | null;
  amount_cents: number;
  fee_cents: number;
  tax_cents: number;
  net_cents: number;
  category_id: number | null;
  category_source: "none" | "type" | "rule" | "mcc" | "manual";
  mcc_code: string | null;
  symbol: string | null;
  shares: number | null;
};
type Page = {
  total: number;
  page: number;
  page_size: number;
  sum_cents: number;
  sum_in_cents: number;
  sum_out_cents: number;
  items: Tx[];
};
type Account = { id: number; name: string; n_transactions: number };
type Suggestion = { field: string; operator: string; value: string; category_id: number; n_similar: number };

type Filters = {
  from: string;
  to: string;
  account: string;
  category: string;
  min: string;
  max: string;
  direction: string;
  q: string;
  sort: string;
  page: number;
};

const EMPTY: Filters = { from: "", to: "", account: "", category: "", min: "", max: "", direction: "", q: "", sort: "date_desc", page: 1 };
const PAGE_SIZE = 50;

const SOURCE_LABEL: Record<Tx["category_source"], string> = {
  none: "ohne Kategorie",
  type: "automatisch nach Buchungstyp",
  rule: "automatisch per Regel",
  mcc: "automatisch per MCC-Code",
  manual: "manuell gesetzt",
};

const card = "rounded-lg border border-gray-200 bg-white p-5 dark:border-gray-800 dark:bg-gray-900";
const input = "rounded-md border border-gray-300 bg-white px-2 py-1 text-sm dark:border-gray-700 dark:bg-gray-900";
const btnSecondary =
  "rounded-md border border-gray-300 px-3 py-1.5 text-sm hover:bg-gray-100 disabled:opacity-50 dark:border-gray-700 dark:hover:bg-gray-800";
const btn =
  "rounded-md bg-gray-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-gray-700 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-gray-300";

function readUrl(): Filters {
  const p = new URLSearchParams(window.location.search);
  return {
    ...EMPTY,
    ...Object.fromEntries([...p.entries()].filter(([k]) => k in EMPTY && k !== "page")),
    page: Number(p.get("page")) || 1,
  };
}

function writeUrl(f: Filters) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(f)) {
    if (v !== EMPTY[k as keyof Filters] && v !== "") p.set(k, String(v));
  }
  const qs = p.toString();
  window.history.replaceState(null, "", `${window.location.pathname}${qs ? `?${qs}` : ""}`);
}

const iso = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

function presets(): { label: string; from: string; to: string }[] {
  const now = new Date();
  const y = now.getFullYear();
  const m = now.getMonth();
  return [
    { label: "Alle", from: "", to: "" },
    { label: "Dieser Monat", from: iso(new Date(y, m, 1)), to: iso(new Date(y, m + 1, 0)) },
    { label: "Letzter Monat", from: iso(new Date(y, m - 1, 1)), to: iso(new Date(y, m, 0)) },
    { label: "Letzte 3 Monate", from: iso(new Date(y, m - 2, 1)), to: iso(new Date(y, m + 1, 0)) },
    { label: "Dieses Jahr", from: `${y}-01-01`, to: `${y}-12-31` },
    { label: "Letztes Jahr", from: `${y - 1}-01-01`, to: `${y - 1}-12-31` },
  ];
}

const toCents = (s: string) => {
  const n = Number(s.replace(",", "."));
  return s.trim() && Number.isFinite(n) ? String(Math.round(n * 100)) : "";
};

export default function TransactionsPage() {
  const [filters, setFilters] = useState<Filters>(readUrl);
  const [qInput, setQInput] = useState(filters.q);
  const [data, setData] = useState<Page | null>(null);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [suggestion, setSuggestion] = useState<Suggestion | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const cats = useCategories();

  const update = (patch: Partial<Filters>) => setFilters((f) => ({ ...f, page: 1, ...patch }));

  useEffect(() => {
    api<Account[]>("/api/accounts").then(setAccounts).catch(() => {});
  }, []);

  // Suche erst nach kurzer Tipppause
  useEffect(() => {
    const t = setTimeout(() => {
      if (qInput !== filters.q) update({ q: qInput });
    }, 300);
    return () => clearTimeout(t);
  }, [qInput, filters.q]);

  const query = useMemo(() => {
    const p = new URLSearchParams({ sort: filters.sort, page: String(filters.page), page_size: String(PAGE_SIZE) });
    if (filters.from) p.set("date_from", filters.from);
    if (filters.to) p.set("date_to", filters.to);
    if (filters.account) p.set("account_id", filters.account);
    if (filters.category) p.set("category", filters.category);
    if (toCents(filters.min)) p.set("min_cents", toCents(filters.min));
    if (toCents(filters.max)) p.set("max_cents", toCents(filters.max));
    if (filters.direction) p.set("direction", filters.direction);
    if (filters.q.trim()) p.set("q", filters.q.trim());
    return p.toString();
  }, [filters]);

  // Export: dieselben Filter, alle Seiten
  const exportQuery = useMemo(() => {
    const p = new URLSearchParams(query);
    p.delete("page");
    p.delete("page_size");
    return p.toString();
  }, [query]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api<Page>(`/api/transactions?${query}`));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [query]);

  useEffect(() => {
    writeUrl(filters);
    load();
  }, [filters, load]);

  async function assign(tx: Tx, categoryId: number | null) {
    setNotice(null);
    try {
      const r = await api<{ category_id: number | null; category_source: Tx["category_source"]; suggestion: Suggestion | null }>(
        `/api/transactions/${tx.id}/category`,
        { method: "PUT", json: { category_id: categoryId } },
      );
      setData((d) =>
        d && {
          ...d,
          items: d.items.map((t) =>
            t.id === tx.id ? { ...t, category_id: r.category_id, category_source: r.category_source } : t,
          ),
        },
      );
      setSuggestion(r.suggestion && r.suggestion.n_similar > 0 ? r.suggestion : null);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function createRule(s: Suggestion) {
    try {
      const r = await api<{ changed: number }>("/api/rules", {
        method: "POST",
        json: { field: s.field, operator: s.operator, value: s.value, category_id: s.category_id },
      });
      setSuggestion(null);
      setNotice(`Regel gespeichert – ${r.changed} Buchungen neu zugeordnet.`);
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  const active = JSON.stringify({ ...filters, page: 1, sort: "" }) !== JSON.stringify({ ...EMPTY, sort: "" });
  const preset = presets().find((p) => p.from === filters.from && p.to === filters.to);

  return (
    <div className="space-y-4">
      <section className={card}>
        <div className="flex flex-wrap items-end gap-3 text-sm">
          <label className="flex flex-col gap-1">
            <span className="text-xs text-gray-500">Suche</span>
            <input
              className={`${input} w-56`}
              placeholder="Gegenpartei, Zweck, ISIN …"
              value={qInput}
              onChange={(e) => setQInput(e.target.value)}
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-gray-500">Zeitraum</span>
            <select
              className={input}
              value={preset?.label ?? "custom"}
              onChange={(e) => {
                const p = presets().find((x) => x.label === e.target.value);
                if (p) update({ from: p.from, to: p.to });
              }}
            >
              {presets().map((p) => (
                <option key={p.label}>{p.label}</option>
              ))}
              {!preset && <option value="custom">Eigener Zeitraum</option>}
            </select>
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-gray-500">von</span>
            <input type="date" className={input} value={filters.from} onChange={(e) => update({ from: e.target.value })} />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-gray-500">bis</span>
            <input type="date" className={input} value={filters.to} onChange={(e) => update({ to: e.target.value })} />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-gray-500">Kategorie</span>
            <select className={input} value={filters.category} onChange={(e) => update({ category: e.target.value })}>
              <option value="">Alle</option>
              <option value="none">Ohne Kategorie</option>
              {cats
                .filter((c) => c.parent_id === null)
                .sort((a, b) => a.id - b.id)
                .flatMap((p) => [p, ...cats.filter((c) => c.parent_id === p.id).sort((a, b) => a.id - b.id)])
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.parent_id ? `   ${c.name}` : c.name}
                  </option>
                ))}
            </select>
          </label>
          {accounts.length > 1 && (
            <label className="flex flex-col gap-1">
              <span className="text-xs text-gray-500">Konto</span>
              <select className={input} value={filters.account} onChange={(e) => update({ account: e.target.value })}>
                <option value="">Alle</option>
                {accounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="flex flex-col gap-1">
            <span className="text-xs text-gray-500">Richtung</span>
            <select className={input} value={filters.direction} onChange={(e) => update({ direction: e.target.value })}>
              <option value="">Ein & Aus</option>
              <option value="out">Ausgaben</option>
              <option value="in">Eingänge</option>
            </select>
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-gray-500">Betrag von / bis (€)</span>
            <span className="flex gap-1">
              <input className={`${input} w-20`} placeholder="-100" value={filters.min} onChange={(e) => update({ min: e.target.value })} />
              <input className={`${input} w-20`} placeholder="0" value={filters.max} onChange={(e) => update({ max: e.target.value })} />
            </span>
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-xs text-gray-500">Sortierung</span>
            <select className={input} value={filters.sort} onChange={(e) => update({ sort: e.target.value })}>
              <option value="date_desc">Neueste zuerst</option>
              <option value="date_asc">Älteste zuerst</option>
              <option value="amount_asc">Größte Ausgaben</option>
              <option value="amount_desc">Größte Eingänge</option>
            </select>
          </label>
          {active && (
            <button
              className={btnSecondary}
              onClick={() => {
                setQInput("");
                setFilters(EMPTY);
              }}
            >
              Filter zurücksetzen
            </button>
          )}
        </div>
      </section>

      {suggestion && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-sky-200 bg-sky-50 px-4 py-3 text-sm dark:border-sky-900 dark:bg-sky-950">
          <span>
            Regel daraus erstellen? Alle Buchungen von „{suggestion.value}“ →{" "}
            <b>{categoryLabel(cats, suggestion.category_id)}</b> ({suggestion.n_similar} weitere{" "}
            {suggestion.n_similar === 1 ? "Buchung" : "Buchungen"}, auch künftige)
          </span>
          <span className="flex gap-2">
            <button className={btnSecondary} onClick={() => setSuggestion(null)}>
              Nein, nur diese
            </button>
            <button className={btn} onClick={() => createRule(suggestion)}>
              Regel erstellen
            </button>
          </span>
        </div>
      )}
      {notice && <p className="text-sm text-emerald-600 dark:text-emerald-400">✓ {notice}</p>}
      {error && <p className="text-sm text-red-600">{error}</p>}

      <section className={card}>
        {data && (
          <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2 text-sm">
            <span className="text-gray-500">
              {data.total.toLocaleString("de-DE")} {data.total === 1 ? "Buchung" : "Buchungen"}
              {loading && " · lädt …"}
              {data.total > 0 && (
                <>
                  {" · "}
                  <a
                    className="underline hover:text-gray-900 dark:hover:text-gray-100"
                    href={`/api/transactions/export.csv?${exportQuery}`}
                    download
                    title="Alle Buchungen zu den aktuellen Filtern als CSV (Excel/Numbers)"
                  >
                    Als CSV exportieren
                  </a>
                </>
              )}
            </span>
            <span className="flex gap-4 tabular-nums">
              <span className="text-emerald-600">+{formatCents(data.sum_in_cents)}</span>
              <span>{formatCents(data.sum_out_cents)}</span>
              <span className="font-semibold">Saldo {formatCents(data.sum_cents)}</span>
            </span>
          </div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-gray-500">
              <tr>
                <th className="py-1 pr-3 font-normal">Datum</th>
                {accounts.length > 1 && <th className="py-1 pr-3 font-normal">Konto</th>}
                <th className="py-1 pr-3 font-normal">Gegenpartei / Zweck</th>
                <th className="py-1 pr-3 text-right font-normal">Betrag</th>
                <th className="py-1 font-normal">Kategorie</th>
              </tr>
            </thead>
            <tbody>
              {data?.items.map((t) => (
                <tr key={t.id} className="border-t border-gray-100 align-top dark:border-gray-800">
                  <td className="py-1.5 pr-3 whitespace-nowrap tabular-nums">{formatDate(t.booking_date)}</td>
                  {accounts.length > 1 && <td className="py-1.5 pr-3 text-xs text-gray-500">{t.account}</td>}
                  <td className="max-w-md py-1.5 pr-3">
                    <div className="truncate">{t.counterparty ?? "–"}</div>
                    <div className="truncate text-xs text-gray-500" title={t.purpose ?? undefined}>
                      {[
                        t.purpose && t.purpose !== t.counterparty ? t.purpose : null,
                        t.shares ? `${Math.abs(t.shares).toLocaleString("de-DE")} Stk.` : null,
                        t.symbol,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </div>
                  </td>
                  <td
                    className={`py-1.5 pr-3 text-right whitespace-nowrap tabular-nums ${t.net_cents > 0 ? "text-emerald-600" : ""}`}
                    title={
                      t.fee_cents || t.tax_cents
                        ? `Brutto ${formatCents(t.amount_cents)}, Gebühr ${formatCents(t.fee_cents)}, Steuer ${formatCents(t.tax_cents)}`
                        : undefined
                    }
                  >
                    {formatCents(t.net_cents)}
                  </td>
                  <td className="py-1.5">
                    <span className="flex items-center gap-1.5" title={SOURCE_LABEL[t.category_source]}>
                      <CategorySelect
                        value={t.category_id}
                        placeholder={t.category_source === "manual" ? "Automatisch zuordnen" : "Ohne Kategorie"}
                        onChange={(id) => assign(t, id)}
                        className={`max-w-52 rounded-md border bg-white px-1.5 py-0.5 text-xs dark:bg-gray-900 ${
                          t.category_id ? "border-gray-200 dark:border-gray-800" : "border-amber-300 dark:border-amber-800"
                        }`}
                      />
                      {t.category_source === "manual" && <span className="text-xs text-gray-400">✎</span>}
                    </span>
                  </td>
                </tr>
              ))}
              {data && data.items.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-6 text-center text-gray-500">
                    Keine Buchungen für diese Filter.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {data && pages > 1 && (
          <div className="mt-3 flex items-center justify-end gap-3 text-sm">
            <button
              className={btnSecondary}
              disabled={filters.page <= 1}
              onClick={() => setFilters((f) => ({ ...f, page: f.page - 1 }))}
            >
              ← Zurück
            </button>
            <span className="text-gray-500 tabular-nums">
              Seite {filters.page} von {pages}
            </span>
            <button
              className={btnSecondary}
              disabled={filters.page >= pages}
              onClick={() => setFilters((f) => ({ ...f, page: f.page + 1 }))}
            >
              Weiter →
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
