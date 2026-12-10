"""
Auto Image Occlusion Addon for Anki
====================================

Adds automatic text detection to Anki's native Image Occlusion feature.
Uses pytesseract OCR to detect text regions and automatically creates occlusion shapes.

Features:
- 🤖 Button in Image Occlusion editor toolbar
- Automatic text detection using Tesseract OCR
- Configurable confidence thresholds and filters
- Handles image scaling and coordinate normalization
- Filters overlapping regions
- Keyboard shortcut: Ctrl+Shift+A

Architecture:
- Python backend: Runs OCR using pytesseract
- JavaScript frontend: Injects button and handles UI
- Communication: pycmd() for Python ↔ JavaScript messaging
- Coordinate system: Normalized (0-1 range) relative to bounding box
- Hook: editor_mask_editor_did_load_image (precise IO editor timing)

Author: Inspired by logseq-anki-sync
License: GNU AGPL v3+
"""

from aqt import gui_hooks
from aqt.qt import QAction

from .card_extras import card_html
from .message_handler import handle_messages


def open_workspace(editor=None):
    from .smart_workspace import open_workspace as open_dialog
    open_dialog(editor)


def add_editor_button(buttons, editor):
    if editor.addMode:
        buttons.append(editor.addButton(None, "smart-image-workspace", open_workspace,
                                       label="Smart Image Occlusion", disables=False))


def add_tools_action():
    from aqt import mw
    action = QAction("Smart Image Occlusion", mw)
    action.triggered.connect(lambda: open_workspace())
    mw.form.menuTools.addAction(action)


def load_mask_editor(editor, path_or_nid):
    from .editor_integration import on_mask_editor_image_loaded
    on_mask_editor_image_loaded(editor, path_or_nid)


def init():
    """Initialize the addon by registering hooks"""
    gui_hooks.editor_mask_editor_did_load_image.append(load_mask_editor)
    gui_hooks.webview_did_receive_js_message.append(handle_messages)
    gui_hooks.card_will_show.append(card_html)
    gui_hooks.editor_did_init_buttons.append(add_editor_button)
    gui_hooks.main_window_did_init.append(add_tools_action)
