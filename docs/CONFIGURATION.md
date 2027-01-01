# Configuration

## Server configuration

To use the full example, copy `roost/settings.example.toml` to `~/.config/roost/roost.toml` outside the repository and replace the placeholder directories with absolute paths. The `init` command creates a configuration automatically. Except for `init` and `bots`, PC commands require `--config`; the server has no default configuration path.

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

# Optional Git repositories for commit history.
# [[repos]]
# name = "example"
# path = "/absolute/path/to/repository"
# git = ["git"]
# since = 2027-01-01T00:00:00Z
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
| `repos` | No | `()` | Optional array of `[[repos]]` tables for commit history. |
| `[[bots]].name` | Yes | None | Unique bot name matching the validated name rules. |
| `[[bots]].port` | Yes | None | Unique bot API port. |
| `[[bots]].label` | No | `name` | Display label for the bot. |
| `[[models]].id` | Yes | None | Unique model ID; `mixed` is reserved. |
| `[[models]].label` | No | `id` | Display label for the model. |
| `[[models]].service` | Yes | None | systemd user service name queried for model state. |
| `[[models]].command` | Yes | None | Argument vector without a shell; its first item must be an absolute executable path. |
| `[[models]].running_bots` | No | `[]` | Bots that must be running for this model. |
| `[[models]].stopped_bots` | No | `[]` | Bots that must be stopped for this model. |
| `[[models]].model` | No | Not set | Optional non-empty model name in the program; links this `[[models]]` entry to a detected Basalt or llama-server model. |
| `[[repos]].name` | Yes | None | Unique repository name using letters, digits, dot, underscore or hyphen. |
| `[[repos]].path` | Yes | None | Absolute repository path visible to the configured Git command; it is not resolved or checked locally. |
| `[[repos]].git` | No | `["git"]` | Nonempty argument vector used to run Git without a shell. |
| `[[repos]].since` | No | Not set | Optional timezone-aware TOML datetime; commits at or after this time are included. |

Omitting `bots` uses the built-in defaults. Omitting `models` or using `models = []` disables model switching, and `approvals = false` hides the approval queue and its app controls.

With `[[repos]]`, the phone shows the changes of each commit. If a bot can write to the repository, run Git in the same place as the bot, for example `git = ["docker", "exec", "-u", "bot", "bot-one", "timeout", "10", "git"]`, with `path` as seen there. Set `since` to the moment you turn the preview on to show only new commits.

With separate files, `bots_dir` contains `<name>.env` and a matching `<name>/` directory for each bot. With the Hermes layout, the `default` bot uses `.env`, `config.yaml` and `state.db` directly in the Hermes root, and each profile uses the same files in `profiles/<name>/`.

Run `.venv/bin/python -m roost bots --bots-dir /absolute/path/to/bots` to read and list ready and skipped bots, including the reason for each skip. It does not write configuration, does not require `--config`, and returns exit status 1 when no ready bot is found.

The optional `[[models]].model` field is not set by default. When present, it must be a non-empty model name in the program and links the entry to a detected Basalt or llama-server model. For example, `model = "my-model"` selects that detected name.

On every `GET /v1/status`, Roost scans in parallel with a 1 s timeout per request. It checks a non-empty `model_url` first, then `http://127.0.0.1:8090` and `http://127.0.0.1:11434`, without duplicates and without Roost's own port. Ollama uses `GET /api/version`, `GET /api/tags` and `GET /api/ps`; Basalt and llama-server use `GET /v1/models`. Detected identifiers are `basalt/<name>`, `ollama/<name>` and `llama-server/<name>`.

Safe switching requires supported bot settings files. If a bot settings file contains `provider`, it must have the value `custom`, as in `provider: custom`; omitting `provider` is allowed and is not an additional requirement. The model context must be at least 64 000 tokens. For Ollama, the context comes from `OLLAMA_CONTEXT_LENGTH` or `num_ctx` in the Modelfile and must be visible in the scan as at least 64 000. Unsupported bot settings files are not changed.

Roost writes previous settings in `state_dir` as `<name>.config.yaml.bak`; the directory has mode `0700` and copies have mode `0600`. The update is transactional, and on error, previous files are restored. After a switching error, the server tries to restore the previous model and reports whether that succeeded.

## Running the server

For a foreground server, run `.venv/bin/python -m roost serve --config ~/.config/roost/roost.toml`.

[Back to README](../README.md)
