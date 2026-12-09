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

case "${1:-}" in
    --fresh) base=$(mktemp -d "${TMPDIR:-/tmp}/anki-smart-test.XXXXXXXX") ;;
    "")
        base="$HOME/Library/Application Support/AnkiSmartOcclusion/isolated-v1"
        for path in "${base%/*}" "$base" "$base/addons21" "$base/addons21/anki_smart_occlusion"; do
            [[ ! -L "$path" ]] || { echo "Refusing to use a symlink: $path" >&2; exit 1; }
        done
        if [[ ! -d "$base" ]]; then
            mkdir -p "$base"
            touch "$base/.smart-occlusion-isolated"
        fi
        [[ -f "$base/.smart-occlusion-isolated" ]] || { echo "Unrecognized Anki test folder: $base" >&2; exit 1; }
        ;;
    *) echo "Usage: $0 [--fresh]" >&2; exit 1 ;;
esac

addon="$base/addons21/anki_smart_occlusion"
mkdir -p "$addon"
for file in "$repo"/*.py "$repo"/*.js "$repo"/{config.json,config.md,manifest.json,LICENSE}; do
    target="$addon/${file##*/}"
    [[ ! -L "$target" ]] || { echo "Refusing to overwrite a symlink: $target" >&2; exit 1; }
    cp "$file" "$target"
done
printf 'Isolated Anki base: %s\n' "$base"
exec "$exe" -b "$base"
