[CmdletBinding()]
param([string]$AnkiExe = 'D:\Anki\Anki.exe')

$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $AnkiExe -PathType Leaf)) { throw "Anki executable missing at $AnkiExe" }
if (Get-Process -Name anki,anki-console,anki-launcher -ErrorAction SilentlyContinue) {
    throw 'Close Anki normally and wait for it to exit before starting the isolated base.'
}
$repoRoot = Split-Path -Parent $PSScriptRoot
$binary = Get-Item -LiteralPath $AnkiExe
Write-Host "Anki executable: $($binary.FullName)  File version: $($binary.VersionInfo.FileVersion)"
$ocr = Get-Command tesseract.exe -ErrorAction SilentlyContinue
$ocrExe = if ($ocr) { $ocr.Source } else { Join-Path $env:ProgramFiles 'Tesseract-OCR\tesseract.exe' }
if (-not (Test-Path -LiteralPath $ocrExe -PathType Leaf)) { throw 'Tesseract was not found on PATH or under Program Files.' }
& $ocrExe --version | Select-Object -First 1
$prod = Join-Path $env:APPDATA 'Anki2'
Write-Host "Regular Anki base: $prod"
$pref = Get-Item -LiteralPath (Join-Path $prod 'prefs21.db') -ErrorAction SilentlyContinue
if ($pref) { Write-Host "Regular preferences file metadata: $($pref.Length) bytes, last modified $($pref.LastWriteTime)" }
Get-ChildItem -LiteralPath $env:TEMP -Directory -Filter 'anki-smart-test-*' -ErrorAction SilentlyContinue |
    ForEach-Object { Write-Host "Earlier temporary test directory: $($_.FullName)" }

$testBase = Join-Path $env:LOCALAPPDATA 'AnkiSmartOcclusion\isolated-v1'
$addon = Join-Path $testBase 'addons21\anki_smart_occlusion'
$marker = Join-Path $testBase '.smart-occlusion-isolated'
$ownerMarker = Join-Path $addon '.smart-occlusion-managed'
foreach ($path in @((Split-Path $testBase), $testBase, (Join-Path $testBase 'addons21'), $addon)) {
    if ((Test-Path -LiteralPath $path) -and ((Get-Item -LiteralPath $path).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Refusing to use a redirected test path: $path"
    }
}
if (Test-Path -LiteralPath $testBase) {
    if (-not (Test-Path -LiteralPath $marker -PathType Leaf)) { throw "Existing unrecognized test base: $testBase" }
} else {
    New-Item -ItemType Directory -Path $testBase -Force | Out-Null
    New-Item -ItemType File -Path $marker | Out-Null
}
if (Test-Path -LiteralPath $addon) {
    if (-not (Test-Path -LiteralPath $ownerMarker -PathType Leaf)) { throw "Unrelated add-on at $addon" }
} else {
    New-Item -ItemType Directory -Path $addon -Force | Out-Null
    New-Item -ItemType File -Path $ownerMarker | Out-Null
}
$runtimeFiles = Get-ChildItem -LiteralPath $repoRoot -File | Where-Object {
    $_.Extension -in '.py','.js' -or $_.Name -in 'manifest.json','config.json','config.md','LICENSE'
}
foreach ($file in $runtimeFiles) { Copy-Item -LiteralPath $file.FullName -Destination $addon }
Write-Host "Starting isolated Anki in $testBase. For the restart check, close Anki normally and run this script again."
Start-Process -FilePath $AnkiExe -ArgumentList @('-b', ('"' + $testBase + '"'))
