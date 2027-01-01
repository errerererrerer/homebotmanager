# Security details

- Every request except `POST /v1/pair` requires a signature. The `device` key authorizes ordinary requests; the `approval` key authorizes model switches and decisions. Using `approval` requires a fingerprint or screen lock.
- The signature covers the method, raw path and query, timestamp, nonce, and SHA-256 of the body. Headers are `X-Roost-Device`, `X-Roost-Key`, `X-Roost-Time`, `X-Roost-Nonce`, and `X-Roost-Signature`. Timestamps outside 60 seconds and reused nonces are rejected.
- Request bodies are limited to 1 MiB.
- Each phone can make at most 600 authenticated requests in a rolling 60-second window; later requests receive 429 with Retry-After.
- Replies to messages sent from the app are also sent to Telegram through the bot account. Undelivered replies wait on disk for at most 24 hours in a file with permissions 0600.
- State directories use mode 0700 and state files mode 0600. Audit events contain no message content, signatures, keys, or pairing codes.
- Tokens, keys, the PC address, and signing files are never committed.

## Commit preview

The server hides secrets in commit texts and changed lines before it sends them: known API keys and tokens, `Bearer` values, passwords in addresses, private key blocks, and quoted values assigned to names that end with `password`, `secret`, `token` or `api_key`. Files such as `.env`, `*.pem`, `*.key`, keystores and everything in a `secrets` folder are listed by name only. The filter knows only common patterns, so keep secrets out of repositories. Git runs read-only, and the settings of a repository cannot start programs or use the network.

[Back to README](../README.md)
