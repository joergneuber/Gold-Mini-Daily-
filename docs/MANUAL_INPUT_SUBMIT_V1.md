# MANUAL_INPUT submit helper v1

Status: Apps Script draft on multi-strategy; not deployed to a live spreadsheet.

## Behavior

- Adds four metadata headers at the end of MANUAL_INPUT: manual_input_id, snapshot_hash, submitted_at_utc, status.
- The user selects exactly one data row and chooses Multi-Strategy → Ausgewählte Zeile einreichen.
- A UUID is generated once and stored as manual_input_id; a repeated submit preserves it.
- The snapshot hash covers all non-metadata input columns, sorted by header name, using text-only values and compact JSON.
- Submission writes the four metadata cells together and sets status=SUBMITTED.
- A submitted row cannot be submitted again with changed input. The Python validator recomputes the same hash before processing.
- No broker, order, external API, mail or network action occurs.

## Required setup

1. Create the private MANUAL_INPUT tab and define its business input headers after the instrument/strategy field audit.
2. Paste apps_script/MANUAL_INPUT_SUBMIT.gs into the spreadsheet's Apps Script project and save.
3. Reload the spreadsheet; run MANUAL_INPUT: Metadaten einrichten once.
4. If a dedicated Sheets automation identity is later selected, set its email as the Apps Script property AUTOMATION_EDITOR_EMAIL. Without it, row protection is warning-only; snapshot validation remains active.

## Explicit assumptions / gates

- This draft treats one submitted row as one manual_input_id. Multi-row file/import grouping remains open against the D1–D3/B5 event model.
- All business input cells must be plain text. Numeric/date cell values and formulas are rejected to prevent locale and binary-float precision drift.
- The actual business field list, instrument ID, strategy enums and decimal scales are not yet finalized.
- Apps Script syntax and cross-language snapshot hashing are locally checked; Google Apps Script runtime and live-sheet behavior are not yet tested.
