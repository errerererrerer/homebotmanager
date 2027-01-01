# Approval queue builder guide

For people who want to build the planner queue, the server reads only validated waiting orders and does not start orders itself. An order uses `<bots_dir>/bot-planner/queue/<id>.json` and `<id>.status`; the ID contains eight digits, a hyphen and six digits. The JSON object names a plan and one to ten group IDs:

```json
{
  "plan": "plan-example.md",
  "groups": ["1", "4a"]
}
```

The adjacent status file must start with `waiting: approval`:

```text
waiting: approval
```

The referenced plan is stored in `<bots_dir>/bot-planner/plans/`, and its name must match `plan-[a-z0-9-]+.md`. Group headers use `##`, `###` or `####`, a word, whitespace and a group ID of one to eight letters or digits. A title may follow `-`, `—`, `–` or `:`. The first non-empty line after a header must be `**Label:** description`; it becomes the summary. Every requested group ID must have exactly one header:

```markdown
## Group 1 — First group
**Goal:** first description
## Group 4a — Second group
**Purpose:** second description
```

Create `<bots_dir>/planner-dispatch.hold` to hold the dispatcher queue. Its existence is reported as `queue_held` in `/v1/status` when approvals are enabled; `/v1/status` also reports `group_running`. The Status tab shows the current plan and the state of its groups from `queue/<id>.progress`, and shows only the group titles when that file is missing. Use `.venv/bin/python -m roost decision <id> --config ~/.config/roost/roost.toml` to read a verified saved decision. The first valid decision counts, and the command never starts an order.

`/v1/status` adds `request_time`, an integer PC epoch timestamp read once per request. `plan_progress.order` and every waiting entry include optional `name` from the plan's first `# Plan: ` line and `started` from the UTC order ID, or `null` when unavailable. Each group includes `started`, `ended`, and `duration_seconds`; running groups also use `elapsed_seconds`. Finished and stopped durations are fixed from `ended`, or from progress `updated` when `ended` is missing. Missing or invalid progress returns `null` for these timing fields without hiding legacy order titles. Estimated action times come from the median of the 20 most recently completed `done` actions in the bounded `.progress` read.

The Status tab uses a non-empty plan `name` for readable order and waiting names, hiding identifiers and file names when it is available. It shows the local start date and time for each started group, a separate marker when the local day changes, and durations in minutes below one hour or hours and minutes from one hour onward. Running durations grow while the tab is open; finished, rejected and stopped durations stay fixed. These new status fields are optional, so an older server without them keeps the legacy names, identifiers and timing fallback.

GET /v1/status/history accepts optional `before` and `limit` (default 20, from 1 to 50) and returns `orders`, `next_before` and `more`. It lists finished and rejected orders from newest to oldest, including orders without `.progress`; waiting and running orders are excluded. The existing `/v1/status` does not read this history.

[Back to README](../README.md)
