# Roost: Hermes bots, in your pocket

<img src="docs/logo.svg" alt="Roost logo" width="128">

Roost connects an Android phone to Hermes Agent bots running on one PC; the repository contains the Python server in `roost/` and the Android app in `android/`. It provides signed remote control, status, conversations, approval workflows and a preview of the changes in each commit.

<img src="docs/screenshots/status.png" alt="Status screen" width="200"> <img src="docs/screenshots/chat.png" alt="Chat screen" width="200"> <img src="docs/screenshots/usage.png" alt="Usage screen" width="200"> <img src="docs/screenshots/settings-dark.png" alt="Dark settings screen" width="200">

## How it works

<img src="docs/how-it-works.svg" alt="Diagram of the parts of Roost and how they connect" width="600">

See [How Roost works](docs/HOW_IT_WORKS.md) for the same parts step by step.

## Prerequisites

- Linux with systemd.
- Python 3.12 or newer.
- On Debian and Ubuntu, also install the python3-venv package.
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
`install.sh` proposes `$HERMES_HOME`; if it is empty and `~/.hermes` exists, it proposes `~/.hermes`. It lists ready bots and skipped bots with the reason for each skip. Set `API_SERVER_ENABLED=true` in each bot `.env` so that Hermes opens its API. The installer skips bots whose API is turned off. Each bot needs an `API_SERVER_KEY` of at least 16 characters; with several bots, each has a separate `API_SERVER_PORT`. Use separate `<name>.env` files or the Hermes layout with the default bot's `.env` in the Hermes root and profile `.env` files in `profiles/<name>/`.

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

The `--bots-dir` option accepts both layouts: separate `<name>.env` files or the Hermes root with profiles in `profiles/<name>/`.

## Building and installing the Android app

A ready APK is attached to each release on the [Releases page](https://github.com/errerererrerer/roost/releases). It is signed with a different key than your own build, so uninstall one before you install the other.

Install JDK 21 and Android SDK 37 and set `ANDROID_HOME` to the Android SDK directory. The Quick start Gradle command builds the debug APK; `adb install -r android/app/build/outputs/apk/debug/app-debug.apk` installs the APK. Updates require the same signing key. Keep the debug key from `~/.android/debug.keystore` and never publish it.

The app lets you choose English or Polish in the Settings screen, available from the gear icon on each main tab. The screen also contains notifications, Appearance (Light, Dark, or Same as phone), Model selection, and phone unpairing and shows the app version from the package. To add another language, create `res/values-<code>/strings.xml` and add one entry to `LANGUAGE_OPTIONS`.

The app shows models found in Basalt, Ollama and llama-server and switches all bots to them.

## Pairing a phone

Run `.venv/bin/python -m roost pair --config ~/.config/roost/roost.toml` to create a one-time code, then enter the PC address and code in the app. The app sends `POST /v1/pair` with `code`, `name`, `device_key`, and `approval_key`. The server stores two distinct public P-256 keys and returns `device_id`.

The code is valid for five minutes and one use. Five failed attempts invalidate it. Private keys never leave Android Keystore.

## Revoking a phone

Use Unpair phone in Settings or run `.venv/bin/python -m roost revoke <id> --config ~/.config/roost/roost.toml` to disconnect a phone. Revocation removes its registration, nonces, and saved conversations.

## Network access

The server listens only on `127.0.0.1:8650`. Enter `http://<pc-name>.<tailnet>.ts.net:8650` in the app. Never expose the port to the internet or the local network, and do not use `tailscale funnel`.

## Security notes

The server listens only on `127.0.0.1` and is available to devices on the user's Tailscale network.
A paired, unlocked phone can write to bots without a fingerprint.
Approvals and model changes require a fingerprint or screen lock.
A lost phone can be disconnected with the `revoke` command.

## Documentation

- See [How Roost works](docs/HOW_IT_WORKS.md) for diagrams of the parts and the message flow.
- See [Server configuration](docs/CONFIGURATION.md) for the full TOML example, field reference and server startup.
- See [HTTP API](docs/API.md) for endpoint details and response fields.
- See [Approval queue builder guide](docs/PLANNER.md) for the queue format, status and decision commands.
- See [Security details](docs/SECURITY_DETAILS.md) for request signing, limits and state-file protections.

## Reporting vulnerabilities

See [SECURITY.md](SECURITY.md) for private reporting through GitHub.

## License

Roost is available under the MIT License. See [LICENSE.md](LICENSE.md).
