import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { formatDateTime } from "./format";

type BackupFile = { name: string; size: number; created: string };
type Info = {
  folder: string;
  folder_exists: boolean;
  sync_warning: string | null;
  can_choose_folder: boolean;
  backups: BackupFile[];
};

const card = "rounded-lg border border-gray-200 bg-white p-5 dark:border-gray-800 dark:bg-gray-900";
const input = "rounded-md border border-gray-300 bg-white px-2 py-1.5 text-sm dark:border-gray-700 dark:bg-gray-900";
const btn =
  "rounded-md bg-gray-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-gray-700 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-gray-300";
const btnSecondary =
  "rounded-md border border-gray-300 px-3 py-1.5 text-sm hover:bg-gray-100 disabled:opacity-50 dark:border-gray-700 dark:hover:bg-gray-800";
const btnDanger =
  "rounded-md bg-red-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-50";

const MIN = 8;
const size = (b: number) => (b < 1024 * 1024 ? `${Math.max(1, Math.round(b / 1024))} KB` : `${(b / 1024 / 1024).toFixed(1).replace(".", ",")} MB`);

/** Dateinamen enthalten lokale Zeit: finanz-backup-2026-12-09_221500 */
function backupTime(b: BackupFile) {
  const m = b.name.match(/(\d{4})-(\d{2})-(\d{2})_(\d{2})(\d{2})/);
  return m ? `${m[3]}.${m[2]}.${m[1]}, ${m[4]}:${m[5]}` : formatDateTime(b.created);
}

