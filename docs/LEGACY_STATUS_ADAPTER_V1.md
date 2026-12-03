# Legacy status adapter v1

The adapter normalizes dictionaries returned by the existing V1e and Range-Ausbruch status functions. It is an observation DTO only.

## Deliberate limits

- It does not import or call mini_daily_gold.py, so it cannot make market-data requests or change the legacy strategy calculations.
- It does not create signal_id, trade_id, event_id, transaction_id or outbox_message_id.
- It preserves legacy price values and marks numeric values as LEGACY_NUMERIC. It does not silently convert binary floats into exact decimal strings.
- It requires an explicit timezone-aware source timestamp, either from the legacy alert event or supplied by the caller as the snapshot timestamp.
- It maps PREPARE to NO_SETUP + action PREPARE; a preparation alert is not represented as an entry.
- It blocks Charttechnik C and Mean Reversion because neither has a production live entrypoint in the reviewed branch.
- production_eligible is always false until strategy IDs, versions, management profiles, exact decimal provenance, source timestamps and D3 event identity are finalized.

## Status/action mapping

| Legacy source | Normalized status | Action | Direction |
|---|---|---|---|
| offen + KAUF | READY | ENTRY | LONG |
| offen + HALTEN | READY | HOLD | LONG |
| keine_position + VERKAUF + STOP event | READY | EXIT | LONG |
| keine_position + KEIN_SIGNAL + PREPARE event | NO_SETUP | PREPARE | NONE |
| keine_position + KEIN_SIGNAL | NO_SETUP | NONE | NONE |
| keine_daten or unknown combination | DATA_ERROR | NONE | NONE |
| strategy has no live entrypoint | BLOCKED | NONE | NONE |

The adapter does not change any strategy entry, stop, TP, cooldown, CRV or management rule.

This adapter is not used by the Sheets worker yet; it is a pure boundary module awaiting final strategy version, management profile and event identity decisions.
