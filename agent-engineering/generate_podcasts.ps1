# generate_podcasts.ps1
# "Agent Engineering, Demystified" — 3-episode podcast generator.
# Uses OpenAI TTS (tts-1-hd, onyx voice) for narration.
# Requires OPENAI_API_KEY in the Windows user environment.

[CmdletBinding()]
param(
    [string]$Voice    = "onyx",          # onyx | echo | fable | alloy | nova | shimmer
    [ValidateSet("tts-1-hd", "tts-1", "gpt-4o-mini-tts")]
    [string]$Model    = "tts-1-hd",
    [int[]] $Episodes = @(),             # leave empty for all 3
    [ValidateSet("mp4", "mp3")]
    [string]$Format   = "mp4",           # mp3 = 24 kHz mono 160k, player-compatible
    [string]$Instructions,               # gpt-4o-mini-tts only; tts-1 ignores it
    [switch]$NoEq                        # skip ffmpeg EQ/loudnorm
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Agent Engineering, Demystified — Podcast Generator"        -ForegroundColor Cyan
Write-Host "  3 Episodes | OpenAI TTS | Podcast Quality"                 -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

# -- 1. Python ---------------------------------------------------------------
Write-Host "[1/4] Checking Python..." -ForegroundColor Yellow
try {
    $pyVersion = python --version 2>&1
    Write-Host "      Found: $pyVersion" -ForegroundColor Green
} catch {
    Write-Host "      ERROR: Python not found. Install from https://python.org" -ForegroundColor Red
    exit 1
}

# -- 2. OpenAI API key -------------------------------------------------------
Write-Host "[2/4] Checking OpenAI API key..." -ForegroundColor Yellow

$apiKey = [System.Environment]::GetEnvironmentVariable("OPENAI_API_KEY", "User")
if (-not $apiKey) { $apiKey = $env:OPENAI_API_KEY }   # fallback: session env

if (-not $apiKey) {
    Write-Host "      ERROR: OPENAI_API_KEY not found." -ForegroundColor Red
    Write-Host "      Set it permanently with:" -ForegroundColor Yellow
    Write-Host '      [System.Environment]::SetEnvironmentVariable("OPENAI_API_KEY","sk-...","User")' -ForegroundColor Yellow
    exit 1
}

# Pass the key to the child process via the environment, never on the command
# line — an argv key lands in transcripts and in the process list.
$env:OPENAI_API_KEY = $apiKey
Write-Host "      Found: key present ($($apiKey.Length) chars)" -ForegroundColor Green

# -- 3. ffmpeg ---------------------------------------------------------------
Write-Host "[3/4] Checking ffmpeg..." -ForegroundColor Yellow
try {
    $ffmpegVer = (ffmpeg -version 2>&1 | Select-Object -First 1).ToString()
    $shown = $ffmpegVer.Substring(0, [Math]::Min(60, $ffmpegVer.Length))
    Write-Host "      Found: $shown" -ForegroundColor Green
} catch {
    Write-Host "      Not found — output will be MP3 instead of MP4 (plays fine)," -ForegroundColor DarkYellow
    Write-Host "      and multi-chunk episodes fall back to a raw byte join." -ForegroundColor DarkYellow
    Write-Host "      Install: https://ffmpeg.org/download.html" -ForegroundColor DarkYellow
}

# -- 4. Generate -------------------------------------------------------------
Write-Host "[4/4] Generating episodes..." -ForegroundColor Yellow
Write-Host ""

$OutputDir = Join-Path $ScriptDir "output"
if (-not (Test-Path $OutputDir)) { New-Item -ItemType Directory -Path $OutputDir | Out-Null }
$env:OUTPUT_DIR = $OutputDir

$pyArgs = @(
    "generate_podcasts_hd.py"
    "--provider",   "openai"
    "--voice",      $Voice
    "--model",      $Model
    "--output-dir", $OutputDir
    "--format",     $Format
)
if ($NoEq)         { $pyArgs += "--no-eq" }
if ($Instructions) { $pyArgs += @("--instructions", $Instructions) }
if ($Episodes.Count -gt 0) {
    $pyArgs += "--episodes"
    $Episodes | ForEach-Object { $pyArgs += "$_" }
}

python @pyArgs
$exit = $LASTEXITCODE

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
if ($exit -eq 0) {
    Write-Host "  Done. Files are in: $OutputDir" -ForegroundColor Green
} else {
    Write-Host "  Generator exited with code $exit — re-run to retry failures." -ForegroundColor Red
}
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

exit $exit
