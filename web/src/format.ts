const eur = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR" });

const eurWhole = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR", maximumFractionDigits: 0 });

export const formatCents = (cents: number) => eur.format(cents / 100);

/** Auf volle Euro gerundet (für Diagramme und Vergleiche). */
export const formatEuro = (cents: number) => eurWhole.format(Math.round(cents / 100));

export const formatDate = (iso: string) =>
  new Date(iso.length === 10 ? `${iso}T00:00:00` : iso).toLocaleDateString("de-DE");

export const formatDateTime = (iso: string) =>
  new Date(iso.endsWith("Z") ? iso : `${iso}Z`).toLocaleString("de-DE", {
    dateStyle: "short",
    timeStyle: "short",
  });
