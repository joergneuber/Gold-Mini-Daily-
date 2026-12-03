# Google-Sheets-State-Architektur – Multi-Strategy

**Grundlage:** D4.0.2 technische Revision 0.3 (Google Sheets), Implementierungsplan Revision 1.2 und Nutzerfreigaben vom 03.12.2026.  
**Repository:** joergneuber/Gold-Mini-Daily-  
**Entwicklungsbranch:** `multi-strategy`  
**Produktionsbranch:** `main` (Classic; bleibt bis zur vollständigen Abnahme unverändert)

## 1. Ziel und fachlicher Scope

Ein privates Google Sheets auf Google Drive ist der maßgebliche persistente State-Speicher der brokerlosen Gold-Multi-Strategy. Tatsächlich ausgeführte Trades werden manuell erfasst. Es gibt keine Brokeranbindung, keine Brokerabfragen, keine automatischen Orders, keine Kauf-/Verkaufsaufträge und keine automatischen Stornierungen. Alerts sind ausschließlich Benachrichtigungen.

Vier Strategien bleiben getrennt:
1. Trendfolge V1e
2. Range-Ausbruch
3. Charttechnik C – Reversal
4. Mean Reversion

Die frühere private GitHub-State-Repo-/Git-Commit-Persistenz ist für diese Zielarchitektur verworfen. Es wird kein `multi-strategy-state`-Branch angelegt.

## 2. Führende Datenhaltung und Datenschutz

- Das private Google Sheet ist die maßgebliche persistente State-Quelle.
- `EVENTS` ist führend und append-only; `POSITIONS` und `PORTFOLIO` sind ausschließlich abgeleitete Projektionen.
- GitHub enthält Programmcode, Tests sowie nicht-personenbezogene technische Schemas/Dokumentation.
- Trade-, Positions-, Portfolio-, Kontodaten und Rohpayloads dürfen niemals in Git-Dateien, Commit-Inhalte, Actions-Logs, Job Summaries, Actions-Caches oder Actions-Artefakte gelangen.
- Keine öffentlichen Sheet-Freigaben; Zugriff nur für ausdrücklich freigegebene Konten.
- Keine Migration aus `trade_alert_state.json`, Actions Cache/Artifacts oder öffentlichen GitHub-Dateien. Der Classic-Alert-Cache ist kein D4-State.
- Keine kostenpflichtigen Datenfeeds/APIs als Voraussetzung.

## 3. Logische Sheets-Tabs

Die Namen sind die in D4.0.2 Revision 0.3 vorgeschlagenen logischen Rollen; das Sheet ist noch nicht angelegt und die reale Struktur muss vor Live-Betrieb geprüft werden.

| Tab | Rolle |
|---|---|
| `MANUAL_INPUT` | Kontrollierter Eingangsbereich; Nutzer erfasst tatsächliche Ausführungen. Eingereichte Zeilen nach Submit nicht mehr ändern; Statusspalte durch Workflow. |
| `EVENTS` | Führende Eventhistorie, append-only; nur Single Writer. |
| `POSITIONS` | Abgeleitete Positionsprojektion. |
| `PORTFOLIO` | Abgeleitete Portfolio-/Risikoprojektion. |
| `TRANSACTIONS` | Transaktionsmarker und Recovery-Nachweis. |
| `QUARANTINE` | Append-only für ungültige/unklare Eingänge; keine Buchungswirkung. |
| `OUTBOX` | Persistente Alert-Anforderungen. |
| `OUTBOX_RECEIPTS` | Append-only Zustellversuche und Empfängerquittungen. |
| `AUDIT` | Append-only Audit- und Recovery-Ereignisse. |
| `CONTROL` | Schema-/Replay-Version, Integritätsstatus und Konfigurationsreferenzen. |

## 4. Getrennte Identitäten und manuelle Ausführung

`event_id`, `manual_input_id`, `manual_execution_ref`, `transaction_id`, `outbox_message_id` und `quarantine_id` haben getrennte Rollen und dürfen nicht gegeneinander ausgetauscht werden.

