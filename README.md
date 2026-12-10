# Anki Smart Occlusion

This is a fork of Auto Image Occlusion, originally created by BEST8OY. [Original add-on](https://github.com/BEST8OY/Auto-Image-Occlusion-Anki-Addon)

Create editable occlusions in Anki’s native Image Occlusion editor (25.09+).
The original one-click OCR tool is available alongside conversational Smart Occlusion.
This fork was developed with AI assistance. On the development branch, Smart Occlusion
can send a screenshot and OCR geometry to a ChatGPT plan or a local Ollama vision model,
then stage native mask edits for review.

![Anki Version](https://img.shields.io/badge/anki-25.09+-green)
![License](https://img.shields.io/badge/license-AGPL--3.0-orange)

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

### Install Smart Occlusion from GitHub

1. On the [Releases page](https://github.com/botchedit0/AI-Auto-Occlusion-Anki-Addon/releases), open the Smart Occlusion pre-release and download `smart-occlusion.ankiaddon` under **Assets**. The automatically generated source archives are for developers.
2. In desktop Anki 25.09 or newer, choose **Tools → Add-ons → Install from file**, then select `smart-occlusion.ankiaddon`.
3. Restart Anki. Open **Tools → Smart Image Occlusion** for PDFs, or open **Add → Image Occlusion** for a single image.

If the Releases page has no `.ankiaddon` asset yet, see [how to build the installer](docs/chatgpt-sign-in.md#build-the-installer).
Tesseract is required for OCR and the current AI workflow. For AI, set up your own ChatGPT sign-in or select a vision model in local Ollama. ChatGPT analysis sends selected page images, OCR text, and instructions to OpenAI after you approve the run. See the [privacy and sign-in details](docs/chatgpt-sign-in.md).

If you already test Smart Occlusion using the development launcher, test the release package in a separate clean profile to avoid loading both copies. The original author's OCR-only AnkiWeb add-on uses code `1414192727`.

## Usage

1. Open **Add** cards, select Image Occlusion note type
2. Load your image
3. Click the magic wand button or press `Ctrl+Shift+X`
4. Wait 2-10 seconds for OCR processing
5. Adjust the generated occlusion boxes as needed
6. Click **Add** to create your cards

## Smart Occlusion on Windows

For the first run, follow the [isolated Windows launcher and live acceptance checks](docs/local-testing.md).
The regular profile and AnkiWeb are outside the test workflow.

1. Paste a screenshot in **Add → Image Occlusion**. Open **Smart Occlusion → Settings → Continue with ChatGPT**.
2. Authorize plan use, select a discovered vision model, and save. Manage this app’s credit permission under **ChatGPT Settings → Usage**. Each analysis and follow-up asks for approval before sending.
3. Enter a study instruction and click **Analyze Image**. Ask a follow-up with **Modify Existing Masks**. You can drag or resize preview rectangles and undo a proposal before applying.
4. Check desired corrections and pearls, then **Accept Changes → Ready/Finish**. Use the regular native controls to adjust shapes, add tags and save. Identical answers can share a card. Existing non-rectangular shapes and rotated groups appear as protected context. AI-generated regions are rectangles.
5. For local inference select **Local Ollama** in settings and discover installed vision models at the default loopback address.

The latest applied batch can be undone in the current image session before further manual mask changes. Editing starts from the current native rectangles and preserves existing group ordinals where available. Removing or combining a saved group prompts for confirmation. On existing notes Anki can autosave approved edits. Use the isolated collection until the [live checks](docs/local-testing.md) pass on your machine.

[Authentication and usage details](docs/chatgpt-sign-in.md)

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

- [logseq-anki-sync](https://github.com/debanjandhar12/logseq-anki-sync) - Original auto-detection concept
- [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) - Text detection engine
- Magic wand icon: [Material Design Icons](https://materialdesignicons.com/) (mdiAutoFix)

## License

GNU AGPL v3+ (same as Anki)

### Card-specific corrections and Step 1 pearls

In Smart Occlusion, each box shows its native card number. Boxes grouped into one card share that number. Each suggested correction, pearl or explanation shows its target card and recall topic before approval. Approved entries appear on the matching card back. Ordinary Back Extra text and explanations saved by older versions remain shared, because they have no recorded target.

Smart Occlusion follows the target mask when you regroup or remove it through the panel. Undo restores the prior Back Extra along with the prior masks. To verify a slide, create two card groups, approve a different pearl for each, and preview both answers in Browse.

### Isolated profile on Intel macOS

Quit Anki with **Command-Q**. From this checkout, run
`./scripts/Start-IsolatedAnki.command` in Terminal. The launcher uses your
installed Anki and Tesseract and opens a dedicated local Anki base with the
add-on already staged. Complete Anki's first-run prompts, leave AnkiWeb sync
disconnected, and open **Add → Image Occlusion → Smart Occlusion**.

The launcher reuses the isolated collection, account session, and settings when
you reopen it. Run `./scripts/Start-IsolatedAnki.command --fresh` for a separate
temporary collection. Terminal prints the active data folder. For a custom app
location, run `ANKI_APP="/path/to/Anki.app" ./scripts/Start-IsolatedAnki.command`.


### Smart Image Occlusion workspace

Open **Tools → Smart Image Occlusion** or use the button in Anki’s **Add**
editor. The workspace creates the **Smart Image Occlusion** note type using
Anki’s native Image Occlusion template. **Settings** opens the shared provider,
study preferences, colors, and Back Extra settings.

- **User input** lets you draw rectangles by dragging on the preview.
- **Tesseract occlusion** prepares masks from local OCR.
- **AI image occlusion** reads the pages with local OCR, then asks before sending
  the selected images and OCR context to your provider. It builds answer-only
  masks while leaving the cues visible. Pages without a useful cue and answer
  stay empty.

Use **Add material** to open a PDF or image or paste from the clipboard. You can
also drop a PDF into the workspace. PDF rendering uses Qt PDF when
available and falls back to an existing `pdftoppm` on PATH. Choose **Slide by
slide** to prepare the current page or **Full PDF** to OCR and prepare all
checked pages. The **Study goal** dropdown fills in editable instructions. Full
PDF refinement processes pages individually with a brief OCR outline for
context. Use **Page actions → Split current page with AI** on a handout page to
replace it with independently editable slide previews.

Scroll the thumbnail strip horizontally or use **Go to page**. Uncheck pages to
exclude them and uncheck masks or explanations in the page checklist to omit
them. **Add selected pages to Final Review** collects checked pages from each
batch while the workspace is open. Continue analyzing, then open **Final
Review**, select a destination deck, and click **Ready/Finish** to create the
notes. In Final Review, click **Manual review** to move, resize or add boxes. Use the
checklist for individual masks and **Include this slide in the deck** to skip
or restore a whole slide. Anki creates one note per checked page with included masks. Card group
numbering starts separately for each page.


Full PDF analysis sends one page per AI request and keeps completed drafts while
the workspace stays open. **Settings → AI pages per batch** defaults to **Auto**,
which processes all checked study pages. Set a smaller batch to review results
sooner or shorten a run. The first pass attempts each page once. Failed pages go to the end of the
queue for up to five retries by default. Set zero to ten with **AI retries per
page**. **Analysis report** lists first-pass skips, recoveries, and pages that
reached the retry limit. Final Review uses PDF page order. Account or quota failures pause the run. Run **Analyze with AI** again in Full PDF mode after a
provider interruption to continue with unfinished pages. To redo completed pages,
use **Page actions → Reanalyze completed pages**. Provider usage limits still
apply to the run.


While analyzing, use **Run in background** to return to Anki and study. Reopen
**Tools → Smart Image Occlusion** to inspect the same run. Background runs
show a notice when they finish or need attention. **Stop here** stops the
current run and moves completed, checked slides with masks into Final Review.
Click **Ready/Finish** there when you want to create the notes.


In **Final Review → Manual review**, Shift-click multiple boxes and use
**Group selected** to test them together or **Ungroup selected** to split them.
Enter space-separated tags for every imported card or use page rules such as
`1-12, 18: neuro::brainstem`. Page rules use source PDF numbering. **Tag existing
notes in selected deck** applies tags to notes already in that deck. After
**Ready/Finish**, Anki opens the destination deck. If its new-card limit leaves
no new cards available, you can choose to increase today’s limit.


In Final Review, **Manual review** enables Anki-style rectangle shortcuts.
Shift-click adds or removes a box from the selection. Use **G** to group, **U**
to ungroup, and **C** to change the fill of selected boxes. **?** opens the full
shortcut list, including alignment, zoom, duplicate, and undo or redo.
