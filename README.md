# Roost: Hermes bots, in your pocket

<img src="docs/logo.svg" alt="Roost logo" width="128">

Roost connects an Android phone to Hermes Agent bots running on one PC; the repository contains the Python server in `roost/` and the Android app in `android/`. It provides signed remote control, status, conversations and approval workflows.

## Prerequisites

- Linux with systemd.
- Python 3.12 or newer.
- Tailscale installed and enabled on both the PC and the phone.
- Hermes Agent bots with API enabled: `API_SERVER_ENABLED`, `API_SERVER_KEY` and `API_SERVER_PORT` in `<name>.env`, with bot data in the adjacent `<name>` directory containing `state.db`.
- An Android 9 or newer phone.

## Quick start

Replace `/absolute/path/to/bots` with the absolute bot directory. Install JDK 21 and Android SDK 37 before the APK commands and set `ANDROID_HOME` as described below.

```console
git clone https://github.com/errerererrerer/roost.git
cd roost
./install.sh /absolute/path/to/bots
(cd android && ./gradlew assembleDebug)
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
.venv/bin/python -m roost pair --config ~/.config/roost/roost.toml
```

`install.sh` installs or updates the server and preserves existing settings when run again. Tailscale setup may require `sudo`. On the phone, allow installation from the computer; USB debugging must be enabled for `adb`.

When `install.sh` offers to pair a phone, answer `n` until the app is installed. The last command prints a one-time code: enter it in the app together with the address printed by `check`. If the server must keep running without a login, also run `loginctl enable-linger`.

## Manual installation

Use these separate commands when you do not want to run `install.sh`. Then build, install and pair the app as in Quick start.

```console
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/python -m roost init --bots-dir /absolute/path/to/bots
.venv/bin/python -m roost check --config ~/.config/roost/roost.toml
.venv/bin/python -m roost service --config ~/.config/roost/roost.toml
systemctl --user daemon-reload
systemctl --user enable --now roost
systemctl --user restart roost
tailscale serve --bg --tcp 8650 tcp://127.0.0.1:8650
```

## Security notes

The server listens only on `127.0.0.1` and is available to devices on the user's Tailscale network.
A paired, unlocked phone can write to bots without a fingerprint.
Approvals and model changes require a fingerprint or screen lock.
A lost phone can be disconnected with the `revoke` command.

## Network access

The server listens only on `127.0.0.1:8650`. Enter `http://<pc-name>.<tailnet>.ts.net:8650` in the app. Never expose the port to the internet or the local network, and do not use `tailscale funnel`.

## Server configuration

To use the full example, copy `roost/settings.example.toml` to `~/.config/roost/roost.toml` outside the repository and replace the placeholder directories with absolute paths. The `init` command creates a configuration automatically. Except for `init`, PC commands require `--config`; the server has no default configuration path.

Missing required fields, invalid values or types, missing files, and relative paths are rejected with a configuration error.

```toml
# Required server and directory settings.
host = "127.0.0.1"
port = 8650
bots_dir = "/absolute/path/to/bots"
state_dir = "/absolute/path/to/state"

# Optional message prefixes and approval queue control.
note_prefix = ""
note_aside = ""
approvals = false
# Optional local model server address, for example http://127.0.0.1:8090, used to show tokens per second.
model_url = ""
# Empty uses the PC path; otherwise set the absolute folder visible to the bot.
bot_home = ""
# Whether bots can see photos.
photos = false

# Bot endpoints and their display labels.
[[bots]]
name = "bot-one"
port = 8642
label = "Bot one"

[[bots]]
name = "bot-two"
port = 8643
label = "Bot two"

# The first model command item must be an executable absolute path.
[[models]]
id = "example"
label = "Example model"
service = "example-server"
command = ["/absolute/path/to/example-model.sh", "example"]
running_bots = ["bot-one"]
stopped_bots = ["bot-two"]
```

