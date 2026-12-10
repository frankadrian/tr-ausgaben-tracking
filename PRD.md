# PRD: Finanz-App (lokal, privat)

> Format: Ralph-Loop. Dieses Dokument beschreibt Ziel, Architektur und Leitplanken.
> Die abarbeitbaren User Stories stehen in `prd.json` (je Story `passes: false → true`).
> Der Agent-Loop liest `PROMPT.md`, nimmt die nächste offene Story, setzt sie um,
> prüft die Akzeptanzkriterien und protokolliert in `progress.txt`.

## 1. Ziel

Eine kleine Desktop-/Local-Web-App, mit der ich meine Kontobewegungen von
**Trade Republic**, **ING** und **DKB** an einem Ort sehe und auswerte:
Wofür gebe ich Geld aus (Kategorien, Händler, Monate, Trends, Fixkosten)?

### Phasen

| Phase | Umfang | Status |
|---|---|---|
| **1 – Trade Republic** | Gesamte App (Import-Pipeline, Kategorien, Dashboard, Datenschutz) mit Trade Republic als einziger Bank: automatischer Sync via `pytr`, CSV als Fallback | **aktiv** |
| 2 – ING & DKB | CSV-Importer + FinTS-Sync für ING und DKB (Stories mit `phase: "2-ing-dkb"`, `deferred: true`) | zurückgestellt |

Die Architektur bleibt von Anfang an bankunabhängig, damit Phase 2 nur weitere
Importer/Connectoren hinzufügt.

## 2. Oberste Leitplanke: Daten bleiben auf dem Rechner

| Regel | Umsetzung |
|---|---|
| Kein Cloud-Backend, keine Aggregatoren (kein finAPI, Tink, GoCardless …) | Bankzugriff nur direkt von meinem Mac zur Bank |
| Keine Telemetrie, keine Analytics, keine externen CDNs im Frontend | Alle JS/CSS-Assets werden lokal gebündelt |
| Server lauscht nur auf `127.0.0.1` | Kein Zugriff aus dem Netzwerk |
| Zugangsdaten nie im Klartext auf Platte | macOS-Schlüsselbund via `keyring`; PIN optional jedes Mal abfragen |
| Datenbank verschlüsselt | SQLite mit SQLCipher (Passwort beim Start) – alternativ FileVault als Minimum |
| Keine Cloud-LLMs für Kategorisierung | Regelbasiert + optional lokales Modell (später) |
| Ausgehende Verbindungen nur zu Bank-Endpunkten | Allowlist im Code + Test, der das prüft |

Die einzige Netzwerkverbindung der App in Phase 1 geht an Trade Republic
(`api.traderepublic.com`, WebSocket). In Phase 2 kommen die FinTS-Endpunkte von ING und DKB
dazu (genaue URLs in Story S-13 verifizieren).

## 3. Bankanbindung – was ist realistisch?

