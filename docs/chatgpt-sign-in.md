# ChatGPT account integration

Smart Occlusion starts an OAuth public-client flow in the system browser. A fresh loopback listener receives the callback. Initial registration uses an installation identifier and `dynamic_agent_client`. Returning registrations reuse the issued client ID. The client checks state, PKCE, nonce, the signed ID token (OpenAI JWKS, issuer, audience, expiration and subject), and the plan-use scope. Account switching is available in Settings.

Windows stores credentials in a local file encrypted with DPAPI for the
current user. macOS stores credentials in Keychain. Linux uses Secret Service
through `secret-tool`. On macOS and Linux, existing credentials migrate when
first accessed. The add-on verifies the credential store copy before removing
the legacy file. The local `keyring.json` file contains only an installation
identifier and a storage flag. A file lock serializes token refreshes within
each Anki base. Sign-out attempts OpenAI revocation and clears local credentials.

Model discovery and Responses use the selected registration's access token. The model picker filters the authenticated catalog for listed vision models. For catalogs without explicit input modalities the add-on recognizes the documented vision slugs gpt-6.1-sol and gpt-6.2-sol. Each HTTP inference includes the original image at native dimensions, OCR data, current masks and image-specific instructions. The client requests streamed, non-stored structured output and rejects incomplete or failed streams. PDF analysis can retry transient request failures up to the configured per-page limit.

OpenAI lets users choose whether an app can use credits after reaching plan limits. The published request contract does not specify an included-usage-only switch. The user approves a ChatGPT analysis run before it starts. Manage credit access for this app in [ChatGPT usage settings](https://chatgpt.com/settings/usage). Cancelling a dispatched request discards its result and interrupts active stream reads. Usage already incurred remains subject to OpenAI's settings.

[Registration](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) · [Accounts and sessions](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions) · [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) · [Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)

The browser handles your ChatGPT password. Anki saves the selected account, last
image prompt, and add-on preferences in its local configuration. Approved
inference requests send study material to the selected provider.

### Build the installer

Build public releases from an explicit list of committed runtime files. Run this
from the repository root to produce the archive for the AnkiWeb add-on page.

```bash
git archive --format=zip --output=smart-occlusion.ankiaddon HEAD -- \
  *.py smart_editor.js config.json config.md manifest.json LICENSE
```

Publish that archive. The installed add-on directory and the Anki data folder
contain local user state and are unsuitable as release inputs.


### Verify a release build

Run `python -m unittest discover -s tests` before packaging. The migration tests
use a fake credential store and a synthetic token to check that migration
removes the old file, leaves no token bytes in the profile files or captured
process output, and preserves the old file if credential verification fails.

Install the exact release archive in a disposable Anki profile. Test sign-in,
restart, an approved inference, token refresh, and sign-out on each supported
platform. On macOS or Linux, check that `smart-occlusion-auth/accounts.bin` is
absent after migration and that `keyring.json` has only the `host` and `stored`
fields. In Keychain Access, inspect the Smart Occlusion item name and attributes
without displaying its secret value. The Windows DPAPI file is expected to
remain. Archive and log checks should use synthetic tokens and report matches
without printing secrets.
