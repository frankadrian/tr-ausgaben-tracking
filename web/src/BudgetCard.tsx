import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { formatCents, formatDate, formatEuro } from "./format";
import { linkProps } from "./nav";

type Meter = { budget_cents: number; spent_cents: number; ratio: number; status: "ok" | "warn" | "over" };
type Budget = Meter & { category_id: number; name: string; color: string | null };
type Candidate = { category_id: number; name: string; suggestion_cents: number };
type Budgets = {
  month: string;
  mode: "calendar" | "salary";
  date_from: string;
  date_to: string;
  label: string;
  elapsed_ratio: number | null;
  days_left: number | null;
  overall: Meter | null;
  overall_suggestion_cents: number;
  total_budget_cents: number;
  total_spent_cents: number;
  items: Budget[];
  candidates: Candidate[];
};

const card = "rounded-lg border border-gray-200 bg-white p-5 dark:border-gray-800 dark:bg-gray-900";
const input = "w-28 rounded-md border border-gray-300 bg-white px-2 py-1 text-right text-sm tabular-nums dark:border-gray-700 dark:bg-gray-900";
const btnSecondary =
  "rounded-md border border-gray-300 px-3 py-1.5 text-sm hover:bg-gray-100 disabled:opacity-50 dark:border-gray-700 dark:hover:bg-gray-800";

const STATUS = {
  ok: { bar: "bg-emerald-500", text: "text-emerald-700 dark:text-emerald-400", dot: "bg-emerald-500" },
  warn: { bar: "bg-amber-500", text: "text-amber-700 dark:text-amber-400", dot: "bg-amber-500" },
  over: { bar: "bg-red-500", text: "text-red-700 dark:text-red-400", dot: "bg-red-500" },
};

/** „250“, „250,50“ oder „1.250“ → Cent; null bei ungültiger Eingabe. */
export function parseEuro(text: string): number | null {
  const t = text.trim().replace(/\s|€/g, "").replace(/\.(?=\d{3}(\D|$))/g, "").replace(",", ".");
  if (!/^\d+(\.\d{1,2})?$/.test(t)) return null;
  const cents = Math.round(Number(t) * 100);
  return cents > 0 ? cents : null;
}

/** Volle Euro ohne Nachkommastellen, sonst exakt (Budget 400,50 € nicht als „401 €“). */
const euroExact = (cents: number) => (cents % 100 ? formatCents(cents) : formatEuro(cents));

