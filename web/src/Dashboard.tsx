import { useEffect, useMemo, useState } from "react";
import { api } from "./api";
import BudgetCard from "./BudgetCard";
import { CHART_CSS, colorMap, NONE, shownIds } from "./chartColors";
import { formatCents, formatDate, formatEuro } from "./format";
import { linkProps } from "./nav";

type Comparison = { label: string; income_cents: number; expense_cents: number };
type Summary = {
  income_cents: number;
  expense_cents: number;
  savings_cents: number;
  savings_rate: number | null;
  transfer_cents: number;
  investment_cents: number;
  uncategorized_count: number;
  uncategorized_in_cents: number;
  uncategorized_out_cents: number;
  previous: Comparison | null;
  average: Comparison | null;
};
type CategoryRow = {
  id: number | null;
  name: string;
  expense_cents: number;
  share: number;
  previous_cents: number | null;
  average_cents: number | null;
  children: { id: number; name: string; expense_cents: number }[];
};
type Month = {
  month: string;
  date_from: string;
  date_to: string;
  label: string;
  income_cents: number;
  expense_cents: number;
  savings_cents: number;
  by_category: Record<string, number>;
};
type Mode = "calendar" | "salary";
type Monthly = { mode: Mode; categories: { id: number; name: string }[]; months: Month[] };
type Period = { key: string; date_from: string; date_to: string; label: string; estimated_end: boolean };
type PeriodInfo = { mode: Mode; payday: number; current: Period; match: Period | null; previous: Period | null; next: Period | null };
type Range2 = { from: string; to: string };
type Merchant = { counterparty: string; expense_cents: number; count: number; category: string | null };
type Range = { first: string | null; last: string | null };

const card = "rounded-lg border border-gray-200 bg-white p-5 dark:border-gray-800 dark:bg-gray-900";
const chip = "rounded-md px-2.5 py-1 text-sm";
const MONTHS_SHORT = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];

const pad = (n: number) => String(n).padStart(2, "0");
const iso = (y: number, m: number, d: number) => `${y}-${pad(m)}-${pad(d)}`;
const lastDay = (y: number, m: number) => new Date(y, m, 0).getDate();
const monthBounds = (y: number, m: number) => ({ from: iso(y, m, 1), to: iso(y, m, lastDay(y, m)) });
const shiftMonth = (y: number, m: number, d: number) => {
  const i = y * 12 + (m - 1) + d;
  return [Math.floor(i / 12), (i % 12) + 1] as const;
};
const euro = formatEuro;
const percent = (x: number) => `${Math.round(x * 100)} %`;

/** Zeitraum aus der URL; ohne Angabe null → aktueller Zeitraum laut Einstellung. */
function readPeriod(): Range2 | null {
  const p = new URLSearchParams(window.location.search);
  if (p.has("from") || p.has("to")) return { from: p.get("from") ?? "", to: p.get("to") ?? "" };
  return null;
}

const asRange = (p: Period): Range2 => ({ from: p.date_from, to: p.date_to });
const dayMonth = (iso: string) => `${iso.slice(8, 10)}.${iso.slice(5, 7)}.`;

function txLink(params: Record<string, string | number | null | undefined>) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") p.set(k, String(v));
  return `/buchungen?${p}`;
}

/** Veränderung als Text mit Pfeil – nie nur über Farbe. */
function Delta({ now, before, label }: { now: number; before: number; label: string }) {
  if (before === 0) return <span className="text-gray-500">{label}: {euro(before)}</span>;
  const d = (now - before) / Math.abs(before);
  const arrow = Math.abs(d) < 0.005 ? "→" : d > 0 ? "▲" : "▼";
  return (
    <span className="text-gray-500">
      {label}: {euro(before)}{" "}
      <span className="text-gray-700 dark:text-gray-300">
        ({arrow} {d > 0 ? "+" : ""}
        {Math.round(d * 100)} %)
      </span>
    </span>
  );
}

