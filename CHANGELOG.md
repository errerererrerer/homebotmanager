# Changelog

## [1.0.0] - 2027-01-02

The app for the whole team of bots. The server has moved to its own repository, [roost-server](https://github.com/errerererrerer/roost-server).

### Added

- The Decisions tab shows every question of the bots with its reason and the whole plan or change; you answer with your fingerprint, without Telegram
- Create, remove and restore bots in Settings
- Connect repositories, switch between them, choose which bots may use them, and manage the keys that you typed in on the PC
- Stop the running order or leave a note for the coder in the Status tab
- The chat shows the whole history saved on the PC, how full a long conversation is and what the bot knows only from a summary
- A plan and a history of orders for each repository
- The app says when it or the server is too old and which one to update
- The power of the graphics card in the Power section

### Changed

- This repository holds only the app. The server and the bots are in roost-server
- The app needs the server 1.0.0 or newer

Good to know:
- Update the server first; its README tells how to switch from the old repository

## [0.21.0] - 2027-01-01

Shows on the phone what each commit changed.

### Added

- A screen with the changes of a commit: removed lines in red, added lines in green, line numbers on the left
- A message about a new commit has the button "See changes", and the Status tab opens a list of recent commits
- The server reads the repositories named in `[[repos]]` in its settings; without them the preview stays off
- The server hides known kinds of keys, tokens and passwords before it sends any line, and shows files such as `.env` by name only

### Changed

- A model switch during a bot order now says that an order is running

### Fixed

- A copy of the order script in another folder no longer makes the bots look busy

Good to know:
- Set `since` in `[[repos]]` to show only commits made after that moment
- The secret filter knows only common patterns, so keep secrets out of your repositories

## [0.20.0] - 2027-01-01

Works with a standard Hermes folder, finds your models and switches between them.

### Added

- The installer suggests your Hermes folder, lists the bots it found and tells why a bot was skipped
- The server works with the Hermes folder (`~/.hermes` with profiles) as well as with one env file per bot
- The command `roost bots` lists ready and skipped bots without changing anything
- The server finds models in Basalt, Ollama and llama-server by itself
- Settings and the Status tab show all found models, which one is in memory and which one the bots use
- You can switch all bots to a found model from the phone: the server loads it, tests it and only then changes the bot settings
- After a failed switch the server restores the previous model and the app tells why it failed

Good to know:
- Hermes needs a model with at least 64,000 tokens of context, smaller models are refused

## [0.19.0] - 2027-01-01

Appearance choice, a safer installer and a shorter README.

### Added

- Settings let you choose the appearance: light, dark or same as the phone
- The server accepts at most 600 requests per phone in a minute and answers further ones with 429 and Retry-After
- The installer and the check command tell whether Tailscale is missing, signed out or turned off
- AMD graphics cards are marked as experimental, because they were not tested on a real card
- Screenshots in the README and a ready APK attached to the release

### Changed

- The model switch moved from the Status tab to Settings
- The Status and Approvals tabs have clearer icons
- The README is shorter, the details are in docs/

### Fixed

- The installer stops with a clear message when python3-venv is missing, also on the second run
- The installer no longer suggests tailscale commands when Tailscale is not installed

## [0.18.0] - 2027-01-01

New look and a conversation list.

### Added

- A new light and dark appearance that follows the phone setting
- The chat tab opens with a list of conversations: the last message, its time and the number of unread messages. A tap opens the conversation

### Changed

- Status, Usage, Orders, Settings and pairing are arranged in cards
- Bot answers use the full width of the screen, and the message field has the file and send buttons inside
- The processor load of all cores fits on the screen in four columns

## [0.17.0] - 2026-12-31

Response statistics and plan history.

### Added

- Usage shows the writing speed over time (last hour, 24 hours, 7 days, highest value) with a small 24-hour chart, averages per answer and per conversation, waiting times and a comparison of the bots
- A bot message in the chat shows its number of tokens, speed and time, when they are known
- Plan history: a button in Status opens a list of finished plans with their result and duration. A tap shows the tasks of a plan with their times
- The current plan shows how long a task usually takes and when the plan should end

### Changed

- Long names in Status no longer overlap with their state
- The start and duration of a plan count from its first task, not from the moment it was queued

## [0.16.0] - 2026-12-31

Phone notifications for every bot message.

### Added

- Every new bot message in the chat now gives a phone notification, also from Telegram and from scripts on the PC. Each bot has one notification, and later messages update it without a sound
- A button in Settings that opens the phone settings of the permanent connection notification, so that it can be hidden

### Changed

- The permanent notification shows the real state: connecting, connected or no connection. It can be swiped away
- A tap on a notification opens the chat of that bot at once, without showing another chat first
- The notification category "Bot replies" is now called "Bot messages"

## [0.15.0] - 2026-12-31

A Settings screen, a readable plan and PC uptime.

### Added

- A Settings screen behind a gear button on every tab: language, notifications, server address, unpairing and the app version
- The current plan shows its name, start date, and the start time and duration of every task. A new date appears above a task that started after midnight
- PC uptime in the Usage tab

### Changed

- Language, notifications and unpairing moved from the Status tab to Settings
- Status, Chat, Approvals and Usage have their title in one top bar

## [0.14.0] - 2026-12-31

All-time tokens and hardware detection.

### Added

- Token totals since the beginning, which survive deleted conversations and restarts
- The processor name with its number of cores and threads
- Every NVIDIA and AMD card with its load, memory, temperature and power. AMD cards need no extra software and have not been tested on real hardware yet
- The name of the model server: Basalt, llama-server or Ollama. Ollama does not report its current speed, and the app says so

### Changed

- Token counts from one billion up have their own unit
- A PC without a graphics card no longer shows empty graphics rows

## [0.13.0] - 2026-12-31

A clearer Status tab.

### Added

- The Status tab shows the current plan: how many groups are done, the state of every group, and the step, round and time of the group in progress
- Orders that wait for approval or in the queue are listed below the plan
- Each model shows whether it is running

### Changed

- Bots and models are short rows, and language, notifications and unpairing scroll with the tab
- An open Status tab refreshes every 5 seconds

## [0.12.0] - 2026-12-31

Languages and a new name.

### Added

- Language choice in the app: English by default, Polish optional, more languages with one translation file and one line of code
- Notifications and numbers follow the chosen language

### Changed

- The project and the app are now called Roost
- New app icon and project logo

## [0.11.0] - 2026-12-31

Files and photos in chat.

### Added

- Files and photos in chat messages, up to 5 files of 20 MB each, also without text
- Android "Share" from other apps to a chosen bot
- Uploads in small parts that continue after a lost connection
- Settings `bot_home` and `photos`; the app says when the bots cannot see images

### Changed

- The app stays in one window when it is opened from a notification or a share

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
