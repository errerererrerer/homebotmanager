# HTTP API

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/v1/pair` | Pair a phone with a one-time code and public keys. |
| `GET` | `/v1/status` | Read the model, services, bots, queue, and dispatcher state. |
| `GET` | /v1/status/history | Read finished and rejected plan orders with `before` and `limit` pagination. |
| `GET` | `/v1/usage` | Read token totals for today, the last 7 days, the last 30 days and since the beginning, plus CPU, memory, NVIDIA and AMD GPU cards, CPU temperature and optional whole-computer power usage. |
| `POST` | `/v1/mode` | Start an asynchronous switch to a configured or detected model ID. |
| `GET` | `/v1/mode/{job_id}` | Read model-switch progress and result. |
| `POST` | `/v1/chat/{bot}` | Start an asynchronous conversation with a bot. The optional `message_id` (32 lowercase hexadecimal characters) prevents duplicate sending. |
| `GET` | `/v1/chat/{bot}/{job_id}` | Read conversation progress, text, or failure detail. |
| `GET` | `/v1/messages/{bot}` | Read Telegram messages with optional `after` and `limit` pagination. |
| `GET` | `/v1/approvals` | List orders waiting for approval. |
| `POST` | `/v1/approvals/{id}` | Save an `approve` or `reject` decision; the server does not run the order. |
| `POST` | `/v1/notices` | Wait for phone chat, order and bot message notices with a resumable cursor. |
| `GET` | `/v1/commits` | List the newest 50 commits of the configured repositories. |
| `GET` | `/v1/commits/{repo}/{sha}` | Read the description and the changed files of one commit. |
| `GET` | `/v1/commits/{repo}/{sha}/files/{index}` | Read the changed lines of one file, at most 500 from the optional `offset`. |
| `POST` | `/v1/files/{file_id}` | Upload one raw file chunk at the required offset query parameter. |

FastAPI documentation routes `/docs`, `/redoc`, and `/openapi.json` are disabled.

## Response fields

`GET /v1/messages/{bot}` keeps its existing contract: `last_id` advances through raw rows even when a page contains only hidden entries. Without `after`, or when `after` is beyond the database sequence, it returns the latest messages rather than only new ones.

Files are at most 20 MiB, are sent in chunks, and unused files disappear after 24 hours.
`POST /v1/chat/{bot}` accepts `files`, a list of up to 5 objects with `id`, `name` and `size`. The server moves each file to `<bots_dir>/<bot>/cache/roost/` and appends its path to the message. The file disappears after 30 days. The server and bots must run as the same user ID so the bot can read it. `/v1/status` returns `photos`.
`/v1/notices` accepts `seen` (`null` or an object with bounded `chats`, `orders` and `messages` maps) and `wait` (0-110 seconds, default 0). It returns the next `seen` cursor and notices of six kinds: `reply`, `reply_failed`, `message`, `order_waiting`, `order_finished`, and `order_lost`. The `messages` map stores one cursor per configured bot. The first read (`seen: null` or a missing `messages` map) initializes current positions without replaying history. If one bot database is unavailable, its cursor stays unchanged while other bots and orders continue; when the database returns, reading resumes from that cursor.

The all-time token totals (`tokens.all_time`, with `tokens.all_time_since`) come from `<state_dir>/token-history.db` and do not decrease after conversations are deleted.

Response statistics use Basalt `GET /metrics` and the read-only bot databases in `<bots_dir>/<bot>/state.db`. Basalt reports per-request output tokens, time to first token, decode speed and duration; llama-server and Ollama do not report those per-response measurements. Missing speeds, times and tokens stay `null` instead of becoming zero. Average writing speed is total output tokens divided by total writing time, and writing time requires a positive `decode_tok_s`. Response statistics are stored in `<state_dir>/response-stats.db` with only numbers, timestamps, bot names and conversation identifiers.

The `gpus` list contains every NVIDIA card read with `nvidia-smi` and every AMD card read from `amdgpu` driver files. AMD card support has only been tested with synthetic files, not on a real card. Each AMD card in the `gpus` list also has the `experimental` field set to `true`; NVIDIA cards and the legacy `gpu` field do not have this field.

`/v1/usage` also returns `plug` for the whole-computer power measurement. When another program on the PC writes the latest reading from a plug to `<state_dir>/plug.json`, the response includes that power. The UTF-8 JSON file has the form `{"watts": 183.4, "time": 1798286400}`, where `time` is epoch seconds. A reading older than 60 seconds or more than 60 seconds in the future returns `{"watts": null}`; a missing or invalid file returns `plug: null`.

`/v1/usage` also returns optional top-level `uptime_seconds`, read from the first whitespace-separated number in `/proc/uptime` and converted to whole seconds by truncating the fraction. Missing, unreadable or invalid content, negative values and non-finite values produce `uptime_seconds: null`; zero is returned as `0`. The Usage tab shows a PC uptime row in days, hours and minutes when this field is present; the row is hidden for `null`, while zero shows `0` minutes. The optional status and usage fields have null defaults, so an older server response keeps the existing view without errors.

`/v1/usage` also returns `model_speed` with `state`, `output_per_s`, `input_per_s` and `program`. When `model_url` is empty, the entire `model_speed` field is `null`. If the model server does not answer, `state` is `null`. The state is `idle`, `reading`, `writing` or `loaded`, describing whether the model is idle, reading a prompt, writing tokens or loaded in Ollama. It works with model servers that provide `GET /slots`, such as `llama-server`, and with Ollama. The `program` field identifies Basalt, `llama-server` or Ollama when recognized. Ollama does not report current token speeds; when a model is loaded, both speed fields are `null`.

`GET /v1/status` returns a `models` list containing configured and detected entries. Each entry has `id`, `label`, `state`, `program` and `loaded`. `program` is `Basalt`, `Ollama`, `llama-server` or `null`; `loaded` is `true`, `false` or `null`. The `mode` field contains the detected model ID used by the bots or the legacy `current_mode` result, including `mixed`. The response does not contain model addresses, paths or context.

`POST /v1/mode` accepts `mode` equal to a detected identifier `basalt/<name>`, `ollama/<name>` or `llama-server/<name>`, or the `id` of a `[[models]]` entry as before. `GET /v1/mode/{job_id}` returns the job result. For a failed job, `detail` can be `order running`, `bots busy`, `bot settings not supported`, `context too small`, `unload failed`, `load failed`, `test failed` or `bot settings not saved`; the legacy script result remains `script failed`. The `reason` key is absent when the error occurs before the model is started. After startup, it is `previous model restored` or `previous model not restored`; for a script, it contains at most the last 4000 characters of its result. During detected model switching, `detail` and `reason` contain no secrets, addresses or model response content.

The `/v1/commits` addresses read the repositories from `[[repos]]` and answer 404 with `not found` for an unknown or too old commit, and 503 with `git error` when Git fails or needs more than 10 seconds. The list contains `repo`, `sha`, `subject` and `time`; its `available` field is `false` when no repository is configured. The commit adds `body`, `additions`, `deletions`, `more_files` and at most 300 `files` with `index`, `path`, `old_path`, `status`, `additions`, `deletions`, `binary` and `hidden`. A merge is compared with its first parent. Each line of a file has `kind` (`hunk`, `context`, `added` or `removed`), the `old` and `new` line numbers and `text` of at most 1000 characters; `next_offset` is `null` on the last page, and `too_large` is `true` when the change of one file exceeds 5 MiB.

A script message in `GET /v1/messages/{bot}` has a `commit` object with `repo` and `sha` when its first line contains `commit <sha> (<repo>)` and the repository is configured.

[Back to README](../README.md)
