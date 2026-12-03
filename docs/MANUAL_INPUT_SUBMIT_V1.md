# MANUAL_INPUT submit helper v1

Status: Apps Script draft on multi-strategy; not deployed to a live spreadsheet.

## Behavior

- Adds four metadata headers at the end of MANUAL_INPUT: manual_input_id, snapshot_hash, submitted_at_utc, status.
- The user selects exactly one data row and chooses Multi-Strategy → Ausgewählte Zeile einreichen.
- The current draft proposes a UUID for manual_input_id and preserves it across repeated submits. The exact ID format and one-row-versus-batch grouping remain OPEN in D4; this is not yet a final identity decision.
- The snapshot hash covers all non-metadata input columns, sorted by header name, using text-only values and compact JSON.
- Submission writes the four metadata cells together and sets status=SUBMITTED. DRAFT/SUBMITTED/PROCESSED/QUARANTINED are provisional workflow labels pending final status-enum reconciliation.
- A submitted row cannot be submitted again with changed input. The Python validator recomputes the same hash before processing.
- No broker, order, external API, mail or network action occurs.

## Required setup

1. Create the private MANUAL_INPUT tab and define its business input headers after the instrument/strategy field audit.
2. Paste apps_script/MANUAL_INPUT_SUBMIT.gs into the spreadsheet's Apps Script project and save.
3. Reload the spreadsheet; run MANUAL_INPUT: Metadaten einrichten once.
4. If a dedicated Sheets automation identity is later selected, set its email as the Apps Script property AUTOMATION_EDITOR_EMAIL. Without it, row protection is warning-only; snapshot validation remains active.

## Explicit assumptions / gates

- This draft treats one submitted row as one manual_input_id. Multi-row file/import grouping remains open against the D1–D3/B5 event model; one manual_input_id may ultimately reference multiple internal event IDs.
- All business input cells must be plain text. Numeric/date cell values and formulas are rejected to prevent locale and binary-float precision drift.
- The actual business field list, instrument ID, strategy enums, decimal scales and manual_input_id format are not yet finalized.
- Apps Script syntax and cross-language snapshot hashing are locally checked; Google Apps Script runtime and live-sheet behavior are not yet tested.


## Cross-language verification

The branch CI runs the Apps Script helper in a Node VM with a stubbed Apps Script digest service and verifies that the generated sorted snapshot and SHA-256 match the Python canonical JSON fixture, including a non-ASCII text value. This is a parity test of the current draft algorithm, not approval of the still-open manual_input_id/status contract.
