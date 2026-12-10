import { useEffect, useState } from "react";
import { formatCents, formatDate } from "./format";
import { linkProps } from "./nav";

type PriceChange = { date: string; old_cents: number; new_cents: number };
type Item = {
  key: string;
  counterparty: string;
  category: string | null;
  interval: string;
  interval_label: string;
  amount_cents: number;
  monthly_cents: number;
  variable: boolean;
  count: number;
  first_date: string;
  last_date: string;
  next_date: string | null;
  active: boolean;
  price_changes: PriceChange[];
};
type Data = {
  reference_date: string;
  monthly_total_cents: number;
  yearly_total_cents: number;
  active_count: number;
  items: Item[];
};

const card = "rounded-lg border border-gray-200 bg-white p-5 dark:border-gray-800 dark:bg-gray-900";
const tile = "rounded-lg border border-gray-200 bg-white p-4 dark:border-gray-800 dark:bg-gray-900";
const badge = "inline-block rounded px-1.5 py-0.5 text-xs font-medium";

function drilldown(it: Item) {
  const p = new URLSearchParams({ q: it.counterparty, from: it.first_date });
  return `/buchungen?${p}`;
}

function PriceBadge({ c }: { c: PriceChange }) {
  const up = c.new_cents > c.old_cents;
  return (
    <span
      className={`${badge} ${
        up
          ? "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300"
          : "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
      }`}
      title={`Preisänderung am ${formatDate(c.date)}`}
    >
      {up ? "teurer" : "günstiger"}: {formatCents(c.old_cents)} → {formatCents(c.new_cents)}
    </span>
  );
}

function Table({ items, inactive }: { items: Item[]; inactive?: boolean }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[640px] table-fixed text-sm">
        <thead className="text-left text-xs text-gray-500">
          <tr className="border-b border-gray-200 dark:border-gray-800">
            <th className="py-2 pr-3 font-medium">Zahlung an</th>
            <th className="w-32 py-2 pr-3 font-medium">Intervall</th>
            <th className="w-28 py-2 pr-3 text-right font-medium">Betrag</th>
            <th className="w-28 py-2 pr-3 text-right font-medium">pro Monat</th>
            <th className="w-36 py-2 pr-3 font-medium">{inactive ? "Zuletzt" : "Nächste Zahlung"}</th>
          </tr>
        </thead>
        <tbody>
          {items.map((it) => {
            const last = it.price_changes[it.price_changes.length - 1];
            return (
              <tr key={it.key} className="border-b border-gray-100 align-top last:border-0 dark:border-gray-800/60">
                <td className="py-2.5 pr-3">
                  <a {...linkProps(drilldown(it))} className="font-medium hover:underline">
                    {it.counterparty}
                  </a>
                  <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-gray-500">
                    <span>{it.category ?? "Ohne Kategorie"}</span>
                    <span>·</span>
                    <span>
                      {it.count} {it.count === 1 ? "Zahlung" : "Zahlungen"} seit {formatDate(it.first_date)}
                    </span>
                    {last && <PriceBadge c={last} />}
                  </div>
                </td>
                <td className="py-2.5 pr-3">{it.interval_label}</td>
                <td className="py-2.5 pr-3 text-right tabular-nums">
                  {it.variable && <span title="Betrag schwankt – Mittel der letzten Zahlungen">≈ </span>}
                  {formatCents(it.amount_cents)}
                </td>
                <td className="py-2.5 pr-3 text-right tabular-nums text-gray-600 dark:text-gray-400">
                  {inactive ? "–" : formatCents(it.monthly_cents)}
                </td>
                <td className="py-2.5 pr-3 tabular-nums">
                  {inactive ? formatDate(it.last_date) : it.next_date ? formatDate(it.next_date) : "–"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export default function RecurringPage() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    fetch("/api/recurring")
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setData)
      .catch(() => setError(true));
  }, []);

  if (error) return <p className="text-sm text-red-600">Fixkosten konnten nicht geladen werden.</p>;
  if (!data) return <p className="text-sm text-gray-500">Lade …</p>;

  const active = data.items.filter((i) => i.active);
  const inactive = data.items.filter((i) => !i.active);
  const changed = active.filter((i) => i.price_changes.length > 0).length;

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-semibold">Abos & Fixkosten</h2>
        <p className="mt-1 text-sm text-gray-500">
          Automatisch erkannt: gleiche Gegenpartei, regelmäßiger Rhythmus, ähnlicher Betrag. Stand der Daten:{" "}
          {formatDate(data.reference_date)}.
        </p>
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <div className={tile}>
          <div className="text-sm text-gray-500">Fixkosten pro Monat</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{formatCents(data.monthly_total_cents)}</div>
          <div className="mt-1 text-xs text-gray-500">≈ {formatCents(data.yearly_total_cents)} im Jahr</div>
        </div>
        <div className={tile}>
          <div className="text-sm text-gray-500">Aktive Abos</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{data.active_count}</div>
          <div className="mt-1 text-xs text-gray-500">jährliche Zahlungen anteilig umgerechnet</div>
        </div>
        <div className={tile}>
          <div className="text-sm text-gray-500">Preisänderungen</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{changed}</div>
          <div className="mt-1 text-xs text-gray-500">
            {changed === 1 ? "aktives Abo" : "aktive Abos"} mit geändertem Betrag
          </div>
        </div>
      </div>

      <section className={card}>
        <h3 className="mb-3 font-medium">Aktiv</h3>
        {active.length ? (
          <Table items={active} />
        ) : (
          <p className="text-sm text-gray-500">
            Noch keine wiederkehrenden Zahlungen erkannt. Monatliche Abos brauchen mindestens drei Zahlungen.
          </p>
        )}
      </section>

      {inactive.length > 0 && (
        <section className={card}>
          <h3 className="font-medium">Nicht mehr aktiv ({inactive.length})</h3>
          <p className="mb-3 mt-0.5 text-xs text-gray-500">Die erwartete Zahlung ist ausgeblieben.</p>
          <Table items={inactive} inactive />
        </section>
      )}
    </div>
  );
}
