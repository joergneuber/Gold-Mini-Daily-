"""Minimal Google Sheets v4 client with redacted failures.

The module never logs credentials, spreadsheet contents, request bodies, or
Google API response payloads. It exposes batchUpdate, not values.append, so
state writers cannot accidentally bypass the transaction boundary.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

ALLOWED_SHEETS_SCOPES = {
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
}


class SheetsConfigurationError(RuntimeError):
    """Missing or invalid local configuration; contains no secret values."""


class SheetsApiError(RuntimeError):
    """Sanitized API failure; never includes the original exception text."""

    def __init__(self, operation: str, status_code: int | None, error_type: str):
        self.operation = operation
        self.status_code = status_code
        self.error_type = error_type
        suffix = f" (HTTP {status_code})" if status_code is not None else ""
        super().__init__(f"Google Sheets {operation} failed{suffix}: {error_type}")


def _status_code(exc: Exception) -> int | None:
    response = getattr(exc, "resp", None)
    status = getattr(response, "status", None)
    return status if isinstance(status, int) else None


def _load_secret_json(env_name: str) -> dict[str, Any]:
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        raise SheetsConfigurationError(f"Missing required environment variable: {env_name}")
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        raise SheetsConfigurationError(f"Invalid JSON in {env_name}") from None
    if not isinstance(value, dict):
        raise SheetsConfigurationError(f"{env_name} must contain a JSON object")
    return value


def _validate_cell_rows(rows: Any) -> None:
    if not isinstance(rows, list) or not rows:
        raise ValueError("Sheets write rows must be a non-empty list")
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != {"values"} or not isinstance(row["values"], list):
            raise ValueError("Sheets writes may contain only explicit cell-value rows")
        for cell in row["values"]:
            if not isinstance(cell, Mapping) or set(cell) != {"userEnteredValue"}:
                raise ValueError("Sheets writes may set only userEnteredValue")
            value = cell["userEnteredValue"]
            if not isinstance(value, Mapping) or set(value) != {"stringValue"} or not isinstance(value["stringValue"], str):
                raise ValueError("Sheets transaction cells must be exact text values")


def _validate_batch_requests(requests: Sequence[Mapping[str, Any]]) -> None:
    if not isinstance(requests, Sequence) or isinstance(requests, (str, bytes)) or not requests:
        raise ValueError("An empty Sheets batch is not allowed")
    for request in requests:
        if not isinstance(request, Mapping) or len(request) != 1:
            raise ValueError("Each Sheets batch item must contain exactly one permitted request")
        request_type, body = next(iter(request.items()))
        if not isinstance(body, Mapping):
            raise ValueError("Sheets batch request body must be an object")
        if request_type == "appendCells":
            if set(body) != {"sheetId", "rows", "fields"}:
                raise ValueError("appendCells request contains unsupported fields")
            if not isinstance(body["sheetId"], int) or isinstance(body["sheetId"], bool) or body["sheetId"] < 0:
                raise ValueError("appendCells sheetId must be a non-negative integer")
            if body["fields"] != "userEnteredValue":
                raise ValueError("appendCells may set only userEnteredValue")
            _validate_cell_rows(body["rows"])
        elif request_type == "updateCells":
            if set(body) != {"start", "rows", "fields"}:
                raise ValueError("updateCells request contains unsupported fields")
            start = body["start"]
            if (not isinstance(start, Mapping) or set(start) != {"sheetId", "rowIndex", "columnIndex"}
                    or any(not isinstance(start[key], int) or isinstance(start[key], bool) or start[key] < 0
                           for key in ("sheetId", "rowIndex", "columnIndex"))):
                raise ValueError("updateCells start must contain non-negative sheet/row/column indexes")
            if body["fields"] != "userEnteredValue":
                raise ValueError("updateCells may set only userEnteredValue")
            _validate_cell_rows(body["rows"])
        else:
            raise ValueError("Only appendCells and updateCells are permitted in a Sheets transaction")


@dataclass
class SheetsClient:
    _service: Any
    spreadsheet_id: str

    @classmethod
    def from_environment(cls) -> "SheetsClient":
        spreadsheet_id = os.environ.get("GOOGLE_SHEETS_SPREADSHEET_ID", "").strip()
        if not spreadsheet_id:
            raise SheetsConfigurationError("Missing required environment variable: GOOGLE_SHEETS_SPREADSHEET_ID")
        scope = os.environ.get("GOOGLE_SHEETS_SCOPE", "").strip()
        if scope not in ALLOWED_SHEETS_SCOPES:
            raise SheetsConfigurationError("GOOGLE_SHEETS_SCOPE must be an explicitly selected supported Sheets scope")

        service_account_json = os.environ.get("GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON", "").strip()
        oauth_json = os.environ.get("GOOGLE_SHEETS_OAUTH_TOKEN_JSON", "").strip()
        if bool(service_account_json) == bool(oauth_json):
            raise SheetsConfigurationError(
                "Set exactly one of GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON or GOOGLE_SHEETS_OAUTH_TOKEN_JSON"
            )

        try:
            if service_account_json:
                data = _load_secret_json("GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON")
                from google.oauth2.service_account import Credentials

                credentials = Credentials.from_service_account_info(data, scopes=[scope])
            else:
                data = _load_secret_json("GOOGLE_SHEETS_OAUTH_TOKEN_JSON")
                required = ("refresh_token", "token_uri", "client_id", "client_secret")
                if any(not isinstance(data.get(key), str) or not data[key] for key in required):
                    raise SheetsConfigurationError("OAuth token JSON is missing required fields")
                from google.oauth2.credentials import Credentials

                credentials = Credentials(
                    token=None,
                    refresh_token=data["refresh_token"],
                    token_uri=data["token_uri"],
                    client_id=data["client_id"],
                    client_secret=data["client_secret"],
                    scopes=[scope],
                )
            from googleapiclient.discovery import build

            service = build("sheets", "v4", credentials=credentials, cache_discovery=False)
        except SheetsConfigurationError:
            raise
        except Exception as exc:
            raise SheetsConfigurationError(
                f"Unable to initialize Google Sheets authentication ({type(exc).__name__})"
            ) from None
        return cls(_service=service, spreadsheet_id=spreadsheet_id)

    def get_metadata(self) -> dict[str, Any]:
        try:
            result = self._service.spreadsheets().get(
                spreadsheetId=self.spreadsheet_id,
                fields="spreadsheetId,properties(title),sheets(properties(sheetId,title,index,gridProperties(rowCount,columnCount)))",
            ).execute()
        except Exception as exc:
            raise SheetsApiError("metadata read", _status_code(exc), type(exc).__name__) from None
        if not isinstance(result, dict):
            raise SheetsApiError("metadata read", None, "InvalidResponse")
        returned_id = result.get("spreadsheetId")
        if returned_id != self.spreadsheet_id:
            raise SheetsApiError("metadata read", None, "SpreadsheetIdentityMismatch")
        return result

    def read_values(self, range_a1: str) -> list[list[Any]]:
        if not isinstance(range_a1, str) or not range_a1.strip():
            raise ValueError("A non-empty A1 range is required")
        try:
            result = self._service.spreadsheets().values().get(
                spreadsheetId=self.spreadsheet_id,
                range=range_a1,
                valueRenderOption="UNFORMATTED_VALUE",
                dateTimeRenderOption="SERIAL_NUMBER",
            ).execute()
        except Exception as exc:
            raise SheetsApiError("values read", _status_code(exc), type(exc).__name__) from None
        if not isinstance(result, dict):
            raise SheetsApiError("values read", None, "InvalidResponse")
        values = result.get("values", [])
        if not isinstance(values, list):
            raise SheetsApiError("values read", None, "InvalidResponse")
        return values

    def batch_update(self, requests: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        _validate_batch_requests(requests)
        try:
            result = self._service.spreadsheets().batchUpdate(
                spreadsheetId=self.spreadsheet_id,
                body={"requests": list(requests), "includeSpreadsheetInResponse": False},
            ).execute()
        except Exception as exc:
            raise SheetsApiError("atomic batch update", _status_code(exc), type(exc).__name__) from None
        if not isinstance(result, dict):
            raise SheetsApiError("atomic batch update", None, "InvalidResponse")
        return result
