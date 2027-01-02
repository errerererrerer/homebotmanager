# Roost: Hermes bots, in your pocket

<img src="docs/logo.svg" alt="Roost logo" width="128">

Roost is an Android app for Hermes Agent bots that run on your own PC. You talk to the bots, see what they do, decide what they may start, look at the changes in each commit and manage bots, repositories and models. You need no Telegram and no cloud.

The app needs the server on the PC. The server, the bots and their scripts are in [roost-server](https://github.com/errerererrerer/roost-server).

<img src="docs/screenshots/status.png" alt="Status screen" width="200"> <img src="docs/screenshots/chat.png" alt="Chat screen" width="200"> <img src="docs/screenshots/decisions.png" alt="Decisions screen" width="200"> <img src="docs/screenshots/usage.png" alt="Usage screen" width="200">

## How it works

<img src="docs/how-it-works.svg" alt="Diagram of the parts of Roost and how they connect" width="600">

The phone talks only to the Roost server, through your own Tailscale network. Nothing is open to the internet. Every request is signed with a key that never leaves the phone, and decisions also need your fingerprint or screen lock.

## Prerequisites

- A PC with the [Roost server](https://github.com/errerererrerer/roost-server).
- A phone with Android 9 or newer.
- Tailscale on both, signed in to the same account.

## Installing the app

Are you starting from zero? The guide [From a clean Ubuntu to the first order](https://github.com/errerererrerer/roost-server/blob/main/docs/QUICK_START.md) has every step for the PC and the phone.

1. Install the server on the PC first.
2. Download the APK from the [Releases page](https://github.com/errerererrerer/roost/releases) on the phone and open it.
3. On the PC, in the folder of the server, run `.venv/bin/python -m roost pair`. It prints a code that works once, for five minutes.
4. Enter the address of the PC (`http://<pc-name>.<tailnet>.ts.net:8650`) and the code in the app. `.venv/bin/python -m roost check` shows the address.
5. In Settings turn on **Phone notifications**, so that you see when a bot needs your decision.

To update, install the newer APK over the old one. The pairing and the settings stay.

## What is where

| Tab | What you do there |
| --- | --- |
| **Status** | see the plan that is being worked on, its history, recent commits and the bots; stop the work or leave a note for the coder |
| **Chats** | write to each bot, also with files |
| **Decisions** | read what a bot wants to do, and approve or reject it with your fingerprint |
| **Usage** | the load of the PC, power and used tokens, and the highest values so far with their time; the button next to Refresh starts them again |
| **Settings**, the gear at the top | bots, repositories, keys, model, notifications, language and the paired phone |

When something does not work, see [Troubleshooting](https://github.com/errerererrerer/roost-server/blob/main/docs/TROUBLESHOOTING.md).

## Versions of the app and the server

The app compares its version with the server. When one of them is too old for the other one, a card at the top of each tab says which one to update and to which version. Everything that still works stays available.

An app before 1.0 has no such card. With a server of 1.0 or newer it shows "This app is too old for the Roost server on the PC" in the chat with the first bot, once a day and without a notification, and its Approvals tab only says that something went wrong. Install the newest APK over it; the pairing stays.

**Coming from 0.21.0 or older:** the server used to be in this repository. It has moved to [roost-server](https://github.com/errerererrerer/roost-server), and its README tells how to switch. Update the app and the server on the same day.

## Language

The app is in English. You can switch it to Polish in Settings. To add a language, create `android/app/src/main/res/values-<code>/strings.xml` and add one entry to `LANGUAGE_OPTIONS`.

## Building the app yourself

Install JDK 21 and Android SDK 37 and set `ANDROID_HOME` to the folder of the SDK.

```console
git clone https://github.com/errerererrerer/roost.git
cd roost/android
./gradlew testDebugUnitTest assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Your own build is signed with another key than the APK from the Releases page, so uninstall one before you install the other. An update needs the same key: keep `~/.android/debug.keystore` and never publish it.

## Reporting vulnerabilities

See [SECURITY.md](SECURITY.md) for private reporting through GitHub.

## License

Roost is available under the MIT License. See [LICENSE.md](LICENSE.md).
