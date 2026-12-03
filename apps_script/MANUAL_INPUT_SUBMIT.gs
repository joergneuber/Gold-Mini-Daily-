/**
 * MANUAL_INPUT submission helper for the private Multi-Strategy workbook.
 *
 * No network requests, broker access or trading actions. Submission writes
 * only the four metadata cells for one selected row and applies a row guard.
 */
const MS_MANUAL_INPUT = Object.freeze({
  SHEET_NAME: "MANUAL_INPUT",
  HEADER_ROW: 1,
  METADATA_HEADERS: ["manual_input_id", "snapshot_hash", "submitted_at_utc", "status"],
  DRAFT: "DRAFT",
  SUBMITTED: "SUBMITTED",
  PROCESSED: "PROCESSED",
  QUARANTINED: "QUARANTINED",
  PROTECTION_PREFIX: "MULTI_STRATEGY_SUBMITTED:",
  AUTOMATION_EDITOR_PROPERTY: "AUTOMATION_EDITOR_EMAIL",
});

function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu("Multi-Strategy")
    .addItem("MANUAL_INPUT: Metadaten einrichten", "setupManualInputSheet")
    .addItem("Ausgewählte Zeile einreichen", "submitSelectedManualInput")
    .addToUi();
}

function setupManualInputSheet() {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(MS_MANUAL_INPUT.SHEET_NAME);
  if (!sheet) throw new Error("Tab MANUAL_INPUT wurde nicht gefunden.");

  const lastColumn = sheet.getLastColumn();
  if (lastColumn < 1) throw new Error("MANUAL_INPUT benötigt zuerst eine Kopfzeile mit Eingabefeldern.");
  const headers = sheet.getRange(1, 1, 1, lastColumn).getDisplayValues()[0].map(v => String(v).trim());
  validateHeaderNames_(headers);

  const present = MS_MANUAL_INPUT.METADATA_HEADERS.filter(name => headers.includes(name));
  if (present.length === 0) {
    sheet.getRange(1, lastColumn + 1, 1, MS_MANUAL_INPUT.METADATA_HEADERS.length)
      .setValues([MS_MANUAL_INPUT.METADATA_HEADERS]);
  } else {
    assertMetadataLayout_(headers);
  }

  const metadataStart = sheet.getLastColumn() - MS_MANUAL_INPUT.METADATA_HEADERS.length + 1;
  sheet.getRange(1, metadataStart, Math.max(1, sheet.getMaxRows()), MS_MANUAL_INPUT.METADATA_HEADERS.length)
    .setNumberFormat("@");
  SpreadsheetApp.getActiveSpreadsheet().toast("MANUAL_INPUT-Metadaten eingerichtet.", "Multi-Strategy", 5);
}

function submitSelectedManualInput() {
  const lock = LockService.getDocumentLock();
  if (!lock.tryLock(10000)) throw new Error("Ein anderer Submit-Vorgang läuft bereits. Bitte erneut versuchen.");

  try {
    const spreadsheet = SpreadsheetApp.getActiveSpreadsheet();
    const sheet = spreadsheet.getActiveSheet();
    if (sheet.getName() !== MS_MANUAL_INPUT.SHEET_NAME) {
      throw new Error("Bitte eine Zeile im Tab MANUAL_INPUT auswählen.");
    }

    const selected = sheet.getActiveRange();
    if (!selected || selected.getNumRows() !== 1 || selected.getRow() <= MS_MANUAL_INPUT.HEADER_ROW) {
      throw new Error("Bitte genau eine Datenzeile auswählen.");
    }

    const rowNumber = selected.getRow();
    const lastColumn = sheet.getLastColumn();
    const headers = sheet.getRange(1, 1, 1, lastColumn).getDisplayValues()[0].map(v => String(v).trim());
    validateHeaderNames_(headers);
    assertMetadataLayout_(headers);
    const headerMap = headerMap_(headers);
    const rowRange = sheet.getRange(rowNumber, 1, 1, lastColumn);
    const values = rowRange.getValues()[0];
    const formulas = rowRange.getFormulas()[0];

    const metadata = {};
    MS_MANUAL_INPUT.METADATA_HEADERS.forEach(name => { metadata[name] = headerMap[name]; });
    const status = String(values[metadata.status - 1] || "").trim();
    const snapshot = buildInputSnapshot_(headers, headerMap, values, formulas);
    const snapshotHash = sha256Hex_(JSON.stringify(snapshot));
    const existingId = String(values[metadata.manual_input_id - 1] || "").trim();

    if (status === MS_MANUAL_INPUT.PROCESSED || status === MS_MANUAL_INPUT.QUARANTINED) {
      spreadsheet.toast("Diese Eingabe wurde bereits abgeschlossen und kann nicht erneut eingereicht werden.", "Multi-Strategy", 6);
      return;
    }

    if (status === MS_MANUAL_INPUT.SUBMITTED) {
      const storedHash = String(values[metadata.snapshot_hash - 1] || "").trim();
      if (!existingId || !storedHash) {
        throw new Error("SUBMITTED-Zeile ohne stabile ID oder Snapshot-Hash. Keine erneute Einreichung möglich.");
      }
      if (storedHash !== snapshotHash) {
        throw new Error("Eingabe nach Submit verändert. Nicht erneut einreichen; die Workflow-Prüfung muss den Konflikt quarantänisieren.");
      }
      protectSubmittedRow_(sheet, rowNumber, lastColumn, existingId);
      spreadsheet.toast("Diese Zeile ist bereits eingereicht; die bestehende manual_input_id bleibt erhalten.", "Multi-Strategy", 6);
      return;
    }

    if (status && status !== MS_MANUAL_INPUT.DRAFT) {
      throw new Error("Unbekannter MANUAL_INPUT-Status. Keine Änderung vorgenommen.");
    }

    const manualInputId = existingId || Utilities.getUuid();
    const existingTimestamp = String(values[metadata.submitted_at_utc - 1] || "").trim();
    const submittedAt = existingTimestamp || new Date().toISOString();
    const metadataStart = metadata.manual_input_id;
    sheet.getRange(rowNumber, metadataStart, 1, 4).setValues([[
      manualInputId,
      snapshotHash,
      submittedAt,
      MS_MANUAL_INPUT.SUBMITTED,
    ]]);

    protectSubmittedRow_(sheet, rowNumber, lastColumn, manualInputId);
    spreadsheet.toast("Zeile eingereicht. manual_input_id und Snapshot sind jetzt stabil.", "Multi-Strategy", 6);
  } finally {
    lock.releaseLock();
  }
}

