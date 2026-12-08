"""Run word-level OCR and validate provider results in the background."""

import base64
import binascii

from .ocr_engine import _recognize
from .smart_provider import AnalysisRequest, PROVIDERS, Word, validate_response


MAX_PNG_BYTES = 16 * 1024 * 1024
MAX_MESSAGE_LENGTH = (MAX_PNG_BYTES + 2) // 3 * 4 + 1024


def analyze_image(payload, config):
    data_url = payload.get("imageData")
    prefix = "data:image/png;base64,"
    if not isinstance(data_url, str) or not data_url.startswith(prefix):
        raise ValueError("Smart Occlusion requires a PNG screenshot.")
    encoded = data_url[len(prefix):]
    if len(encoded) > (MAX_PNG_BYTES + 2) // 3 * 4:
        raise ValueError("The screenshot is too large for Smart Occlusion.")
    try:
        png = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Could not decode the screenshot.") from exc
    if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > MAX_PNG_BYTES:
        raise ValueError("Invalid PNG screenshot or screenshot too large.")

    provider = config.get("smart_provider", "mock")
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise ValueError("The selected Smart Occlusion provider is unavailable.")
    instructions = config.get("smart_instructions", "")
    if not isinstance(instructions, str) or len(instructions) > 4000:
        raise ValueError("Smart Occlusion instructions must be at most 4,000 characters.")
    tsv_data, (width, height) = _recognize(png, None, config)
    words = words_from_tsv(tsv_data, width, height)
    if not words:
        raise ValueError("Tesseract found no words in this screenshot.")
    request = AnalysisRequest(png, width, height, words, instructions)
    result = validate_response(PROVIDERS[provider]().analyze(request), words)
    return dict(result, width=width, height=height)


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