| Field | Required | Default | Meaning |
| --- | --- | --- | --- |
| `host` | Yes | None | Must be `127.0.0.1`. |
| `port` | Yes | None | Server TCP port from 1024 to 65535; it must differ from every bot port. |
| `bots_dir` | Yes | None | Absolute directory containing bot env files, bot data and planner files. |
| `state_dir` | Yes | None | Absolute private directory for server state. |
| `note_prefix` | No | `""` | Prefix for script messages entered into bot conversations. |
| `note_aside` | No | `""` | Prefix for asides visible only to the bot. |
| `approvals` | No | `true` | Enables approval queue status and routes; `false` hides them. |
| `model_url` | No | `""` | Optional local model server address, for example `http://127.0.0.1:8090`, used to show tokens per second. |
| `bot_home` | No | `""` | Empty uses the PC path; otherwise an absolute folder under which the bot sees its own `<bots_dir>/<bot>` directory, such as `/opt/data` in the container. |
| `photos` | No | `false` | Whether bots can see photos; `/v1/status` returns this value. |
| `bots` | No | Built-in five bots | Array of `[[bots]]` tables; omission uses the built-in defaults. |
| `models` | No | None | Array of `[[models]]` tables; omission disables model switching. |
| `[[bots]].name` | Yes | None | Unique bot name matching the validated name rules. |
| `[[bots]].port` | Yes | None | Unique bot API port. |
| `[[bots]].label` | No | `name` | Display label for the bot. |
| `[[models]].id` | Yes | None | Unique model ID; `mixed` is reserved. |
| `[[models]].label` | No | `id` | Display label for the model. |
| `[[models]].service` | Yes | None | systemd user service name queried for model state. |
| `[[models]].command` | Yes | None | Argument vector without a shell; its first item must be an absolute executable path. |
| `[[models]].running_bots` | No | `[]` | Bots that must be running for this model. |
| `[[models]].stopped_bots` | No | `[]` | Bots that must be stopped for this model. |

Omitting `bots` uses the built-in defaults. Omitting `models` or using `models = []` disables model switching, and `approvals = false` hides the approval queue and its app controls.

## Approval queue builder guide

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

## Running the server

For a foreground server, run `.venv/bin/python -m roost serve --config ~/.config/roost/roost.toml`.

## Building and installing the Android app

Install JDK 21 and Android SDK 37 and set `ANDROID_HOME` to the Android SDK directory. The Quick start Gradle command builds the debug APK; `adb install -r android/app/build/outputs/apk/debug/app-debug.apk` installs the APK. Updates require the same signing key. Keep the debug key from `~/.android/debug.keystore` and never publish it.

The app lets you choose English or Polish in the Settings screen, available from the gear icon on each main tab. The screen also contains notifications and phone unpairing and shows the app version from the package. To add another language, create `res/values-<code>/strings.xml` and add one entry to `LANGUAGE_OPTIONS`.

The app's light or dark appearance follows the phone setting.

## Pairing a phone

Run `.venv/bin/python -m roost pair --config ~/.config/roost/roost.toml` to create a one-time code, then enter the PC address and code in the app. The app sends `POST /v1/pair` with `code`, `name`, `device_key`, and `approval_key`. The server stores two distinct public P-256 keys and returns `device_id`.

The code is valid for five minutes and one use. Five failed attempts invalidate it. Private keys never leave Android Keystore.

## Revoking a phone

Use Unpair phone in Settings or run `.venv/bin/python -m roost revoke <id> --config ~/.config/roost/roost.toml` to disconnect a phone. Revocation removes its registration, nonces, and saved conversations.

## HTTP endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/v1/pair` | Pair a phone with a one-time code and public keys. |
| `GET` | `/v1/status` | Read the model, services, bots, queue, and dispatcher state. |
| `GET` | /v1/status/history | Read finished and rejected plan orders with `before` and `limit` pagination. |
| `GET` | `/v1/usage` | Read token totals for today, the last 7 days, the last 30 days and since the beginning, plus CPU, memory, NVIDIA and AMD GPU cards, CPU temperature and optional whole-computer power usage. |
| `POST` | `/v1/mode` | Start an asynchronous switch to a configured model ID. |
| `GET` | `/v1/mode/{job_id}` | Read model-switch progress and result. |
| `POST` | `/v1/chat/{bot}` | Start an asynchronous conversation with a bot. The optional `message_id` (32 lowercase hexadecimal characters) prevents duplicate sending. |
| `GET` | `/v1/chat/{bot}/{job_id}` | Read conversation progress, text, or failure detail. |
| `GET` | `/v1/messages/{bot}` | Read Telegram messages with optional `after` and `limit` pagination. |
| `GET` | `/v1/approvals` | List orders waiting for approval. |
| `POST` | `/v1/approvals/{id}` | Save an `approve` or `reject` decision; the server does not run the order. |
| `POST` | `/v1/notices` | Wait for phone chat, order and bot message notices with a resumable cursor. |
| `POST` | `/v1/files/{file_id}` | Upload one raw file chunk at the required offset query parameter. |

`GET /v1/messages/{bot}` keeps its existing contract: `last_id` advances through raw rows even when a page contains only hidden entries. Without `after`, or when `after` is beyond the database sequence, it returns the latest messages rather than only new ones.

