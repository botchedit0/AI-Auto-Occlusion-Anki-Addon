"""PDF and image workspace that saves native Image Occlusion notes."""
import html
import json
import re
import shutil
import subprocess
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from anki.stdmodels import StockNotetypeKind
from aqt import gui_hooks, mw
from aqt.qt import (
    QApplication, QBuffer, QButtonGroup, QCheckBox, QColor, QColorDialog, QComboBox, QDialog, QEvent,
    QFileDialog, QFrame, QHBoxLayout, QIcon, QImage, QInputDialog, QIODevice, QKeySequence, QLabel, QLineEdit,
    QListView, QListWidget, QListWidgetItem, QMenu, QPainter, QPlainTextEdit, QPen, QPixmap, QPoint,
    QPushButton, QRectF, QScrollArea, QSize, QSplitter, Qt, QTimer, QVBoxLayout, QWidget,
)
from aqt.utils import askUser, showInfo, showWarning, tooltip

from .card_extras import update_extras
from .ocr_engine import _recognize, _parse_and_clean_lines, _merge_lines_syntax_aware
from .smart_analysis import (analyze_page_queue, analyze_visual_cloze, configured_batch_pages,
                             configured_page_retries, multiple_choice_extras, words_from_tsv)
from .smart_edits import apply_edits
from .smart_inference import infer, validate_model
from .smart_provider import AnalysisRequest
from .smart_session import Cancellation, ProviderError, Store
from .smart_settings import settings, show_settings

NOTE_TYPE = "Smart Image Occlusion"
_workspace = None


WORKSPACE_STYLE = """
QDialog { background: #1b1120; }
QLabel, QCheckBox { color: #f8edf8; }
QLabel[role="title"] { font-size: 23px; font-weight: 700; }
QLabel[role="secondary"] { color: #decadf; }
QLabel[role="section"] { font-weight: 700; }
QLabel[role="analysis-done"] { color: #ffed36; font-size: 20px; font-weight: 800; }
QPushButton[role="analysis-link"] {
    background: transparent; color: #dbc3ee; border: 1px solid transparent;
    font-size: 11px; font-weight: 400; text-decoration: underline; padding: 3px 6px;
}
QPushButton[role="analysis-link"]:hover { color: #fff1fa; }
QPushButton[role="analysis-link"]:focus { border-color: #dbc3ee; }
QLineEdit, QPlainTextEdit, QComboBox, QListWidget, QScrollArea, QMenu {
    background: #26182c; color: #f8edf8; border: 1px solid #614466;
    border-radius: 7px;
}
QLineEdit, QComboBox { padding: 6px 9px; min-height: 22px; }
QComboBox QAbstractItemView {
    background: #26182c; color: #f8edf8; selection-background-color: #5c3d67;
    selection-color: #fff1fa;
}
QMenu::item { padding: 7px 22px; }
QMenu::item:selected, QListWidget::item:selected { background: #5c3d67; color: #fff1fa; }
QMenu::item:disabled { color: #a58ca8; }
QListWidget::item { padding: 4px; border-radius: 4px; }
QPushButton {
    background: #402c47; color: #f8edf8; border: 1px solid #87678e;
    border-radius: 7px; padding: 7px 12px; font-weight: 600;
}
QPushButton:hover { background: #5c3d67; }
QPushButton:checked { background: #5c3d67; border-color: #d6afff; }
QPushButton[role="primary"] { background: #d6afff; color: #2e153f; }
QPushButton[role="primary"]:hover { background: #e4caff; }
QPushButton[role="cancel"] { background: #ffaecb; color: #381325; }
QPushButton[role="cancel"]:hover { background: #ffd0e0; }
QPushButton[role="finish"] { background: #a1e5b9; color: #12371f; }
QPushButton[role="finish"]:hover { background: #c3f4d3; }
QPushButton:disabled, QPushButton[role]:disabled {
    background: #302137; color: #a58ca8; border-color: #49344f;
}
QLineEdit:focus, QComboBox:focus, QPushButton:focus, QListWidget:focus {
    border-color: #e4caff;
}
QSplitter::handle { background: #614466; width: 3px; }
"""

STUDY_GOALS = (
    ("USMLE Step 1", "I am studying for USMLE Step 1. Test mechanisms, pathway steps, and distinguishing findings. Keep clues visible and suggest a brief pearl for each relevant card."),
    ("USMLE Step 2 CK", "I am studying for USMLE Step 2 CK. Keep the clinical clues visible and test one diagnosis, next best test, or management decision per card."),
    ("Course exam", "I am studying for a course exam. Use the slide’s terminology and mask key concepts, definitions, and steps while leaving enough context to recall each answer."),
    ("Learn a new topic", "I am learning this topic for the first time. Test one essential idea per card and give short plain-language explanations."),
    ("Diagram labels", "I am learning this diagram. Hide structure labels while keeping the pointers and landmarks visible. Group repeated labels for one structure."),
)


def note_type(col):
    existing = col.models.by_name(NOTE_TYPE)
    if existing:
        col._backend.get_image_occlusion_fields(existing["id"])
        return existing
    model = json.loads(col._backend.get_stock_notetype_legacy(StockNotetypeKind.KIND_IMAGE_OCCLUSION))
    model["name"] = NOTE_TYPE
    col.models.add(model)
    return model


def image_bytes(image):
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("Could not encode the page image.")
    return bytes(buffer.data())


def pdf_pages(path):
    try:
        from PyQt6.QtPdf import QPdfDocument
    except ImportError:
        executable = shutil.which("pdftoppm")
        if not executable:
            raise ValueError("PDF rendering needs Qt PDF or pdftoppm on PATH. You can paste a screenshot instead.")
        with TemporaryDirectory() as folder:
            prefix = str(Path(folder) / "page")
            subprocess.run([executable, "-scale-to", "1600", "-png", path, prefix],
                           check=True, capture_output=True, timeout=300)
            images = [QImage(str(file)) for file in sorted(Path(folder).glob("page-*.png"),
                      key=lambda file: int(file.stem.split("-")[-1]))]
    else:
        document = QPdfDocument(None)
        if document.load(path) != QPdfDocument.Error.None_:
            raise ValueError("Could not open this PDF. Check whether it is damaged or password protected.")
        images = [document.render(index, document.pagePointSize(index).toSize().scaled(
            QSize(1600, 1600), Qt.AspectRatioMode.KeepAspectRatio))
            for index in range(document.pageCount())]
    if not images or any(image.isNull() for image in images):
        raise ValueError("The PDF did not render all pages.")
    return images


@dataclass(eq=False)
class Page:
    title: str
    image: QImage
    ocr: dict | None = None
    masks: list = field(default_factory=list)
    corrections: list = field(default_factory=list)
    pearls: list = field(default_factory=list)
    answers: list = field(default_factory=list)
    approved: set = field(default_factory=set)
    excluded: set = field(default_factory=set)
    saved: bool = False
    answer_only: bool = False
    ai_complete: bool = False
    order: tuple[int, ...] = ()
    undo_masks: list = field(default_factory=list)
    redo_masks: list = field(default_factory=list)


@dataclass(frozen=True)
class AnalysisResult:
    status: str
    report: str
    no_masks: int = 0
    retry_limit: int = 0
    finished: bool = False


def ocr_page(page, config, *, include_image=True):
    width, height = page.image.width(), page.image.height()
    png = image_bytes(page.image) if include_image or page.ocr is None else b""
    if page.ocr is None:
        page.ocr, _ = _recognize(png, (width, height), config)
    return AnalysisRequest(png if include_image else b"", width, height, words_from_tsv(page.ocr, width, height),
                           config.get("smart_instructions", ""))


def ocr_masks(page, request, config):
    size = request.width, request.height
    lines = _parse_and_clean_lines(page.ocr, size, config)
    regions = _merge_lines_syntax_aware(lines, float(config.get("vertical_merge_factor", .8)), size, config)
    return [
        dict(id=f"ocr-{index}", group=f"ocr-{index}", locked=False,
             box=[region["left"] / size[0], region["top"] / size[1],
                  region["width"] / size[0], region["height"] / size[1]])
        for index, region in enumerate(regions[:1000], 1)
    ]


def analyze(page, request, config, store, stop, instruction, masks):
    payload = dict(masks=masks, history=[], instruction=instruction)
    raw = infer(config.get("smart_provider", "chatgpt"), store, config.get("smart_account"),
                config.get("smart_model"), request, payload, stop)
    return apply_edits(raw, masks, request)


def page_groups(page):
    groups = {}
    for mask in page.masks:
        groups.setdefault(mask["group"], len(groups) + 1)
    return groups