const addDays = (iso: string, n: number) => {
  const d = new Date(`${iso}T00:00:00`);
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

const toInput = (cents: number) => (cents % 100 ? (cents / 100).toFixed(2).replace(".", ",") : String(cents / 100));

function statusText(b: Meter) {
  const left = b.budget_cents - Math.max(b.spent_cents, 0);
  if (b.status === "over") return `${formatEuro(-left)} überschritten`;
  if (b.status === "warn") return `knapp – noch ${formatEuro(left)}`;
  return `noch ${formatEuro(left)}`;
}

function Bar({ b, elapsed, large }: { b: Meter; elapsed: number | null; large?: boolean }) {
  const pct = Math.min(b.ratio, 1) * 100;
  return (
    <div className={`relative rounded-full bg-gray-100 dark:bg-gray-800 ${large ? "h-3.5" : "h-2.5"}`}>
      <div className={`h-full rounded-full ${STATUS[b.status].bar}`} style={{ width: `${pct}%` }} />
      {elapsed !== null && (
        <div
          className={`absolute -top-1 w-0.5 bg-gray-500 dark:bg-gray-400 ${large ? "h-5.5" : "h-4.5"}`}
          style={{ left: `${elapsed * 100}%` }}
          title="Heute: so viel vom Zeitraum ist vorbei"
        />
      )}
    </div>
  );
}

function Editor({ data, onChange }: { data: Budgets; onChange: () => void }) {
  const [values, setValues] = useState<Record<number, string>>(() =>
    Object.fromEntries(data.items.map((b) => [b.category_id, toInput(b.budget_cents)])),
  );
  const [adding, setAdding] = useState("");
  const [overall, setOverall] = useState(data.overall ? toInput(data.overall.budget_cents) : "");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setValues(Object.fromEntries(data.items.map((b) => [b.category_id, toInput(b.budget_cents)])));
    setOverall(data.overall ? toInput(data.overall.budget_cents) : "");
  }, [data]);

  const save = async (id: number | "total", text: string) => {
    const cents = parseEuro(text);
    if (cents === null) return setError("Bitte einen Betrag größer 0 eingeben, z. B. 250 oder 99,50.");
    setError(null);
    try {
      await api(`/api/budgets/${id}`, { method: "PUT", json: { monthly_cents: cents } });
      onChange();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const remove = async (id: number | "total") => {
    await fetch(`/api/budgets/${id}`, { method: "DELETE" });
    onChange();
  };
  const add = async () => {
    const c = data.candidates.find((c) => String(c.category_id) === adding);
    if (!c) return;
    await save(c.category_id, toInput(c.suggestion_cents || 10000));
    setAdding("");
  };

  return (
    <div className="mt-4 space-y-3 rounded-md bg-gray-50 p-3 text-sm dark:bg-gray-950">
      <div className="flex items-center gap-2 border-b border-gray-200 pb-3 dark:border-gray-800">
        <span className="flex-1">
          <span className="font-medium">Alle Ausgaben</span>
          <span className="ml-2 text-xs text-gray-500">
            Gesamtbudget {data.mode === "salary" ? "von Gehalt zu Gehalt" : "für den Monat"}
          </span>
        </span>
        <input
          className={input}
          value={overall}
          placeholder={data.overall_suggestion_cents ? toInput(data.overall_suggestion_cents) : ""}
          aria-label="Gesamtbudget in Euro"
          onChange={(e) => setOverall(e.target.value)}
          onBlur={(e) => {
            const v = e.target.value.trim();
            if (v && v !== (data.overall ? toInput(data.overall.budget_cents) : "")) save("total", v);
          }}
          onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
        />
        <span className="text-gray-500">€</span>
        {data.overall ? (
          <button className="px-1 text-gray-500 hover:text-red-600" aria-label="Gesamtbudget entfernen" onClick={() => remove("total")}>
            ✕
          </button>
        ) : (
          <span className="w-5" />
        )}
      </div>
      {!data.overall && data.overall_suggestion_cents > 0 && (
        <p className="-mt-1 text-xs text-gray-500">
          Vorschlag: {formatEuro(data.overall_suggestion_cents)} (Ø Ausgaben der letzten 3 {data.mode === "salary" ? "Zeiträume" : "Monate"}, aufgerundet)
        </p>
      )}
      {data.overall && data.total_budget_cents > data.overall.budget_cents && (
        <p className="-mt-1 text-xs text-amber-700 dark:text-amber-400">
          Die Kategorie-Budgets ergeben zusammen {euroExact(data.total_budget_cents)} – mehr als das Gesamtbudget.
        </p>
      )}
      {data.items.length > 0 && (
        <ul className="space-y-2">
          {data.items.map((b) => (
            <li key={b.category_id} className="flex items-center gap-2">
              <span className="flex-1">{b.name}</span>
              <input
                className={input}
                value={values[b.category_id] ?? ""}
                aria-label={`Budget ${b.name} in Euro`}
                onChange={(e) => setValues({ ...values, [b.category_id]: e.target.value })}
                onBlur={(e) => e.target.value !== toInput(b.budget_cents) && save(b.category_id, e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
              />
              <span className="text-gray-500">€</span>
              <button className="px-1 text-gray-500 hover:text-red-600" aria-label={`Budget ${b.name} entfernen`} onClick={() => remove(b.category_id)}>
                ✕
              </button>
            </li>
          ))}
        </ul>
      )}
      {data.candidates.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <select
            className="rounded-md border border-gray-300 bg-white px-2 py-1 dark:border-gray-700 dark:bg-gray-900"
            value={adding}
            onChange={(e) => setAdding(e.target.value)}
            aria-label="Kategorie für neues Budget"
          >
            <option value="">Kategorie wählen …</option>
            {data.candidates.map((c) => (
              <option key={c.category_id} value={c.category_id}>
                {c.name}
                {c.suggestion_cents ? ` (Ø ${formatEuro(c.suggestion_cents)})` : ""}
              </option>
            ))}
          </select>
          <button className={btnSecondary} disabled={!adding} onClick={add}>
            Budget hinzufügen
          </button>
          <span className="text-xs text-gray-500">Vorschlag: Ø der letzten 3 {data.mode === "salary" ? "Zeiträume" : "Monate"}, aufgerundet</span>
        </div>
      )}
      {error && <p className="text-red-600">{error}</p>}
    </div>
  );
}

/** „noch 760 € für 14 Tage · ca. 54 € pro Tag“ – nur im laufenden Zeitraum und solange noch etwas übrig ist. */
function perDay(b: Meter, days: number | null) {
  const left = b.budget_cents - Math.max(b.spent_cents, 0);
  if (days === null || left <= 0) return null;
  return `${formatEuro(left)} für ${days === 1 ? "heute" : `${days} Tage`} · ca. ${formatEuro(left / days)} pro Tag`;
}

export default function BudgetCard({ periodKey, version }: { periodKey: string; version: number }) {
  const [data, setData] = useState<Budgets | null>(null);
  const [editing, setEditing] = useState(false);

  const load = useCallback(() => {
    api<Budgets>(`/api/budgets?month=${periodKey}`).then(setData).catch(() => setData(null));
    // version: neu laden, wenn sich die Zeitraum-Einstellung ändert
  }, [periodKey, version]);
  useEffect(load, [load]);

  if (!data) return null;
  const { date_from: from, date_to: to } = data;
  const salary = data.mode === "salary";
  const any = data.overall !== null || data.items.length > 0;
  const elapsed =
    data.elapsed_ratio !== null
      ? `${Math.round(data.elapsed_ratio * 100)} % des ${salary ? "Zeitraums" : "Monats"} vorbei` +
        (salary ? ` · nächstes Gehalt ${data.days_left === 1 ? "morgen" : `am ${formatDate(addDays(to, 1))}`}` : "")
      : null;
  const summary = data.overall
    ? elapsed
    : data.items.length
      ? `${formatEuro(data.total_spent_cents)} von ${formatEuro(data.total_budget_cents)} ausgegeben` + (elapsed ? ` · ${elapsed}` : "")
      : salary
        ? "Obergrenze von Gehalt zu Gehalt für alle Ausgaben oder je Kategorie – mit Ampel, wie viel noch übrig ist."
        : "Monatliche Obergrenze für alle Ausgaben oder je Kategorie – mit Ampel, wie viel schon ausgegeben ist.";
  const daily = data.overall ? perDay(data.overall, data.days_left) : null;

  return (
    <section className={card}>
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="font-semibold">Budgets{salary ? ` · ${data.label}` : ""}</h3>
          {summary && <p className="text-sm text-gray-500">{summary}</p>}
        </div>
        <button className={btnSecondary} onClick={() => setEditing(!editing)}>
          {editing ? "Fertig" : any ? "Bearbeiten" : "Budget festlegen"}
        </button>
      </div>

      {data.overall && (
        <div className="mt-4">
          <div className="mb-1.5 flex flex-wrap items-baseline justify-between gap-2">
            <a className="flex items-center gap-1.5 font-medium hover:underline" {...linkProps(`/buchungen?direction=out&from=${from}&to=${to}`)}>
              <span className={`h-2 w-2 rounded-full ${STATUS[data.overall.status].dot}`} />
              Alle Ausgaben
            </a>
            <span className="tabular-nums">
              <span className="text-lg font-semibold">{formatCents(Math.max(data.overall.spent_cents, 0))}</span>
              <span className="text-gray-500"> / {euroExact(data.overall.budget_cents)}</span>
            </span>
          </div>
          <Bar b={data.overall} elapsed={data.elapsed_ratio} large />
          <div className={`mt-1 text-xs ${STATUS[data.overall.status].text}`}>
            {Math.round(data.overall.ratio * 100)} % · {statusText(data.overall)}
          </div>
          {daily && (
            <p className="mt-2 text-sm">
              Noch <span className="font-semibold tabular-nums">{daily}</span>
            </p>
          )}
        </div>
      )}

      {data.items.length > 0 && (
        <ul className={`mt-4 grid gap-x-8 gap-y-4 sm:grid-cols-2 ${data.overall ? "border-t border-gray-100 pt-4 dark:border-gray-800" : ""}`}>
          {data.items.map((b) => (
            <li key={b.category_id}>
              <div className="mb-1 flex items-baseline justify-between gap-2 text-sm">
                <a className="flex items-center gap-1.5 font-medium hover:underline" {...linkProps(`/buchungen?category=${b.category_id}&from=${from}&to=${to}`)}>
                  <span className={`h-2 w-2 rounded-full ${STATUS[b.status].dot}`} />
                  {b.name}
                </a>
                <span className="tabular-nums text-gray-600 dark:text-gray-400">
                  {formatCents(Math.max(b.spent_cents, 0))} / {euroExact(b.budget_cents)}
                </span>
              </div>
              <Bar b={b} elapsed={data.elapsed_ratio} />
              <div className={`mt-1 text-xs ${STATUS[b.status].text}`}>
                {Math.round(b.ratio * 100)} % · {statusText(b)}
              </div>
            </li>
          ))}
        </ul>
      )}

      {editing && <Editor data={data} onChange={load} />}
    </section>
  );
}
