"""Single-request multimodal provider transport."""
import base64
import json
from dataclasses import asdict

from .smart_edits import SCHEMA, PROMPT
from .smart_session import access, http, json_http, ProviderError, RESOURCE

OLLAMA = "http://127.0.0.1:11434/api"
JSON_HEADERS = {"Content-Type": "application/json"}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode()


def bearer(store, account):
    return dict(JSON_HEADERS, Authorization="Bearer " + access(store, account))


def models(provider, store, account):
    if provider == "chatgpt":
        catalog = json_http(RESOURCE + "/models", headers=bearer(store, account))
        result = []
        for m in catalog["models"]:
            modalities = m.get("input_modalities")
            # Older catalogs omit modalities. Only use documented vision slugs in that case.
            vision = ("image" in modalities if isinstance(modalities, list)
                      else m["slug"] in {"gpt-6.1-sol", "gpt-6.2-sol", "gpt-6-luna"})
            if m.get("visibility") == "list" and vision:
                result.append((m["slug"], m.get("display_name") or m["slug"]))
        return result
    if provider != "ollama":
        raise ValueError("Unknown inference provider.")
    result = []
    for entry in json_http(OLLAMA + "/tags")["models"]:
        name = entry["name"]
        if name.endswith(":cloud") or name.endswith("-cloud"):
            continue
        info = json_http(OLLAMA + "/show", data=encoded({"model": name}), headers=JSON_HEADERS)
        if "vision" in info.get("capabilities", []) and not info.get("remote_host") and not info.get("remote_model"):
            result.append((name, name))
    return result


def read_stream(stream, cancelled):
    parts, event, total = [], [], 0
    while True:
        if cancelled.is_set():
            raise ValueError("Analysis cancelled.")
        line = stream.readline(2_000_001)
        if not line:
            break
        if len(line) > 2_000_000:
            raise ValueError("Response event too large.")
        line = line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            event.append(line[5:].lstrip())
        if line or not event:
            continue
        raw = b"\n".join(event)
        event.clear()
        if raw == b"[DONE]":
            break
        msg = json.loads(raw)
        kind = msg.get("type")
        if kind == "response.output_text.delta":
            delta = msg["delta"]
            total += len(delta)
            if total > 160_000:
                raise ValueError("Response exceeded the edit limit.")
            parts.append(delta)
        elif kind == "response.completed":
            return "".join(parts)
        elif kind in ("error", "response.failed", "response.incomplete"):
            error = msg.get("response", {}).get("error") or msg.get("error") or msg
            if error.get("code") == "rate_limit_exceeded":
                raise ProviderError("The provider rate limited this request.", retry_inference=True)
            if error.get("code") in ("subscription_sharing_usage_limit_exceeded", "subscription_sharing_usage_unavailable",
                                      "insufficient_quota"):
                raise ProviderError("ChatGPT plan usage is unavailable. Check Settings → Usage. No retry was sent.")
            raise ValueError("ChatGPT could not complete the response.")
    raise ValueError("The stream ended before ChatGPT confirmed completion.")


def validate_model(provider, store, account, model):
    if not model or model not in dict(models(provider, store, account)):
        raise ProviderError("Choose an available vision model in Smart Occlusion settings.")


def infer(provider, store, account, model, request, payload, cancelled, *, model_checked=False):
    if not model_checked:
        validate_model(provider, store, account, model)
    prompt = json.dumps(dict(width=request.width, height=request.height, words=[asdict(w) for w in request.words],
                             preferences=request.instructions, masks=payload["masks"],
                             card_numbers=payload.get("cardNumbers", {}), history=payload["history"],
                             instruction=payload["instruction"]), ensure_ascii=False, separators=(",", ":"))
    image = base64.b64encode(request.png).decode()
    if cancelled.is_set():
        raise ValueError("Analysis cancelled.")
    if provider == "ollama":
        body = dict(model=model, stream=False, format=SCHEMA,
                    messages=[dict(role="system", content=PROMPT), dict(role="user", content=prompt, images=[image])])
        with http(OLLAMA + "/chat", data=encoded(body), headers=JSON_HEADERS) as stream, cancelled.reading(stream):
            reply = json.loads(stream.read(1_000_001))
        if not reply.get("done") or cancelled.is_set():
            raise ValueError("The local model did not complete the request.")
        return reply["message"]["content"]
    body = dict(model=model, instructions=PROMPT, store=False, stream=True,
                input=[dict(role="user", content=[dict(type="input_text", text=prompt),
                                                  dict(type="input_image", image_url="data:image/png;base64," + image)])],
                text=dict(format=dict(type="json_schema", name="occlusion_edits", strict=True, schema=SCHEMA)))
    with http(RESOURCE + "/responses", headers=bearer(store, account), data=encoded(body)) as stream, cancelled.reading(stream):
        return read_stream(stream, cancelled)