- `manual_input_id` identifiziert einen eingereichten manuellen Eingabevorgang und muss retry-/neustartstabil sein.
- `manual_execution_ref` ist optional und darf nur eine vom Nutzer belegte Ausführungs-/Abrechnungsreferenz enthalten.
- `event_id` bleibt die interne D3-Eventidentität.
- Es werden keine künstlichen `external_fill_id`, `broker_order_id`, `client_order_id` oder `operation_id` erzeugt.
- Jede tatsächliche Teil-Ausführung bleibt ein eigenes `FILL_EVENT`; keine fiktive Sammelausführung.
- `Q_target`, `Q_filled` und `Q_remaining_order` bleiben getrennt. Eine externe Restorder ist nur eine vom Nutzer gemeldete Information, niemals ein Systemauftrag.
- B5.2 hält `FILL_EVENT`, `EXECUTION_ANALYSIS`, `COST_EVENT` und `FX_CONVERSION_EVENT` getrennt. Fehlende Kosten-/FX-Daten sind unbekannt, niemals automatisch null.
- B5.5: Stop-Trigger ist kein Fill; tatsächliche Ausführungspreise und Teil-Exit-Fills werden einzeln erfasst; Position bleibt bis zum vollständigen tatsächlichen Exit `OPEN`/`CLOSING`.

Numerische Feldtypen, Dezimalpräzisionen, Mengen-/Einheiten-/Währungs-/Kostenmodell und die genaue Erzeugung von `manual_input_id` sind noch vor Live-Implementierung gegen das tatsächliche Gold-Instrumentmodell und D1–D3/B5 abzugleichen. Keine Werte oder Einheiten werden geraten.

## 5. Transaktions- und Recovery-Grenze

- Eine einzige `spreadsheets.batchUpdate`-Anfrage veröffentlicht alle tatsächlich betroffenen Event-, Projektions-, Outbox-, Audit-/Quarantäne- und Transaktionsdaten gemeinsam.
- `AppendCellsRequest` und `UpdateCellsRequest` können in dieser Batch gemeinsam verwendet werden.
- `TRANSACTIONS` erhält den `PREPARED`-Marker, `transaction_id`, betroffene `event_id(s)`, Versionen und Write-Set-Nachweis im selben atomaren Batch; kein separater Vorab-Write.
- `COMMITTED` wird nur aus Marker plus Read-after-write-Abgleich des vollständigen erwarteten Write Sets abgeleitet; kein Git-Commit-SHA oder Remote-Branch-Ancestry.
- Bei Timeout/Lost Response niemals blind erneut anhängen. Exakt dieselbe `transaction_id`, Marker, Events, Projektionen, Outbox und Write-Set-Hash read-after-write prüfen.
- Vollständiger konsistenter Nachweis → `COMMITTED` ableiten. Teil-/Widerspruchszustand → `DATA_ERROR` und manuelle Klärung. Ein fehlender Marker allein beweist wegen fehlender zugesicherter starker Folge-Read-/CAS-Semantik keinen Nicht-Commit; Wiederholung nur nach definitiver Nichtanwendungsbestätigung.
- Single Writer: nur ein zentraler State-Sync-Workflow schreibt kanonische Tabs. Alle Producer übergeben Daten/Signale, schreiben aber nicht selbst in Sheets.
- Sheets ist keine relationale Datenbank, kein WORM-Speicher und kein garantiertes Exactly-once-System.

## 6. Geschützte C-/D-/B5-Regeln

Diese Persistenzumstellung verändert keine fachlichen Regeln:

- C1: getrennte Strategiepositionen mit eigenen IDs/Managementprofilen; gemeinsames Portfolio-Risikobudget.
- C2: aggregiertes offenes initiales Gold-Risiko maximal `2.0R`; gemeinsamer periodisch fixierter `1R`-Eurobetrag.
- C3: instrumentweiter Hedge-Blocker; Gegensignal wird `CONFLICT` und schließt keine Position.
- C4: kein automatisches Size-Downsizing ohne ausdrückliche Strategieerlaubnis.
- C5: simultane Signale atomar als Batch prüfen; bei Budgetüberschreitung konkurrierende neue Signale `CONFLICT`; kein Scaling/Prioritätslauf.
- C6: gemeinsamer 1R-Eurobetrag bleibt im Kalenderzeitraum fix.
- C7: Drawdown-Sperre ab 10 %; Freigabe erst bei höchstens 5 % und zwei vollständigen fehlerfreien Prüfzyklen ohne `DATA_ERROR`. Zwei Prüfzyklen gelten ausschließlich für C7.
- D1: unveränderlicher Entry-Snapshot beim ersten tatsächlichen Teilfill; spätere Ausführungen dürfen ihn nicht überschreiben.
- D2: Signal-, Permission-/Portfolio-, Order- und Positionsstatus getrennt; Positionslebenszyklus ausschließlich `OPEN`, `CLOSING`, `CLOSED`; `DATA_ERROR` schließt keine Position.
- D3: deterministische Event-IDs, Dedupe und Audit bleiben maßgeblich.
- D4.1–D4.10: Schutzgarantien bleiben; technische Persistenz-/Recovery-Mechanik wird auf Sheets übersetzt.
- B5.1–B5.5: Teilfills, tatsächlicher Fill-VWAP, Kosten/FX, CRV_BREACH-Restorderbehandlung und Stop-Trigger-vs-Fill bleiben geschützt.