function FolderSection({ info, onChange }: { info: Info; onChange: (i: Info) => void }) {
  const [editing, setEditing] = useState(false);
  const [path, setPath] = useState(info.folder);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async (p: string) => {
    setBusy(true);
    try {
      onChange(await api<Info>("/api/backup/folder", { method: "PUT", json: { path: p } }));
      setEditing(false);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const choose = async () => {
    setBusy(true);
    try {
      const r = await api<{ path: string | null }>("/api/backup/choose-folder", { method: "POST" });
      if (r.path) await save(r.path);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className={card}>
      <h3 className="font-semibold">Backup-Ordner</h3>
      <p className="mt-1 text-sm text-gray-500">
        Ein lokaler Ordner, z. B. auf einer externen Festplatte. Die App überträgt nichts ins Internet.
      </p>
      {editing ? (
        <div className="mt-3 flex flex-wrap gap-2">
          <input className={`${input} min-w-0 flex-1 font-mono`} value={path} onChange={(e) => setPath(e.target.value)} aria-label="Pfad des Backup-Ordners" />
          <button className={btn} disabled={busy || !path.trim()} onClick={() => save(path)}>
            Speichern
          </button>
          <button className={btnSecondary} onClick={() => setEditing(false)}>
            Abbrechen
          </button>
        </div>
      ) : (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <code className="min-w-0 flex-1 truncate rounded bg-gray-100 px-2 py-1.5 text-sm dark:bg-gray-800">{info.folder}</code>
          {info.can_choose_folder && (
            <button className={btnSecondary} disabled={busy} onClick={choose}>
              {busy ? "Dialog offen …" : "Ordner wählen …"}
            </button>
          )}
          <button
            className={btnSecondary}
            onClick={() => {
              setPath(info.folder);
              setEditing(true);
            }}
          >
            Pfad eingeben
          </button>
        </div>
      )}
      {!info.folder_exists && !editing && <p className="mt-2 text-xs text-gray-500">Der Ordner wird beim ersten Backup angelegt.</p>}
      {info.sync_warning && (
        <p className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm dark:border-amber-900 dark:bg-amber-950">
          ⚠ {info.sync_warning}
        </p>
      )}
      {error && <p className="mt-2 text-sm text-red-600">{error}</p>}
    </section>
  );
}

function CreateSection({ onDone }: { onDone: (name: string) => void }) {
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const valid = pw.length >= MIN && pw === pw2;

  const create = async () => {
    setBusy(true);
    try {
      const b = await api<BackupFile>("/api/backup", { method: "POST", json: { password: pw } });
      setPw("");
      setPw2("");
      setError(null);
      onDone(b.name);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className={card}>
      <h3 className="font-semibold">Backup erstellen</h3>
      <p className="mt-1 text-sm text-gray-500">
        Das Backup wird mit diesem Passwort verschlüsselt. Es wird nirgends gespeichert –{" "}
        <b className="font-medium text-gray-700 dark:text-gray-300">ohne das Passwort lässt sich das Backup nicht öffnen.</b>
      </p>
      <form
        className="mt-3 flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (valid) create();
        }}
      >
        <label className="flex flex-col gap-1 text-xs text-gray-500">
          Passwort (mind. {MIN} Zeichen)
          <input className={input} type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} />
        </label>
        <label className="flex flex-col gap-1 text-xs text-gray-500">
          Passwort wiederholen
          <input className={input} type="password" autoComplete="new-password" value={pw2} onChange={(e) => setPw2(e.target.value)} />
        </label>
        <button className={btn} type="submit" disabled={!valid || busy}>
          {busy ? "Sichere …" : "Jetzt sichern"}
        </button>
      </form>
      {pw2 && pw !== pw2 && <p className="mt-2 text-xs text-red-600">Die Passwörter stimmen nicht überein.</p>}
      {error && <p className="mt-2 text-sm text-red-600">{error}</p>}
    </section>
  );
}

function RestoreRow({ b, onRestored }: { b: BackupFile; onRestored: (msg: string) => void }) {
  const [open, setOpen] = useState(false);
  const [pw, setPw] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const restore = async () => {
    setBusy(true);
    try {
      const r = await api<{ safety_copy: string }>("/api/backup/restore", { method: "POST", json: { name: b.name, password: pw } });
      onRestored(`Backup vom ${backupTime(b)} wiederhergestellt. Die bisherigen Daten liegen als „${r.safety_copy}“ im Datenordner.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="py-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
        <span>
          <span className="font-medium">{backupTime(b)}</span>
          <span className="ml-2 text-gray-500">{size(b.size)}</span>
        </span>
        {!open && (
          <button className={btnSecondary} onClick={() => setOpen(true)}>
            Wiederherstellen …
          </button>
        )}
      </div>
      {open && (
        <form
          className="mt-3 space-y-3 rounded-md bg-gray-50 p-3 text-sm dark:bg-gray-950"
          onSubmit={(e) => {
            e.preventDefault();
            if (pw && confirm) restore();
          }}
        >
          <label className="flex flex-col gap-1 text-xs text-gray-500">
            Passwort des Backups
            <input className={`${input} max-w-xs`} type="password" autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} autoFocus />
          </label>
          <label className="flex items-start gap-2">
            <input type="checkbox" className="mt-0.5" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
            <span>
              Alle aktuellen Daten (Buchungen, Kategorien, Regeln, Budgets) werden durch den Stand des Backups ersetzt. Die bisherige
              Datenbank bleibt als Sicherheitskopie im Datenordner liegen.
            </span>
          </label>
          <div className="flex gap-2">
            <button className={btnDanger} type="submit" disabled={!pw || !confirm || busy}>
              {busy ? "Stelle wieder her …" : "Wiederherstellen"}
            </button>
            <button className={btnSecondary} type="button" onClick={() => setOpen(false)}>
              Abbrechen
            </button>
          </div>
          {error && <p className="text-red-600">{error}</p>}
        </form>
      )}
    </li>
  );
}

export default function BackupPage() {
  const [info, setInfo] = useState<Info | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api<Info>("/api/backup").then(setInfo).catch((e) => setError((e as Error).message));
  }, []);
  useEffect(load, [load]);

  if (error) return <p className="text-sm text-red-600">{error}</p>;
  if (!info) return <p className="text-sm text-gray-500">Lade …</p>;

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-semibold">Sicherung</h2>
        <p className="mt-1 text-sm text-gray-500">Verschlüsselte Backups der kompletten Datenbank – und Wiederherstellung.</p>
      </div>
      {notice && <p className="text-sm text-emerald-600 dark:text-emerald-400">✓ {notice}</p>}
      <FolderSection info={info} onChange={setInfo} />
      <CreateSection
        onDone={(name) => {
          setNotice(`Backup „${name}“ gespeichert.`);
          load();
        }}
      />
      <section className={card}>
        <h3 className="font-semibold">Vorhandene Backups</h3>
        {info.backups.length ? (
          <ul className="divide-y divide-gray-100 dark:divide-gray-800">
            {info.backups.map((b) => (
              <RestoreRow
                key={b.name}
                b={b}
                onRestored={(msg) => {
                  setNotice(msg);
                  load();
                }}
              />
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-sm text-gray-500">In diesem Ordner liegen noch keine Backups.</p>
        )}
      </section>
    </div>
  );
}
