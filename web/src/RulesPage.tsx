import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import CategorySelect from "./CategorySelect";
import { formatCents, formatDate } from "./format";

type Field = "counterparty" | "purpose" | "any_text" | "raw_type" | "mcc" | "amount";
type Operator = "contains" | "equals" | "regex" | "amount_range";
type RuleIn = {
  field: Field;
  operator: Operator;
  value: string;
  category_id: number;
  priority?: number;
  amount_min_cents?: number | null;
  amount_max_cents?: number | null;
};
type Rule = RuleIn & { id: number; is_system: boolean; enabled: boolean; category: string; priority: number };
type Stats = { total: number; by_source: Record<string, number>; uncategorized: number; uncategorized_sum_cents: number };
type Group = {
  counterparty: string | null;
  count: number;
  sum_cents: number;
  last_date: string;
  raw_types: string[];
  mcc_codes: string[];
};
type TestResult = {
  n_matches: number;
  n_would_change: number;
  samples: { id: number; booking_date: string; counterparty: string | null; net_cents: number; category: string | null }[];
};
type OwnAccounts = { ibans: string[]; names: string[] };

const FIELDS: Record<Field, string> = {
  any_text: "Gegenpartei oder Zweck",
  counterparty: "Gegenpartei",
  purpose: "Verwendungszweck",
  raw_type: "Buchungstyp",
  mcc: "MCC-Code",
  amount: "Betrag",
};
const OPERATORS: Record<Operator, string> = {
  contains: "enthält",
  equals: "ist genau",
  regex: "Regulärer Ausdruck",
  amount_range: "liegt zwischen (von..bis €)",
};
const TYPE_LABELS: Record<string, string> = {
  CARD_TRANSACTION: "Karte",
  CARD_TRANSACTION_INTERNATIONAL: "Karte (Ausland)",
  TRANSFER_DIRECT_DEBIT_INBOUND: "Lastschrift",
  TRANSFER_INBOUND: "Überweisung ein",
  TRANSFER_INSTANT_INBOUND: "Echtzeit ein",
  CUSTOMER_INBOUND: "Einzahlung",
  TRANSFER_OUTBOUND: "Überweisung aus",
  TRANSFER_INSTANT_OUTBOUND: "Echtzeit aus",
  CUSTOMER_OUTBOUND_REQUEST: "Auszahlung",
};

const card = "rounded-lg border border-gray-200 bg-white p-5 dark:border-gray-800 dark:bg-gray-900";
const btn =
  "rounded-md bg-gray-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-gray-700 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-gray-300";
const btnSecondary =
  "rounded-md border border-gray-300 px-3 py-1.5 text-sm hover:bg-gray-100 disabled:opacity-50 dark:border-gray-700 dark:hover:bg-gray-800";
const input =
  "rounded-md border border-gray-300 bg-white px-2 py-1 text-sm dark:border-gray-700 dark:bg-gray-900";

const toCents = (s: string) => (s.trim() ? Math.round(Number(s.replace(",", ".")) * 100) : null);

