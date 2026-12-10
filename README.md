# finanz-app

Lokale, private App zur Analyse von Kontobewegungen (Phase 1: Trade Republic).
**Einrichtung und Benutzung Schritt für Schritt: [SETUP.md](SETUP.md).**
Plan und Architektur: [PRD.md](PRD.md).

> **Hinweis:** Dies ist ein privates Hobbyprojekt und steht in keiner Verbindung zur
> Trade Republic Bank GmbH. Der Live-Abruf nutzt die inoffizielle Bibliothek
> [`pytr`](https://github.com/pytr-org/pytr), keine offizielle Schnittstelle: Er kann bei
> App-Updates jederzeit brechen, und ob die Nutzung mit den Bedingungen von Trade Republic
> vereinbar ist, musst du selbst beurteilen. Die App nutzt ausschließlich lesende Funktionen
> (keine Orders, keine Überweisungen). Nutzung auf eigenes Risiko, ohne Gewähr. Ohne Live-Abruf
> funktioniert alles auch mit dem CSV-Export aus der TR-App.

## Voraussetzungen

- [uv](https://docs.astral.sh/uv/) (`brew install uv`)
- Node.js ≥ 20 + npm

## Befehle

```bash
make install   # Python- und Frontend-Abhängigkeiten installieren
make web       # Frontend bauen (web/dist)
make run       # App starten → http://127.0.0.1:8765
make dev       # Backend + Vite-Dev-Server mit Hot Reload
make test      # Tests
make lint      # ruff + TypeScript-Check
```

## Datenschutz

Oberstes Ziel: **Die Daten verlassen diesen Rechner nicht.** Keine Cloud, keine Aggregatoren
(FinAPI, Tink …), keine Telemetrie, keine Cloud-KI.

### Welche Verbindungen es gibt

| Verbindung | Wohin | Wann | Was wird übertragen |
|---|---|---|---|
| Browser ↔ App | `127.0.0.1:8765` (nur dieser Rechner) | immer, wenn die App offen ist | alles bleibt lokal |
| App → Trade Republic | `api.traderepublic.com` (HTTPS + WebSocket), `app.traderepublic.com` | nur beim Anmelden und bei „Jetzt abrufen“ | Telefonnummer + PIN beim Login; danach Abruf deiner Timeline |

Sonst keine. Insbesondere: keine Update-Prüfung, keine Fehlerberichte, keine Schriftarten oder
Skripte aus dem Internet. CSV-Importe werden nur im Arbeitsspeicher verarbeitet.

### Wie das technisch abgesichert ist

- **Netzwerk-Sperre** ([`src/finanz/netguard.py`](src/finanz/netguard.py)): Beim Start der App
  und des `finanz-tr`-Befehls wird eine Allowlist aktiv. Jeder andere Zugriff wird im Prozess
  blockiert und protokolliert, egal welche Bibliothek ihn versucht:
  - DNS-Auflösung nur für erlaubte Hosts und `localhost`;
  - Verbindungen nur zu IP-Adressen erlaubter Hosts oder zu Loopback;
  - Lauschen (Server) nur auf Loopback;
  - auch die native HTTP-Bibliothek `curl_cffi` wird geprüft.

  Blockierte Zugriffe stehen im Log und unter `http://127.0.0.1:8765/api/privacy`.
- **Tests** prüfen, dass Zugriffe auf fremde Hosts (DNS, direkte IP, `requests`, `urllib`,
  asyncio/WebSocket, `curl_cffi`) fehlschlagen und der Server nicht auf `0.0.0.0` lauscht.
- Das **Frontend** wird vollständig lokal gebündelt; ein Test prüft den Build auf externe URLs.
- Die **Datenbank** ist mit SQLCipher verschlüsselt; der Schlüssel liegt im macOS-Schlüsselbund.
  Daten liegen in `~/Library/Application Support/finanz-app` (nur für deinen Benutzer lesbar).
- Die **PIN** wird nie gespeichert; im Schlüsselbund liegen nur Telefonnummer und Sitzungs-Cookies.
  „Abmelden“ löscht die Sitzungs-Cookies (die Telefonnummer bleibt zum Vorausfüllen erhalten).
- Es werden ausschließlich lesende Funktionen von pytr genutzt – keine Orders, keine Überweisungen.
- **Backups** (Seite „Sicherung“) landen nur in einem lokalen Ordner, den du wählst (Standard:
  `~/Finanz-Backups`, nicht in `~/Documents`, das macOS oft mit iCloud synchronisiert). Sie sind
  mit einem eigenen Passwort verschlüsselt (SQLCipher, PBKDF2) und hängen nicht am Schlüsselbund –
  ohne Passwort sind sie nicht lesbar. Das Passwort wird nie gespeichert. Liegt der gewählte Ordner
  vermutlich in einer Cloud-Synchronisation, warnt die App. Beim Wiederherstellen bleibt die
  bisherige Datenbank als Sicherheitskopie im Datenordner liegen.
- Der **CSV-Export** ist unverschlüsselt (sonst nicht mit Excel/Numbers lesbar) – exportierte
  Dateien also wie Kontoauszüge behandeln.
- Echte Kontoauszüge gehören nie ins Repo (`fixtures/private/` ist ignoriert).

### Eine Bank hinzufügen (Phase 2)

Neue Hosts (z. B. FinTS-Server von ING/DKB) werden ausschließlich in `ALLOWED_HOSTS` in
`netguard.py` eingetragen – mit Kommentar, wofür. Der Test `test_allowlist_is_only_trade_republic`
schlägt dann bewusst fehl und muss mit angepasst werden.

## Lizenz

[MIT](LICENSE). Die Beispieldatei in `fixtures/` enthält ausschließlich erfundene Daten.