def native_fields(page, config):
    groups = page_groups(page)
    locations = {}
    clozes = []
    counts = {}
    for mask in page.masks:
        if mask["id"] in page.excluded:
            continue
        card = groups[mask["group"]]
        positions = ":".join(f"{key}={value:.6f}" for key, value in
                             zip(("left", "top", "width", "height"), mask["box"]))
        color = mask.get("fill")
        if color and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = "rgb(" + ",".join(str(int(color[i:i+2], 16)) for i in (1, 3, 5)) + ")"
        else:
            color = None
        if not color and config.get("smart_group_colors", True):
            color = f"hsl({round(((card - 1) * 137.508 + 42) % 360)},85%,66%)"
        fill = f":fill={color}" if color else ""
        # In AI mode, other answer groups stay visible as part of the cue.
        hide_other_groups = "" if page.answer_only else ":oi=1"
        clozes.append(f"{{{{c{card}::image-occlusion:rect:{positions}{hide_other_groups}{fill}}}}}")
        locations[mask["id"]] = (card, counts.get(card, 0))
        counts[card] = counts.get(card, 0) + 1
    extras = []
    answer_start = len(page.corrections) + len(page.pearls)
    group_by_mask = {mask["id"]: mask["group"] for mask in page.masks}
    for index, note in enumerate(page.corrections + page.pearls + page.answers):
        if index not in page.approved:
            continue
        target = locations.get(note["mask_id"])
        if target is None and index >= answer_start:
            card = groups.get(group_by_mask.get(note["mask_id"]))
            if card in counts:
                target = (card, 0)
        if target is None:
            continue
        card, member = target
        if "correction" in note:
            text = "Correction: " + note["correction"] + " (Slide: " + note["original"] + ")"
        elif index < answer_start:
            text = "Study pearl: " + note["text"]
        else:
            text = note["text"]
        extras.append(dict(card=card, index=member, topic=note["topic"], text=text))
    return "<br>".join(clozes), update_extras("", extras, [])


def parse_page_tags(text):
    rules = []
    for line in text.splitlines():
        if not line.strip():
            continue
        ranges, separator, tags = line.partition(":")
        if not separator or not tags.strip():
            raise ValueError(f"Add tags after a colon on each page range line. Check “{line}”.")
        for span in ranges.split(","):
            match = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", span)
            if not match:
                raise ValueError(f"Invalid page range “{span.strip()}”.")
            first = int(match[1])
            last = int(match[2] or match[1])
            if not 1 <= first <= last:
                raise ValueError(f"Invalid page range “{span.strip()}”.")
            rules.append((first, last, tags.split()))
    return rules


class PagePreview(QLabel):
    def __init__(self, workspace):
        super().__init__()
        self.workspace = workspace
        self.drag = None
        self.selected_mask = None
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.tool = "select"
        self.zoom = 1.0
        self.translucent = False
        self.drag_recorded = False
        self.drag_positions = []

    def keyPressEvent(self, event):
        if self.workspace.manual_shortcut(event):
            event.accept()
        else:
            super().keyPressEvent(event)

    def mask_rect(self, mask):
        x, y, w, h = mask["box"]
        return QRectF(x * self.width(), y * self.height(), w * self.width(), h * self.height())

    def handle_rect(self, box):
        corner = box.bottomRight()
        return QRectF(corner.x() - 9, corner.y() - 9, 9, 9)

    def mousePressEvent(self, event):
        workspace = self.workspace
        page = workspace.current()
        if event.button() != Qt.MouseButton.LeftButton or not page or not workspace.can_edit_masks(page):
            return
        self.setFocus()
        self.drag_recorded = False
        self.drag_positions = []
        point = event.position()
        if workspace.reviewing and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            mask = next((mask for mask in reversed(page.masks) if self.mask_rect(mask).contains(point)), None)
            if mask is not None:
                workspace.toggle_selected_mask(mask)
            return
        if workspace.reviewing and self.tool == "select":
            selected = self.selected_mask
            if selected and self.handle_rect(self.mask_rect(selected)).contains(point):
                self.drag = (page, point, selected, self.mask_rect(selected), True)
                return
            for mask in reversed(page.masks):
                rect = self.mask_rect(mask)
                if rect.contains(point):
                    resizing = self.handle_rect(rect).contains(point)
                    self.drag = (page, point, mask, rect, resizing)
                    workspace.select_mask(mask)
                    if not resizing:
                        self.drag_positions = [(member, member["box"][:]) for member in page.masks
                                               if member["group"] == mask["group"]]
                        workspace.selected_masks.update(member["id"] for member, _ in self.drag_positions)
                        workspace.update_group_actions()
                        workspace.draw_preview(page)
                    return
            workspace.select_mask(None)
        self.drag = (page, point, None, QRectF(), False)

    def mouseMoveEvent(self, event):
        if self.drag and self.drag[2] is not None:
            self.update_mask(event.position())

    def update_mask(self, point):
        page, start, mask, original, resizing = self.drag
        if self.workspace.current() is not page or not self.workspace.can_edit_masks(page):
            return
        dx, dy = point.x() - start.x(), point.y() - start.y()
        if self.drag_positions:
            dx /= self.width()
            dy /= self.height()
            positions = [box for _, box in self.drag_positions]
            dx = min(1 - max(x+w for x, _, w, _ in positions), max(-min(box[0] for box in positions), dx))
            dy = min(1 - max(y+h for _, y, _, h in positions), max(-min(box[1] for box in positions), dy))
            if dx or dy or self.drag_recorded:
                if not self.drag_recorded:
                    self.workspace.record_mask_edit(page)
                    self.drag_recorded = True
                for member, (x, y, w, h) in self.drag_positions:
                    member["box"] = [x+dx, y+dy, w, h]
                self.workspace.draw_preview(page)
            return
        x, y, w, h = original.x(), original.y(), original.width(), original.height()
        if resizing:
            w = min(self.width() - x, max(min(5, self.width() - x), w + dx))
            h = min(self.height() - y, max(min(5, self.height() - y), h + dy))
        else:
            x = min(self.width() - w, max(0, x + dx))
            y = min(self.height() - h, max(0, y + dy))
        box = [x / self.width(), y / self.height(), w / self.width(), h / self.height()]
        if box == mask["box"]:
            return
        if not self.drag_recorded:
            self.workspace.record_mask_edit(page)
            self.drag_recorded = True
        mask["box"] = box
        self.workspace.draw_preview(page)

    def mouseReleaseEvent(self, event):
        if self.drag is None or event.button() != Qt.MouseButton.LeftButton:
            return
        page, start, mask, _, _ = self.drag
        if self.workspace.current() is page and self.workspace.can_edit_masks(page):
            if mask is not None:
                self.update_mask(event.position())
            else:
                box = QRectF(start, event.position()).normalized().intersected(QRectF(self.rect()))
                if box.width() >= 5 and box.height() >= 5:
                    self.workspace.add_mask([box.x() / self.width(), box.y() / self.height(),
                                             box.width() / self.width(), box.height() / self.height()])
        self.drag = None


