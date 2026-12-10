import { groupCategories, useCategories } from "./categories";

type Props = {
  value: number | null;
  onChange: (id: number | null) => void;
  placeholder?: string;
  disabled?: boolean;
  className?: string;
};

/** Auswahl aus dem Kategorienbaum (Hauptkategorie selbst ist auch wählbar). */
export default function CategorySelect({ value, onChange, placeholder = "Kategorie wählen …", disabled, className }: Props) {
  const cats = useCategories();
  const groups = groupCategories(cats);
  const loading = cats.length === 0;
  return (
    <select
      value={value ?? ""}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}
      className={
        className ??
        "rounded-md border border-gray-300 bg-white px-2 py-1 text-sm dark:border-gray-700 dark:bg-gray-900"
      }
    >
      <option value="">{loading && value !== null ? "…" : placeholder}</option>
      {groups.map(({ parent, children }) => (
        <optgroup key={parent.id} label={parent.name}>
          <option value={parent.id}>{parent.name} (allgemein)</option>
          {children.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  );
}
