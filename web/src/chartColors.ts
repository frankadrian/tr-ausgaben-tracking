/**
 * Kategorische Diagrammfarben (geprüfte Referenzpalette, Reihenfolge = Farbenblind-Sicherheit).
 * Farben folgen der Kategorie, nicht dem Rang: Die Zuordnung wird einmal pro Seite aus der
 * Gesamtsumme des Zeitraums festgelegt. Ab Slot 8 → „Weitere“ (grau).
 */
export const SLOT_COUNT = 7;

export const CHART_CSS = `
.viz-root {
  --series-1: #257de0; --series-2: #f47230; --series-3: #00b894; --series-4: #f2a600;
  --series-5: #ee7fac; --series-6: #008a17; --series-7: #6a4ce2;
  --series-other: #b8b8b8; --series-none: #8a8a8a;
  --grid: #e5e5e5; --surface: #ffffff;
}
@media (prefers-color-scheme: dark) {
  .viz-root {
    --series-1: #338ced; --series-2: #e76624; --series-3: #00a888; --series-4: #d28e05;
    --series-5: #e24d8b; --series-6: #0aac23; --series-7: #9887ef;
    --series-other: #5c5c5c; --series-none: #7a7a7a;
    --grid: #2a2a2a; --surface: #111827;
  }
}`;

export const OTHER = "other";
export const NONE = "0";

/** Kategorie-ID (als String) → CSS-Farbe; „0“ = ohne Kategorie, sonst Slot oder „Weitere“. */
export function colorMap(orderedIds: string[]): (id: string) => string {
  const slots = new Map<string, number>();
  for (const id of orderedIds) {
    if (id === NONE) continue;
    if (slots.size < SLOT_COUNT) slots.set(id, slots.size + 1);
  }
  return (id: string) => {
    if (id === NONE) return "var(--series-none)";
    const s = slots.get(id);
    return s ? `var(--series-${s})` : "var(--series-other)";
  };
}

/** Welche IDs eine eigene Farbe bekommen (Rest wird zu „Weitere“ gebündelt). */
export function shownIds(orderedIds: string[]): Set<string> {
  const out = new Set<string>();
  for (const id of orderedIds) {
    if (id === NONE) out.add(id);
    else if ([...out].filter((x) => x !== NONE).length < SLOT_COUNT) out.add(id);
  }
  return out;
}
