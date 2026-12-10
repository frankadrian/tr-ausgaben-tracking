import { useEffect, useState } from "react";
import { api } from "./api";

export type Category = {
  id: number;
  name: string;
  parent_id: number | null;
  kind: "expense" | "income" | "transfer" | "investment";
  color: string | null;
};

export type CategoryGroup = { parent: Category; children: Category[] };

let cache: Promise<Category[]> | null = null;

export function loadCategories(): Promise<Category[]> {
  cache ??= api<Category[]>("/api/categories").catch((e) => {
    cache = null;
    throw e;
  });
  return cache;
}

export function groupCategories(cats: Category[]): CategoryGroup[] {
  // Reihenfolge wie im Kategorienbaum angelegt (Ausgaben zuerst, dann Einkommen, Umbuchung, Investment)
  const byId = [...cats].sort((a, b) => a.id - b.id);
  const parents = byId.filter((c) => c.parent_id === null);
  return parents.map((p) => ({ parent: p, children: byId.filter((c) => c.parent_id === p.id) }));
}

export function categoryLabel(cats: Category[], id: number | null): string {
  const c = cats.find((x) => x.id === id);
  if (!c) return "–";
  const p = cats.find((x) => x.id === c.parent_id);
  return p ? `${p.name} / ${c.name}` : c.name;
}

export function useCategories(): Category[] {
  const [cats, setCats] = useState<Category[]>([]);
  useEffect(() => {
    loadCategories().then(setCats).catch(() => {});
  }, []);
  return cats;
}