Files are at most 20 MiB, are sent in chunks, and unused files disappear after 24 hours.
`POST /v1/chat/{bot}` accepts `files`, a list of up to 5 objects with `id`, `name` and `size`. The server moves each file to `<bots_dir>/<bot>/cache/roost/` and appends its path to the message. The file disappears after 30 days. The server and bots must run as the same user ID so the bot can read it. `/v1/status` returns `photos`.
`/v1/notices` accepts `seen` (`null` or an object with bounded `chats`, `orders` and `messages` maps) and `wait` (0-110 seconds, default 0). It returns the next `seen` cursor and notices of six kinds: `reply`, `reply_failed`, `message`, `order_waiting`, `order_finished`, and `order_lost`. The `messages` map stores one cursor per configured bot. The first read (`seen: null` or a missing `messages` map) initializes current positions without replaying history. If one bot database is unavailable, its cursor stays unchanged while other bots and orders continue; when the database returns, reading resumes from that cursor.

The all-time token totals (`tokens.all_time`, with `tokens.all_time_since`) come from `<state_dir>/token-history.db` and do not decrease after conversations are deleted.

Response statistics use Basalt `GET /metrics` and the read-only bot databases in `<bots_dir>/<bot>/state.db`. Basalt reports per-request output tokens, time to first token, decode speed and duration; llama-server and Ollama do not report those per-response measurements. Missing speeds, times and tokens stay `null` instead of becoming zero. Average writing speed is total output tokens divided by total writing time, and writing time requires a positive `decode_tok_s`. Response statistics are stored in `<state_dir>/response-stats.db` with only numbers, timestamps, bot names and conversation identifiers.

The `gpus` list contains every NVIDIA card read with `nvidia-smi` and every AMD card read from `amdgpu` driver files. AMD card support has only been tested with synthetic files, not on a real card.

`/v1/usage` also returns `plug` for the whole-computer power measurement. When another program on the PC writes the latest reading from a plug to `<state_dir>/plug.json`, the response includes that power. The UTF-8 JSON file has the form `{"watts": 183.4, "time": 1798286400}`, where `time` is epoch seconds. A reading older than 60 seconds or more than 60 seconds in the future returns `{"watts": null}`; a missing or invalid file returns `plug: null`.

`/v1/usage` also returns optional top-level `uptime_seconds`, read from the first whitespace-separated number in `/proc/uptime` and converted to whole seconds by truncating the fraction. Missing, unreadable or invalid content, negative values and non-finite values produce `uptime_seconds: null`; zero is returned as `0`. The Usage tab shows a PC uptime row in days, hours and minutes when this field is present; the row is hidden for `null`, while zero shows `0` minutes. The optional status and usage fields have null defaults, so an older server response keeps the existing view without errors.

`/v1/usage` also returns `model_speed` with `state`, `output_per_s`, `input_per_s` and `program`. When `model_url` is empty, the entire `model_speed` field is `null`. If the model server does not answer, `state` is `null`. The state is `idle`, `reading`, `writing` or `loaded`, describing whether the model is idle, reading a prompt, writing tokens or loaded in Ollama. It works with model servers that provide `GET /slots`, such as `llama-server`, and with Ollama. The `program` field identifies Basalt, `llama-server` or Ollama when recognized. Ollama does not report current token speeds; when a model is loaded, both speed fields are `null`.

## Security details

- Every request except `POST /v1/pair` requires a signature. The `device` key authorizes ordinary requests; the `approval` key authorizes model switches and decisions. Using `approval` requires a fingerprint or screen lock.
- The signature covers the method, raw path and query, timestamp, nonce, and SHA-256 of the body. Headers are `X-Roost-Device`, `X-Roost-Key`, `X-Roost-Time`, `X-Roost-Nonce`, and `X-Roost-Signature`. Timestamps outside 60 seconds and reused nonces are rejected.
- Request bodies are limited to 1 MiB. FastAPI documentation routes `/docs`, `/redoc`, and `/openapi.json` are disabled.
- Replies to messages sent from the app are also sent to Telegram through the bot account. Undelivered replies wait on disk for at most 24 hours in a file with permissions 0600.
- State directories use mode 0700 and state files mode 0600. Audit events contain no message content, signatures, keys, or pairing codes.
- Tokens, keys, the PC address, and signing files are never committed.

## Reporting vulnerabilities

See [SECURITY.md](SECURITY.md) for private reporting through GitHub.

## License

Roost is available under the MIT License. See [LICENSE.md](LICENSE.md).
