# Configuration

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

## Running the server

For a foreground server, run `.venv/bin/python -m roost serve --config ~/.config/roost/roost.toml`.

[Back to README](../README.md)
