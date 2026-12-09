# ChatGPT account integration

Smart Occlusion starts an OAuth public-client flow in the system browser. A fresh loopback listener receives the callback. Initial registration uses an installation identifier and `dynamic_agent_client`. Returning registrations reuse the issued client ID. The client checks state, PKCE, nonce, the signed ID token (OpenAI JWKS, issuer, audience, expiration and subject), and the plan-use scope. Account switching is available in Settings.

The account store lives outside the add-on in the current Anki base. On Windows, Windows PowerShell calls .NET DPAPI with CurrentUser protection and the OS RSA implementation. On macOS, sign-in verifies signatures with the system OpenSSL command. On other non-Windows systems, it uses the host’s cryptography module when available. The account file is owner-only on non-Windows systems. Tokens stay in the Python process and protected local storage. A file lock serializes rotating refresh tokens within a base. Sign-out attempts OpenAI revocation and clears the local session.

Model discovery and Responses use the selected registration's access token. The model picker filters the authenticated catalog for listed vision models. For catalogs without explicit input modalities the add-on recognizes the documented vision slugs gpt-6.1-sol and gpt-6.2-sol. Each HTTP inference includes the original image at native dimensions, OCR data, current masks and image-specific instructions. The client requests streamed, non-stored structured output and rejects incomplete or failed streams. There is no API-key route or automatic inference retry.

OpenAI lets users choose whether an app can use credits after reaching plan limits. The published request contract does not specify an included-usage-only switch. Every ChatGPT inference requires explicit per-request approval. Manage credit access for this app in [ChatGPT usage settings](https://chatgpt.com/settings/usage). Cancelling a dispatched request discards its result and interrupts active stream reads. Usage already incurred remains subject to OpenAI's settings.

[Registration](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) · [Accounts and sessions](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions) · [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) · [Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)

The browser handles your ChatGPT password. Anki saves the selected account, last
image prompt, and add-on preferences in its local add-on configuration. The
session is tied to the current Anki data folder. On macOS and Linux, owner-only
permissions protect the session file from other OS accounts, and the session file
is readable by software running as your OS user. Approved inference requests send
study material to the selected provider.

Build public releases from an explicit list of committed runtime files. Run this
from the repository root to produce the archive for the AnkiWeb add-on page.

```bash
git archive --format=zip --output=smart-occlusion.ankiaddon HEAD -- \
  *.py smart_editor.js config.json config.md manifest.json LICENSE
```

Publish that archive. The installed add-on directory and the Anki data folder
contain local user state and are unsuitable as release inputs.
