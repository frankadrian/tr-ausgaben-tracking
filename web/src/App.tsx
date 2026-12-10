import { useEffect, useState } from "react";
import BackupPage from "./BackupPage";
import Dashboard from "./Dashboard";
import ImportPage from "./ImportPage";
import { linkProps } from "./nav";
import RecurringPage from "./RecurringPage";
import RulesPage from "./RulesPage";
import TransactionsPage from "./TransactionsPage";

type Health = "pruefe" | "ok" | "fehler";

const PAGES = [
  { path: "/", label: "Übersicht" },
  { path: "/buchungen", label: "Buchungen" },
  { path: "/fixkosten", label: "Fixkosten" },
  { path: "/kategorien", label: "Kategorien" },
  { path: "/import", label: "Import" },
  { path: "/sicherung", label: "Sicherung" },
];

/** Aktueller Pfad; Navigation über nav.go() bzw. linkProps() (löst popstate aus). */
function usePath(): string {
  const [path, setPath] = useState(window.location.pathname);
  useEffect(() => {
    const onPop = () => setPath(window.location.pathname);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  return path;
}

export default function App() {
  const [health, setHealth] = useState<Health>("pruefe");
  const path = usePath();

  useEffect(() => {
    fetch("/api/health")
      .then((r) => r.json())
      .then((d: { status: string }) => setHealth(d.status === "ok" ? "ok" : "fehler"))
      .catch(() => setHealth("fehler"));
  }, []);

  const label = { pruefe: "Verbinde …", ok: "Backend verbunden", fehler: "Backend nicht erreichbar" };
  const dot = { pruefe: "bg-gray-400", ok: "bg-emerald-500", fehler: "bg-red-500" };

  return (
    <div className="min-h-screen bg-gray-50 text-gray-900 dark:bg-gray-950 dark:text-gray-100">
      <header className="border-b border-gray-200 dark:border-gray-800">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3">
          <div className="flex items-center gap-6">
            <h1 className="text-lg font-semibold">Finanzen</h1>
            <nav className="flex gap-1 text-sm">
              {PAGES.map((p) => (
                <a
                  key={p.path}
                  {...linkProps(p.path)}
                  className={`rounded-md px-2.5 py-1 ${
                    path === p.path
                      ? "bg-gray-200 font-medium dark:bg-gray-800"
                      : "text-gray-600 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-900"
                  }`}
                >
                  {p.label}
                </a>
              ))}
            </nav>
          </div>
          <span className="flex items-center gap-2 text-sm text-gray-500">
            <span className={`h-2 w-2 rounded-full ${dot[health]}`} />
            <span className="hidden sm:inline">{label[health]}</span>
          </span>
        </div>
      </header>
      <main className="mx-auto max-w-6xl space-y-6 px-4 py-8">
        {path === "/import" ? (
          <ImportPage />
        ) : path === "/kategorien" ? (
          <RulesPage />
        ) : path === "/buchungen" ? (
          <TransactionsPage />
        ) : path === "/fixkosten" ? (
          <RecurringPage />
        ) : path === "/sicherung" ? (
          <BackupPage />
        ) : (
          <Dashboard key={path} />
        )}
        <p className="pt-4 text-center text-xs text-gray-400">Alle Daten bleiben lokal auf diesem Rechner.</p>
      </main>
    </div>
  );
}
