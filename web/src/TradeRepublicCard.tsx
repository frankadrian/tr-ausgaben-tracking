import { useEffect, useState, type FormEvent } from "react";
import { api } from "./api";

type LoginState = "logged_out" | "waiting_for_app" | "needs_code" | "logged_in" | "failed";
type Status = { state: LoginState; message: string | null; phone: string | null; last_sync: string | null };
type SyncResult = { n_new: number; n_dupes: number; n_merged: number; warnings: string[] };

const btn =
  "rounded-md bg-gray-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-gray-700 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-gray-300";
const btnSecondary =
  "rounded-md border border-gray-300 px-3 py-1.5 text-sm hover:bg-gray-100 disabled:opacity-50 dark:border-gray-700 dark:hover:bg-gray-800";
const input =
  "w-full rounded-md border border-gray-300 bg-white px-3 py-1.5 text-sm dark:border-gray-700 dark:bg-gray-900";

export default function TradeRepublicCard() {
  const [status, setStatus] = useState<Status | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SyncResult | null>(null);
  const [phone, setPhone] = useState("");
  const [pin, setPin] = useState("");
  const [code, setCode] = useState("");

  useEffect(() => {
    api<Status>("/api/tr/status").then(setStatus).catch((e: Error) => setError(e.message));
  }, []);

  async function run<T>(fn: () => Promise<T>): Promise<T | undefined> {
    setBusy(true);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function login(e: FormEvent) {
    e.preventDefault();
    const s = await run(() => api<Status>("/api/tr/login", { method: "POST", json: { phone, pin } }));
    setPin(""); // PIN sofort aus dem Speicher der Seite entfernen
    if (!s) return;
    setStatus(s);
    if (s.state === "waiting_for_app") {
      const done = await run(() => api<Status>("/api/tr/login/confirm", { method: "POST" }));
      if (done) setStatus(done);
      else setStatus({ ...s, state: "logged_out" });
    }
  }

  async function submitCode(e: FormEvent) {
    e.preventDefault();
    const s = await run(() => api<Status>("/api/tr/login/code", { method: "POST", json: { code } }));
    setCode("");
    if (s) setStatus(s);
  }

  async function sync() {
    setResult(null);
    const r = await run(() => api<SyncResult>("/api/tr/sync", { method: "POST" }));
    if (r) {
      setResult(r);
      api<Status>("/api/tr/status").then(setStatus);
    }
  }

  async function logout() {
    const s = await run(() => api<Status>("/api/tr/logout", { method: "POST" }));
    if (s) setStatus(s);
    setResult(null);
  }

  const state = status?.state;
  return (
    <section className="rounded-lg border border-gray-200 bg-white p-5 dark:border-gray-800 dark:bg-gray-900">
      <div className="flex items-center justify-between">
        <h2 className="font-semibold">Trade Republic</h2>
        {state === "logged_in" && (
          <span className="text-sm text-emerald-600 dark:text-emerald-400">Verbunden · {status?.phone}</span>
        )}
      </div>

      {status === null && !error && <p className="mt-3 text-sm text-gray-500">Lade …</p>}

      {(state === "logged_out" || state === "failed") && (
        <form onSubmit={login} className="mt-4 grid max-w-sm gap-3">
          {status?.message && <p className="text-sm text-amber-600">{status.message}</p>}
          <label className="grid gap-1 text-sm">
            Telefonnummer
            <input className={input} value={phone} onChange={(e) => setPhone(e.target.value)}
              placeholder={status?.phone ?? "+49…"} autoComplete="tel" required />
          </label>
          <label className="grid gap-1 text-sm">
            PIN
            <input className={input} type="password" inputMode="numeric" pattern="[0-9]{4}" maxLength={4}
              value={pin} onChange={(e) => setPin(e.target.value)} autoComplete="off" required />
          </label>
          <p className="text-xs text-gray-500">
            Die PIN geht nur an Trade Republic und wird nicht gespeichert. Danach bestätigst du den Login in der TR-App.
          </p>
          <button className={btn} disabled={busy}>Anmelden</button>
        </form>
      )}

      {state === "waiting_for_app" && (
        <p className="mt-4 text-sm">📱 Bitte bestätige den Login jetzt in der Trade-Republic-App …</p>
      )}

      {state === "needs_code" && (
        <form onSubmit={submitCode} className="mt-4 flex max-w-sm gap-2">
          <input className={input} value={code} onChange={(e) => setCode(e.target.value)}
            placeholder="Code aus der Authenticator-App" inputMode="numeric" required />
          <button className={btn} disabled={busy}>Bestätigen</button>
        </form>
      )}

      {state === "logged_in" && (
        <div className="mt-4 space-y-3">
          <p className="text-sm text-gray-500">
            Letzter Abruf: {status?.last_sync ? new Date(status.last_sync).toLocaleString("de-DE") : "noch nie"}
          </p>
          <div className="flex gap-2">
            <button className={btn} onClick={sync} disabled={busy}>
              {busy ? "Rufe ab …" : "Jetzt abrufen"}
            </button>
            <button className={btnSecondary} onClick={logout} disabled={busy}>Abmelden</button>
          </div>
          {result && (
            <div className="text-sm">
              <p>
                {result.n_new} neue Buchungen · {result.n_dupes} bereits vorhanden
                {result.n_merged > 0 && ` (davon ${result.n_merged} mit CSV-Daten zusammengeführt)`}
              </p>
              {result.warnings.map((w) => (
                <p key={w} className="text-amber-600">{w}</p>
              ))}
            </div>
          )}
        </div>
      )}

      {error && <p className="mt-3 text-sm text-red-600">{error}</p>}
    </section>
  );
}
