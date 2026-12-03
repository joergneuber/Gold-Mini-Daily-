# Google-Sheets-State-Architektur – Multi-Strategy

**Status:** Architekturentscheidung aus dem Nutzerentscheid vom 03.12.2026  
**Repository:** joergneuber/Gold-Mini-Daily-  
**Entwicklungsbranch:** `multi-strategy`  
**Produktionsbranch:** `main` (Classic; bis zur ausdrücklichen Produktionsfreigabe unverändert)

## 1. Zweck und Geltungsbereich

Dieses Dokument hält die neuere Entscheidung fest, den persistenten Zustand der Multi-Strategy in einem privaten Google Sheet auf Google Drive zu führen. Es ersetzt für die Multi-Strategy die zuvor vorgesehene private Git-State-/Git-Commit-Persistenz. Es ändert keine fachlichen Strategieregeln.

Das Sheet dient der manuellen Erfassung tatsächlicher Trades und der Verwaltung der daraus abgeleiteten Positions- und Portfoliozustände. Es ist keine Brokeranbindung und löst keine automatischen Orders aus.

Vier Strategien bleiben fachlich getrennt:
1. Trendfolge V1e
2. Range-Ausbruch
3. Charttechnik C – Reversal
4. Mean Reversion

## 2. Führende Datenhaltung

- Das private Google Sheet ist die maßgebliche persistente State-Quelle der Multi-Strategy.
- GitHub enthält ausschließlich Programmcode, Tests und nicht-personenbezogene technische Schemas/Dokumentation.
- Private Trade-, Positions-, Portfolio- und Kontodaten dürfen nicht in Git-Dateien, Commit-Inhalte, Actions-Logs, Actions-Caches oder Actions-Artefakte geschrieben werden.
- Es wird kein zusätzlicher `multi-strategy-state`-Branch angelegt.
- `events` ist append-only und bildet die führende Ereignishistorie.
- Positions- und Portfolioansichten sind daraus abgeleitete Projektionen; sie dürfen die Ereignishistorie nicht ersetzen oder rückwirkend umschreiben.
- Manuelle Trade-Erfassung ist der einzige Weg, tatsächliche Ausführungen in das System einzubringen. Keine Broker-API, keine automatische Orderaufgabe und keine automatische Orderänderung.

## 3. Transaktions- und Veröffentlichungsgrenze

Git-Commits werden für den persistenten Multi-Strategy-Zustand durch eine Google-Sheets-Transaktion ersetzt:

- Zusammengehörige Änderungen werden in genau einem `spreadsheets.batchUpdate` veröffentlicht.
- Eine stabile `transaction_id` identifiziert jeden fachlichen Schreibvorgang.
- Ereignis-/Positions-/Portfolio-/Outbox-/Quarantäneänderungen, soweit im Vorgang betroffen, werden gemeinsam veröffentlicht.
- Ein Transaktionsmarker wird im selben Batch geschrieben.
- Nach dem Schreiben erfolgt Read-after-write-Prüfung anhand der `transaction_id` und der erwarteten Inhalte/Versionen.
- Bei Timeout oder unklarem API-Ergebnis wird zuerst nach derselben `transaction_id` gesucht. Es wird niemals blind erneut angehängt.
- Single Writer: zustandsverändernde Workflows dürfen nicht parallel schreiben. Die Workflow-Concurrency muss serialisieren und laufende Vorgänge nicht abbrechen.
- Sheets ist keine relationale Datenbank. Datenmodell, Schlüssel, Validierung, Deduplizierung und Recovery müssen explizit implementiert und getestet werden.

## 4. Logische Tabellenrollen

Die folgenden Rollen sind erforderlich. Die konkreten Tab-Namen und Spalten werden in den versionierten Schemas festgelegt und vor dem ersten Live-Schreibzugriff gegen das tatsächlich ausgewählte private Sheet geprüft.

- **Manuelle Trades:** Eingabefläche für tatsächliche, vom Nutzer manuell erfasste Ausführungen.
- **Events:** append-only Ereignishistorie; interne `event_id`, externe Fill-ID (falls manuell vorhanden), `transaction_id`, fachlicher Zeitstempel und Scope bleiben getrennte Identitäten/Felder.
- **Positions:** abgeleitete Einzelpositionen; Strategie-/Setup-/Positionsidentität und eigenes Managementprofil bleiben getrennt.
- **Portfolio:** abgeleitete gemeinsame Portfolio-/Risikoprojektion.
- **Outbox:** persistente Alert-Anforderungen und Zustellquittungen; Statuswerte bleiben `SENT`, `FAILED`, `SKIPPED_DUPLICATE`.
- **Quarantine:** append-only Ablage ungültiger/unklarer Meldungen; keine Buchungswirkung.
- **Transactions:** Transaktionsmarker und Recovery-Nachweise.

Die Namen oben bezeichnen zunächst logische Rollen, keine Behauptung, dass die Tabs im vorhandenen Sheet bereits so heißen.

## 5. Unverändert geschützte Fachregeln

Die Google-Sheets-Umstellung ist ausschließlich eine Änderung der technischen Persistenz- und Synchronisationsschicht. Sie darf insbesondere nicht verändern:

- C1: getrennte Strategiepositionen mit eigenen IDs/Managementprofilen; gemeinsames Portfolio-Risikobudget.
- C2: maximal aggregiertes initiales offenes Gold-Risiko von 2.0R; gemeinsamer periodisch fixierter 1R-Eurobetrag.
- C3: instrumentweiter Hedge-Blocker; Gegensignal wird `CONFLICT` und schließt keine Position.
- C4: kein automatisches Size-Downsizing ohne ausdrückliche Strategieerlaubnis.
- C5: simultane Signale als atomarer Batch; bei Budgetüberschreitung konkurrierende neue Signale `CONFLICT`; kein Scaling/Prioritätslauf.
- C6: gemeinsamer 1R-Eurobetrag bleibt im Kalenderzeitraum fix.
- C7: Drawdown-Sperre ab 10 %; Freigabe erst bei höchstens 5 % und zwei vollständigen fehlerfreien Prüfzyklen ohne `DATA_ERROR`.
- D1–D3 sowie D4.1–D4.10, soweit fachlich anwendbar; die technische Commit-/Recovery-Mechanik wird für Sheets neu abgebildet.
- B5.1–B5.5, einschließlich Teilfills, tatsächlicher Fillpreise, Kosten/FX und Stop-Trigger-vs-Fill-Trennung.

Positionen behalten ausschließlich die Lebenszykluswerte `OPEN`, `CLOSING`, `CLOSED`. `DATA_ERROR`, `CRV_BREACH`, BE, Trailing, Stop und Fill-Events sind keine Positionsstatuswerte. Ein Datenfehler schließt keine Position.

## 6. D4-Übertragung auf Google Sheets

Die fachlichen D4-Schutzgarantien bleiben bestehen; nur ihre technische Durchsetzung wird angepasst:

- D4.1 / Single Writer: serialisierte Schreibvorgänge statt Git-State-Branch-/Lease-Konstruktion.
- D4.2: begrenzte technische Retries mit Backoff und Fehlerhistorie; keine Endlosschleifen.
- D4.3 / D4.8: append-only Events bleiben führend; beschädigte/unvollständige Historie führt fail-safe zu `DATA_ERROR`; nur eindeutig aus validierter Historie ableitbare Projektionen dürfen rekonstruiert werden.
- D4.4 / D4.10: persistente Outbox, Empfänger-Dedupe und Quittungsprüfung; keine Exactly-once-Behauptung für nicht-idempotente Empfänger.
- D4.5: ein gemeinsamer atomarer Sheets-Batch ist die Veröffentlichungsgrenze; `transaction_id` und Read-after-write ersetzen Commit-SHA/Remote-Ancestry.
- D4.6: fachliche Zeitordnung ausschließlich nach gültigem `event_timestamp` mit expliziter Zeitzone, normalisiert nach UTC; `ingest_timestamp` ersetzt ihn niemals.
- D4.7: ungültige externe Fill-ID oder ungültiger Ereigniszeitstempel führt in Quarantäne und `DATA_ERROR`, ohne Buchungswirkung; keine künstlichen Fill-IDs.
- D4.9: Crash-/Timeout-Recovery prüft Transaktionsmarker und erwartete Inhalte, bevor ein Vorgang erneut ausgeführt wird.
- D4.10: Recovery und Freigabe bleiben scope-bezogen; intakte offene Positionen werden nicht allein wegen eines Fehlers geschlossen.

## 7. Branch- und Produktionsgrenzen

- Die gesamte Multi-Strategy-Implementierung entsteht und wird zunächst ausschließlich auf `multi-strategy` geprüft.
- `main` bleibt vorerst Classic-Produktion. Die bestehende `.github/workflows/mini_daily_gold.yml` und die übrigen Classic-Produktionsdateien werden nicht geändert.
- Für die Übergangsphase ist Variante B freigegeben: genau eine zusätzliche, isolierte Synchronisations-Workflowdatei auf `main`. Sie darf ausschließlich Programmcode aus dem Branch `multi-strategy` auschecken und ausführen.
- Diese Bridge darf keine private Sheet-Daten in GitHub speichern, loggen, cachen oder als Artefakt veröffentlichen.
- Die Bridge wird erst aktiviert, wenn der Multi-Strategy-Sync-Code und seine Tests vorhanden und lokal/CI-seitig geprüft sind. Der erste Live-Schreibtest benötigt einen explizit ausgewählten Sheet-Zielbereich und Read-after-write-Nachweis.
- Classic/`main` wird erst abgelöst, wenn Multi-Strategy fachlich vollständig, technisch stabil und fehlerfrei nach den festgelegten Abnahmekriterien läuft und der Nutzer die Produktionsumstellung ausdrücklich freigibt. Die jetzige Freigabe für Variante B ist keine Freigabe zur Ablösung.

## 8. Noch vor Live-Betrieb nachzuweisen

1. Versionierte Schemas und Pflichtfelder für alle logischen Tabellenrollen.
2. Stabile IDs und Dedupe-Regeln für manuelle Trades, Events, Transaktionen und Outbox.
3. Vollständige atomare Batch-Grenze inklusive Transaktionsmarker.
4. Read-after-write und sichere Recovery bei Timeout, Prozessabbruch und parallelem Workflow-Start.
5. Validierung der vorhandenen OAuth-Berechtigung für die Sheets API; das bisherige Drive-Upload-Token wird nicht ungeprüft als Sheets-fähig vorausgesetzt.
6. Secret- und Datenschutzprüfung: keine privaten Sheet-Inhalte in Logs, Caches, Artefakten oder Git.
7. Forensischer Vergleich gegen die vorhandenen Strategie- und C1–C7/D1–D4/B5-Regeln.
8. Tests für Normalfälle, Duplikate, Quarantäne, Teilfills, Recovery und Scope-Sperren.
9. Ein kontrollierter Live-Lesetest und danach ein ausdrücklich freigegebener Schreibtest im privaten Sheet.

## 9. Statusdisziplin

Dieses Dokument ist eine Architektur-Entscheidungsnotiz. Es behauptet weder, dass die Sheets-Implementierung bereits existiert, noch dass die OAuth-Berechtigung, das private Sheet oder ein Live-Schreibzugriff bereits geprüft wurden. Offene technische Details müssen vor Live-Betrieb konkretisiert und getestet werden.