export default function RulesPage() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [rules, setRules] = useState<Rule[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    const [s, g, r] = await Promise.all([
      api<Stats>("/api/categorize/stats"),
      api<Group[]>("/api/categorize/uncategorized?limit=100"),
      api<Rule[]>("/api/rules"),
    ]);
    setStats(s);
    setGroups(g);
    setRules(r);
  }, []);

  useEffect(() => {
    reload().catch((e) => setError((e as Error).message));
  }, [reload]);

  async function run(action: () => Promise<string>) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      setMessage(await action());
      await reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const createRule = (rule: RuleIn) =>
    run(async () => {
      const r = await api<{ changed: number }>("/api/rules", { method: "POST", json: rule });
      return `Regel gespeichert – ${r.changed} Buchungen neu zugeordnet.`;
    });

  const own = rules.filter((r) => !r.is_system);
  const system = rules.filter((r) => r.is_system);
  const categorized = stats ? stats.total - stats.uncategorized : 0;

  return (
    <div className="space-y-6">
      <section className={card}>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="font-semibold">Kategorisierung</h2>
            {stats && (
              <p className="mt-1 text-sm text-gray-500">
                {categorized} von {stats.total} Buchungen haben eine Kategorie
                {stats.total > 0 && ` (${Math.round((categorized / stats.total) * 100)} %)`}
                {" · "}nach Typ {stats.by_source.type ?? 0}, Regel {stats.by_source.rule ?? 0}, MCC{" "}
                {stats.by_source.mcc ?? 0}, manuell {stats.by_source.manual ?? 0}
              </p>
            )}
          </div>
          <button
            className={btnSecondary}
            disabled={busy}
            onClick={() =>
              run(async () => {
                const r = await api<{ checked: number; changed: number }>("/api/categorize/recompute", {
                  method: "POST",
                });
                return `${r.checked} Buchungen geprüft, ${r.changed} geändert. Manuell gesetzte bleiben unverändert.`;
              })
            }
          >
            Alle neu berechnen
          </button>
        </div>
        {message && <p className="mt-3 text-sm text-emerald-600 dark:text-emerald-400">✓ {message}</p>}
        {error && <p className="mt-3 text-sm text-red-600">{error}</p>}
      </section>

      <section className={card}>
        <h2 className="font-semibold">Ohne Kategorie</h2>
        <p className="mt-1 text-sm text-gray-500">
          Kategorie wählen legt eine Regel „Gegenpartei ist genau …“ an und ordnet alle passenden Buchungen zu.
          Überweisungen an dich selbst erkennt die App über „Eigene Konten“ unten.
        </p>
        {groups.length === 0 ? (
          <p className="mt-3 text-sm text-gray-500">Alles zugeordnet. 🎉</p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-gray-500">
                <tr>
                  <th className="py-1 pr-3 font-normal">Gegenpartei</th>
                  <th className="py-1 pr-3 font-normal">Art</th>
                  <th className="py-1 pr-3 text-right font-normal">Anzahl</th>
                  <th className="py-1 pr-3 text-right font-normal">Summe</th>
                  <th className="py-1 pr-3 font-normal">Zuletzt</th>
                  <th className="py-1 font-normal">Kategorie</th>
                </tr>
              </thead>
              <tbody>
                {groups.map((g) => (
                  <tr key={g.counterparty ?? ""} className="border-t border-gray-100 dark:border-gray-800">
                    <td className="max-w-xs truncate py-1.5 pr-3">{g.counterparty ?? <i className="text-gray-400">ohne Namen</i>}</td>
                    <td className="py-1.5 pr-3 text-xs text-gray-500">
                      {g.raw_types.map((t) => TYPE_LABELS[t] ?? t).join(", ")}
                      {g.mcc_codes.length > 0 && ` · MCC ${g.mcc_codes.join(", ")}`}
                    </td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{g.count}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{formatCents(g.sum_cents)}</td>
                    <td className="py-1.5 pr-3 whitespace-nowrap">{formatDate(g.last_date)}</td>
                    <td className="py-1.5">
                      <CategorySelect
                        value={null}
                        disabled={busy || !g.counterparty}
                        onChange={(id) =>
                          id &&
                          g.counterparty &&
                          createRule({ field: "counterparty", operator: "equals", value: g.counterparty, category_id: id })
                        }
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className={card}>
        <h2 className="font-semibold">Eigene Regeln</h2>
        <p className="mt-1 text-sm text-gray-500">
          Kleinere Priorität wird zuerst geprüft. Eigene Regeln (Standard 100) gehen den mitgelieferten (500) vor.
        </p>
        <NewRuleForm onSave={createRule} busy={busy} />
        {own.length > 0 && (
          <RuleTable
            rules={own}
            busy={busy}
            onToggle={(r) =>
              run(async () => {
                await api(`/api/rules/${r.id}`, { method: "PATCH", json: { enabled: !r.enabled } });
                return r.enabled ? "Regel deaktiviert." : "Regel aktiviert.";
              })
            }
            onDelete={(r) =>
              run(async () => {
                const res = await api<{ changed: number }>(`/api/rules/${r.id}`, { method: "DELETE" });
                return `Regel gelöscht – ${res.changed} Buchungen neu zugeordnet.`;
              })
            }
          />
        )}
      </section>

      <OwnAccountsCard busy={busy} run={run} />

      <section className={card}>
        <details>
          <summary className="cursor-pointer font-semibold">Mitgelieferte Händlerregeln ({system.length})</summary>
          <p className="mt-1 text-sm text-gray-500">
            Gelten für Kartenzahlungen und Lastschriften, nicht für Überweisungen. Regeln ab Priorität 900 (z. B.
            PayPal) greifen erst, wenn der MCC-Code nichts liefert.
          </p>
          <RuleTable
            rules={system}
            busy={busy}
            onToggle={(r) =>
              run(async () => {
                await api(`/api/rules/${r.id}`, { method: "PATCH", json: { enabled: !r.enabled } });
                return r.enabled ? `„${r.value}“ deaktiviert.` : `„${r.value}“ aktiviert.`;
              })
            }
          />
        </details>
      </section>
    </div>
  );
}

function NewRuleForm({ onSave, busy }: { onSave: (r: RuleIn) => void; busy: boolean }) {
  const [field, setField] = useState<Field>("any_text");
  const [operator, setOperator] = useState<Operator>("contains");
  const [value, setValue] = useState("");
  const [categoryId, setCategoryId] = useState<number | null>(null);
  const [priority, setPriority] = useState("100");
  const [minEur, setMinEur] = useState("");
  const [maxEur, setMaxEur] = useState("");
  const [test, setTest] = useState<TestResult | null>(null);
  const [testError, setTestError] = useState<string | null>(null);

  const isAmount = field === "amount";
  const rule: RuleIn | null =
    categoryId && (value.trim() || isAmount)
      ? {
          field,
          operator: isAmount ? "amount_range" : operator,
          value: isAmount ? `${minEur}..${maxEur}` : value,
          category_id: categoryId,
          priority: Number(priority) || 100,
          amount_min_cents: isAmount ? null : toCents(minEur),
          amount_max_cents: isAmount ? null : toCents(maxEur),
        }
      : null;
  const key = JSON.stringify(rule);

  useEffect(() => {
    setTest(null);
    setTestError(null);
    if (!rule) return;
    const t = setTimeout(() => {
      api<TestResult>("/api/rules/test", { method: "POST", json: rule })
        .then(setTest)
        .catch((e) => setTestError((e as Error).message));
    }, 300);
    return () => clearTimeout(t);
  }, [key]);

  return (
    <div className="mt-4 rounded-md bg-gray-50 p-3 dark:bg-gray-950">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        Wenn
        <select className={input} value={field} onChange={(e) => setField(e.target.value as Field)}>
          {Object.entries(FIELDS).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        {!isAmount && (
          <>
            <select className={input} value={operator} onChange={(e) => setOperator(e.target.value as Operator)}>
              {(["contains", "equals", "regex"] as Operator[]).map((k) => (
                <option key={k} value={k}>
                  {OPERATORS[k]}
                </option>
              ))}
            </select>
            <input
              className={`${input} w-48`}
              placeholder={field === "mcc" ? "z. B. 5411" : "Suchtext"}
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
          </>
        )}
        <span className="text-gray-500">{isAmount ? "zwischen" : "und Betrag zwischen"}</span>
        <input className={`${input} w-20`} placeholder="von €" value={minEur} onChange={(e) => setMinEur(e.target.value)} />
        <input className={`${input} w-20`} placeholder="bis €" value={maxEur} onChange={(e) => setMaxEur(e.target.value)} />
        → <CategorySelect value={categoryId} onChange={setCategoryId} />
        <label className="flex items-center gap-1 text-gray-500">
          Priorität
          <input className={`${input} w-16`} value={priority} onChange={(e) => setPriority(e.target.value)} />
        </label>
        <button
          className={btn}
          disabled={busy || !rule || !!testError}
          onClick={() => {
            if (!rule) return;
            onSave(rule);
            setValue("");
            setMinEur("");
            setMaxEur("");
          }}
        >
          Regel speichern
        </button>
      </div>
      <p className="mt-1 text-xs text-gray-500">
        Beträge mit Vorzeichen: Ausgaben sind negativ (z. B. von -50 bis -10). Groß-/Kleinschreibung egal.
      </p>
      {testError && <p className="mt-2 text-sm text-red-600">{testError}</p>}
      {test && (
        <div className="mt-2 text-sm">
          <p className="text-gray-600 dark:text-gray-400">
            Trifft {test.n_matches} Buchungen, davon würden {test.n_would_change} eine neue Kategorie bekommen.
          </p>
          {test.samples.length > 0 && (
            <ul className="mt-1 text-xs text-gray-500">
              {test.samples.map((s) => (
                <li key={s.id}>
                  {formatDate(s.booking_date)} · {s.counterparty ?? "–"} · {formatCents(s.net_cents)} · jetzt:{" "}
                  {s.category ?? "ohne"}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

function RuleTable({
  rules,
  busy,
  onToggle,
  onDelete,
}: {
  rules: Rule[];
  busy: boolean;
  onToggle: (r: Rule) => void;
  onDelete?: (r: Rule) => void;
}) {
  const amount = (r: Rule) =>
    r.amount_min_cents != null || r.amount_max_cents != null
      ? ` · Betrag ${r.amount_min_cents != null ? formatCents(r.amount_min_cents) : "…"} bis ${
          r.amount_max_cents != null ? formatCents(r.amount_max_cents) : "…"
        }`
      : "";
  return (
    <div className="mt-3 overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-gray-500">
          <tr>
            <th className="py-1 pr-3 font-normal">Prio</th>
            <th className="py-1 pr-3 font-normal">Bedingung</th>
            <th className="py-1 pr-3 font-normal">Kategorie</th>
            <th className="py-1 font-normal" />
          </tr>
        </thead>
        <tbody>
          {rules.map((r) => (
            <tr key={r.id} className={`border-t border-gray-100 dark:border-gray-800 ${r.enabled ? "" : "opacity-50"}`}>
              <td className="py-1 pr-3 tabular-nums">{r.priority}</td>
              <td className="py-1 pr-3">
                {FIELDS[r.field]} {OPERATORS[r.operator]} <code className="text-xs">„{r.value}“</code>
                <span className="text-xs text-gray-500">{amount(r)}</span>
              </td>
              <td className="py-1 pr-3">{r.category}</td>
              <td className="py-1 text-right whitespace-nowrap">
                <button className="text-xs text-gray-500 hover:underline" disabled={busy} onClick={() => onToggle(r)}>
                  {r.enabled ? "deaktivieren" : "aktivieren"}
                </button>
                {onDelete && (
                  <button className="ml-3 text-xs text-red-600 hover:underline" disabled={busy} onClick={() => onDelete(r)}>
                    löschen
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function OwnAccountsCard({ busy, run }: { busy: boolean; run: (a: () => Promise<string>) => void }) {
  const [ibans, setIbans] = useState("");
  const [names, setNames] = useState("");

  useEffect(() => {
    api<OwnAccounts>("/api/settings/own-accounts")
      .then((o) => {
        setIbans(o.ibans.join("\n"));
        setNames(o.names.join("\n"));
      })
      .catch(() => {});
  }, []);

  const lines = (s: string) => s.split("\n").map((l) => l.trim()).filter(Boolean);

  return (
    <section className={card}>
      <h2 className="font-semibold">Eigene Konten</h2>
      <p className="mt-1 text-sm text-gray-500">
        Überweisungen von/an diese IBANs oder Namen werden als „Umbuchung“ markiert und zählen nicht als Einnahme oder
        Ausgabe. Nur hier auf dem Rechner gespeichert.
      </p>
      <div className="mt-3 grid gap-4 sm:grid-cols-2">
        <label className="text-sm">
          IBANs (eine pro Zeile)
          <textarea
            className={`${input} mt-1 block h-24 w-full font-mono`}
            value={ibans}
            onChange={(e) => setIbans(e.target.value)}
            placeholder="DE00 0000 0000 0000 0000 00"
          />
        </label>
        <label className="text-sm">
          Namen, wie sie in Überweisungen stehen (einer pro Zeile)
          <textarea
            className={`${input} mt-1 block h-24 w-full`}
            value={names}
            onChange={(e) => setNames(e.target.value)}
            placeholder="Vorname Nachname"
          />
        </label>
      </div>
      <button
        className={`${btn} mt-3`}
        disabled={busy}
        onClick={() =>
          run(async () => {
            const r = await api<{ own: OwnAccounts; changed: number }>("/api/settings/own-accounts", {
              method: "PUT",
              json: { ibans: lines(ibans), names: lines(names) },
            });
            setIbans(r.own.ibans.join("\n"));
            setNames(r.own.names.join("\n"));
            return `Gespeichert – ${r.changed} Buchungen neu zugeordnet.`;
          })
        }
      >
        Speichern
      </button>
    </section>
  );
}
