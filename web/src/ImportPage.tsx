import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import { api } from "./api";
import { formatCents, formatDate, formatDateTime } from "./format";
import TradeRepublicCard from "./TradeRepublicCard";

type Importer = { key: string; label: string };
type PreviewRow = {
  booking_date: string;
  counterparty: string | null;
  purpose: string | null;
  raw_type: string | null;
  amount_cents: number;
  net_cents: number;
};
type Preview = {
  importer: string;
  label: string;
  filename: string | null;
  account: string;
  account_exists: boolean;
  n_rows: number;
  n_new: number;
  n_dupes: number;
  n_merged: number;
  date_from: string | null;
  date_to: string | null;
  warnings: string[];
  rows: PreviewRow[];
};
type Run = {
  id: number;
  account: string | null;
  source: "csv" | "api";
  filename: string | null;
  started_at: string;
  finished_at: string | null;
  n_new: number;
  n_dupes: number;
  n_merged: number;
  warnings: string[];
  error: string | null;
};

const card = "rounded-lg border border-gray-200 bg-white p-5 dark:border-gray-800 dark:bg-gray-900";
const btn =
  "rounded-md bg-gray-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-gray-700 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-gray-300";
const btnSecondary =
  "rounded-md border border-gray-300 px-3 py-1.5 text-sm hover:bg-gray-100 disabled:opacity-50 dark:border-gray-700 dark:hover:bg-gray-800";

function form(file: File, importer: string) {
  const fd = new FormData();
  fd.append("file", file);
  if (importer) fd.append("importer", importer);
  return fd;
}