export default function Dashboard() {
  const [period, setPeriod] = useState<Range2 | null>(readPeriod);
  const [info, setInfo] = useState<PeriodInfo | null>(null);
  const [settingsVersion, setSettingsVersion] = useState(0);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [cats, setCats] = useState<CategoryRow[]>([]);
  const [monthly, setMonthly] = useState<Monthly | null>(null);
  const [merchants, setMerchants] = useState<Merchant[]>([]);
  const [range, setRange] = useState<Range>({ first: null, last: null });
  const [error, setError] = useState<string | null>(null);

  const qs = new URLSearchParams();
  if (period?.from) qs.set("date_from", period.from);
  if (period?.to) qs.set("date_to", period.to);
  const q = qs.toString();
  // genau ein Zeitraum (Kalendermonat bzw. Gehaltszeitraum) gewählt? Nur wenn die Antwort zum Bereich passt.
  const match = info?.match && period && info.match.date_from === period.from && info.match.date_to === period.to ? info.match : null;
  const salary = info?.mode === "salary";

  // Diagramm: 12 Zeiträume bis zum Ende des Bereichs (bzw. letzter Buchung bei „Gesamt“)
  const chartEnd = period ? period.to || range.last || new Date().toISOString().slice(0, 10) : null;

  useEffect(() => {
    api<Range>("/api/analytics/range").then(setRange).catch(() => {});
  }, []);

  useEffect(() => {
    api<PeriodInfo>(`/api/periods?${period ? q : ""}`)
      .then((i) => {
        setInfo(i);
        if (!period) setPeriod(asRange(i.current));
      })
      .catch((e) => setError((e as Error).message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, period === null, settingsVersion]);

  const changeSettings = async (mode: Mode, payday: number) => {
    try {
      await api("/api/periods/settings", { method: "PUT", json: { mode, payday } });
      const i = await api<PeriodInfo>("/api/periods");
      setInfo(i);
      setPeriod(asRange(i.current));
      setSettingsVersion((v) => v + 1);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  useEffect(() => {
    if (!period) return;
    const p = new URLSearchParams();
    if (period.from) p.set("from", period.from);
    if (period.to) p.set("to", period.to);
    window.history.replaceState(null, "", `/${p.toString() ? `?${p}` : ""}`);
    Promise.all([
      api<Summary>(`/api/analytics/summary?${q}`),
      api<CategoryRow[]>(`/api/analytics/categories?${q}`),
      api<Merchant[]>(`/api/analytics/merchants?${q}&limit=10`),
    ])
      .then(([s, c, m]) => {
        setSummary(s);
        setCats(c);
        setMerchants(m);
        setError(null);
      })
      .catch((e) => setError((e as Error).message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, period === null, settingsVersion]);

  useEffect(() => {
    if (!chartEnd) return;
    api<Monthly>(`/api/analytics/monthly?end_date=${chartEnd}&months=12`)
      .then(setMonthly)
      .catch((e) => setError((e as Error).message));
  }, [chartEnd, settingsVersion]);

  // Reihenfolge nach Summe, „Ohne Kategorie“ zuletzt (oben im Stapel, am Ende der Legende)
  const order = useMemo(() => {
    const ids = (monthly?.categories ?? []).map((c) => String(c.id));
    return [...ids.filter((id) => id !== NONE), ...ids.filter((id) => id === NONE)];
  }, [monthly]);
  const color = useMemo(() => colorMap(order), [order]);

  const now = new Date();
  const y = now.getFullYear();
  const currentLabel = salary ? "Aktueller Zeitraum" : "Dieser Monat";
  const presets = [
    { label: currentLabel, ...(info ? asRange(info.current) : monthBounds(y, now.getMonth() + 1)) },
    { label: "Letzte 12 Monate", from: monthBounds(...shiftMonth(y, now.getMonth() + 1, -11)).from, to: monthBounds(y, now.getMonth() + 1).to },
    { label: "Dieses Jahr", from: `${y}-01-01`, to: `${y}-12-31` },
    { label: "Letztes Jahr", from: `${y - 1}-01-01`, to: `${y - 1}-12-31` },
    { label: "Gesamt", from: "", to: "" },
  ];
  const activePreset = period ? presets.find((p) => p.from === period.from && p.to === period.to) : undefined;
  const title = !period
    ? ""
    : match
      ? match.label
      : activePreset
        ? activePreset.label
        : `${period.from ? formatDate(period.from) : "Anfang"} – ${period.to ? formatDate(period.to) : "heute"}`;
  const prevLabel = salary ? "Vorzeitraum" : "Vormonat";

  const empty = range.first === null;

  return (
    <div className="viz-root space-y-6">
      <style>{CHART_CSS}</style>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          {match && info?.previous && (
            <button
              className={`${chip} hover:bg-gray-200 dark:hover:bg-gray-800`}
              aria-label={salary ? "Vorheriger Zeitraum" : "Vorheriger Monat"}
              onClick={() => setPeriod(asRange(info.previous!))}
            >
              ‹
            </button>
          )}
          <h2 className="text-xl font-semibold tabular-nums">{title}</h2>
          {match && info?.next && (
            <button
              className={`${chip} hover:bg-gray-200 dark:hover:bg-gray-800`}
              aria-label={salary ? "Nächster Zeitraum" : "Nächster Monat"}
              onClick={() => setPeriod(asRange(info.next!))}
            >
              ›
            </button>
          )}
        </div>
        <div className="flex flex-wrap gap-1">
          {presets.map((p) => (
            <button
              key={p.label}
              onClick={() => setPeriod({ from: p.from, to: p.to })}
              className={`${chip} ${
                activePreset?.label === p.label
                  ? "bg-gray-200 font-medium dark:bg-gray-800"
                  : "text-gray-600 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-900"
              }`}
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>

      {info && <PeriodSettings info={info} onChange={changeSettings} />}

      {error && <p className="text-sm text-red-600">{error}</p>}

      {!period ? null : empty ? (
        <section className={card}>
          <p className="text-sm text-gray-500">
            Noch keine Buchungen. <a className="underline" {...linkProps("/import")}>Daten importieren oder von Trade Republic abrufen</a>.
          </p>
        </section>
      ) : (
        <>
          {summary && <Kpis s={summary} month={!!match} period={period} />}

          {match && <BudgetCard periodKey={match.key} version={settingsVersion} />}

          <section className={card}>
            <h3 className="font-semibold">{monthly?.mode === "salary" ? "Ausgaben pro Gehaltszeitraum" : "Ausgaben pro Monat"}</h3>
            <p className="text-sm text-gray-500">
              {monthly?.mode === "salary"
                ? "Die letzten 12 Zeiträume von Gehalt zu Gehalt (beschriftet mit dem Gehaltstag)"
                : "12 Monate"}{" "}
              bis {monthly?.months.length ? formatDate(monthly.months[monthly.months.length - 1].date_to) : "…"}, gestapelt nach
              Kategorie. Klick auf einen Balken wählt den Zeitraum aus.
            </p>
            {monthly && (
              <MonthlyChart data={monthly} color={color} selected={match?.key ?? null} onSelect={(m) => setPeriod({ from: m.date_from, to: m.date_to })} />
            )}
          </section>

          <div className="grid gap-6 lg:grid-cols-5">
            <section className={`${card} lg:col-span-3`}>
              <h3 className="font-semibold">Ausgaben nach Kategorie</h3>
              <p className="text-sm text-gray-500">
                {match
                  ? salary
                    ? "Mit Vergleich zum Vorzeitraum und zum Durchschnitt der 6 Zeiträume davor. "
                    : "Mit Vergleich zum Vormonat und zum Durchschnitt der 6 Monate davor. "
                  : ""}
                Klick zeigt die Buchungen.
              </p>
              <CategoryBars rows={cats} color={color} month={!!match} period={period} prevLabel={prevLabel} />
            </section>
            <section className={`${card} lg:col-span-2`}>
              <h3 className="font-semibold">Top-10-Händler</h3>
              <p className="text-sm text-gray-500">Nach Ausgaben im Zeitraum, Erstattungen abgezogen.</p>
              <MerchantList rows={merchants} period={period} />
            </section>
          </div>
        </>
      )}
    </div>
  );
}

function Kpis({ s, month, period }: { s: Summary; month: boolean; period: { from: string; to: string } }) {
  const tile = "rounded-lg border border-gray-200 bg-white p-4 dark:border-gray-800 dark:bg-gray-900";
  const fedByTransfers = s.transfer_cents > 0 && s.income_cents < s.expense_cents;
  return (
    <div className="space-y-3">
      <div className="grid gap-4 sm:grid-cols-3">
        <div className={tile}>
          <div className="text-sm text-gray-500">Einnahmen</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{formatCents(s.income_cents)}</div>
          {month && s.previous && s.average && (
            <div className="mt-2 space-y-0.5 text-xs">
              <div><Delta now={s.income_cents} before={s.previous.income_cents} label={s.previous.label} /></div>
              <div><Delta now={s.income_cents} before={s.average.income_cents} label={s.average.label.replace(" davor", "")} /></div>
            </div>
          )}
        </div>
        <div className={tile}>
          <div className="text-sm text-gray-500">Ausgaben</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{formatCents(s.expense_cents)}</div>
          {month && s.previous && s.average && (
            <div className="mt-2 space-y-0.5 text-xs">
              <div><Delta now={s.expense_cents} before={s.previous.expense_cents} label={s.previous.label} /></div>
              <div><Delta now={s.expense_cents} before={s.average.expense_cents} label={s.average.label.replace(" davor", "")} /></div>
            </div>
          )}
        </div>
        <div className={tile}>
          <div className="text-sm text-gray-500">Gespart</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{formatCents(s.savings_cents)}</div>
          <div className="mt-2 text-xs text-gray-500">
            Sparquote{" "}
            <span className="font-medium text-gray-700 dark:text-gray-300">
              {s.savings_rate === null ? "–" : percent(s.savings_rate)}
            </span>
          </div>
        </div>
      </div>
      <p className="text-xs text-gray-500">
        Nicht mitgezählt: Investments {formatCents(s.investment_cents)} · Umbuchungen zwischen eigenen Konten netto{" "}
        {formatCents(s.transfer_cents)}.
        {fedByTransfers &&
          " Das Konto wird per Umbuchung aufgefüllt – Einnahmen auf anderen Konten (z. B. Gehalt) sind hier noch nicht enthalten, die Sparquote ist daher nur bedingt aussagekräftig."}
      </p>
      {s.uncategorized_count > 0 && (
        <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm dark:border-amber-900 dark:bg-amber-950">
          ⚠ {s.uncategorized_count} {s.uncategorized_count === 1 ? "Buchung" : "Buchungen"} ohne Kategorie ({formatCents(s.uncategorized_out_cents)} /{" "}
          +{formatCents(s.uncategorized_in_cents)}) {s.uncategorized_count === 1 ? "zählt" : "zählen"} vorerst als Ausgabe bzw. Einnahme.{" "}
          <a className="underline" {...linkProps(txLink({ category: "none", from: period.from, to: period.to }))}>
            Ansehen
          </a>{" "}
          ·{" "}
          <a className="underline" {...linkProps("/kategorien")}>
            Zuordnen
          </a>
        </p>
      )}
    </div>
  );
}

/** Pfad für einen Balken mit abgerundeten oberen Ecken (unten bündig an der Grundlinie). */
function topRounded(x: number, y: number, w: number, h: number, r: number) {
  const rr = Math.min(r, w / 2, h);
  return `M${x},${y + h}V${y + rr}Q${x},${y} ${x + rr},${y}H${x + w - rr}Q${x + w},${y} ${x + w},${y + rr}V${y + h}Z`;
}

function niceStep(max: number) {
  const raw = max / 4;
  const mag = 10 ** Math.floor(Math.log10(raw || 1));
  const f = raw / mag;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * mag;
}

function MonthlyChart({
  data,
  color,
  selected,
  onSelect,
}: {
  data: Monthly;
  color: (id: string) => string;
  selected: string | null;
  onSelect: (m: Month) => void;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const ids = data.categories.map((c) => String(c.id));
  const order = [...ids.filter((id) => id !== NONE), ...ids.filter((id) => id === NONE)];
  const shown = shownIds(order);
  const names = new Map(data.categories.map((c) => [String(c.id), c.name]));
  const hasOther = order.some((id) => !shown.has(id));
  const legend = [
    ...order.filter((id) => shown.has(id) && id !== NONE),
    ...(hasOther ? ["other"] : []),
    ...order.filter((id) => id === NONE),
  ];

  // Segmente je Monat: gezeigte Kategorien einzeln, Rest als „Weitere“; nur positive Ausgaben stapeln
  const stacks = data.months.map((m) => {
    const segs: { id: string; cents: number }[] = [];
    let other = 0;
    for (const id of order) {
      const v = m.by_category[id] ?? 0;
      if (v <= 0 || id === NONE) continue;
      if (shown.has(id)) segs.push({ id, cents: v });
      else other += v;
    }
    if (other > 0) segs.push({ id: "other", cents: other });
    const none = m.by_category[NONE] ?? 0;
    if (none > 0) segs.push({ id: NONE, cents: none });
    return segs;
  });
  const max = Math.max(1, ...stacks.map((s) => s.reduce((a, b) => a + b.cents, 0)));
  const step = niceStep(max);
  const top = Math.ceil(max / step) * step;

  const W = 760;
  const H = 250;
  const L = 64;
  const B = 26;
  const T = 8;
  const plotH = H - B - T;
  const band = (W - L) / data.months.length;
  const barW = Math.min(36, band * 0.62);
  const yOf = (c: number) => T + plotH - (c / top) * plotH;
  const label = (id: string) => (id === "other" ? "Weitere" : names.get(id) ?? id);
  const fill = (id: string) => (id === "other" ? "var(--series-other)" : color(id));

  return (
    <div className="mt-3">
      <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-gray-600 dark:text-gray-400">
        {legend.map((id) => (
          <span key={id} className="flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: fill(id) }} />
            {label(id)}
          </span>
        ))}
        <button className="ml-auto text-xs underline" onClick={() => setTable((t) => !t)}>
          {table ? "Als Diagramm" : "Als Tabelle"}
        </button>
      </div>

      {table ? (
        <div className="overflow-x-auto">
          <table className="w-full text-right text-xs tabular-nums">
            <thead className="text-gray-500">
              <tr>
                <th className="py-1 pr-3 text-left font-normal">{data.mode === "salary" ? "Zeitraum" : "Monat"}</th>
                {legend.map((id) => (
                  <th key={id} className="py-1 pr-3 font-normal">{label(id)}</th>
                ))}
                <th className="py-1 font-normal">Summe</th>
              </tr>
            </thead>
            <tbody>
              {data.months.map((m, i) => (
                <tr key={m.month} className="border-t border-gray-100 dark:border-gray-800">
                  <td className="py-1 pr-3 text-left">{data.mode === "salary" ? m.label : `${MONTHS_SHORT[Number(m.month.slice(5)) - 1]} ${m.month.slice(0, 4)}`}</td>
                  {legend.map((id) => (
                    <td key={id} className="py-1 pr-3">{euro(stacks[i].find((s) => s.id === id)?.cents ?? 0)}</td>
                  ))}
                  <td className="py-1 font-medium">{euro(m.expense_cents)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="relative">
          <svg
            viewBox={`0 0 ${W} ${H}`}
            className="w-full"
            role="img"
            aria-label={`Ausgaben pro ${data.mode === "salary" ? "Gehaltszeitraum" : "Monat"}, gestapelt nach Kategorie`}
          >
            {Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step).map((v) => (
              <g key={v}>
                <line x1={L} x2={W} y1={yOf(v)} y2={yOf(v)} stroke="var(--grid)" strokeWidth={1} />
                <text x={L - 8} y={yOf(v) + 4} textAnchor="end" fontSize={11} className="fill-gray-500">
                  {euro(v)}
                </text>
              </g>
            ))}
            {data.months.map((m, i) => {
              const x = L + i * band + (band - barW) / 2;
              let acc = 0;
              const segs = stacks[i];
              const isSel = selected === m.month;
              return (
                <g
                  key={m.month}
                  onMouseEnter={() => setHover(i)}
                  onMouseLeave={() => setHover(null)}
                  onClick={() => onSelect(m)}
                  className="cursor-pointer"
                  opacity={selected && !isSel && hover !== i ? 0.55 : 1}
                >
                  <rect x={L + i * band} y={T} width={band} height={plotH + B} fill="transparent" />
                  {segs.map((s, j) => {
                    const y0 = yOf(acc + s.cents);
                    const h = yOf(acc) - y0;
                    acc += s.cents;
                    // oberstes Segment mit runden Ecken; darunter je 2px Abstand zum nächsten
                    return j === segs.length - 1 ? (
                      <path key={s.id} d={topRounded(x, y0, barW, h, 4)} fill={fill(s.id)} />
                    ) : (
                      <rect key={s.id} x={x} y={y0 + 2} width={barW} height={Math.max(0, h - 2)} fill={fill(s.id)} />
                    );
                  })}
                  <text
                    x={x + barW / 2}
                    y={H - 8}
                    textAnchor="middle"
                    fontSize={11}
                    className={isSel ? "fill-gray-900 font-semibold dark:fill-gray-100" : "fill-gray-500"}
                  >
                    {data.mode === "salary" ? (
                      dayMonth(m.date_from)
                    ) : (
                      <>
                        {MONTHS_SHORT[Number(m.month.slice(5)) - 1]}
                        {m.month.endsWith("-01") || i === 0 ? ` ${m.month.slice(2, 4)}` : ""}
                      </>
                    )}
                  </text>
                </g>
              );
            })}
            <line x1={L} x2={W} y1={yOf(0)} y2={yOf(0)} stroke="currentColor" strokeOpacity={0.3} />
          </svg>
          {hover !== null && (
            <div
              className="pointer-events-none absolute top-2 z-10 w-56 rounded-md border border-gray-200 bg-white p-2 text-xs shadow-lg dark:border-gray-700 dark:bg-gray-900"
              style={{
                left: `${Math.min(70, ((L + (hover + 0.5) * band) / W) * 100 + 2)}%`,
              }}
            >
              <div className="mb-1 font-semibold">{data.months[hover].label}</div>
              {[...stacks[hover]].reverse().map((s) => (
                <div key={s.id} className="flex items-center justify-between gap-2">
                  <span className="flex items-center gap-1.5 truncate">
                    <span className="inline-block h-2 w-2 shrink-0 rounded-sm" style={{ background: fill(s.id) }} />
                    {label(s.id)}
                  </span>
                  <span className="tabular-nums">{euro(s.cents)}</span>
                </div>
              ))}
              <div className="mt-1 flex justify-between border-t border-gray-200 pt-1 font-medium dark:border-gray-700">
                <span>Ausgaben</span>
                <span className="tabular-nums">{euro(data.months[hover].expense_cents)}</span>
              </div>
              <div className="flex justify-between text-gray-500">
                <span>Einnahmen</span>
                <span className="tabular-nums">{euro(data.months[hover].income_cents)}</span>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function CategoryBars({
  rows,
  color,
  month,
  period,
  prevLabel,
}: {
  rows: CategoryRow[];
  color: (id: string) => string;
  month: boolean;
  period: { from: string; to: string };
  prevLabel: string;
}) {
  const visible = rows.filter((r) => r.expense_cents > 0);
  const max = Math.max(1, ...visible.map((r) => r.expense_cents));
  if (visible.length === 0) return <p className="mt-3 text-sm text-gray-500">Keine Ausgaben im Zeitraum.</p>;
  return (
    <ul className="mt-4 space-y-3">
      {visible.map((r) => {
        const id = r.id === null ? NONE : String(r.id);
        const href = txLink({ category: r.id ?? "none", from: period.from, to: period.to });
        return (
          <li key={id}>
            <a {...linkProps(href)} className="group block rounded-md p-1 -m-1 hover:bg-gray-50 dark:hover:bg-gray-800/50">
              <div className="flex items-baseline justify-between gap-3 text-sm">
                <span className="flex items-center gap-2 font-medium">
                  <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: color(id) }} />
                  {r.name}
                  <span className="font-normal text-gray-500">{percent(r.share)}</span>
                </span>
                <span className="tabular-nums">{formatCents(r.expense_cents)}</span>
              </div>
              <div className="mt-1 h-2 rounded-r bg-gray-100 dark:bg-gray-800">
                <div className="h-2 rounded-r" style={{ width: `${(r.expense_cents / max) * 100}%`, background: "var(--series-1)" }} />
              </div>
              <div className="mt-1 flex flex-wrap justify-between gap-x-3 text-xs">
                <span className="truncate text-gray-500">
                  {r.children
                    .slice(0, 3)
                    .map((c) => `${c.name} ${euro(c.expense_cents)}`)
                    .join(" · ")}
                </span>
                {month && r.previous_cents !== null && r.average_cents !== null && (
                  <span className="flex gap-3">
                    <Delta now={r.expense_cents} before={r.previous_cents} label={prevLabel} />
                    <Delta now={r.expense_cents} before={r.average_cents} label="Ø" />
                  </span>
                )}
              </div>
            </a>
          </li>
        );
      })}
    </ul>
  );
}

function MerchantList({ rows, period }: { rows: Merchant[]; period: { from: string; to: string } }) {
  const max = Math.max(1, ...rows.map((r) => r.expense_cents));
  if (rows.length === 0) return <p className="mt-3 text-sm text-gray-500">Keine Ausgaben im Zeitraum.</p>;
  return (
    <ol className="mt-4 space-y-2.5">
      {rows.map((r, i) => (
        <li key={r.counterparty}>
          <a
            {...linkProps(txLink({ q: r.counterparty, from: period.from, to: period.to }))}
            className="block rounded-md p-1 -m-1 hover:bg-gray-50 dark:hover:bg-gray-800/50"
          >
            <div className="flex items-baseline justify-between gap-3 text-sm">
              <span className="truncate">
                <span className="mr-1.5 text-gray-400 tabular-nums">{i + 1}.</span>
                {r.counterparty}
              </span>
              <span className="shrink-0 tabular-nums">{formatCents(r.expense_cents)}</span>
            </div>
            <div className="mt-1 flex items-center gap-2">
              <div className="h-1.5 flex-1 rounded-r bg-gray-100 dark:bg-gray-800">
                <div className="h-1.5 rounded-r" style={{ width: `${(r.expense_cents / max) * 100}%`, background: "var(--series-1)" }} />
              </div>
              <span className="w-28 shrink-0 truncate text-right text-xs text-gray-500">
                {r.count}× {r.category ?? ""}
              </span>
            </div>
          </a>
        </li>
      ))}
    </ol>
  );
}


/** Umschalter Kalendermonat / Gehaltszeitraum und Zahltag. */
function PeriodSettings({ info, onChange }: { info: PeriodInfo; onChange: (mode: Mode, payday: number) => void }) {
  const salary = info.mode === "salary";
  const opt = (active: boolean) =>
    `px-2.5 py-1 ${active ? "bg-gray-200 font-medium dark:bg-gray-800" : "text-gray-600 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-900"}`;
  return (
    <div className="-mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-gray-500">
      <span>Zeitraum:</span>
      <div className="inline-flex overflow-hidden rounded-md border border-gray-200 dark:border-gray-800" role="group" aria-label="Zeitraum">
        <button className={opt(!salary)} aria-pressed={!salary} onClick={() => salary && onChange("calendar", info.payday)}>
          Kalendermonat
        </button>
        <button className={opt(salary)} aria-pressed={salary} onClick={() => !salary && onChange("salary", info.payday)}>
          Von Gehalt zu Gehalt
        </button>
      </div>
      {salary && (
        <>
          <label className="flex items-center gap-1.5">
            Gehalt kommt am
            <select
              className="rounded-md border border-gray-300 bg-white px-1.5 py-0.5 text-gray-900 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100"
              value={info.payday}
              onChange={(e) => onChange("salary", Number(e.target.value))}
              aria-label="Zahltag"
            >
              {Array.from({ length: 31 }, (_, i) => i + 1).map((d) => (
                <option key={d} value={d}>
                  {d}.
                </option>
              ))}
            </select>
          </label>
          <span className="text-xs">
            Beginn = Gehaltseingang (Kategorie „Gehalt“), sonst der Zahltag – am Wochenende oder Feiertag der Werktag davor.
          </span>
        </>
      )}
    </div>
  );
}
