"""Anki bridge for Smart Occlusion requests and local provider settings."""

import html
import json
import re
from subprocess import TimeoutExpired

from aqt import mw
from aqt.editor import Editor
from aqt.qt import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QPlainTextEdit,
)
from aqt.utils import showWarning

from .smart_analysis import MAX_MESSAGE_LENGTH, analyze_image


ANALYZE = "smartOcclusion:"
SETTINGS = "smartOcclusionSettings"
_pending = set()


def handle_smart_message(message, editor):
    if not isinstance(editor, Editor):
        return False
    if message == SETTINGS:
        show_settings(editor)
        return True
    if not message.startswith(ANALYZE):
        return False

    request_id, separator, payload = message[len(ANALYZE):].partition(":")
    if not separator or not re.fullmatch(r"[a-z0-9-]{1,64}", request_id):
        return True
    web = editor.web

    def send(result):
        reply = json.dumps(dict(result, requestId=request_id))
        try:
            web.eval(f"window.SmartOcclusion?.receive({reply})")
        except RuntimeError:
            # The editor may have closed while the worker was running.
            pass

    if len(payload) > MAX_MESSAGE_LENGTH:
        send({"error": "The screenshot is too large for Smart Occlusion."})
        return True
    key = id(web)
    if key in _pending:
        send({"error": "An analysis is already running for this editor."})
        return True
    config = dict(mw.addonManager.getConfig(__name__) or {})
    _pending.add(key)

    def work():
        return analyze_image(json.loads(payload), config)

    def done(future):
        _pending.discard(key)
        try:
            result = future.result()
        except ValueError as exc:
            result = {"error": str(exc)}
        except TimeoutExpired:
            result = {"error": "Tesseract timed out."}
        except RuntimeError as exc:
            result = {"error": str(exc)}
        except Exception:
            result = {"error": "Smart Occlusion could not analyze this screenshot."}
        send(result)

    try:
        mw.taskman.run_in_background(work, done, uses_collection=False)
    except Exception:
        _pending.discard(key)
        send({"error": "Could not start Smart Occlusion analysis."})
    return True


def show_settings(editor):
    config = mw.addonManager.getConfig(__name__) or {}
    dialog = QDialog(editor.widget)
    dialog.setWindowTitle("Smart Occlusion Settings")
    form = QFormLayout(dialog)
    provider = QComboBox(dialog)
    provider.addItem("Local mock", "mock")
    model = QComboBox(dialog)
    model.addItem("Deterministic demo")
    form.addRow("Provider", provider)
    form.addRow("Authentication", QLabel("No account required", dialog))
    form.addRow("Model", model)
    instructions = QPlainTextEdit(dialog)
    saved = config.get("smart_instructions", "")
    instructions.setPlainText(saved if isinstance(saved, str) else "")
    instructions.setPlaceholderText("Saved for providers that support custom instructions.")
    form.addRow("AI instructions", instructions)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
        parent=dialog,
    )

    def save():
        text = instructions.toPlainText()
        if len(text) > 4000:
            showWarning("Instructions must be at most 4,000 characters.", parent=dialog)
            return
        latest = mw.addonManager.getConfig(__name__) or {}
        latest.update(smart_provider=provider.currentData(), smart_instructions=text)
        mw.addonManager.writeConfig(__name__, latest)
        dialog.accept()

    buttons.accepted.connect(save)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    dialog.resize(460, 260)
    dialog.exec()


def prepare_extra(message, editor):
    """Return Anki field values with preview-approved text appended to Back Extra."""
    if not isinstance(editor, Editor) or not editor.note or len(message) > 60_000:
        return {"error": "Could not update the current note’s Back Extra field."}
    try:
        data = json.loads(message)
        lines = data["lines"]
        if str(editor.note.id) != data["noteId"]:
            return {"error": "The note changed. Run Smart Occlusion again."}
        if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
            raise ValueError("Invalid Back Extra content")
        collection = editor.mw.col
        index = editor.mw.backend.get_image_occlusion_fields(editor.note.mid).back_extra
        fields = [
            [name, collection.media.escape_media_filenames(value)]
            for name, value in editor.note.items()
        ]
        block = "".join(f"<div>{html.escape(line)}</div>" for line in lines)
        fields[index][1] += f"<div>{block}</div>"
        return {"fields": fields}
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return {"error": "Could not update the current note’s Back Extra field."}
