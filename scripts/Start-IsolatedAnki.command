#!/bin/bash
set -eu
umask 077

repo=$(cd "$(dirname "$0")/.." && pwd)
app=${ANKI_APP:-/Applications/Anki.app}
if [[ -z ${ANKI_APP:-} && ! -d "$app" ]]; then
    app="$HOME/Applications/Anki.app"
fi
if [[ $(uname -s) != Darwin || ! -f "$app/Contents/Info.plist" ]]; then
    echo "Run this on your Mac with Anki installed. Set ANKI_APP if Anki.app is in a custom location." >&2
    exit 1
fi
if pgrep -ix 'anki|anki-launcher|anki-console' >/dev/null; then
    echo "Quit Anki with Command-Q, then run this launcher again." >&2
    exit 1
fi

# Launch the bundle's declared executable so it inherits the OCR search path.
binary=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$app/Contents/Info.plist")
exe="$app/Contents/MacOS/$binary"
[[ -x "$exe" ]] || { echo "Missing Anki executable at $exe" >&2; exit 1; }
export PATH="$PATH:/usr/local/bin:/opt/local/bin:/opt/homebrew/bin"
if ! command -v tesseract >/dev/null; then
    echo "OCR requires Tesseract. If already installed elsewhere, add its bin directory to PATH." >&2
    exit 1
fi

base=$(mktemp -d "${TMPDIR:-/tmp}/anki-smart-test.XXXXXXXX")
addon="$base/addons21/anki_smart_occlusion"
mkdir -p "$addon"
cp "$repo"/*.py "$repo"/*.js "$repo"/{config.json,config.md,manifest.json,LICENSE} "$addon/"
printf 'Temporary Anki base: %s\nTo reopen this session after quitting Anki, run:\n  %q -b %q\n' "$base" "$exe" "$base"
exec "$exe" -b "$base"
