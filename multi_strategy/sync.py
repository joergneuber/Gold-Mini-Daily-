"""Read-only Sheets connection/layout preflight for the Multi-Strategy worker.

This entrypoint intentionally does not process MANUAL_INPUT rows or write any
spreadsheet data. State processing will be added only after the remaining D1-D3
identity and four-strategy producer contracts are reconciled.
"""
from __future__ import annotations

import argparse

from .sheets_client import SheetsClient
from .sheets_layout import inspect_layout, require_valid_layout


def preflight_layout(client: SheetsClient):
    metadata = client.get_metadata()
    report = inspect_layout(client.spreadsheet_id, metadata)
    require_valid_layout(report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Google Sheets layout preflight")
    parser.add_argument(
        "--preflight-only",
        action="store_true",
        help="connect and validate required tabs without reading or writing business data",
    )
    args = parser.parse_args(argv)
    if not args.preflight_only:
        parser.error("only --preflight-only is currently supported; state writes are not enabled")

    client = SheetsClient.from_environment()
    preflight_layout(client)
    print("Google Sheets read-only preflight: connection and required tab layout OK.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