| Bank | Automatisch? | Weg | Risiko / Hinweis |
|---|---|---|---|
| **Trade Republic** | Ja, inoffiziell | Bibliothek [`pytr`](https://github.com/pytr-org/pytr) (Python), nutzt die WebSocket-API der App. Login mit Telefonnummer + PIN + Bestätigung in der App/SMS. Liefert Timeline (Konto- & Kartenumsätze, Sparpläne, Trades, Zinsen) und PDFs. | Keine offizielle API → kann bei App-Updates brechen. Login einer neuen „Session“ kann die Handy-App abmelden (Web-Login-Modus bevorzugen). |
| **ING** | Ja, offiziell | **FinTS/HBCI** mit [`python-fints`](https://github.com/raphaelm/python-fints). PIN + TAN-Freigabe in der ING-App (decoupled). | Benötigt **FinTS-Produkt-Registrierungsnummer** (kostenlos bei der Deutschen Kreditwirtschaft beantragen, dauert ggf. einige Wochen). |
| **DKB** | Ja, offiziell | **FinTS/HBCI** mit `python-fints`, TAN via DKB-App (decoupled). | Gleiche Registrierungsnummer. DKB-FinTS-Verhalten nach der Banking-Umstellung in Spike verifizieren. |
| **Alle** | Fallback | **CSV-Import** aus Online-Banking / App-Export. | Immer verfügbar, robust, Grundlage für Tests. |

**Strategie Phase 1:** Trade Republic zuerst – CSV-Import (aus `pytr export_transactions`)
als Testdaten-Basis und Fallback, direkt danach der automatische Sync via `pytr`.
**Für Phase 2:** FinTS-Registrierungsnummer kann schon jetzt beantragt werden, damit die
Wartezeit parallel läuft – ist aber kein Blocker für Phase 1.

## 4. Architektur

```
┌──────────────────────── Mein Mac (offline bis auf Bank-Endpunkte) ────────────────────────┐
│                                                                                          │
│  Browser (localhost)  ──HTTP──►  FastAPI (127.0.0.1:8765)                                │
│  React/Vite, lokal gebündelt         │                                                   │
│  Charts: Recharts/ECharts            ├── importers/   csv_ing, csv_dkb, csv_tr           │
│                                      ├── connectors/  tr_pytr, fints_ing, fints_dkb      │
│                                      ├── core/        normalize, dedupe, categorize      │
│                                      ├── analytics/   aggregations, recurring detection  │
│                                      └── storage/     SQLite + SQLCipher (finanz.db)     │
│                                                       Secrets → macOS Keychain           │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

**Stack**
- Backend: Python 3.12, FastAPI, SQLAlchemy/SQLModel, Alembic, `uv` als Paketmanager
- Bank: `pytr`, `python-fints`, `keyring`
- DB: SQLite (+ `sqlcipher3` für Verschlüsselung)
- Frontend: React + Vite + TypeScript, Tailwind, Recharts – alles lokal gebündelt
- Tests: `pytest`, Playwright (optional) für UI-Smoke
- Start: `make run` bzw. `uv run finanz` → öffnet Browser auf `http://127.0.0.1:8765`

Warum Python? Beide wichtigen Bank-Bibliotheken (`pytr`, `python-fints`) sind Python.

## 5. Datenmodell (Kern)

- **account**: id, bank (`tr|ing|dkb`), name, iban, currency, type (giro/depot/karte)
- **transaction**: id, account_id, booking_date, value_date, amount (Cent, signed),
  currency, counterparty, purpose, raw_type, category_id, source (`csv|api`),
  import_hash (für Dedupe), raw_json, created_at
- **category**: id, name, parent_id, kind (`expense|income|transfer|investment`)
- **rule**: id, priority, field, operator (contains/regex/equals/amount_range), value, category_id
- **import_run**: id, account_id, source, started_at, finished_at, n_new, n_dupes, error

**Dedupe:** `import_hash = sha256(account, booking_date, amount, normalisierter Verwendungszweck/Gegenpartei)`
+ Zähler für identische Buchungen am selben Tag. CSV und API dürfen sich überlappen, ohne Duplikate.

**Umbuchungen** zwischen eigenen Konten (z. B. DKB → TR) werden als `transfer` erkannt und
aus den Ausgaben herausgerechnet. Wertpapierkäufe/Sparpläne = `investment`, nicht „Ausgabe“.

## 6. Funktionen (MVP → später)

**MVP (Phase 1, nur Trade Republic)**
1. Trade-Republic-Sync via `pytr` + CSV-Import als Fallback (inkl. Vorschau & Dedupe)
2. Transaktionsliste mit Suche/Filter, manuelles Umkategorisieren
3. Regelbasierte Auto-Kategorisierung (mit Standardregeln für typische Händler)
4. Dashboard: Ausgaben pro Monat, pro Kategorie, Top-Händler, Einnahmen vs. Ausgaben
5. Lokale Sicherheit: 127.0.0.1, verschlüsselte DB, Keychain

6. Erkennung wiederkehrender Zahlungen (Abos, Verträge) und Fixkosten-Übersicht
7. Budgets pro Kategorie mit Ampel
8. Export (CSV/Excel), verschlüsseltes Backup

**Phase 2 (später)**
9. CSV-Import ING & DKB
10. ING- & DKB-Sync via FinTS

**Nicht-Ziele:** Mehrbenutzer, Mobile-App, Zahlungen auslösen, Steuer-/Anlageberatung.

## 7. Offene Fragen / Risiken

- FinTS-Registrierungsnummer: Antrag stellen (Formular bei der DK; Name des Produkts z. B. „finanz-app (privat)“).
- `pytr` ist inoffiziell – Nutzungsbedingungen von TR beachten; Konnektor isolieren, damit ein Bruch nichts anderes kaputt macht.
- TR-CSV-Export: Trade Republic bietet Kontoauszüge/Exporte teils nur als PDF → ggf. `pytr export_transactions` als „halbautomatischer“ CSV-Weg.
- Welche CSV-Formate exakt? → Beispieldateien (synthetisch) in `fixtures/` ablegen; Story S-04..S-06 hängen daran.

## 8. Trade-Republic-Exportformat (analysiert am 2026-12-09)

Quelle: Transaktionsexport aus der TR-App.
Synthetische Beispieldatei (erfundene Werte, echtes Format): `fixtures/trade_republic/transaction_export_sample.csv`.

**Datei:** UTF-8 ohne BOM, Komma-getrennt, alle Felder in `"…"`, Dezimalpunkt, Datum ISO
(`datetime` in UTC mit `Z`, `date` = Buchungstag). Zeilen **nicht** chronologisch sortiert.
Felder können Zeilenumbrüche enthalten.

**Spalten:** `datetime, date, account_type, category, type, asset_class, name, symbol, shares,
price, amount, fee, tax, currency, original_amount, original_currency, fx_rate, description,
transaction_id, counterparty_name, counterparty_iban, payment_reference, mcc_code`

- `transaction_id`: UUID, eindeutig → ideale Dedupe-ID (auch für den späteren `pytr`-Sync prüfen, ob dieselbe ID kommt)
- `amount` ist **brutto**; `fee` und `tax` stehen separat (negativ = Abzug, positiv = Erstattung).
  Kontowirkung = `amount + fee + tax`.
- `category`: `CASH` oder `TRADING`; `asset_class`: `FUND`, `STOCK` oder leer
- `mcc_code`: bei fast allen Kartenzahlungen vorhanden → sehr gute Grundlage für Kategorien

**Typen und Zuordnung:**

| `type` | Bedeutung | Vorzeichen | Zuordnung in der App |
|---|---|---|---|
| `CARD_TRANSACTION`, `CARD_TRANSACTION_INTERNATIONAL` | Kartenzahlung (positiv = Erstattung) | ± | Ausgabe → Kategorie über Händler/MCC |
| `TRANSFER_DIRECT_DEBIT_INBOUND` | SEPA-Lastschrift (Name irreführend!) | − | Ausgabe, Gläubiger aus `description` |
| `TRANSFER_INBOUND`, `TRANSFER_INSTANT_INBOUND`, `CUSTOMER_INBOUND` | Eingehende Überweisung | + | Umbuchung, wenn eigener Name/IBAN, sonst Einnahme |
| `TRANSFER_OUTBOUND`, `TRANSFER_INSTANT_OUTBOUND`, `CUSTOMER_OUTBOUND_REQUEST` | Ausgehende Überweisung | − | Umbuchung, wenn eigener Name/IBAN, sonst Ausgabe |
| `INTEREST_PAYMENT` | Zinsen | + | Einkommen (Kapitalerträge) |
| `DIVIDEND` | Dividende (ggf. USD mit `fx_rate`) | + | Einkommen (Kapitalerträge) |
| `BENEFITS_SAVEBACK` | Saveback-Gutschrift | + | Einkommen (Cashback) |
| `TAX_OPTIMIZATION` | Steuerkorrektur (amount 0, nur `tax`) | ± | Steuern |
| `BUY`, `SELL`, `IPO_SUBSCRIPTION` | Wertpapiergeschäft / Sparplan | ± | Investment (nicht in Ausgaben) |

**Eigenheiten:** Bei manchen Kartenzahlungen endet `description` auf `null` (z. B. `REWE …null`) –
beim Import entfernen. Händlernamen variieren in der Schreibweise (`EDEKA X` / `EDEKA x`,
`DM-Drogerie Markt` / `DM DROGERIE SAGT DANKE`) → normalisieren, bevor Regeln greifen.

## 9. Trade-Republic-Timeline (Live-Abruf, analysiert am 2026-12-09)

Quelle: Stichprobe der letzten 60 Tage über `pytr` (v2-Web-Login), danach gelöscht.

- **IDs:** Timeline-`id` ≠ CSV-`transaction_id` → eigene Spalte `api_id`.
- **Zeitstempel:** Timeline = Zeitpunkt der Zahlung, CSV = Buchung (bis zu ~2,5 Tage später).
- **Händlernamen:** bereinigt („REWE“ statt „REWE … oHG“), **kein MCC-Code** in der API.
- **Beträge:** Timeline-Betrag = Kontowirkung (netto). Steuer/Gebühr/Stückzahl nur als deutscher
  Text in den Details („Steuern: 1,17 €“, „0,59545 × 83,97 €“) → werden geparst und auf brutto
  zurückgerechnet. Saveback erscheint negativ, ist aber Guthaben (CSV positiv).
- **Typen:** andere Namen als in der CSV (z. B. `BANK_TRANSACTION_OUTGOING_DIRECT_DEBIT`) →
  Übersetzung auf CSV-Typen in `connectors/tr_mapping.py`.

- **Saveback:** EIN Timeline-Eintrag (`SAVEBACK_AGGREGATE`, −X) = Gutschrift +X **und** Kauf −X
  (kontoneutral). Die CSV hat dafür zwei Zeilen → wir erzeugen ebenfalls zwei Buchungen
  (`<id>:saveback` und `<id>`).
- **Orders:** In der CSV ggf. mehrere Zeilen (Teilausführungen: ganze Stücke + Bruchstück; IPO:
  Vorauszahlung + Erstattung + Zuteilung mit 0 €), in der Timeline eine Buchung.
- `BANK_TRANSACTION_OUTGOING_SCHEDULED` = ausgeführter Dauerauftrag → `TRANSFER_OUTBOUND`.

**Zusammenführung CSV ↔ API:** gleiche Kontowirkung + Buchungstag ±4 Tage + Gegenstück stammt aus
der jeweils anderen Quelle → bestehende Buchung wird ergänzt (CSV maßgeblich für Beträge/Datum,
sonst nur fehlende Felder). Bei Wertpapieren zusätzlich Gruppen-Zuordnung: gleiche ISIN,
±10 Tage, Summe mehrerer Buchungen = Gegenseite → die CSV-Zeilen bleiben, tragen die API-ID
(`<id>`, `<id>#2`, …). Mit einer kompletten echten Historie geprüft: alle CSV-Zeilen zugeordnet, 0 Duplikate,
Saldo = TR-Guthaben auf den Cent.
