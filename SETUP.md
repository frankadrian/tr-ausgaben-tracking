# Einrichtung und Benutzung

Diese Anleitung führt dich Schritt für Schritt von „Repo geklont“ bis zur ersten Auswertung
deiner Trade-Republic-Buchungen. Alles läuft nur auf deinem Rechner.

> **Systemvoraussetzung:** Entwickelt und getestet auf **macOS**. Der Schlüssel der Datenbank
> und die Trade-Republic-Sitzung liegen im macOS-Schlüsselbund, die Daten unter
> `~/Library/Application Support/finanz-app`. Andere Systeme sind nicht getestet.

---

## 1. Werkzeuge installieren

Du brauchst [Homebrew](https://brew.sh), dann:

```bash
brew install uv node git
```

- **uv** verwaltet Python und die Python-Pakete. Python 3.12 musst du nicht selbst
  installieren, das holt uv bei Bedarf.
- **Node.js ≥ 20** wird nur zum Bauen der Oberfläche gebraucht.

## 2. Projekt holen und installieren

```bash
git clone <URL-dieses-Repos> finanz-app
cd finanz-app
make install
```

`make install` installiert die Python-Abhängigkeiten (in `.venv/`) und die Frontend-Pakete
(in `web/node_modules/`). Danach optional prüfen, ob alles funktioniert:

```bash
make test
```

## 3. App starten

```bash
make run
```

Das baut die Oberfläche und startet die App. Der Browser öffnet sich automatisch unter
**http://127.0.0.1:8765**. Die App ist nur von diesem Rechner aus erreichbar.

Beim **ersten Start**:

- legt die App ihren Datenordner an (`~/Library/Application Support/finanz-app`, nur für deinen
  Benutzer lesbar),
- erzeugt einen zufälligen Schlüssel für die verschlüsselte Datenbank und speichert ihn im
  Schlüsselbund unter „finanz-app“. macOS fragt eventuell, ob Python auf den Schlüsselbund
  zugreifen darf: „Immer erlauben“ erspart dir die Frage bei jedem Start.
- legt Standard-Kategorien und Regeln an.

Beenden: im Terminal `Ctrl+C`.

> ⚠️ **Den Schlüsselbund-Eintrag „finanz-app / db-key“ nicht löschen.** Ohne ihn lässt sich die
> Datenbank nicht mehr öffnen. Mach deshalb regelmäßig Backups (Schritt 8).

## 4. Buchungen in die App holen

Oben im Menü auf **Import**. Es gibt zwei Wege, die du auch kombinieren kannst: Buchungen,
die in beiden Quellen vorkommen, werden automatisch zusammengeführt, nicht doppelt gezählt.

### Weg A: CSV-Export (empfohlen für den Anfang)

1. In der Trade-Republic-App den **Transaktionsexport** als CSV erstellen (zu finden in den
   Profil- bzw. Konto-Einstellungen; der genaue Ort kann sich mit App-Updates ändern).
2. Die Datei auf den Mac holen.
3. In der App unter **Import** die Datei in das Feld ziehen (oder anklicken und auswählen).
4. Die **Vorschau** prüfen: Zeitraum, Anzahl neuer und bereits vorhandener Buchungen.
5. **Datei importieren** klicken.

Die Datei wird nur im Arbeitsspeicher verarbeitet und nicht gespeichert. Du kannst denselben
oder einen neueren Export jederzeit erneut importieren, schon Vorhandenes wird erkannt.

Zum Ausprobieren ohne eigene Daten: `fixtures/trade_republic/transaction_export_sample.csv`
enthält erfundene Beispielbuchungen. Wenn du die später wieder loswerden willst, siehe
[Neu anfangen](#neu-anfangen).

### Weg B: Live-Abruf von Trade Republic

> Nutzt die inoffizielle Bibliothek `pytr` (siehe Hinweis in der [README](README.md)).
> Nur lesend, aber auf eigenes Risiko.

1. Unter **Import** in der Karte **Trade Republic** auf **Anmelden**.
2. Telefonnummer (`+49…`) und PIN eingeben. Die **PIN wird nie gespeichert.**
3. Den Login **in der Trade-Republic-App bestätigen** oder, falls verlangt, den Code aus der
   Authenticator-App eingeben.
4. **Jetzt abrufen** klicken. Beim ersten Mal wird die komplette Historie geholt, danach nur
   Neues.

Die Sitzung bleibt im Schlüsselbund gespeichert, beim nächsten Mal reicht **Jetzt abrufen**.
**Abmelden** löscht die Sitzung.

Alternativ auf der Kommandozeile (praktisch zur Fehlersuche):

```bash
uv run finanz-tr login
uv run finanz-tr status
uv run finanz-tr logout
```

## 5. Kategorien einrichten

Die meisten Buchungen ordnet die App beim Import automatisch zu (über Händlerregeln, den
MCC-Code von Kartenzahlungen und den Buchungstyp). Den Rest erledigst du einmalig:

1. Menü **Kategorien** → Abschnitt **Eigene Konten**: deinen Namen und die IBANs deiner
   anderen Konten (z. B. Girokonto) eintragen. Überweisungen dorthin oder von dort zählen dann
   als **Umbuchung**, nicht als Einnahme oder Ausgabe. **Das ist wichtig für richtige Zahlen.**
2. Abschnitt **Ohne Kategorie**: Hier stehen die Gegenparteien ohne Zuordnung, die häufigsten
   zuerst. Einer Gegenpartei eine Kategorie geben → daraus wird eine Regel, die auch für
   künftige Buchungen gilt.
3. Unter **Eigene Regeln** kannst du Regeln genauer fassen (Suchtext oder regulärer Ausdruck,
   Gegenpartei/Verwendungszweck/MCC/Buchungstyp, Betragsbereich, Priorität) oder abschalten.
4. Dein Gehalt der Kategorie **Gehalt** zuordnen, falls das nicht schon automatisch passiert
   ist. Das braucht die Auswertung „von Gehalt zu Gehalt“ (Schritt 6).

Einzelne Buchungen kannst du unter **Buchungen** direkt umkategorisieren.
**Automatisch zuordnen** wendet die Regeln erneut auf alle Buchungen ohne Kategorie an.

## 6. Auswerten

- **Übersicht:** Einnahmen, Ausgaben und Gespartes im Zeitraum, Ausgaben nach Kategorie,
  Top-10-Händler und Verlauf der letzten 12 Zeiträume. Mit Klick auf eine Kategorie siehst du
  die Buchungen dahinter.
  - **Zeitraum:** Umschalten zwischen **Kalendermonat** und **Von Gehalt zu Gehalt**. Bei
    letzterem stellst du ein, an welchem Tag das Gehalt kommt. Der Zeitraum beginnt mit dem
    tatsächlichen Gehaltseingang (Kategorie „Gehalt“), sonst mit dem Zahltag.
  - **Budgets:** eine Obergrenze für alle Ausgaben oder je Kategorie, mit Ampel, wie viel
    schon verbraucht ist.
- **Buchungen:** alle Buchungen mit Suche (Gegenpartei, Zweck, ISIN …), Filtern nach
  Zeitraum, Konto, Kategorie, Richtung und Betrag. **Als CSV exportieren** speichert die
  gefilterte Liste als CSV für Excel/Numbers. **Achtung:** Diese Datei ist unverschlüsselt.
- **Fixkosten:** erkannte Abos und wiederkehrende Zahlungen, Fixkosten pro Monat,
  Preisänderungen und ausgebliebene Zahlungen.

## 7. Aktuell halten

Einfach ab und zu die App starten (`make run`) und entweder **Jetzt abrufen** klicken oder
einen neuen CSV-Export importieren. Neue Buchungen werden automatisch kategorisiert.

## 8. Backups

Menü **Sicherung**:

1. **Backup-Ordner** wählen. Standard ist `~/Finanz-Backups`. Nimm keinen Ordner, der mit
   iCloud, Dropbox o. Ä. synchronisiert wird; die App warnt dich, wenn es danach aussieht.
2. Ein **Passwort** vergeben und **Jetzt sichern** klicken. Das Backup ist mit diesem Passwort
   verschlüsselt und unabhängig vom Schlüsselbund. Du kannst es also auch auf einem neuen Mac
   wiederherstellen.
3. Das Passwort sicher aufbewahren (z. B. im Passwort-Manager). **Ohne Passwort lässt sich das
   Backup nicht öffnen**, die App speichert es nicht.

**Wiederherstellen:** in der Liste **Vorhandene Backups** auf **Wiederherstellen** und das
Passwort eingeben. Die bisherige Datenbank bleibt als Sicherheitskopie im Datenordner liegen.

## 9. Aktualisieren

```bash
git pull
make install
make run
```

Änderungen an der Datenbankstruktur werden beim Start automatisch übernommen. Vorher ein
Backup zu machen schadet nicht.

---

## Häufige Fragen und Probleme

**Die Seite zeigt „Frontend noch nicht gebaut“.**
`make web` ausführen (oder `make run`, das baut die Oberfläche mit).

**„Address already in use“ beim Start.**
Die App läuft schon (z. B. in einem anderen Terminal-Fenster) oder ein anderes Programm nutzt
Port 8765. Das andere Fenster schließen bzw. mit `Ctrl+C` beenden.

**Der Live-Abruf funktioniert nicht mehr.**
Trade Republic ändert die (inoffizielle) Schnittstelle gelegentlich. Abmelden, neu anmelden;
hilft das nicht, mit `uv run finanz-tr status` prüfen und vorerst den CSV-Export nutzen.

**Kann ich sehen, ob die App irgendwohin telefoniert?**
Ja: http://127.0.0.1:8765/api/privacy zeigt die erlaubten Hosts (nur Trade Republic) und
alle blockierten Verbindungsversuche. Details in der [README](README.md#datenschutz).

**Wo liegen meine Daten?**
`~/Library/Application Support/finanz-app/finanz.db` (verschlüsselt). Den Ort kannst du mit der
Umgebungsvariable `FINANZ_DATA_DIR` ändern, z. B. für eine zweite Test-Datenbank:

```bash
FINANZ_DATA_DIR=~/finanz-test make run
```

### Neu anfangen

Alles löschen und mit leerer Datenbank starten (**unwiderruflich**, vorher ggf. Backup):

1. App beenden.
2. Den Ordner `~/Library/Application Support/finanz-app` löschen.
3. In der App **Schlüsselbundverwaltung** nach „finanz-app“ suchen und die Einträge löschen
   (DB-Schlüssel, Trade-Republic-Sitzung, Telefonnummer).
4. `make run`: Die App startet wie beim ersten Mal.

## Für Entwickler

```bash
make dev      # Backend + Vite-Dev-Server mit Hot Reload (Frontend: http://127.0.0.1:5173)
make lint     # ruff + TypeScript-Check
make format   # Code formatieren
```

Die API-Dokumentation gibt es lokal unter http://127.0.0.1:8765/api/docs.
Architektur und Hintergründe: [PRD.md](PRD.md).