## 7. Branch- und Produktionsgrenzen

- Die Multi-Strategy-Implementierung und Tests erfolgen zunächst ausschließlich auf `multi-strategy`.
- `main` bleibt Classic-Produktion. Die bestehende `.github/workflows/mini_daily_gold.yml` und alle übrigen Classic-Produktionsdateien bleiben unangetastet.
- Variante B ist jetzt ausdrücklich freigegeben: eine zusätzliche, isolierte Synchronisations-Workflowdatei auf `main`, die ausschließlich Programmcode aus `multi-strategy` auscheckt und ausführt.
- Diese Bridge wird erst aktiviert, wenn der Sheets-Writer und seine Tests vorhanden und geprüft sind. Sie erhält minimale GitHub-Rechte, keine Contents-Schreibrechte und darf keine privaten Sheet-Daten speichern, loggen, cachen oder als Artefakt veröffentlichen.
- Die Multi-Strategy soll Classic auf `main` erst ablösen, wenn sie fachlich vollständig, technisch stabil und fehlerfrei nach den Abnahmekriterien läuft und die Produktionsumschaltung ausdrücklich freigegeben ist. Die jetzige Variante-B-Freigabe ist keine Freigabe zur Ablösung.

## 8. Implementierungsreihenfolge und offene Gates

1. **Phase 0:** Live-HEADs/Tree frisch prüfen; vollständige forensische Baseline; C1–C7/D1–D3/B5.1–B5.5 gegen Code/Register abgleichen; Gold-Instrument-, Mengen-, Preis-, Währungs-, Kosten- und bestehende Positionsdaten belegen.
2. **Phase 1:** Sheets-Client, Tab-/Header-/Schema-Versionen, Validierung und getrennte Identitäten.
3. **Phase 2:** manuelle Ausführungserfassung und B5.1–B5.5.
4. **Phase 3:** Sheets-Transaktionen, Projektionen, Quarantäne, Audit und Recovery.
5. **Phase 4:** gemeinsames Portfolio-/Risikomodell C1–C7.
6. **Phase 5:** vier getrennte Strategiemodule; vorhandene Logik zuerst adaptieren, dann kontrolliert entkoppeln.
7. **Phase 6:** persistente Outbox und Benachrichtigungen.
8. **Phase 7:** zentraler State-Sync-Workflow und die freigegebene isolierte Bridge auf `main`.

Vor Live-Betrieb zusätzlich erforderlich: private Arbeitsmappe, bestätigte Tab-/Schutzstruktur, Automationsidentität und OAuth/API-Aktivierung, Backup/Restore, manuelle Eingangs-ID-Strategie, Initialisierungsquelle für reale offene Positionen und kontrollierter Test in einer privaten Testmappe. Das bestehende Drive-Upload-Secret wird nicht ungeprüft als Sheets-Authentifizierung übernommen.

## 9. Status

Die Nutzerfreigabe vom 03.12.2026 erlaubt die Implementierung auf `multi-strategy` und Variante B für eine zusätzliche isolierte Bridge auf `main`. Sie erlaubt noch keine Live-Änderung der privaten Google-Sheets-Arbeitsmappe, solange Zielmappe/Automationsidentität und kontrollierter Testzugriff nicht konkret vorliegen. Backtests bleiben separat gesperrt.
## Write boundary hardening

The Sheets client accepts only appendCells and updateCells requests, with userEnteredValue stringValue cells only. It rejects delete/clear/format/formula operations and any non-text cell value. A repository test enforces that transaction.py is the only module that calls the client's batch_update boundary. The underlying Google service object is not exposed as a public attribute.
