"""Read-only validation of the expected private spreadsheet layout.

This module intentionally does not create, rename, clear, or protect tabs.
Those operations require a separate, explicitly controlled sheet-initialization
step after the target spreadsheet has been selected.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

REQUIRED_TABS = (
    "MANUAL_INPUT",
    "EVENTS",
    "POSITIONS",
    "PORTFOLIO",
    "TRANSACTIONS",
    "QUARANTINE",
    "OUTBOX",
    "OUTBOX_RECEIPTS",
    "AUDIT",
    "CONTROL",
)


@dataclass(frozen=True)
class LayoutReport:
    spreadsheet_id: str
    spreadsheet_title: str | None
    present_tabs: tuple[str, ...]
    missing_tabs: tuple[str, ...]

    @property
    def valid(self) -> bool:
        return not self.missing_tabs


def inspect_layout(spreadsheet_id: str, metadata: dict[str, Any], required_tabs: Iterable[str] = REQUIRED_TABS) -> LayoutReport:
    if not isinstance(metadata, dict):
        raise ValueError("Spreadsheet metadata must be an object")
    metadata_id = metadata.get("spreadsheetId")
    if metadata_id is not None and metadata_id != spreadsheet_id:
        raise ValueError("Spreadsheet metadata ID does not match the configured target")
    sheets = metadata.get("sheets", [])
    if not isinstance(sheets, list):
        raise ValueError("Spreadsheet metadata has an invalid sheets collection")
    present = []
    for sheet in sheets:
        properties = sheet.get("properties", {}) if isinstance(sheet, dict) else {}
        title = properties.get("title") if isinstance(properties, dict) else None
        if isinstance(title, str) and title:
            present.append(title)
    required = tuple(required_tabs)
    present_set = set(present)
    missing = tuple(name for name in required if name not in present_set)
    title = metadata.get("properties", {}).get("title")
    return LayoutReport(
        spreadsheet_id=spreadsheet_id,
        spreadsheet_title=title if isinstance(title, str) else None,
        present_tabs=tuple(present),
        missing_tabs=missing,
    )


def require_valid_layout(report: LayoutReport) -> None:
    if not report.valid:
        raise ValueError("Spreadsheet layout is incomplete; missing required tabs: " + ", ".join(report.missing_tabs))
