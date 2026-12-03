from __future__ import annotations

from pathlib import Path

import yaml


WORKFLOW_PATH = Path(__file__).parents[1] / ".github" / "workflows" / "multi_strategy_state.yml"


def _workflow():
    with WORKFLOW_PATH.open("r", encoding="utf-8") as handle:
        return yaml.load(handle, Loader=yaml.BaseLoader)


def test_state_workflow_uses_default_branch_bridge_and_branch_worker():
    workflow = _workflow()
    assert workflow["on"]["workflow_dispatch"] == ""
    assert workflow["on"]["schedule"][0]["cron"] == "30 7-20 * * 1-5"
    assert workflow["on"]["schedule"][0]["timezone"] == "Europe/Berlin"

    dispatch = workflow["jobs"]["dispatch_state_worker"]
    worker = workflow["jobs"]["state_worker"]
    assert "refs/heads/main" in dispatch["if"]
    assert "SHEETS_SYNC_ENABLED" in dispatch["if"]
    assert dispatch["permissions"] == {"actions": "write"}
    assert "GOOGLE_SHEETS" not in str(dispatch)

    assert "refs/heads/multi-strategy" in worker["if"]
    assert "SHEETS_SYNC_ENABLED" in worker["if"]
    assert worker["permissions"] == {"contents": "read"}
    assert worker["concurrency"]["cancel-in-progress"] == "false"
    assert "python -m multi_strategy.sync --preflight-only" in str(worker)
    assert "GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON" in str(worker)


def test_state_worker_has_no_sheet_write_command_yet():
    workflow = _workflow()
    worker_text = str(workflow["jobs"]["state_worker"])
    assert "batch_update" not in worker_text
    assert "values.append" not in worker_text
    assert "--preflight-only" in worker_text
