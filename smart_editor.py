"""Anki task and native field bridge. Credentials never enter the webview."""
import json
import re
from subprocess import TimeoutExpired

from aqt import mw
from aqt.editor import Editor
from aqt.utils import askUser

from .smart_analysis import MAX_MESSAGE_LENGTH, analyze_image
from .card_extras import update_extras
from .smart_session import Cancellation, Store
from .smart_settings import settings, show_settings

try:
    from aqt.editor import NewEditor
except ImportError:
    NewEditor = Editor

EDITORS = (Editor, NewEditor)
_pending = {}


def handle_smart_message(message, editor):
    if not isinstance(editor, EDITORS):
        return False
    web = editor.web
    key = id(web)
    if message.startswith("smartOcclusionSavePrompt:"):
        prompt = message.partition(":")[2]
        if len(prompt) <= 4000:
            config = settings()
            if config.get("smart_last_prompt", "") != prompt:
                config["smart_last_prompt"] = prompt
                mw.addonManager.writeConfig(__name__, config)
        return True
    if message in ("smartOcclusionPanelOpen", "smartOcclusionPanelClosed"):
        window = web.window()
        if message == "smartOcclusionPanelOpen":
            screen = window.screen()
            if screen and not window.isMaximized() and not window.isFullScreen():
                area = screen.availableGeometry()
                # The dialog covers 92% of webview width and 90% of its height.
                if web.width() * web.height() * 0.92 * 0.90 < area.width() * area.height() / 2:
                    editor._smart_occlusion_enlarged = True
                    window.showMaximized()
        elif getattr(editor, "_smart_occlusion_enlarged", False):
            editor._smart_occlusion_enlarged = False
            if window.isMaximized() and not window.isFullScreen():
                window.showNormal()
        return True
    if message == "smartOcclusionSettings":
        def cancel_account(client):
            for _, event, account in list(_pending.values()):
                if account == client:
                    event.set()

        show_settings(editor, cancel_account)
        return True
    if message.startswith("smartOcclusionCancel:"):
        entry = _pending.get(key)
        if entry and entry[0] == message.partition(":")[2]:
            entry[1].set()
        return True
    if not message.startswith("smartOcclusion:"):
        return False
    request_id, separator, payload = message.partition(":")[2].partition(":")
    if not separator:
        return True
    if not re.fullmatch(r"[a-z0-9-]{1,64}", request_id):
        return True

    def send(result):
        try:
            web.eval("window.SmartOcclusion?.receive(" + json.dumps(dict(result, requestId=request_id)) + ")")
        except RuntimeError:
            pass

    if key in _pending:
        send({"error": "Wait for the previous request to finish cancelling."})
        return True
    if len(payload) > MAX_MESSAGE_LENGTH:
        send({"error": "Image or mask history is too large."})
        return True
    config = settings()
    if not config.get("smart_model"):
        send({"error": "Open Settings, connect a provider, discover a vision model, and save."})
        return True
    chatgpt = config.get("smart_provider", "chatgpt") == "chatgpt"
    if chatgpt and not askUser(
        "Send this image, OCR, masks and instructions to ChatGPT for this request? "
        "OpenAI may use credits if enabled for this app in ChatGPT Settings → Usage. "
        "Anki cannot enforce a plan-only spending limit. Approve this request?",
        parent=editor.widget, defaultno=True,
    ):
        send({"error": "Request cancelled before upload."})
        return True
    cancelled = Cancellation()
    store = Store(mw.pm.base)
    _pending[key] = request_id, cancelled, config.get("smart_account") if chatgpt else None

    def work():
        return analyze_image(json.loads(payload), config, store, cancelled)

    def done(future):
        _pending.pop(key, None)
        try:
            result = future.result()
        except (ValueError, RuntimeError) as exc:
            result = {"error": str(exc)}
        except TimeoutExpired:
            result = {"error": "Tesseract timed out."}
        except Exception:
            result = {"error": "Analysis failed. Check the provider connection and retry."}
        send({"error": "Analysis cancelled."} if cancelled.is_set() else result)

    try:
        mw.taskman.run_in_background(work, done, uses_collection=False)
    except Exception:
        _pending.pop(key, None)
        send({"error": "Could not start analysis."})
    return True


def prepare_extra(message, editor):
    """Read latest fields and return an escaped append, or a checked undo."""
    if not isinstance(editor, EDITORS) or len(message) > 3_000_000:
        return {"error": "Invalid editor state."}
    try:
        data = json.loads(message)
        if "info" in data:
            info = data["info"]
            mid = int(info["mid"])
            names = [f["name"] for f in editor.mw.col.models.get(mid)["flds"]]
            values = info["fields"]
            if len(names) != len(values):
                raise ValueError()
        else:
            note = editor.note
            if str(note.id) != data["noteId"]:
                raise ValueError()
            names, values = list(note.keys()), list(note.values())
            mid = note.mid
        media = editor.mw.col.media
        fields = [[n, media.escape_media_filenames(v)] for n, v in zip(names, values)]
        index = editor.mw.backend.get_image_occlusion_fields(mid).back_extra
        before = fields[index][1]
        if "undo" in data:
            old, expected = data["undo"]
            if before != expected:
                return {"error": "Back Extra has changed since Apply. Undo would replace a manual edit."}
            after = old
        else:
            after = update_extras(before, data["lines"], data.get("moves", []))
            if after == before:
                return {"unchanged": True}
        fields[index][1] = after
        return {"fields": fields, "undo": [before, after], "index": index}
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return {"error": "Could not update this note’s Back Extra."}


def editor_info(editor):
    if not isinstance(editor, EDITORS):
        return {"error": "Open a native Anki editor."}
    config = settings()
    nid = getattr(editor, "nid", None) or getattr(getattr(editor, "note", None), "id", 0)
    saved = not editor.addMode and bool(nid)
    reserved = [card.ord + 1 for card in editor.mw.col.get_note(nid).cards()] if saved else []
    provider = config.get("smart_provider", "chatgpt")
    account = config.get("smart_account", "")
    connected = provider == "ollama"
    if provider == "chatgpt" and account:
        try:
            connected = Store(mw.pm.base).labels().get(account, ("", False))[1]
        except (ValueError, OSError):
            connected = False
    return {"autoCorrections": config.get("smart_auto_corrections", False),
            "autoPearls": config.get("smart_auto_pearls", False),
            "lastPrompt": config.get("smart_last_prompt", ""), "groupColors": config.get("smart_group_colors", True), "connected": connected, "saved": saved, "reserved": reserved, "model": config.get("smart_model", ""),
            "provider": config.get("smart_provider", "chatgpt"), "modern": NewEditor != Editor
            and isinstance(editor, NewEditor)}
