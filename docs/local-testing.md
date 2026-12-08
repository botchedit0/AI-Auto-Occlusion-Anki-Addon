# Test Smart Occlusion in desktop Anki

Use Anki 25.09 or later and install Tesseract with the English language data.
The mock provider works locally without an API key or account.

## Try it in a separate Anki profile

Open a terminal in a checkout of the `smart-occlusion` branch. Close any running
Anki instance before launching another data directory. On macOS or Linux, use
the following commands with your installed Anki executable.

```sh
test_profile="$(mktemp -d)"
addon="$test_profile/addons21/anki_smart_occlusion"
mkdir -p "$addon"
git archive HEAD | tar -xf - -C "$addon"
anki -b "$test_profile"
```

You can also copy the branch files into
`addons21/anki_smart_occlusion` within a dedicated Anki data directory on
other platforms. Keep `manifest.json` and `__init__.py` at the root of
that add-on folder.

1. Take a screenshot of these two lines in a large, easy-to-read font. The
   first line is deliberately inaccurate so the mock can demonstrate review.

   ```text
   Insulin raises blood glucose
   This also raises levels
   ```

2. Open **Add**, choose **Image Occlusion**, and paste the screenshot.
3. Click **Smart Occlusion** beside the original OCR controls. Check that the
   preview shows both instances of “raises” in one group, a separate “levels”
   mask, an educational note, and a correction with its checkbox cleared.
4. Try **Cancel**, then reopen the preview. Choose whether to approve the
   correction, and click **Apply to editor**. Check that the masks can be
   selected in the native editor. Use Anki’s ungroup action to edit a single
   rectangle within the group.
5. Click **Add**. The note should have two cards in **Hide All, Guess One**
   mode. The education text should appear on the card backs. The correction
   should appear only when approved.
6. On a fresh image, click the original OCR button to check that it still
   adds editable rectangles.

For a lossless comparison with the clipboard image, enable Anki’s
**Paste clipboard images as PNG** preference. Anki’s clipboard import can
otherwise encode the image as JPEG before Smart Occlusion runs.

## Repeatable checks

The unit tests run without Anki.

```sh
python -m unittest discover -s tests -v
```

For the desktop smoke test, install the Anki 25.09 Python distribution in a
separate Python environment, then run the test in a desktop session with
Tesseract on your PATH.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install "aqt==25.9"
python tests/smoke_anki.py
```

The test copies the working add-on into a fresh data directory, prints its
location, and drives the real Anki editor. It checks clipboard import, the
toolbar, preview Cancel, legacy OCR, mock masks and education, selectable
native groups, and actual Add operations with and without correction approval.
It verifies card counts, card backs, Hide All, Guess One serialization, and
the imported image in the test collection. The path it prints can be reopened
with Anki’s `-b` option for inspection.