export default function ImportPage() {
  const [importers, setImporters] = useState<Importer[]>([]);
  const [importer, setImporter] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [done, setDone] = useState<Run | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const loadRuns = useCallback(() => api<Run[]>("/api/import/runs").then(setRuns).catch(() => {}), []);

  useEffect(() => {
    api<Importer[]>("/api/import/importers").then(setImporters).catch(() => {});
    loadRuns();
  }, [loadRuns]);

  async function choose(f: File, imp = importer) {
    setFile(f);
    setPreview(null);
    setDone(null);
    setError(null);
    setBusy(true);
    try {
      setPreview(await api<Preview>("/api/import/preview", { method: "POST", body: form(f, imp) }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function doImport() {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const run = await api<Run>("/api/import", { method: "POST", body: form(file, importer) });
      setDone(run);
      setPreview(null);
      setFile(null);
      loadRuns();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    const f = e.dataTransfer.files[0];
    if (f) choose(f);
  }

  function reset() {
    setFile(null);
    setPreview(null);
    setError(null);
    if (inputRef.current) inputRef.current.value = "";
  }

  return (
    <div className="space-y-6">
      <TradeRepublicCard />
      <section className={card}>
        <h2 className="font-semibold">Datei importieren</h2>
        <p className="mt-1 text-sm text-gray-500">
          Export aus der Banking-App (CSV). Die Datei wird nur lokal verarbeitet und nicht gespeichert.
        </p>

        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          onClick={() => inputRef.current?.click()}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => e.key === "Enter" && inputRef.current?.click()}
          className={`mt-4 flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed px-4 py-10 text-center text-sm transition ${
            dragging
              ? "border-gray-900 bg-gray-50 dark:border-gray-100 dark:bg-gray-800"
              : "border-gray-300 hover:border-gray-400 dark:border-gray-700"
          }`}
        >
          <span className="font-medium">{file ? file.name : "CSV-Datei hierher ziehen"}</span>
          <span className="text-gray-500">{file ? "Andere Datei wählen" : "oder klicken zum Auswählen"}</span>
          <input
            ref={inputRef}
            type="file"
            accept=".csv,text/csv"
            className="hidden"
            onChange={(e) => e.target.files?.[0] && choose(e.target.files[0])}
          />
        </div>

        <label className="mt-3 flex items-center gap-2 text-sm">
          Format
          <select
            value={importer}
            onChange={(e) => {
              setImporter(e.target.value);
              if (file) choose(file, e.target.value);
            }}
            className="rounded-md border border-gray-300 bg-white px-2 py-1 dark:border-gray-700 dark:bg-gray-900"
          >
            <option value="">Automatisch erkennen</option>
            {importers.map((i) => (
              <option key={i.key} value={i.key}>
                {i.label}
              </option>
            ))}
          </select>
        </label>

        {busy && !preview && <p className="mt-4 text-sm text-gray-500">Verarbeite …</p>}
        {error && <p className="mt-4 text-sm text-red-600">{error}</p>}
        {done && (
          <p className="mt-4 text-sm text-emerald-600 dark:text-emerald-400">
            ✓ Import abgeschlossen: {done.n_new} neue Buchungen, {done.n_dupes} bereits vorhanden
            {done.n_merged > 0 && ` (davon ${done.n_merged} mit vorhandenen Daten zusammengeführt)`}.
          </p>
        )}
      </section>

      {preview && (
        <section className={card}>
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <h2 className="font-semibold">Vorschau</h2>
              <p className="text-sm text-gray-500">
                {preview.label} · Konto „{preview.account}“{!preview.account_exists && " (wird neu angelegt)"}
              </p>
            </div>
            <div className="flex gap-2">
              <button className={btnSecondary} onClick={reset} disabled={busy}>
                Abbrechen
              </button>
              <button
                className={btn}
                onClick={doImport}
                disabled={busy || (preview.n_new === 0 && preview.n_merged === 0)}
              >
                {busy
                  ? "Importiere …"
                  : preview.n_new > 0
                    ? `${preview.n_new} Buchungen importieren`
                    : preview.n_merged > 0
                      ? `${preview.n_merged} Buchungen ergänzen`
                      : "Nichts Neues"}
              </button>
            </div>
          </div>

          <dl className="mt-4 grid grid-cols-2 gap-4 text-sm sm:grid-cols-4">
            <Stat label="Zeilen in der Datei" value={preview.n_rows} />
            <Stat label="Neu" value={preview.n_new} accent />
            <Stat label="Bereits vorhanden" value={preview.n_dupes} hint={
              preview.n_merged ? `davon ${preview.n_merged} werden ergänzt` : undefined} />
            <Stat
              label="Zeitraum"
              value={preview.date_from && preview.date_to
                ? `${formatDate(preview.date_from)} – ${formatDate(preview.date_to)}` : "–"}
            />
          </dl>

          {preview.warnings.map((w) => (
            <p key={w} className="mt-3 text-sm text-amber-600">⚠ {w}</p>
          ))}

          <div className="mt-4 overflow-x-auto">
            <p className="mb-2 text-xs text-gray-500">Neueste {preview.rows.length} Zeilen der Datei</p>
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-gray-500">
                <tr>
                  <th className="py-1 pr-3 font-normal">Datum</th>
                  <th className="py-1 pr-3 font-normal">Gegenpartei</th>
                  <th className="py-1 pr-3 font-normal">Typ</th>
                  <th className="py-1 text-right font-normal">Betrag</th>
                </tr>
              </thead>
              <tbody>
                {preview.rows.map((r, i) => (
                  <tr key={i} className="border-t border-gray-100 dark:border-gray-800">
                    <td className="py-1 pr-3 whitespace-nowrap">{formatDate(r.booking_date)}</td>
                    <td className="max-w-xs truncate py-1 pr-3" title={r.purpose ?? undefined}>
                      {r.counterparty ?? "–"}
                    </td>
                    <td className="py-1 pr-3 text-xs text-gray-500">{r.raw_type}</td>
                    <td className={`py-1 text-right tabular-nums ${r.net_cents < 0 ? "" : "text-emerald-600"}`}>
                      {formatCents(r.net_cents)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className={card}>
        <h2 className="font-semibold">Letzte Importe</h2>
        {runs.length === 0 ? (
          <p className="mt-2 text-sm text-gray-500">Noch keine Importe.</p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-gray-500">
                <tr>
                  <th className="py-1 pr-3 font-normal">Zeitpunkt</th>
                  <th className="py-1 pr-3 font-normal">Quelle</th>
                  <th className="py-1 pr-3 font-normal">Konto</th>
                  <th className="py-1 pr-3 text-right font-normal">Neu</th>
                  <th className="py-1 pr-3 text-right font-normal">Vorhanden</th>
                  <th className="py-1 font-normal">Status</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.id} className="border-t border-gray-100 align-top dark:border-gray-800">
                    <td className="py-1 pr-3 whitespace-nowrap">{formatDateTime(r.started_at)}</td>
                    <td className="py-1 pr-3">
                      {r.source === "api" ? "Abruf" : "Datei"}
                      {r.filename && <span className="block text-xs text-gray-500">{r.filename}</span>}
                    </td>
                    <td className="py-1 pr-3">{r.account ?? "–"}</td>
                    <td className="py-1 pr-3 text-right tabular-nums">{r.n_new}</td>
                    <td className="py-1 pr-3 text-right tabular-nums">{r.n_dupes}</td>
                    <td className="py-1 text-xs">
                      {r.error ? (
                        <span className="text-red-600">Fehler: {r.error}</span>
                      ) : r.finished_at ? (
                        <span className="text-emerald-600">OK</span>
                      ) : (
                        <span className="text-gray-500">läuft …</span>
                      )}
                      {r.warnings.map((w) => (
                        <span key={w} className="block text-amber-600">{w}</span>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

function Stat({ label, value, accent, hint }: { label: string; value: number | string; accent?: boolean; hint?: string }) {
  return (
    <div>
      <dt className="text-xs text-gray-500">{label}</dt>
      <dd className={`text-lg font-semibold tabular-nums ${accent ? "text-emerald-600 dark:text-emerald-400" : ""}`}>
        {value}
      </dd>
      {hint && <dd className="text-xs text-gray-500">{hint}</dd>}
    </div>
  );
}
