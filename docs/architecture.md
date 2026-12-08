# Existing add-on architecture

Reviewed the complete tracked tree at `0e2ad81` in
`botchedit0/AI-Auto-Occlusion-Anki-Addon`.

| File | Responsibility |
| --- | --- |
| `__init__.py`, `addon.py` | Import the add-on and register Anki's image-loaded and webview-message hooks. |
| `editor_integration.py` | Build and cache the injected JavaScript, then evaluate it 50 ms after the native image-loaded hook. |
| `js_builder.py` | Builds an idempotent webview script. Watches for the toolbar, wraps the native reset function, and installs the OCR button, merge-factor popover and keyboard shortcut. Reads the unmasked image element through a temporary canvas and sends a PNG and existing shape geometry via `pycmd()`. |
| `message_handler.py` | Dispatches OCR and completion messages. Decodes image bytes, invokes Tesseract synchronously, filters collisions against existing masks, and returns results through a JavaScript callback. |
| `ocr_engine.py` | Resolves the native Tesseract executable and image dimensions, runs the CLI with a timeout, parses TSV without CSV quote handling, and groups OCR words by line. Uses confidence and diagram-artifact heuristics, merges lines with syntax and proximity rules, then pads and clamps rectangles. Raw words are discarded at the legacy output boundary. |
| `config.json`, `config.md` | OCR defaults and configuration reference. The merge popover also persists its value locally and the OCR path writes it to add-on configuration. |
| `manifest.json` | Package identity, display name, version and minimum Anki version (25.09). |
| `README.md`, `AGENTS.md` | Installation, usage and repository rules, including zero external Python dependencies and root-level ZIP packaging. |
| `LICENSE`, `.gitignore` | GNU AGPL license and ignore rules. |

The original path creates native rectangles through `maskEditor`. Anki handles
image import, editable canvas state, cloze serialization and note creation. The
repository had no test suite, build tooling or provider code.

## Smart Occlusion integration points

Use the existing image-loaded hook and toolbar. Run Smart OCR and inference on
Anki's task manager using a configuration snapshot. Preserve OCR word IDs and
pixel bounds and validate the provider's proposed groups before showing a
preview. Anki 25.09's `MaskEditorAPI.addShapeGroup` preserves grouped rectangles
under a single cloze. The native toolbar controls Hide All, Guess One, and
Anki's Back Extra field persists approved education content on the note.
Use Anki's native Add action for new notes. Existing notes use the desktop
editor’s normal field autosave after the user applies the preview.

Native API reference: [Anki 25.09 image occlusion source](https://github.com/ankitects/anki/tree/25.09/ts/routes/image-occlusion).
