# Changelog

## [0.10.0] - 2026-12-30

First public version.

### Added

- Python server for one PC that talks to Hermes Agent bots and listens only on localhost
- Android app with bot status, chat, order approvals and a usage tab
- Phone pairing with a one-time code, signed requests, fingerprint for approvals
- Shared chat history with Telegram and unread message counters
- Phone notifications for bot replies and orders, without Google services
- CPU, GPU, RAM, power and token usage, including tokens per second
- `install.sh` that sets up or updates the server with one command

### Fixed

- Tapping the permanent connection notification now opens the app
- Notifications no longer crash when Android blocks their start after a reboot
