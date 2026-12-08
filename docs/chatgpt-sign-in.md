# Official Sign in with ChatGPT investigation

The cookbook documents dynamic client registration for open-source apps.
Generate and persist a per-installation host UUID. Open the system browser
with fresh state, nonce and PKCE values, and receive the authorization code
on the documented loopback callback. Persist the issued client ID for the
profile, exchange the code with the PKCE verifier, and verify the ID token's
signature, issuer, audience and nonce. Use protected OS credential storage
for tokens, separate profiles, and follow the official refresh, reconnect
and logout lifecycle. Keep tokens out of the Anki webview and add-on config.
The cookbook uses the official TypeScript SDK. For a Python/Qt app, evaluate
a narrowly scoped bridge to that SDK against the add-on's packaging constraints.

The user must grant `chatgpt.tokens.use.direct` to use their plan. The cookbook
describes eligible Plus and Pro accounts and mentions available credits in
addition to included usage. Before enabling the provider, verify how the
official flow enforces included-allowance-only usage for this app. This
prototype makes no OAuth or inference request and cannot spend credits.

Use the profile's OAuth bearer token with `GET https://api.openai.com/v1/models`.
Show only entries whose visibility is `list` and use their returned slugs.
Use that same token for `POST https://api.openai.com/v1/responses` with
`store: false` and `stream: true`. Require a terminal `response.completed`
event. Surface incomplete responses, unavailable models and exhausted
allowances without retrying with an API key or another provider.

The guide's example models, **gpt-6.1-sol** and **gpt-6.2-sol**, both list image
input and Structured Outputs on their official model pages. This establishes
model capabilities. Account authorization remains account-specific. Before
shipping, verify the model appears in the signed-in account's catalog and
complete a Responses stream using `input_image` and a strict
`text.format` JSON schema with an eligible test account. This review did
not make an authenticated request.

Sources: [OpenAI cookbook](https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt),
[Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference),
[GPT-6.1 Sol](https://developers.openai.com/api/docs/models/gpt-6.1-sol),
[GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol).
