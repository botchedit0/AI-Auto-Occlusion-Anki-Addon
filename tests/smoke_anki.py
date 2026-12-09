"""Opt-in desktop smoke test using real Anki, Qt WebEngine and Tesseract."""

import argparse
import importlib
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

import aqt
from anki.collection import Config
from anki.lang import set_lang
from aqt import gui_hooks
from aqt.profiles import ProfileManager
from aqt.qt import QFont, QImage, QPainter, QTimer, Qt


PREVIEW = """document.querySelector('dialog[open][aria-label="Smart Occlusion"]')"""
SMART = """[...document.querySelectorAll(".top-tool-bar-container button")]
    .find(button => button.textContent.trim() === "Smart Occlusion")"""
APPROVAL = """[...document.querySelectorAll("dialog[open] label")]
    .find(label => label.textContent.includes("Correction:")).querySelector("input")"""
PEARL = APPROVAL.replace("Correction:", "Step 1 pearl:")

SOURCE = Path(__file__).resolve().parents[1]


class DesktopSmoke:
    def __init__(self):
        self.dialog = None
        self.fixture = QImage(960, 200, QImage.Format.Format_RGB888)
        self.fixture.fill(Qt.GlobalColor.white)
        self.saved = 0

    def start(self):
        # Only the isolated test process gets this provider fixture.
        analysis = importlib.import_module("anki_smart_occlusion.smart_analysis")
        def fixture(provider, store, account, model, request, payload, cancelled):
            ops = []
            for word in request.words:
                if word.text.lower() in {"raises", "levels"}:
                    ops.append(dict(op="ADD_MASK", id=f"word-{word.id}", group=word.text.lower(),
                                    word_ids=[word.id], box=[]))
            target = next(op["id"] for op in ops if op["group"] == "raises")
            label = dict(mask_id=target, topic="Insulin action")
            return json.dumps(dict(operations=ops, pearls=[dict(**label,text="Insulin recruits GLUT4.")],
                                   corrections=[dict(**label,original="Insulin raises blood glucose",
                                                     correction="Insulin lowers blood glucose.")]))
        analysis.infer = fixture
        settings = aqt.mw.addonManager.getConfig("anki_smart_occlusion") or {}
        settings.update(smart_provider="ollama", smart_model="desktop-test-fixture")
        aqt.mw.addonManager.writeConfig("anki_smart_occlusion", settings)

        painter = QPainter(self.fixture)
        font = QFont("DejaVu Sans")
        font.setPixelSize(44)
        painter.setFont(font)
        painter.drawText(140, 80, "Insulin raises blood glucose")
        painter.drawText(140, 142, "This also raises levels")
        painter.end()

        aqt.mw.col.set_config_bool(Config.Bool.PASTE_IMAGES_AS_PNG, True)
        self.dialog = aqt.dialogs.open("AddCards", aqt.mw)
        self.dialog.resize(1100, 800)
        self.dialog.set_note_type(aqt.mw.col.models.by_name("Image Occlusion")["id"])
        self.paste(self.select_hide_one)

    def paste(self, then):
        picker = 'document.querySelector("#io-pick-image-clipboard button")'

        def click(_):
            aqt.mw.app.clipboard().setImage(self.fixture)
            self.js(f"{picker}.click()")
            self.wait_js(f"Boolean(({SMART})?.offsetWidth)", then)

        self.wait_js(f"Boolean({picker})", click)

    def select_hide_one(self, _):
        mode = 'document.querySelector(".top-tool-bar-container .dropdown-tool-mode")'
        hide_one = '[...document.querySelectorAll(".floating.show .dropdown-item")][1]'

        def selected(_):
            self.js(f"{hide_one}.click()")
            self.js(f"if ({hide_one}) {mode}.click()")
            self.wait_js(f"!({hide_one})", self.cancel_preview)

        self.js(f"{mode}.click()")
        self.wait_js(f"Boolean({hide_one})", selected)

    def cancel_preview(self, _):
        def cancel(_):
            self.click_preview("Ready/Finish")
            self.wait_js(f"!{PREVIEW} && maskEditor.getShapes().length === 0", self.legacy_ocr)

        self.js(f"({SMART}).click()")
        self.wait_js(f"Boolean({PREVIEW})", cancel)

    def legacy_ocr(self, _):
        print("PASS native clipboard, Smart Occlusion toolbar and preview cancellation")
        self.js('document.getElementById("auto-detect-btn").click()')
        self.wait_js("maskEditor.getShapes().length === 2", self.start_preview)

    def start_preview(self, _):
        # Remove the two OCR masks before testing the independent Smart workflow.
        self.js("""for (const object of canvas.getObjects().slice()) {
            if (object.id !== "boundingBox") canvas.remove(object);
        }""")
        self.preview()

    def preview(self, _=None):
        self.js(f"({SMART}).click()")
        def analyze(_):
            self.click_preview("Analyze Image")
            self.wait_js(f'Boolean({PREVIEW}?.querySelector("label"))', self.check_preview)
        self.wait_js(f"Boolean({PREVIEW})", analyze)

    def check_preview(self, _):
        def apply(data):
            assert data == [True, True, 3, False], data
            self.js(f"({PEARL}).click()")
            if self.saved:
                self.js(f"({APPROVAL}).click()")
            self.click_preview("Accept Changes")
            self.wait_js(f'{PREVIEW}?.textContent.includes("Applied to the native editor.")', close)

        def close(_):
            self.click_preview("Ready/Finish")
            self.wait_js(f"!{PREVIEW} && maskEditor.getShapes().length === 2", self.verify_groups)

        self.js(f"""(() => {{
            const preview = {PREVIEW};
            return [preview.textContent.includes("Insulin lowers blood glucose."),
                preview.textContent.includes("GLUT4"),
                preview.querySelectorAll("img ~ span").length,
                ({APPROVAL}).checked];
        }})()""", apply)

    def verify_groups(self, _):
        def add(shapes):
            assert shapes == [1, 2, True], shapes
            self.dialog.addButton.click()

        self.js("""[
            ...maskEditor.getShapes().map(shape => Array.isArray(shape) ? shape.length : 1).sort(),
            canvas.getObjects().find(object => object.type === "group")?.selectable,
        ]""", add)

    def note_added(self, note):
        col = aqt.mw.col
        stored = col.get_note(note.id)
        indices = aqt.mw.backend.get_image_occlusion_fields(note.mid)
        clozes = stored.fields[indices.occlusions]
        extra = stored.fields[indices.back_extra]
        approved = bool(self.saved)
        assert clozes.count(":oi=1") == 3, clozes
        assert ("Insulin lowers blood glucose." in extra) == approved, extra
        cards = stored.cards()
        assert len(cards) == 2, cards
        card_html = importlib.import_module("anki_smart_occlusion.card_extras").card_html
        answers = [card_html(card.answer(), card, "reviewAnswer") for card in cards]
        assert sum("GLUT4" in answer for answer in answers) == 1, answers
        (image_name,) = col.media.files_in_str(note.mid, stored.fields[indices.image])
        image = QImage(str(Path(col.media.dir()) / image_name))
        assert image.convertToFormat(QImage.Format.Format_RGB888) == self.fixture
        print(f"PASS native Add saved two Hide All, Guess One cards and original pixels ({approved=})")

        self.saved += 1
        if self.saved == 1:
            QTimer.singleShot(0, lambda: self.paste(self.preview))
        else:
            gui_hooks.add_cards_did_add_note.remove(self.note_added)
            QTimer.singleShot(0, aqt.mw.unloadProfileAndExit)

    def click_preview(self, label):
        self.js(f"""[...document.querySelectorAll("dialog[open] button")]
            .find(button => button.textContent === "{label}").click()""")

    def js(self, source, callback=lambda _: None):
        self.dialog.editor.web.evalWithCallback(source, callback)

    def wait_js(self, source, callback):
        deadline = time.monotonic() + 10

        def poll():
            self.js(source, received)

        def received(value):
            if value:
                callback(value)
            elif time.monotonic() < deadline:
                QTimer.singleShot(60, poll)
            else:
                self.js('document.querySelector("dialog [role=status]")?.textContent', failed)

        def failed(status):
            raise AssertionError(f"Timed out waiting for {source}. Preview status: {status}")

        poll()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, help="Parent directory for a fresh test profile")
    args = parser.parse_args()
    base = Path(tempfile.mkdtemp(prefix="anki-smart-test-", dir=args.work_dir))
    print(f"Isolated Anki data directory: {base}")
    os.environ.setdefault("XDG_CACHE_HOME", str(base / "cache"))
    os.environ.setdefault("XDG_CONFIG_HOME", str(base / "config"))
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        (base / "gldriver6").write_text("software\n", encoding="utf-8")

    addon = base / "addons21" / "anki_smart_occlusion"
    addon.mkdir(parents=True)
    for path in SOURCE.iterdir():
        if path.suffix in {".py", ".js"} or path.name in {
            "config.json", "config.md", "manifest.json", "LICENSE",
        }:
            shutil.copy2(path, addon / path.name)

    # Give the test a separate collection and bypass the first-run language picker.
    set_lang("en_US")
    pm = ProfileManager(base)
    pm.setupMeta()
    pm.create("Smart Occlusion Test")
    pm.load("Smart Occlusion Test")
    pm.meta.update(firstRun=False, defaultLang="en")
    pm.save()
    pm.db.close()
    aqt.AnkiApp.KEY += "-" + base.name

    app = aqt._run(argv=["anki", "-b", str(base), "-l", "en"], exec=False)
    assert app is not None
    smoke = DesktopSmoke()
    gui_hooks.profile_did_open.append(lambda: QTimer.singleShot(0, smoke.start))
    gui_hooks.add_cards_did_add_note.append(smoke.note_added)

    failed = False

    def fail(kind, error, stack):
        nonlocal failed
        failed = True
        traceback.print_exception(kind, error, stack)
        if aqt.mw.col is not None:
            aqt.mw.unloadProfileAndExit()
        else:
            app.exit(1)

    sys.excepthook = fail
    QTimer.singleShot(55_000, lambda: fail(TimeoutError, TimeoutError("Desktop test timed out"), None))
    code = app.exec()
    if failed:
        return 1
    if code == 0 and smoke.saved != 2:
        print("The test exited before both cards tests finished.", file=sys.stderr)
        return 1
    return code


if __name__ == "__main__":
    sys.exit(main())