function validateHeaderNames_(headers) {
  if (!headers.length || headers.some(name => !name)) {
    throw new Error("Alle Spalten benötigen eindeutige, nicht leere Header.");
  }
  if (new Set(headers).size !== headers.length) {
    throw new Error("Doppelte Header in MANUAL_INPUT sind nicht zulässig.");
  }
  const forbidden = headers.filter(name => /api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret|private[_-]?key/i.test(name));
  if (forbidden.length) {
    throw new Error("Secret-/Credential-Felder sind im MANUAL_INPUT nicht zulässig.");
  }
}

function assertMetadataLayout_(headers) {
  const start = headers.length - MS_MANUAL_INPUT.METADATA_HEADERS.length;
  const actual = headers.slice(start);
  if (JSON.stringify(actual) !== JSON.stringify(MS_MANUAL_INPUT.METADATA_HEADERS)) {
    throw new Error("Die vier MANUAL_INPUT-Metadaten müssen zusammenhängend und in der vorgesehenen Reihenfolge am Tabellenende stehen.");
  }
}

function headerMap_(headers) {
  const result = {};
  headers.forEach((name, index) => { result[name] = index + 1; });
  return result;
}

function buildInputSnapshot_(headers, headerMap, values, formulas) {
  const excluded = new Set(MS_MANUAL_INPUT.METADATA_HEADERS);
  const fields = headers.filter(name => !excluded.has(name)).sort();
  const snapshot = {};
  fields.forEach(name => {
    const column = headerMap[name] - 1;
    if (formulas[column]) throw new Error("Formeln sind in MANUAL_INPUT-Eingabefeldern nicht zulässig.");
    const value = values[column];
    if (value !== "" && typeof value !== "string") {
      throw new Error("Alle manuellen Eingabewerte müssen als Text gespeichert werden; Zahlen/Datumszellen würden Präzision verlieren.");
    }
    snapshot[name] = value == null ? "" : value;
  });
  return snapshot;
}

function sha256Hex_(text) {
  const bytes = Utilities.computeDigest(
    Utilities.DigestAlgorithm.SHA_256,
    text,
    Utilities.Charset.UTF_8
  );
  return bytes.map(value => ((value + 256) % 256).toString(16).padStart(2, "0")).join("");
}

function protectSubmittedRow_(sheet, rowNumber, lastColumn, manualInputId) {
  const description = MS_MANUAL_INPUT.PROTECTION_PREFIX + manualInputId;
  const existing = sheet.getProtections(SpreadsheetApp.ProtectionType.RANGE)
    .find(item => item.getDescription() === description);
  const protection = existing || sheet.getRange(rowNumber, 1, 1, lastColumn).protect();
  protection.setDescription(description);
  const automationEmail = PropertiesService.getScriptProperties()
    .getProperty(MS_MANUAL_INPUT.AUTOMATION_EDITOR_PROPERTY);

  if (automationEmail) {
    protection.setWarningOnly(false);
    protection.addEditor(automationEmail);
    if (protection.canDomainEdit()) protection.setDomainEdit(false);
  } else {
    // Until the dedicated Sheets automation identity is configured, use a
    // warning guard; the Python snapshot hash still detects later edits.
    protection.setWarningOnly(true);
  }
}
