# Multi-Strategy workflow bridge

Status: implementation prepared on multi-strategy; main-branch PR not yet opened.

## Separation

- The scheduled workflow exists on main, because GitHub evaluates scheduled workflows on the default branch.
- The main job has only actions:write permission and dispatches the same workflow to multi-strategy using GITHUB_TOKEN.
- The main job receives no Google Sheets credentials and performs no Sheets reads or writes.
- The state worker runs only when github.ref is refs/heads/multi-strategy; it checks out that branch and receives the Sheets credentials only in that job.
- The state worker uses a non-cancelling concurrency group so two state writers cannot overlap.

## Enablement gate

Both jobs require the repository Actions variable SHEETS_SYNC_ENABLED to equal true. Until that variable is explicitly enabled, the bridge and worker do not dispatch or run. The variable must remain unset/false until the spreadsheet, dedicated automation identity, schema and full state processor are ready.

The provisional schedule mirrors the existing Gold Trade Alerts cadence: weekdays, hourly from 07:30 through 20:30 Europe/Berlin. This cadence is not yet a final business decision and remains disabled behind SHEETS_SYNC_ENABLED.

## Current worker behavior

The only implemented worker command is python -m multi_strategy.sync --preflight-only. It checks Google Sheets authentication and required tab presence using read-only metadata access. It does not read business rows, create tabs, change headers, append events, update projections or send notifications.

## GitHub requirement

GitHub requires a workflow_dispatch workflow file to exist on the default branch, while the dispatch ref selects the branch whose latest commit is used for the run. The same workflow file therefore needs to exist on both main and multi-strategy. The main copy is only the trigger; the state job is guarded to run on multi-strategy only.

The state workflow is present on the development branch, but the main-branch copy still needs its dedicated pull request. The repository variable SHEETS_SYNC_ENABLED is intentionally not set by this implementation.

## Deployment blocker on main

The repository currently has two active rulesets:
- Protect-main-from-ChatGPT: main requires a pull request with one approving review; no bypass actor is configured.
- Restrict-all-branches-except-multi-strategy: branch creation/update is restricted to main and multi-strategy.

The connector cannot create a temporary PR branch under these rules, and the current actor cannot bypass main protection. No attempt is made to weaken or bypass either ruleset. The bridge file therefore remains dormant on multi-strategy until the repository owner changes the allowed PR path and approval requirements. The existing main branch is not retired or altered; any future default-branch migration/removal is a separate cutover after Multi-Strategy passes all functional, recovery, regression and operational gates and receives explicit approval.
