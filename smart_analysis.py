"""Run word-level OCR and validate provider results in the background."""

import base64
import struct

from .ocr_engine import _recognize
from .smart_provider import AnalysisRequest, Word
from .smart_edits import apply_edits
from .smart_inference import infer
from .smart_session import ProviderError


MAX_PNG_BYTES = 16 * 1024 * 1024
MAX_MESSAGE_LENGTH = (MAX_PNG_BYTES + 2) // 3 * 4 + 1_000_000


def analyze_image(payload, config, store=None, cancelled=None):
    data_url = payload.get("imageData") if isinstance(payload, dict) else None
    prefix = "data:image/png;base64,"
    if not isinstance(data_url, str) or not data_url.startswith(prefix):
        raise ValueError("Smart Occlusion requires a PNG screenshot.")
    encoded = data_url[len(prefix):]
    if len(encoded) > (MAX_PNG_BYTES + 2) // 3 * 4:
        raise ValueError("The screenshot is too large for Smart Occlusion.")
    try:
        png = base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise ValueError("Could not decode the screenshot.") from exc
    if (not 24 <= len(png) <= MAX_PNG_BYTES
            or png[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"):
        raise ValueError("Invalid PNG screenshot or screenshot too large.")

    width, height = struct.unpack(">II", png[16:24])
    if not width or not height or width * height > 32_000_000:
        raise ValueError("Unsupported screenshot dimensions.")

    provider = config.get("smart_provider", "chatgpt")
    if provider not in ("chatgpt", "ollama"):
        raise ValueError("The selected Smart Occlusion provider is unavailable.")
    if not isinstance(payload.get("instruction"), str) or not 0 < len(payload["instruction"]) <= 4000:
        raise ValueError("Enter an instruction of up to 4,000 characters.")
    if not isinstance(payload.get("masks"), list) or len(payload["masks"]) > 1000:
        raise ValueError("Invalid native mask state.")
    if not isinstance(payload.get("history"), list) or len(payload["history"]) > 24:
        raise ValueError("Invalid image conversation.")
    instructions = config.get("smart_instructions", "")
    if not isinstance(instructions, str) or len(instructions) > 4000:
        raise ValueError("Smart Occlusion instructions must be at most 4,000 characters.")
    tsv_data, _ = _recognize(png, (width, height), config)
    words = words_from_tsv(tsv_data, width, height)
    request = AnalysisRequest(png, width, height, words, instructions)
    raw = infer(provider, store, config.get("smart_account"), config.get("smart_model"),
                request, payload, cancelled)
    result = apply_edits(raw, payload["masks"], request)
    return dict(result, width=width, height=height)


# The workspace builds a new cloze draft from OCR coordinates. Starting with
# no masks prevents OCR regions from surviving an empty edit response.
VISUAL_CLOZE = """Build a new visual cloze draft using ADD_MASK operations.
First identify a visible cue and its answer. Cover only the smallest answer
span that makes the recall question useful. Preserve question stems, lead-ins,
headings, labels that serve as cues, arrows, and surrounding context.
For 'Main energy carrier: ATP', mask only ATP. For 'Capital of France? Paris',
mask only Paris. In a diagram, mask the answer label but keep the pointer and
structure visible. For a table, preserve the headers and enough of the row to
identify what the answer cell tests. Use answer-only word IDs when OCR found
the answer. Avoid selecting a whole OCR line that contains both cue and answer.
Group repeated copies that would give away the same answer, but test unrelated
answers separately. Use the layout, whitespace, and headers to distinguish
sections. Skip material with no clear cue-answer pair. Return no masks if
nothing on this page makes a useful visual cloze."""


DEFAULT_AI_PAGE_RETRIES = 5
MAX_AI_PAGE_RETRIES = 10
MAX_BATCH_PAGES = 1000


def configured_page_retries(config):
    count = config.get("smart_page_retries", DEFAULT_AI_PAGE_RETRIES)
    if type(count) is int and 0 <= count <= MAX_AI_PAGE_RETRIES:
        return count
    return DEFAULT_AI_PAGE_RETRIES


def configured_batch_pages(config):
    size = config.get("smart_batch_pages", 0)
    return size if type(size) is int and 0 <= size <= MAX_BATCH_PAGES else 0


DEFAULT_MCQ_MASKS = 7
MCQ_REGIONS = ("choices", "printed answer", "explanation")


def multiple_choice_instruction(mask):
    hidden = [name for index, name in enumerate(MCQ_REGIONS) if mask & (1 << index)]
    visible = [name for name in MCQ_REGIONS if name not in hidden]
    return f"""For multiple-choice questions, these settings override the general visual cloze rules.
Always keep the entire vignette and question stem visible.
Cover when present: {", ".join(hidden) or "nothing"}.
Keep visible: {", ".join(visible) or "no answer regions"}.
If choices are covered, use ONE tight rectangle around the complete choice list, including letters.
Use a normalized rectangle if choices span lines. If choices appear in separate columns and one
box would hide the stem or unrelated text, use a box per column in the same group.
Treat the standalone answer key and explanation as separate regions. If an answer is highlighted
within the choice list and choices should stay visible, keep their text readable. Never mask the
stem to cover an answer area. Group the requested regions for each question into one card, using
a unique group ID starting with mcq-. If no requested area exists, create no card for that question.
For every MCQ card, use UPDATE_BACK_EXTRA linked to one of its masks. Include the correct option
and concise reasoning from the vignette. If the source gives no answer, identify yours as
AI-inferred. If there is insufficient evidence, state the uncertainty instead of guessing.
Never mask the option text when the choices are set to remain visible."""


def multiple_choice_extras(result):
    """Select answer explanations linked to the question's own mask group."""
    groups = {mask["id"]: mask["group"] for mask in result["masks"]}
    return [note for note in result["extra"] if groups.get(note["mask_id"], "").startswith("mcq-")]


def analyze_page_queue(pages, analyze, cancelled, on_attempt, *, retries=DEFAULT_AI_PAGE_RETRIES):
    """Run the first pass before retrying pending pages in rounds."""
    pending = list(pages)
    for retry in range(retries + 1):
        if not pending or cancelled.is_set():
            return
        if retry and cancelled.wait(min(2 ** (retry - 1), 16)):
            return
        next_round = []
        for page in pending:
            if cancelled.is_set():
                return
            on_attempt(page, retry)
            try:
                result = analyze(page)
            except (ValueError, OSError) as error:
                if cancelled.is_set():
                    return
                yield page, retry, None, error
                if isinstance(error, ProviderError) and not error.retry_inference:
                    return
                next_round.append(page)
            else:
                if cancelled.is_set():
                    return
                yield page, retry, result, None
        pending = next_round


def analyze_visual_cloze(title, request, config, store, cancelled, goal, outline, *, model_checked=False):
    mask = config.get("smart_mcq_masks", DEFAULT_MCQ_MASKS)
    if type(mask) is not int or not 0 <= mask <= DEFAULT_MCQ_MASKS:
        mask = DEFAULT_MCQ_MASKS
    instruction = (
        f"{VISUAL_CLOZE}\n{multiple_choice_instruction(mask)}\nPage: {title}\nStudy goal: {goal}\n"
        f"Other PDF headings are background only:\n{outline}"
    )
    payload = dict(masks=[], history=[], instruction=instruction)
    raw = infer(config.get("smart_provider", "chatgpt"), store, config.get("smart_account"),
                config.get("smart_model"), request, payload, cancelled, model_checked=model_checked)
    return apply_edits(raw, [], request)


def words_from_tsv(data, width, height):
    words = []
    for i, text in enumerate(data["text"]):
        if data["level"][i] != 5 or data["conf"][i] < 0 or not text.strip():
            continue
        left, top, w, h = (data[key][i] for key in ("left", "top", "width", "height"))
        right, bottom = min(width, left + w), min(height, top + h)
        left, top = max(0, left), max(0, top)
        if right > left and bottom > top:
            line = tuple(data[key][i] for key in ("block_num", "par_num", "line_num"))
            words.append(Word(i, text.strip(), line, left, top, right - left, bottom - top))
    return tuple(words)
