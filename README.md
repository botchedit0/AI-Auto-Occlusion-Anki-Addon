# Anki Smart Occlusion

Create editable occlusions in Anki’s native Image Occlusion editor (25.09+).
The original one-click OCR tool and the Smart Occlusion prototype are both available.

This fork was coded with AI assistance. Smart Occlusion is designed to use AI
to help medical students turn lecture screenshots into study cards by selecting
what to hide and grouping related masks. The current prototype demonstrates
this workflow with a local mock provider.

![Anki Version](https://img.shields.io/badge/anki-25.09+-green)
![License](https://img.shields.io/badge/license-AGPL--3.0-orange)

**Inspired by** [logseq-anki-sync](https://github.com/debanjandhar12/logseq-anki-sync)

## Features

- One-click text detection via magic wand button in the IO toolbar
- Changeable **Merge Factor** input right next to the magic wand (scroll wheel or type to adjust line-grouping tolerance on the fly)
- Keyboard shortcut: `Ctrl+Shift+X`
- Skips existing occlusions (collision detection)
- Merges multi-line labels (configurable & dynamically adjustable)
- Works with 100+ Tesseract languages
- Zero Python dependencies (no Pillow, no pytesseract, no pip downloads)

## Installation

### Prerequisites: Tesseract OCR

**Linux:**
```bash
sudo apt-get install tesseract-ocr
```

**macOS:**
```bash
brew install tesseract
```

**Windows:** Download from [GitHub releases](https://github.com/UB-Mannheim/tesseract/wiki), add `C:\Program Files\Tesseract-OCR` to PATH.

**Additional languages:** Install via package manager (e.g. `sudo apt-get install tesseract-ocr-spa`) or download `.traineddata` files from [tessdata](https://github.com/tesseract-ocr/tessdata) into Tesseract's tessdata directory.

### Install Addon

**Original OCR-only release:** Tools > Add-ons > Get Add-ons > code `1414192727`

**Manual:** Copy this folder to your Anki addons directory:
- Windows: `%APPDATA%\Anki2\addons21\`
- macOS: `~/Library/Application Support/Anki2/addons21/`
- Linux: `~/.local/share/Anki2/addons21/`

Restart Anki. The addon is ready to use immediately with zero setup.

## Usage

1. Open **Add** cards, select Image Occlusion note type
2. Load your image
3. Click the magic wand button or press `Ctrl+Shift+X`
4. Wait 2-10 seconds for OCR processing
5. Adjust the generated occlusion boxes as needed
6. Click **Add** to create your cards

## Smart Occlusion prototype

1. In Anki’s native Image Occlusion editor, paste or load a screenshot and click **Smart Occlusion** beside the OCR controls.
2. Review the proposed masks. Uncheck any concept you want to skip and explicitly approve each correction you want to include.
3. Click **Apply to editor**. Review and edit the native shapes, then use Anki’s **Add** to create a new note. For an existing note, **Apply to editor** updates it through Anki’s normal field autosave. Use Anki’s ungroup action to adjust individual shapes in a group.

The prototype uses a local mock provider and requires neither an account nor an API key. It masks candidate OCR words and groups repeated instances. To preview a demo correction, use an image containing the deliberately false sample line **Insulin raises blood glucose**. Approved corrections and selected explanations go into the note’s **Back Extra** field. The source image stays intact.

Use the settings button beside Smart Occlusion to see provider, authentication, and model status and to save custom instructions for future providers. The mock is deterministic and only supplies sample medical feedback for the fixture above. ChatGPT, Gemini, Ollama, and standard OpenAI API integrations are outside this prototype.

Run the provider and OCR tests with `python -m unittest discover -s tests -v`. See the [architecture review](docs/architecture.md) and [official Sign in with ChatGPT investigation](docs/chatgpt-sign-in.md).

## Configuration

**Tools > Add-ons > Anki Smart Occlusion > Config**

```json
{
    "tesseract_lang": "eng",
    "min_confidence": 48,
    "min_width": 4,
    "min_height": 4,
    "min_area_percent": 0.0001,
    "vertical_merge_factor": 0.8,
    "box_padding": 4,
    "button_shortcut": "Ctrl+Shift+X"
}
```

| Option | Default | Description |
|--------|---------|-------------|
| `tesseract_lang` | `"eng"` | Language code. Use `"eng+fra"` for multiple |
| `tesseract_cmd` | `""` | Path to tesseract binary. Auto-detects if empty |
| `min_confidence` | `48` | OCR confidence threshold (0-100). Lower = more detections |
| `min_width` | `4` | Minimum box width in pixels |
| `min_height` | `4` | Minimum box height in pixels |
| `min_area_percent` | `0.0001` | Minimum box area as fraction of image |
| `vertical_merge_factor` | `0.8` | Max vertical gap as multiple of line height. `0` to disable |
| `box_padding` | `4` | Symmetric padding in pixels around detected text boxes |
| `button_shortcut` | `"Ctrl+Shift+X"` | Keyboard shortcut (modifiers + key) |

See [config.md](config.md) for detailed examples.

## How It Works

1. User clicks button, JS captures the image as base64
2. Image sent to Python via `pycmd()`
3. Tesseract runs PSM 12 (sparse text detection)
4. Words are grouped by line, filtered by confidence/size/text-length
5. Vertically close lines are merged (e.g. multi-line labels)
6. Collision check against existing canvas shapes
7. Results sent back to JS, which creates `Rectangle` shapes on the canvas

## Troubleshooting

**"TesseractNotFoundError":** Tesseract isn't installed or not on PATH. Run `tesseract --version` to verify. On macOS with Homebrew, set `tesseract_cmd` in config (e.g. `"/opt/homebrew/bin/tesseract"`).

**"No text detected":** Lower `min_confidence` (try 35) and `min_area_percent` (try 0.00005). Ensure image has clear, readable text.

**"OCR timeout":** Image too large. Reduce to ~1920px width.

**Poor accuracy:** Adjust `min_confidence` up (fewer false positives) or down (catch more text).

## Architecture

```
__init__.py             # Addon entry point
addon.py                # Hook registration
editor_integration.py   # JS injection via editor_mask_editor_did_load_image hook
js_builder.py           # Generates injected JavaScript (button, OCR flow, canvas interaction)
message_handler.py      # pycmd() message routing (JS <-> Python)
ocr_engine.py           # Native Tesseract runner (PSM 12, line grouping, merging)
```

## Credits

- BEST8OY created the original add-on. [Auto Image Occlusion](https://github.com/BEST8OY/Auto-Image-Occlusion-Anki-Addon)
- [logseq-anki-sync](https://github.com/debanjandhar12/logseq-anki-sync) - Original auto-detection concept
- [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) - Text detection engine
- Magic wand icon: [Material Design Icons](https://materialdesignicons.com/) (mdiAutoFix)

## License

GNU AGPL v3+ (same as Anki)