class Workspace(QDialog):
    def __init__(self):
        super().__init__(mw)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.stop_at_results = False
        self.profile_closing = False
        self.col = mw.col
        self.pages = []
        self.review_queue = []
        self.selected_masks = set()
        self.document_number = 0
        self.analysis_report = ""
        self.analysis_view = None
        self.review_excluded = set()
        self.image_maximized = False
        self.restore_normal_window = False
        self.live_preview = False
        self.stop = None
        self.pending_thumbnails = set()
        self.pending_refresh = False
        self.setWindowTitle("Smart Image Occlusion")
        self.resize(1100, 740)
        self.setAcceptDrops(True)
        self.setStyleSheet(WORKSPACE_STYLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        self.controls = []

        header = QHBoxLayout()
        header.addWidget(self.label("Smart Image Occlusion", "title"), 1)
        self.source_button = source = self.control("Add material", None)
        source_menu = QMenu(source)
        for text, action in (("Open PDF…", self.load_pdf), ("Open image…", self.load_image),
                             ("Paste image", self.paste_image)):
            source_menu.addAction(text, action)
        source.setMenu(source_menu)
        header.addWidget(source)
        header.addWidget(self.control("Settings", self.open_settings))
        layout.addLayout(header)
        window_layout = layout
        self.page_scroll = QScrollArea()
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QFrame.Shape.NoFrame)
        page_body = QWidget()
        self.page_scroll.setWidget(page_body)
        window_layout.addWidget(self.page_scroll, 1)
        layout = QVBoxLayout(page_body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.mode = QButtonGroup(self)
        modes = QHBoxLayout()
        for index, text in enumerate(("User input", "Tesseract occlusion", "AI image occlusion")):
            button = self.control(text, None)
            button.setCheckable(True)
            self.mode.addButton(button, index)
            modes.addWidget(button)
        self.mode.button(2).setChecked(True)
        modes.addStretch()
        self.scope = QComboBox()
        self.scope.addItems(["Slide by slide", "Full PDF"])
        self.scope.setToolTip("Prepare the current page or every checked page.")
        modes.addWidget(self.labeled("Analysis scope", self.scope))
        self.mode_row = QWidget()
        self.mode_row.setLayout(modes)
        layout.addWidget(self.mode_row)

        prompt_row = QHBoxLayout()
        self.study_goal = QComboBox()
        self.study_goal.addItem("Custom prompt", "")
        for title, prompt in STUDY_GOALS:
            self.study_goal.addItem(title, prompt)
        self.prompt = QLineEdit(settings().get("smart_last_prompt") or
                                "Use my study preferences to make focused active-recall cards.")
        self.custom_prompt = self.prompt.text()
        self.prompt.setPlaceholderText("Study goal or instructions")
        self.prompt.setMaxLength(3000)
        self.study_goal.currentIndexChanged.connect(self.select_study_goal)
        self.prompt.textEdited.connect(self.edit_study_goal)
        prompt_row.addWidget(self.labeled("Study goal", self.study_goal))
        prompt_row.addWidget(self.labeled("Instructions", self.prompt), 1)
        self.prompt_row = QWidget()
        self.prompt_row.setLayout(prompt_row)
        layout.addWidget(self.prompt_row)

        self.deck_picker = QComboBox()
        current_deck = self.col.decks.current()["id"]
        for deck in self.col.decks.all_names_and_ids(include_filtered=False):
            self.deck_picker.addItem(deck.name, deck.id)
        self.deck_picker.setCurrentIndex(max(0, self.deck_picker.findData(current_deck)))
        self.deck_row = self.labeled("Send to deck", self.deck_picker)
        self.deck_row.hide()
        layout.addWidget(self.deck_row)
        self.tags_all = QLineEdit()
        self.tags_all.setPlaceholderText("Space-separated tags for every imported page")
        self.tags_ranges = QPlainTextEdit()
        self.tags_ranges.setPlaceholderText("One rule per line, e.g. 1-12, 18: neuro::brainstem")
        self.tags_ranges.setMaximumHeight(72)
        self.tags_panel = QWidget()
        tags_layout = QVBoxLayout(self.tags_panel)
        tags_layout.setContentsMargins(0, 0, 0, 0)
        tags_layout.addWidget(self.labeled("Tags for all imported cards", self.tags_all))
        tags_layout.addWidget(self.labeled("Tags by PDF page", self.tags_ranges))
        self.tag_deck_button = self.control("Tag existing notes in selected deck…", self.tag_destination_deck)
        tags_layout.addWidget(self.tag_deck_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.tags_panel.hide()
        layout.addWidget(self.tags_panel)

        navigation = QHBoxLayout()
        self.page_jump = QComboBox()
        self.page_jump.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.page_jump.setMinimumContentsLength(15)
        self.page_jump.currentIndexChanged.connect(lambda row: self.thumbnails.setCurrentRow(row))
        navigation.addWidget(self.labeled("Go to page", self.page_jump))
        self.page_count = self.label("", "secondary")
        navigation.addWidget(self.page_count, 1)
        page_actions = self.control("Page actions", None)
        page_menu = QMenu(page_actions)
        page_menu.addAction("Include all unsaved pages", lambda: self.check_pages(True))
        page_menu.addAction("Exclude all pages", lambda: self.check_pages(False))
        page_menu.addSeparator()
        self.split_action = page_menu.addAction("Split current page with AI…", self.split_page)
        self.reanalyze_action = page_menu.addAction("Reanalyze completed pages…", lambda: self.prepare(reanalyze=True))
        self.remove_action = page_menu.addAction("Remove current page from Final Review", self.remove_from_review)
        page_actions.setMenu(page_menu)
        navigation.addWidget(page_actions)
        layout.addLayout(navigation)

        self.thumbnails = QListWidget()
        self.thumbnails.setAccessibleName("Pages to include")
        self.thumbnails.setFlow(QListView.Flow.LeftToRight)
        self.thumbnails.setWrapping(False)
        self.thumbnails.setIconSize(QSize(112, 74))
        self.thumbnails.setMaximumHeight(115)
        self.thumbnails.currentRowChanged.connect(self.page_changed)
        self.thumbnails.itemChanged.connect(self.update_page_count)
        layout.addWidget(self.thumbnails)
        content = QSplitter(Qt.Orientation.Horizontal)
        self.preview = PagePreview(self)
        self.analysis_image_scroll = QScrollArea()
        self.analysis_image_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.analysis_image_scroll.setWidget(self.preview)
        self.image_area = QWidget()
        self.image_layout = QVBoxLayout(self.image_area)
        self.image_layout.setContentsMargins(0, 0, 0, 0)
        self.image_layout.addWidget(self.analysis_image_scroll)
        content.addWidget(self.image_area)
        sidebar = QVBoxLayout()
        sidebar.setContentsMargins(8, 0, 0, 0)
        self.manual_review = self.control("Manual review", self.toggle_manual_review)
        self.manual_review.setCheckable(True)
        sidebar.addWidget(self.manual_review)
        edit_actions = QHBoxLayout()
        self.maximize_image_button = self.control("Maximize image", self.toggle_maximized_image)
        self.maximize_image_button.setAutoDefault(False)
        self.done_edit_button = self.control("Done", self.finish_manual_review, "finish")
        self.done_edit_button.setAutoDefault(False)
        edit_actions.addWidget(self.maximize_image_button)
        edit_actions.addWidget(self.done_edit_button)
        self.manual_edit_controls = QWidget()
        self.manual_edit_controls.setLayout(edit_actions)
        sidebar.addWidget(self.manual_edit_controls)
        group_actions = QHBoxLayout()
        self.group_button = self.control("Group selected", lambda: self.regroup_masks(ungroup=False))
        self.ungroup_button = self.control("Ungroup selected", lambda: self.regroup_masks(ungroup=True))
        group_actions.addWidget(self.group_button)
        group_actions.addWidget(self.ungroup_button)
        self.color_button = self.control("Color (C)", self.change_mask_color)
        group_actions.addWidget(self.color_button)
        self.group_button.setText("Group (G)")
        self.ungroup_button.setText("Ungroup (U)")
        self.group_controls = QWidget()
        self.group_controls.setLayout(group_actions)
        sidebar.addWidget(self.group_controls)
        self.include_slide = QCheckBox("Include this slide in the deck")
        self.include_slide.toggled.connect(self.set_current_page_included)
        self.controls.append(self.include_slide)
        sidebar.addWidget(self.include_slide)
        sidebar.addWidget(self.label("Masks and Back Extra", "section"))
        self.checklist = QListWidget()
        self.checklist.setAccessibleName("Masks and Back Extra")
        self.checklist.setWordWrap(True)
        self.checklist.itemChanged.connect(self.selection_changed)
        self.checklist.currentItemChanged.connect(self.highlight_mask)
        sidebar.addWidget(self.checklist)
        review = QWidget()
        review.setLayout(sidebar)
        content.addWidget(review)
        content.setSizes([690, 340])
        layout.addWidget(content, 1)
        layout = window_layout

        actions = QHBoxLayout()
        self.cancel_button = QPushButton("Cancel work")
        self.cancel_button.setProperty("role", "cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_work)
        actions.addWidget(self.cancel_button)
        self.stop_here_button = QPushButton("Stop here")
        self.stop_here_button.setEnabled(False)
        self.stop_here_button.clicked.connect(self.stop_here)
        actions.addWidget(self.stop_here_button)
        self.background_button = QPushButton("Run in background")
        self.background_button.setVisible(False)
        self.background_button.clicked.connect(self.hide)
        actions.addWidget(self.background_button)
        actions.addStretch()
        self.prepare_button = self.control("Prepare masks", self.prepare)
        self.stage_button = self.control("Add selected pages to Final Review", self.stage_pages, "primary")
        self.review_button = self.control("Final Review (0)", self.toggle_review)
        self.finish_button = self.control("Ready/Finish", self.save_pages, "finish")
        self.finish_button.setAutoDefault(False)
        actions.addWidget(self.prepare_button)
        actions.addWidget(self.stage_button)
        actions.addWidget(self.review_button)
        actions.addWidget(self.finish_button)
        layout.addLayout(actions)
        self.status = self.label("Open or drop a PDF, or paste an image.", "secondary")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        analysis_row = QHBoxLayout()
        self.done_label = self.label("DONE!", "analysis-done")
        self.analysis_counts = self.label("", "secondary")
        self.report_button = self.control("Click here for analysis details", self.show_analysis_report, "analysis-link")
        self.report_button.setAutoDefault(False)
        for widget in (self.done_label, self.analysis_counts, self.report_button):
            widget.hide()
            analysis_row.addWidget(widget)
        analysis_row.addStretch()
        layout.addLayout(analysis_row)
        self.mode.idClicked.connect(self.update_actions)
        self.scope.currentIndexChanged.connect(self.update_actions)
        self.deck_picker.currentIndexChanged.connect(self.update_actions)
        self.update_page_count()

    def label(self, text, role=""):
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setProperty("role", role)
        return label

    def labeled(self, text, widget):
        label = self.label(text)
        label.setBuddy(widget)
        self.controls.append(widget)
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(label)
        row.addWidget(widget, 1)
        return container

    def control(self, text, action, role=""):
        button = QPushButton(text)
        button.setProperty("role", role)
        if action:
            button.clicked.connect(action)
        self.controls.append(button)
        return button

    def select_study_goal(self):
        self.prompt.setText(self.study_goal.currentData() or self.custom_prompt)

    def edit_study_goal(self, text):
        self.custom_prompt = text
        self.study_goal.setCurrentIndex(0)

    def page_changed(self, row):
        self.restore_image_size()
        self.manual_review.setChecked(False)
        self.preview.drag = None
        self.preview.selected_mask = None
        self.preview.zoom = 1.0
        self.selected_masks.clear()
        self.page_jump.blockSignals(True)
        self.page_jump.setCurrentIndex(row)
        self.page_jump.blockSignals(False)
        item = self.thumbnails.currentItem()
        if item:
            self.thumbnails.scrollToItem(item)
        self.refresh()
        self.update_actions()

    @property
    def reviewing(self):
        return self.analysis_view is not None

    def is_selectable(self, page):
        return not page.saved and (self.reviewing or page not in self.review_queue)

    def is_included(self, row):
        return self.thumbnails.item(row).checkState() == Qt.CheckState.Checked

    def check_pages(self, included):
        for row, page in enumerate(self.pages):
            if self.is_selectable(page):
                self.thumbnails.item(row).setCheckState(
                    Qt.CheckState.Checked if included else Qt.CheckState.Unchecked)

    def ready_pages(self):
        return [page for page in self.selected_pages()
                if any(mask["id"] not in page.excluded for mask in page.masks)]

    def update_page_count(self, *_):
        count = len(self.selected_pages())
        self.page_count.setText(f"{count} of {len(self.pages)} pages selected" if self.pages else "No pages loaded")
        self.update_actions()

    def update_actions(self, *_):
        reviewing = self.reviewing
        for widget in (self.source_button, self.mode_row, self.prompt_row, self.prepare_button, self.stage_button):
            widget.setVisible(not reviewing)
        self.deck_row.setVisible(reviewing and not self.image_maximized)
        self.tags_panel.setVisible(reviewing and not self.image_maximized)
        self.tag_deck_button.setEnabled(reviewing and not self.stop and self.deck_picker.currentData() is not None)
        manual = reviewing and self.manual_review.isChecked()
        self.group_controls.setVisible(manual)
        self.manual_edit_controls.setVisible(manual)
        self.maximize_image_button.setText("Restore image" if self.image_maximized else "Maximize image")
        self.update_group_actions()
        self.finish_button.setVisible(reviewing)
        self.manual_review.setVisible(reviewing)
        self.include_slide.setVisible(reviewing)
        self.report_button.setVisible(bool(self.analysis_report))
        self.report_button.setEnabled(bool(self.analysis_report) and not self.stop)
        ready = not self.stop and bool(self.ready_pages())
        self.stage_button.setEnabled(not reviewing and ready)
        self.finish_button.setEnabled(reviewing and ready and self.deck_picker.currentData() is not None)
        queued = sum(not page.saved for page in self.review_queue)
        self.review_button.setText("Back to Analysis" if reviewing else f"Final Review ({queued})")
        self.review_button.setEnabled(not self.stop and (reviewing or queued > 0))
        page = self.current()
        review_editable = reviewing and page is not None and not page.saved and not self.stop
        self.manual_review.setEnabled(review_editable)
        self.include_slide.setEnabled(review_editable)
        self.include_slide.blockSignals(True)
        self.include_slide.setChecked(bool(review_editable and self.is_included(self.thumbnails.currentRow())))
        self.include_slide.blockSignals(False)
        editable = not reviewing and page is not None and self.is_selectable(page) and not self.stop
        self.prepare_button.setText(("Draw masks", "Run OCR", "Analyze with AI")[self.mode.checkedId()])
        self.prepare_button.setEnabled(bool(editable or (not reviewing and not self.stop
                                                        and self.scope.currentIndex() and self.selected_pages())))
        self.page_jump.setEnabled(bool(self.pages) and (not self.stop or self.live_preview))
        self.reanalyze_action.setVisible(not reviewing)
        self.reanalyze_action.setEnabled(self.mode.checkedId() == 2 and self.prepare_button.isEnabled())
        self.split_action.setVisible(not reviewing)
        self.split_action.setEnabled(bool(editable))
        self.remove_action.setVisible(reviewing)
        self.remove_action.setEnabled(reviewing and page is not None and not page.saved and not self.stop)

    def stage_pages(self, *, pages=None):
        if pages is None:
            pages = self.ready_pages()
        self.review_queue.extend(pages)
        self.review_queue.sort(key=lambda page: page.order)
        staged = set(pages)
        self.thumbnails.blockSignals(True)
        for row, page in enumerate(self.pages):
            if page in staged:
                item = self.thumbnails.item(row)
                item.setCheckState(Qt.CheckState.Unchecked)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                item.setText(f"{page.title} · Queued")
        self.thumbnails.blockSignals(False)
        self.status.setText(f"Added {len(pages)} page(s) to Final Review. Open Final Review to send them to a deck.")
        self.refresh()
        self.update_page_count()

    def toggle_review(self):
        if self.stop:
            return
        if self.reviewing:
            self.review_excluded = {page for row, page in enumerate(self.pages) if not self.is_included(row)}
            pages, row, included = self.analysis_view
            self.analysis_view = None
            self.set_final_review_scroll(False)
            self.populate(pages, row, included=included)
            self.status.setText("Continue analyzing or add more pages to Final Review.")
        else:
            self.analysis_view = (self.pages, self.thumbnails.currentRow(),
                                  set(self.selected_pages()))
            self.set_final_review_scroll(True)
            self.populate(self.review_queue.copy(), included=set(self.review_queue) - self.review_excluded)
            self.status.setText("Review the checked pages and choose a destination deck before clicking Ready/Finish.")

    def set_final_review_scroll(self, reviewing):
        if reviewing:
            self.analysis_image_scroll.takeWidget()
            self.analysis_image_scroll.hide()
            self.image_layout.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
            self.preview.show()
        else:
            self.image_layout.removeWidget(self.preview)
            self.analysis_image_scroll.setWidget(self.preview)
            self.analysis_image_scroll.show()
        self.page_scroll.verticalScrollBar().setValue(0)
        self.page_scroll.horizontalScrollBar().setValue(0)

    def remove_from_review(self):
        page = self.current()
        if not self.reviewing or page is None or page.saved or self.stop:
            return
        self.review_queue.remove(page)
        self.review_excluded.discard(page)
        remaining = [item for item in self.pages if item is not page]
        included = set(self.selected_pages()) - {page}
        row = min(self.thumbnails.currentRow(), len(remaining) - 1)
        self.populate(remaining, row, included=included)
        self.status.setText(f"Removed {page.title} from Final Review.")

    def open_settings(self):
        show_settings(self, lambda _: None)
        self.refresh()

    @property
    def widget(self):
        return self

    def current(self):
        row = self.thumbnails.currentRow()
        return self.pages[row] if 0 <= row < len(self.pages) else None

    def populate(self, pages, row=0, *, included=None):
        self.pending_thumbnails.clear()
        self.pending_refresh = False
        self.thumbnails.blockSignals(True)
        self.page_jump.blockSignals(True)
        self.thumbnails.clear()
        self.page_jump.clear()
        self.pages = pages
        for page in pages:
            suffix = " · Sent" if page.saved else " · Queued" if not self.is_selectable(page) else ""
            if not suffix and page.ai_complete:
                suffix = " · Analyzed" if page.masks else " · No masks"
            item = QListWidgetItem(self.page_thumbnail(page), page.title + suffix)
            selected = self.is_selectable(page) and (included is None or page in included)
            item.setCheckState(Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked)
            if not self.is_selectable(page):
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            self.thumbnails.addItem(item)
            self.page_jump.addItem(page.title)
        self.thumbnails.blockSignals(False)
        self.page_jump.blockSignals(False)
        self.thumbnails.setCurrentRow(row)
        self.page_changed(self.thumbnails.currentRow())
        self.update_page_count()

    def dragEnterEvent(self, event):
        if not self.reviewing and not self.stop and any(url.isLocalFile() and url.toLocalFile().lower().endswith(".pdf")
               for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        if self.reviewing or self.stop:
            return
        for url in event.mimeData().urls():
            if url.isLocalFile() and url.toLocalFile().lower().endswith(".pdf"):
                self.render_pdf(url.toLocalFile())
                event.acceptProposedAction()
                break

    def load_pdf(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF", "", "PDF files (*.pdf)")
        if path:
            self.render_pdf(path)

    def render_pdf(self, path):
        self.work(lambda _: pdf_pages(path),
                  self.load_document_images,
                  "Rendering PDF pages…")

    def load_document_images(self, images, *, single_image=False):
        self.clear_analysis_summary()
        self.document_number += 1
        self.populate([Page("Image" if single_image else f"Page {index}", image,
                            order=(self.document_number, index))
                       for index, image in enumerate(images, 1)])

    def load_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open image", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.use_image(QImage(path))

    def paste_image(self):
        self.use_image(QApplication.clipboard().image())

    def use_image(self, image):
        if image.isNull():
            showWarning("No readable image was found.", parent=self)
            return
        self.load_document_images([image], single_image=True)

    def set_current_page_included(self, checked):
        item = self.thumbnails.currentItem()
        if item and self.reviewing:
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)

    def can_edit_masks(self, page):
        active = self.manual_review.isChecked() if self.reviewing else self.mode.checkedId() == 0
        return active and not self.stop and self.is_selectable(page)

    def toggle_manual_review(self):
        if not self.manual_review.isChecked():
            self.finish_manual_review()
            return
        self.preview.drag = None
        self.selected_masks.clear()
        self.update_actions()
        page = self.current()
        if page:
            self.draw_preview(page)
        if self.manual_review.isChecked():
            self.preview.tool = "select"
            self.preview.setFocus()
            self.status.setText("Shift-click to select boxes. G groups, U ungroups, C changes color. "
                                "Press ? for shortcuts.")

    def toggle_maximized_image(self):
        if self.image_maximized:
            self.restore_image_size()
        else:
            self.image_maximized = True
            self.restore_normal_window = not (self.isMaximized() or self.isFullScreen())
            if self.restore_normal_window:
                self.showMaximized()
        self.update_actions()
        page = self.current()
        if page:
            self.draw_preview(page)
        top = self.preview.mapTo(self.page_scroll.widget(), QPoint(0, 0)).y()
        self.page_scroll.verticalScrollBar().setValue(top)
        self.preview.setFocus()

    def restore_image_size(self):
        if self.image_maximized:
            self.image_maximized = False
            if self.restore_normal_window:
                self.showNormal()
            self.restore_normal_window = False

    def finish_manual_review(self):
        self.restore_image_size()
        self.manual_review.setChecked(False)
        self.preview.drag = None
        self.preview.selected_mask = None
        self.preview.zoom = 1.0
        self.selected_masks.clear()
        self.refresh()
        self.update_actions()
        self.status.setText("Manual edits kept in Final Review.")

    def toggle_selected_mask(self, mask):
        key = mask["id"]
        if key in self.selected_masks:
            self.selected_masks.remove(key)
        else:
            self.selected_masks.add(key)
        self.update_group_actions()
        self.draw_preview(self.current())

    def update_group_actions(self):
        page = self.current()
        selected = [mask for mask in page.masks if mask["id"] in self.selected_masks] if page else []
        enabled = bool(page and self.reviewing and self.can_edit_masks(page))
        self.color_button.setEnabled(enabled and bool(selected))
        self.group_button.setEnabled(enabled and len({mask["group"] for mask in selected}) > 1)
        self.ungroup_button.setEnabled(enabled and any(
            sum(other["group"] == mask["group"] for other in page.masks) > 1 for mask in selected))

    def record_mask_edit(self, page):
        page.undo_masks.append((deepcopy(page.masks), page.excluded.copy()))
        page.redo_masks.clear()

    def finish_mask_edit(self):
        self.refresh()
        self.update_actions()
        self.preview.setFocus()

    def mask_history(self, *, redo):
        page = self.current()
        source, target = (page.redo_masks, page.undo_masks) if redo else (page.undo_masks, page.redo_masks)
        if source:
            target.append((page.masks, page.excluded))
            page.masks, page.excluded = source.pop()
            self.preview.selected_mask = None
            self.finish_mask_edit()

    def regroup_masks(self, *, ungroup):
        page = self.current()
        if not page or not self.reviewing or not self.can_edit_masks(page):
            return
        selected = [mask for mask in page.masks if mask["id"] in self.selected_masks]
        if ungroup and self.ungroup_button.isEnabled():
            self.record_mask_edit(page)
            groups = {mask["group"] for mask in selected}
            for mask in page.masks:
                if mask["group"] in groups:
                    mask["group"] = "manual-" + uuid4().hex
        elif not ungroup and self.group_button.isEnabled():
            self.record_mask_edit(page)
            group = "manual-" + uuid4().hex
            for mask in selected:
                mask["group"] = group
        else:
            return
        self.finish_mask_edit()

    def change_mask_color(self):
        page = self.current()
        if not page or not self.color_button.isEnabled():
            return
        selected = [mask for mask in page.masks if mask["id"] in self.selected_masks]
        color = QColorDialog.getColor(QColor(selected[0].get("fill", "#ffd14b")), self, "Mask color")
        if color.isValid():
            self.record_mask_edit(page)
            for mask in selected:
                mask["fill"] = color.name()
            self.thumbnails.currentItem().setIcon(self.page_thumbnail(page))
            self.finish_mask_edit()
        else:
            self.preview.setFocus()

    def align_selected_masks(self, page, key):
        boxes = [mask["box"] for mask in page.masks if mask["id"] in self.selected_masks]
        if len(boxes) < 2:
            return
        axis = 0 if key in "lhr" else 1
        start = min(box[axis] for box in boxes)
        end = max(box[axis] + box[axis+2] for box in boxes)
        self.record_mask_edit(page)
        for box in boxes:
            size = box[axis+2]
            if key in "lt":
                box[axis] = start
            elif key in "rb":
                box[axis] = end - size
            else:
                box[axis] = (start + end - size) / 2
        self.finish_mask_edit()

    def manual_shortcut(self, event):
        page = self.current()
        if not self.reviewing or not page or not self.can_edit_masks(page):
            return False
        key = event.text().lower()
        if event.matches(QKeySequence.StandardKey.Undo):
            self.mask_history(redo=False)
        elif event.matches(QKeySequence.StandardKey.Redo) or (
                event.key() == Qt.Key.Key_Y and event.modifiers() == Qt.KeyboardModifier.ControlModifier):
            self.mask_history(redo=True)
        elif key == "?" and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            showInfo("Shift-click adds or removes a box from the selection.<br>"
                     "S Select · R Rectangle · A Select all · G Group · U Ungroup<br>"
                     "C Color · D Duplicate · Delete or Backspace Remove · L Translucency<br>"
                     "[ / ] Zoom · F Reset zoom · Undo and Redo use your system shortcuts.<br>"
                     "Align with Shift+L/H/R horizontally or Shift+T/V/B vertically.", parent=self)
        elif event.modifiers() == Qt.KeyboardModifier.ShiftModifier and key in ("l", "h", "r", "t", "v", "b"):
            self.align_selected_masks(page, key)
        elif event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return False
        elif key in ("g", "u"):
            self.regroup_masks(ungroup=key == "u")
        elif key == "c":
            self.change_mask_color()
        elif key in ("s", "r"):
            self.preview.tool = "select" if key == "s" else "rectangle"
            self.status.setText("Select or move boxes." if key == "s" else "Drag to draw a new rectangle.")
        elif key == "a":
            self.selected_masks = {mask["id"] for mask in page.masks if mask["id"] not in page.excluded}
            self.update_group_actions()
            self.draw_preview(page)
        elif key == "l":
            self.preview.translucent = not self.preview.translucent
            self.draw_preview(page)
        elif key in ("[", "]", "f"):
            multiplier = 1.25 if key == "]" else .8
            self.preview.zoom = 1.0 if key == "f" else min(3, max(.4, self.preview.zoom * multiplier))
            self.draw_preview(page)
        elif key == "d" or event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            selected = [mask for mask in page.masks if mask["id"] in self.selected_masks
                        and mask["id"] not in page.excluded]
            if selected:
                self.record_mask_edit(page)
                if key == "d":
                    copies = {}
                    for mask in selected:
                        group = copies.setdefault(mask["group"], "manual-" + uuid4().hex)
                        x, y, w, h = mask["box"]
                        page.masks.append(dict(mask, id="manual-" + uuid4().hex, group=group,
                                               box=[min(1 - w, x + .02), min(1 - h, y + .02), w, h]))
                    self.selected_masks = {mask["id"] for mask in page.masks[-len(selected):]}
                else:
                    page.excluded.update(mask["id"] for mask in selected)
                    self.selected_masks.clear()
                self.preview.selected_mask = None
                self.finish_mask_edit()
        else:
            return False
        return True

    def select_mask(self, mask):
        self.selected_masks = {mask["id"]} if mask else set()
        self.update_group_actions()
        self.preview.selected_mask = mask
        for index in range(self.checklist.count()):
            item = self.checklist.item(index)
            data = item.data(Qt.ItemDataRole.UserRole)
            if mask is not None and data[0] == "mask" and data[1] == mask["id"]:
                self.checklist.setCurrentItem(item)
                break
        else:
            self.checklist.setCurrentRow(-1)
        self.draw_preview(self.current())

    def highlight_mask(self, item, _previous):
        page = self.current()
        if not page:
            return
        kind, key = item.data(Qt.ItemDataRole.UserRole) if item else (None, None)
        self.preview.selected_mask = next((mask for mask in page.masks
                                          if kind == "mask" and mask["id"] == key), None)
        if self.manual_review.isChecked():
            self.draw_preview(page)

    def add_mask(self, box):
        page = self.current()
        if not page or not self.can_edit_masks(page):
            return
        used = {value for mask in page.masks for value in (mask["id"], mask["group"])}
        self.mask_serial = getattr(self, "mask_serial", 0)
        while True:
            self.mask_serial += 1
            key = f"manual-{self.mask_serial}"
            if key not in used:
                break
        self.record_mask_edit(page)
        page.masks.append(dict(id=key, group=key, locked=False, box=box))
        self.refresh()
        if self.reviewing:
            self.select_mask(page.masks[-1])
        self.update_actions()

    def page_thumbnail(self, page):
        if page.ai_complete:
            return QIcon(self.render_preview(page, self.thumbnails.iconSize(), show_numbers=False))
        return QIcon(QPixmap.fromImage(page.image.scaled(
            self.thumbnails.iconSize(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation)))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.flush_previews()

    def flush_previews(self):
        if not self.pending_thumbnails and not self.pending_refresh:
            return
        if not self.isVisible() or not self.isActiveWindow() or self.profile_closing:
            return
        if self.pending_thumbnails:
            blocked = self.thumbnails.blockSignals(True)
            try:
                for row in sorted(self.pending_thumbnails):
                    page = self.pages[row]
                    item = self.thumbnails.item(row)
                    item.setIcon(self.page_thumbnail(page))
                    item.setText(f"{page.title} · Analyzed" if page.masks else f"{page.title} · No masks")
                self.pending_thumbnails.clear()
            finally:
                self.thumbnails.blockSignals(blocked)
        if self.pending_refresh:
            self.pending_refresh = False
            self.refresh()

    def draw_preview(self, page):
        if self.reviewing:
            width = 650
            if self.image_maximized and self.screen():
                width = max(width, self.screen().availableGeometry().width() - 390)
            width = max(1, round(width * self.preview.zoom))
            height = max(1, round(width * page.image.height() / page.image.width()))
            size = QSize(width, height)
        else:
            size = QSize(650, 660)
        pixmap = self.render_preview(page, size)
        self.preview.setPixmap(pixmap)
        self.preview.setFixedSize(pixmap.size())
        self.image_area.setMinimumSize(pixmap.size() if self.reviewing else QSize(0, 0))

    def render_preview(self, page, size, *, show_numbers=True):
        pixmap = QPixmap.fromImage(page.image.scaled(
            size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        if not page.masks:
            return pixmap
        painter = QPainter(pixmap)
        groups = page_groups(page)
        group_colors = settings().get("smart_group_colors", True)
        for mask in page.masks:
            number = groups[mask["group"]]
            hue = round(((number - 1) * 137.508 + 42) % 360)
            color = QColor.fromHsl(hue, 215, 170, 80 if mask["id"] in page.excluded else 200)
            if not group_colors:
                color = QColor(255, 209, 75, color.alpha())
            if mask.get("fill"):
                color = QColor(mask["fill"])
                color.setAlpha(80 if mask["id"] in page.excluded else 200)
            if show_numbers and self.reviewing and self.preview.translucent:
                color.setAlpha(min(color.alpha(), 55))
            x, y, w, h = mask["box"]
            rect = QRectF(x * pixmap.width(), y * pixmap.height(), w * pixmap.width(), h * pixmap.height())
            painter.fillRect(rect, color)
            painter.setPen(QPen(QColor("#24152b")))
            painter.drawRect(rect)
            if show_numbers:
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(number))
                if self.manual_review.isChecked() and mask["id"] in self.selected_masks:
                    painter.setPen(QPen(QColor("#ffffff"), 2))
                    painter.drawRect(rect)
        selected = self.preview.selected_mask
        if show_numbers and selected and self.reviewing and self.manual_review.isChecked():
            x, y, w, h = selected["box"]
            outline = QRectF(x * pixmap.width(), y * pixmap.height(), w * pixmap.width(), h * pixmap.height())
            painter.setPen(QPen(QColor("#ffffff"), 2))
            painter.drawRect(outline)
            painter.fillRect(self.preview.handle_rect(outline), QColor("#1b1120"))
            painter.drawRect(self.preview.handle_rect(outline))
        painter.end()
        return pixmap

    def refresh(self, *_):
        self.checklist.clear()
        page = self.current()
        if not page:
            self.preview.clear()
            self.preview.setFixedSize(0, 0)
            self.image_area.setMinimumSize(0, 0)
            return
        self.draw_preview(page)
        groups = page_groups(page)
        counts = {}
        for mask in page.masks:
            card = groups[mask["group"]]
            counts[card] = counts.get(card, 0) + 1
            self.add_choice(f"Card {card} · Box {counts[card]}", ("mask", mask["id"]),
                            mask["id"] not in page.excluded, not self.is_selectable(page))
        for index, note in enumerate(page.corrections + page.pearls + page.answers):
            text = note.get("correction") or note["text"]
            self.add_choice(note["topic"] + " · " + text, ("extra", index), index in page.approved, not self.is_selectable(page))

    def add_choice(self, text, data, checked, saved):
        item = QListWidgetItem(text)
        item.setData(Qt.ItemDataRole.UserRole, data)
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        if saved:
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
        self.checklist.addItem(item)

    def selection_changed(self, item):
        page = self.current()
        kind, key = item.data(Qt.ItemDataRole.UserRole)
        checked = item.checkState() == Qt.CheckState.Checked
        target = page.excluded if kind == "mask" else page.approved
        if checked == (kind == "extra"):
            target.add(key)
        else:
            target.discard(key)
        self.draw_preview(page)
        self.update_actions()

    def selected_pages(self):
        return [page for index, page in enumerate(self.pages) if self.is_selectable(page) and self.is_included(index)]

    def prepare(self, *, reanalyze=False):
        current = self.current()
        pages = self.selected_pages() if self.scope.currentIndex() else [current] if current and self.is_selectable(current) else []
        if not pages:
            self.status.setText("Choose a page to prepare.")
            return
        if self.mode.checkedId() == 0:
            self.status.setText("Drag over the page to draw a mask. Uncheck a mask to omit it.")
            return
        config = settings()
        ai = self.mode.checkedId() == 2
        if ai and self.scope.currentIndex() and not reanalyze:
            remaining = [page for page in pages if not page.ai_complete]
            if not remaining:
                self.status.setText("All selected pages have been analyzed. Use Page actions to reanalyze them.")
                return
            pages = remaining
        full_pdf_ai = ai and bool(self.scope.currentIndex())
        custom_batch = configured_batch_pages(config)
        retries = configured_page_retries(config)
        deferred = 0
        if full_pdf_ai and custom_batch:
            deferred = max(0, len(pages) - custom_batch)
            pages = pages[:custom_batch]
        store = Store(mw.pm.base)
        provider = config.get("smart_provider", "chatgpt")
        instruction = self.prompt.text().strip() or "Create focused recall cards for this material."

        def progress(message):
            def update():
                if not self.profile_closing:
                    self.status.setText(message)
            mw.taskman.run_on_main(update)

        def run_ocr(stop):
            prepared, failures = [], []
            for index, page in enumerate(pages, 1):
                if stop.is_set():
                    break
                progress(f"Reading {page.title} with OCR · {index} of {len(pages)}")
                try:
                    request = ocr_page(page, config, include_image=False)
                    if not ai and not page.masks:
                        page.masks = ocr_masks(page, request, config)
                        page.answer_only = False
                except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
                    failures.append(f"{page.title}: {error}")
                else:
                    prepared.append((page, request))
            return prepared, failures

        def show_completed(page, result):
            nonlocal follow_page, following
            if self.profile_closing:
                return
            page.masks = result["masks"]
            page.undo_masks.clear()
            page.redo_masks.clear()
            page.answer_only = True
            page.corrections, page.pearls = result["corrections"], result["pearls"]
            page.answers = multiple_choice_extras(result)
            page.excluded.clear()
            page.approved = {i for i, note in enumerate(page.corrections + page.pearls + page.answers)
                             if i >= len(page.corrections) + len(page.pearls)
                             or config.get("smart_auto_corrections" if "correction" in note else "smart_auto_pearls")}
            page.ai_complete = True
            row = page_rows[page]
            self.pending_thumbnails.add(row)
            active = self.isVisible() and self.isActiveWindow()
            if active and following and self.current() is follow_page:
                follow_page = page
                if self.current() is not page:
                    self.thumbnails.setCurrentRow(row)
                else:
                    self.pending_refresh = True
            else:
                following = False
                if self.current() is page:
                    self.pending_refresh = True
            self.flush_previews()

        page_rows = {page: row for row, page in enumerate(self.pages)}
        follow_page = None
        following = True

        def run_ai(stop, requests, failures):
            validate_model(provider, store, config.get("smart_account"), config.get("smart_model"))
            outline = "\n".join(f"{page.title}: " + " ".join(word.text for word in request.words[:12])
                                for page, request in requests)[:700]
            request_by_page = dict(requests)
            ordinal = {page: index for index, (page, _) in enumerate(requests, 1)}
            skipped, recovered, recovered_empty = [], [], []
            exhausted = {}
            completed = empty = 0
            interruption = ""

            def analyze_one(page):
                request = request_by_page[page]
                request = AnalysisRequest(image_bytes(page.image), request.width, request.height,
                                          request.words, request.instructions)
                return analyze_visual_cloze(page.title, request, config, store, stop,
                                            instruction, outline, model_checked=True)

            def on_attempt(page, retry):
                if retry:
                    progress(f"Retrying {page.title} · retry {retry} of {retries} "
                             f"· {len(skipped)} skipped on first pass")
                else:
                    progress(f"Analyzing {page.title} · {ordinal[page]} of {len(requests)}")

            for page, retry, result, error in analyze_page_queue(
                    request_by_page, analyze_one, stop, on_attempt, retries=retries):
                if error is not None:
                    if isinstance(error, ProviderError) and not error.retry_inference:
                        interruption = f"Stopped at {page.title}. {error} Run Full PDF again to resume."
                        break
                    if not retry:
                        skipped.append(page)
                    if retry == retries:
                        exhausted[page] = str(error)
                    continue
                mw.taskman.run_on_main(lambda page=page, result=result: show_completed(page, result))
                completed += 1
                empty += not result["masks"]
                if retry:
                    (recovered if result["masks"] else recovered_empty).append(page)
            pending = [page for page in skipped
                       if page not in recovered and page not in recovered_empty and page not in exhausted]
            summary = (f"Analyzed {completed} of {len(pages)} pages. "
                       f"First-pass skips: {len(skipped)}. Recovered with masks: {len(recovered)}. "
                       f"Retry limit reached: {len(exhausted)}. No masks: {empty}.")
            if stop.is_set():
                summary = "Analysis cancelled. " + summary
            if interruption:
                summary += " " + interruption
            if deferred:
                summary += f" {deferred} more selected pages remain for later runs."

            def report_section(label, slides):
                titles = ", ".join(page.title for page in sorted(slides, key=lambda page: page.order))
                return f"<b>{label} ({len(slides)})</b><br>{html.escape(titles or 'None')}"

            sections = [
                report_section("Skipped on first pass", skipped),
                report_section("Recovered and available for Final Review", recovered),
                report_section("Recovered with no masks", recovered_empty),
                "<b>Reached retry limit (" + str(len(exhausted)) + ")</b><br>" + ("<br>".join(
                    f"{html.escape(page.title)} · {html.escape(exhausted[page])}"
                    for page in sorted(exhausted, key=lambda page: page.order)
                ) or "None"),
                report_section("Skipped and still pending", pending),
            ]
            if failures:
                sections.append(f"<b>OCR failures ({len(failures)})</b><br>"
                                + "<br>".join(html.escape(failure) for failure in failures))
            report = "<p>" + "</p><p>".join([html.escape(summary), *sections]) + "</p>"
            finished = not stop.is_set() and not interruption and not deferred
            status = f"Analyzed {completed} of {len(pages)} pages." if finished else summary
            return AnalysisResult(status, report, empty, len(exhausted), finished)

        def after_ai(result):
            self.analysis_report = result.report
            self.status.setText(result.status)
            self.done_label.setVisible(result.finished)
            self.analysis_counts.setText(f"No masks: {result.no_masks}  ·  Retry limit reached: {result.retry_limit}")
            self.analysis_counts.setVisible(result.finished)

        if ai:
            provider_message = ("Allow ChatGPT to analyze the selected images with their OCR and study instructions? "
                                "OpenAI may use credits if enabled in ChatGPT Settings → Usage."
                                if provider == "chatgpt" else "Build answer-only masks with your local Ollama model?")
            replace = " This replaces the existing draft masks on each analyzed page." if any(
                page.masks for page in pages) else ""
            batch = f" This run leaves {deferred} selected page(s) for later." if deferred else ""
            if not askUser(f"Analyze {len(pages)} page(s)? {provider_message}{replace}{batch} "
                           f"Retries per failed page: {retries}.", parent=self, defaultno=True):
                return
            follow_page = self.current()
            self.clear_analysis_summary()

            def analyze_batch(stop):
                requests, failures = run_ocr(stop)
                if stop.is_set() or not requests:
                    run_state = "Analysis cancelled." if stop.is_set() else "OCR could not prepare any selected pages."
                    report = "<p>" + html.escape(run_state) + "</p>" + "<br>".join(
                        html.escape(failure) for failure in failures)
                    return AnalysisResult(run_state, report)
                return run_ai(stop, requests, failures)

            self.work(analyze_batch, after_ai, "Running local OCR before AI analysis…",
                      live_preview=True, stop_at_review=lambda: self.review_completed_pages(ai_only=True))
        else:
            def after_ocr(result):
                requests, failures = result
                message = f"OCR finished on {len(requests)} pages."
                if failures:
                    message += f" First error on {failures[0]}"
                self.status.setText(message)

            self.work(run_ocr, after_ocr, "Running local OCR…", stop_at_review=self.review_completed_pages)

    def clear_analysis_summary(self):
        self.analysis_report = ""
        self.done_label.hide()
        self.analysis_counts.hide()
        self.report_button.hide()

    def show_analysis_report(self):
        if self.analysis_report:
            showInfo(self.analysis_report, parent=self, title="Analysis details")

    def split_page(self):
        page = self.current()
        if not page or not self.is_selectable(page) or self.reviewing:
            return
        if page.masks and not askUser("Replace this page’s current draft with separate slide previews?",
                                     parent=self, defaultno=True):
            return
        config = settings()
        if config.get("smart_provider", "chatgpt") == "chatgpt" and not askUser(
            "Send this page and its OCR to ChatGPT to detect individual slide boundaries? "
            "OpenAI may use credits if enabled in ChatGPT Settings → Usage.", parent=self, defaultno=True
        ):
            return
        store = Store(mw.pm.base)
        row = self.thumbnails.currentRow()
        included = [p in self.selected_pages() for p in self.pages]

        def run(stop):
            request = ocr_page(page, config)
            result = analyze(page, request, config, store, stop,
                             "This is page segmentation. Find separate printed slides or note sections "
                             "using visual borders, whitespace, layout and OCR headers. ADD one rectangle per "
                             "complete section, including its title and body. Use normalized box geometry "
                             "instead of word IDs. Return no explanation or educational entries. If there is "
                             "only one section, return no operations.", [])
            crops = sorted((mask["box"] for mask in result["masks"]), key=lambda box: (round(box[1], 1), box[0]))
            if len(crops) < 2:
                raise ValueError("The AI did not find multiple sections on this page.")
            return [Page(f"{page.title} · Slide {i}", page.image.copy(
                round(x * request.width), round(y * request.height),
                round(w * request.width), round(h * request.height)), order=(*page.order, i))
                for i, (x, y, w, h) in enumerate(crops, 1)]

        def finish(sections):
            self.populate(self.pages[:row] + sections + self.pages[row + 1:], row)
            for index, include in enumerate(included[:row] + [included[row]] * len(sections) + included[row + 1:]):
                self.thumbnails.item(index).setCheckState(Qt.CheckState.Checked if include else Qt.CheckState.Unchecked)

        self.work(run, finish, "Finding slide boundaries…")

    def work(self, task, finish, message, *, live_preview=False, stop_at_review=None):
        if self.stop:
            return
        stop = self.stop = Cancellation()
        self.live_preview = live_preview
        self.stop_at_results = False
        for control in [*self.controls, self.checklist, self.thumbnails]:
            control.setEnabled(False)
        if live_preview:
            self.thumbnails.blockSignals(True)
            for row in range(self.thumbnails.count()):
                item = self.thumbnails.item(row)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            self.thumbnails.blockSignals(False)
            self.thumbnails.setEnabled(True)
            self.page_jump.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.stop_here_button.setEnabled(stop_at_review is not None)
        self.background_button.setVisible(stop_at_review is not None)
        self.status.setText(message)

        def done(future):
            if self.profile_closing:
                return
            self.stop = None
            self.live_preview = False
            if live_preview:
                self.thumbnails.blockSignals(True)
                for row, page in enumerate(self.pages):
                    if self.is_selectable(page):
                        item = self.thumbnails.item(row)
                        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                self.thumbnails.blockSignals(False)
            self.cancel_button.setEnabled(False)
            self.stop_here_button.setEnabled(False)
            self.background_button.hide()
            for control in [*self.controls, self.checklist, self.thumbnails]:
                control.setEnabled(True)
            try:
                result = future.result()
                self.status.setText("Work cancelled." if stop.is_set() else "Review the pages and save the ones you want.")
                if live_preview or not stop.is_set():
                    finish(result)
            except Exception as error:
                self.status.setText("Work cancelled." if stop.is_set() else str(error))
            if self.stop_at_results and stop_at_review is not None:
                stop_at_review()
            elif stop_at_review is not None and not stop.is_set() and not self.isActiveWindow():
                tooltip(html.escape(self.status.text()) + "<br>Open Smart Image Occlusion for results.",
                        parent=mw, period=7000)
            self.pending_refresh = True
            self.flush_previews()
            self.update_actions()

        mw.taskman.run_in_background(lambda: task(stop), done, uses_collection=False)

    def stop_here(self):
        if self.stop and self.stop_here_button.isEnabled():
            self.stop_at_results = True
            self.stop_here_button.setEnabled(False)
            self.cancel_button.setEnabled(False)
            self.status.setText("Stopping and keeping completed slides…")
            self.stop.set()

    def review_completed_pages(self, *, ai_only=False):
        pages = [page for page in self.ready_pages() if not ai_only or page.ai_complete]
        if pages:
            self.stage_pages(pages=pages)
        if any(not page.saved for page in self.review_queue):
            self.toggle_review()
            self.status.setText("Stopped here. Review the completed slides before sending them to the deck.")
        else:
            self.status.setText("Stopped here. No completed slides with included masks are ready for Final Review.")

    def cancel_work(self):
        if self.stop:
            self.stop_here_button.setEnabled(False)
            self.stop.set()

    def shutdown_for_profile(self):
        self.profile_closing = True
        if self.stop:
            self.stop.set()
        # Profile shutdown must bypass the window's hide and draft prompts.
        QDialog.reject(self)

    def closeEvent(self, event):
        if self.stop:
            # Ignoring the close event preserves the modeless dialog and its drafts.
            event.ignore()
            if self.background_button.isVisible():
                self.hide()
            return
        super().closeEvent(event)

    def reject(self):
        if self.stop:
            if self.background_button.isVisible():
                self.hide()
            return
        if self.confirm_discard():
            super().reject()

    def confirm_discard(self):
        source = self.analysis_view[0] if self.reviewing else self.pages
        remaining = sum(bool(page.masks) and not page.saved for page in set(source + self.review_queue))
        return not remaining or askUser(
            f"Discard unsaved occlusions on {remaining} page(s) and close?",
            parent=self, defaultno=True,
        )

    def tag_destination_deck(self):
        if self.stop or not self.reviewing or mw.col is not self.col:
            return
        deck = self.col.decks.get(self.deck_picker.currentData(), default=False)
        if not deck:
            return
        tags, accepted = QInputDialog.getText(self, "Tag existing deck notes", "Tags separated by spaces")
        if not accepted or not tags.strip():
            return
        ids = self.col.decks.cids(deck["id"], children=False)
        if not ids:
            self.status.setText("This deck has no existing cards to tag.")
            return
        note_ids = sorted({self.col.get_card(card_id).nid for card_id in ids})
        if not askUser(f"Add these tags to {len(note_ids)} existing notes in {deck['name']}?",
                       parent=self, defaultno=True):
            return
        try:
            self.col.tags.bulk_add(note_ids, " ".join(tags.split()))
        except Exception as error:
            showWarning(f"Could not tag existing notes. {error}", parent=self)
        else:
            mw.reset()
            self.status.setText(f"Applied tags to {len(note_ids)} existing notes in {deck['name']}.")

    def save_pages(self):
        if mw.col is not self.col:
            showWarning("Reopen this workspace in the current profile.", parent=self)
            return
        if self.stop or not self.reviewing:
            return
        pages = self.ready_pages()
        if not pages:
            self.status.setText("Check at least one page with an included mask in Final Review.")
            return
        try:
            config = settings()
            all_tags = self.tags_all.text().split()
            range_tags = parse_page_tags(self.tags_ranges.toPlainText())
            model = note_type(self.col)
            indices = self.col._backend.get_image_occlusion_fields(model["id"])
            deck = self.col.decks.get(self.deck_picker.currentData(), default=False)
            if not deck:
                raise ValueError("Choose an existing destination deck.")
        except Exception as error:
            showWarning(f"Could not start saving. Your drafts are still open. {error}", parent=self)
            return
        count = card_count = 0
        stop = self.stop = Cancellation()
        for control in [*self.controls, self.checklist, self.thumbnails]:
            control.setEnabled(False)
        self.cancel_button.setEnabled(True)

        def finish(message, success=False):
            self.stop = None
            self.cancel_button.setEnabled(False)
            for control in [*self.controls, self.checklist, self.thumbnails]:
                control.setEnabled(True)
            self.status.setText(message)
            self.refresh()
            self.update_page_count()
            if count:
                mw.reset()
            if success and self.confirm_discard():
                self.col.decks.set_current(deck["id"])
                mw.moveToState("overview")
                super(Workspace, self).accept()
                tooltip(html.escape(message), parent=mw)
                if card_count and not self.col.sched.counts()[0] and askUser(
                        "This deck’s new-card limit leaves no new cards available now. "
                        "Increase today’s limit by the number of cards just imported?",
                        parent=mw, defaultno=True):
                    self.col.sched.extend_limits(card_count, 0)
                    mw.moveToState("overview")

        def save_next():
            nonlocal count, card_count
            if self.profile_closing:
                return
            if stop.is_set():
                finish(f"Stopped after saving {count} of {len(pages)} notes. Remaining drafts are still open.")
                return
            page = pages[count]
            try:
                if mw.col is not self.col:
                    raise ValueError("The Anki profile changed.")
                masks, extra = native_fields(page, config)
                note = self.col.new_note(model)
                filename = self.col.media.write_data("smart-occlusion.png", image_bytes(page.image))
                note.fields[indices.image] = f'<img src="{html.escape(filename, quote=True)}">'
                note.fields[indices.occlusions] = masks
                note.fields[indices.header] = html.escape(page.title)
                note.fields[indices.back_extra] = extra
                page_number = page.order[1]
                tags = all_tags + [tag for first, last, values in range_tags
                                   if first <= page_number <= last for tag in values]
                note.tags = list(dict.fromkeys(tags))
                self.col.add_note(note, deck["id"])
                page.saved = True
                count += 1
                item = self.thumbnails.item(self.pages.index(page))
                item.setCheckState(Qt.CheckState.Unchecked)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                item.setText(f"{page.title} · Sent")
                cards = list(note.card_ids())
                if not cards:
                    raise ValueError("Anki saved the note but generated no cards.")
                if set(self.col.decks.for_card_ids(cards)) != {deck["id"]}:
                    self.col.set_deck(cards, deck["id"])
                card_count += len(cards)
            except Exception as error:
                finish(f"Saved {count} of {len(pages)} notes. Error on {page.title}: {error}")
                return
            if count == len(pages):
                finish(f"Saved {count} Image Occlusion notes with {card_count} cards to {deck['name']}.", success=True)
            else:
                self.status.setText(f"Saving notes… {count} of {len(pages)} saved")
                QTimer.singleShot(0, save_next)

        self.status.setText(f"Saving {len(pages)} notes…")
        QTimer.singleShot(0, save_next)


def open_workspace(editor=None):
    global _workspace
    if _workspace is None:
        try:
            note_type(mw.col)
            _workspace = Workspace()
            _workspace.finished.connect(clear_workspace)
        except Exception as error:
            showWarning(str(error))
            return
    if _workspace.isMinimized():
        _workspace.showNormal()
    else:
        _workspace.show()
    _workspace.raise_()
    _workspace.activateWindow()


def clear_workspace(_result):
    global _workspace
    _workspace = None


def close_profile_workspace():
    if _workspace is not None:
        _workspace.shutdown_for_profile()


gui_hooks.profile_will_close.append(close_profile_workspace)
