# Test the Windows integration

Close Anki normally. The following commands use the existing checkout, Anki executable and Tesseract installation. Run them in PowerShell.

```powershell
Set-Location 'D:\Development\AI-Auto-Occlusion-Anki-Addon'
git status --short --branch
git switch smart-occlusion
git pull --ff-only origin smart-occlusion
.\scripts\Start-IsolatedAnki.ps1
```

If Git reports conflicting local work or diverging commits, preserve those changes before updating. The launcher reports the executable, Tesseract version, regular preference file metadata and matching old temporary directories. A timestamp alone cannot establish whether the earlier reported warning affected regular preferences. Record the base path in any fresh error, and compare it with the launcher's printed test base.

The launcher copies runtime files to an add-on folder in a separate base under `%LOCALAPPDATA%\AnkiSmartOcclusion\isolated-v1` and starts Anki with `-b`. It reuses that base for restart testing. Keep AnkiWeb signed out. The ChatGPT login in Smart Occlusion is independent from AnkiWeb. If startup reports a preferences or Qt WebEngine error, record its exact text and path before proceeding. Close Anki and preserve the test directory for diagnosis.

## Live acceptance

1. Check **Help → About** for the runtime version. Open **Add → Image Occlusion**, paste a lecture screenshot, and click **Smart Occlusion → Settings**.
2. Select **ChatGPT plan → Add an account… → Continue with ChatGPT**. Complete the OpenAI consent flow in your system browser. The add-on discovers vision models. Choose one and click **Save**. If discovery needs another attempt, use **Discover vision models**.
3. In **ChatGPT Settings → Usage**, select this app and disable credit access if you want included usage only. Back in Anki, type **Keep the anatomical labels visible and mask the functions. Hide duplicate answers on the same card.** Click **Analyze Image**. Read the per-request approval before sending.
4. Compare the returned masks to your actual screenshot. With no changes applied yet, ask **Keep the first answer and remove its duplicate card.** Click **Modify Existing Masks**. Inspect the changed groups and try **Undo AI Changes**. Drag a preview rectangle or its lower-right handle to adjust it. Hover over a mask to see its ID and group for a precise follow-up.
5. Check only the explanations you want in **Back Extra**. Click **Accept Changes**, then **Ready/Finish**. Check native selection, move, resize, group and ungroup. Use Anki’s ordinary Tags control for your study tags. Click **Add**.
6. Look up the note in **Browse**. Check note/card IDs, card count and Back Extra. Preview both sides, then review one card in the isolated deck. Check that duplicate answers are hidden and that the response and explanation match the image.
7. Reopen that same note's mask editor, move a mask with a follow-up, and apply. Confirm the note ID, card ID and review count survive. Merging or removing an entire group can retire a card. Test the warning with an expendable note and cancel it before proceeding.
8. Close Anki normally and run the launcher again. Confirm the saved account can discover models and analyze a second screenshot. Revoke or sign out to check recovery. If a genuine usage limit occurs, verify an error is shown and no fallback request is sent. Buying credits is unnecessary for this check.
9. To test **Local Ollama**, start your existing Ollama service on Windows, choose that provider and discover installed vision models. Choose one and repeat the image and follow-up steps. The provider uses loopback, checks for local vision capability and never pulls models.

Desktop acceptance requires the actual account, machine and image. The repository tests exercise provider contracts, callbacks, signature checks, OCR geometry, validated edits and cancellation/error paths. Test fixtures in `tests/` are excluded from the live add-on.

```sh
python -m unittest discover -s tests -v
node --check smart_editor.js
```

The optional browser regression uses an existing Chromium installation, Playwright and Pillow with a test double for the native editor. The opt-in desktop fixture harness also needs an existing compatible Anki Python runtime. Neither fixture verifies live ChatGPT inference.
