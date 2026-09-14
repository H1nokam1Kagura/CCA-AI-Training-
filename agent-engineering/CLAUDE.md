# Agent Engineering, Demystified — Podcast Generator

## What This Does
Renders a 3-episode audio series on agent engineering from scripts to audio
using OpenAI TTS. Content lives in `generate_podcasts.py`, the render engine in
`generate_podcasts_hd.py`, and `generate_podcasts.ps1` is the entry point.

**The published audio is the repo root's `Episode_01..03_*.mp3`, not this
folder's `output/`.** Re-render with `-Format mp3` and copy the results up a
level, or the player-compatible files and the ones you just made will differ in
container and loudness. `output/` is gitignored scratch space.

## How to Run
```powershell
.\generate_podcasts.ps1
```

Reads `OPENAI_API_KEY` from the Windows User environment automatically — no
flag, and the key is passed to Python via the environment rather than argv so
it never lands in a transcript or the process list. Finished episodes are
skipped, so re-running after a failure is safe.

## Episodes
| # | Title | Chars | Runtime |
|---|-------|-------|---------|
| 1 | The Machine Learning Mirror | 12,178 | 13.2 min |
| 2 | The Hidden Tax — Context Economics and the Compression Engine | 11,884 | 12.9 min |
| 3 | The Independence Boundary — Evaluation, Governance, and Unforgiving Environments | 10,636 | 11.5 min |

Output: `output/Episode_NN_<Slug>.mp4` by default — AAC 192 kbps. Pass
`-Format mp3` for the published form: MP3 24 kHz mono 160 kbps, matching the CCA
episodes so both series decode identically in the same `<audio>` element. Both
are normalised to −16 LUFS; `../normalize_loudness.py` enforces that across the
whole repo.

## Prerequisites
- Python 3.8+ (stdlib only — no pip packages for the OpenAI path)
- `OPENAI_API_KEY` as a Windows User environment variable
- `ffmpeg` on PATH — **more load-bearing here than in v2.** Each episode is
  3–4 API chunks, and ffmpeg both joins them into one clean stream and applies
  the EQ/loudnorm pass. Without it you get MP3 with a raw byte join.

## Voice and model options
Default: `onyx` on `tts-1-hd` — deep, authoritative, clear.

```powershell
.\generate_podcasts.ps1 -Voice echo             # warm, conversational
.\generate_podcasts.ps1 -Voice fable            # expressive, slight British accent
.\generate_podcasts.ps1 -Model tts-1            # faster + cheaper, lower quality
.\generate_podcasts.ps1 -Episodes 2             # re-render episode 2 only
.\generate_podcasts.ps1 -Format mp3            # published form (see above)
.\generate_podcasts.ps1 -NoEq                   # skip EQ/loudnorm
```

`-Model gpt-4o-mini-tts` additionally accepts `-Instructions "<delivery
notes>"` for tone steering; the `tts-1` family ignores that parameter and takes
a fixed speed of 0.95 instead. `tts-1-hd` is the default because it is the path
proven on the 16-episode v2 series.

## Two things worth knowing before editing
**Scripts are written to be heard, not read.** `generate_podcasts.py` documents
the conventions: structural labels ("Hook:", "Segment 1:") are dropped in favour
of spoken signpost sentences, and digits, times and symbols are spelled out —
TTS reads "line 42" and "10:04:12" unreliably. Paste in raw prose with headings
and the narration will read the scaffolding aloud.

**Chunking is balanced, not greedy.** OpenAI caps a request near 4,096 chars,
so every episode is split. Filling each chunk to the cap left a 268-char orphan
at the end of episode 1 — a synthesis seam immediately before the closing
paragraph. `_split_text` now targets `ceil(len / cap)` even chunks: same chunk
count, every seam at a sentence break.

## Verifying a run
Exit status alone does not prove the audio is right — a dropped chunk still
exits 0. Check runtime against script length; the ratio should be ~15.4
chars/sec across every episode, and a short episode is a lost chunk:

```powershell
ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 .\output\Episode_01_The_Machine_Learning_Mirror.mp4
```

## Troubleshooting
- **OPENAI_API_KEY not found**: set it with
  `[System.Environment]::SetEnvironmentVariable("OPENAI_API_KEY","sk-...","User")`
  then restart the terminal
- **Rate limit (429)**: auto-retries with backoff; just wait
- **`WARN: ffmpeg concat failed`**: the join fell back to byte concatenation.
  Playable, but duration metadata will be wrong — fix ffmpeg and re-render
- **Slow**: ~140s per episode at `tts-1-hd`, roughly 7 min for all three
- **Cost**: ~$1.04 for the full series at `tts-1-hd`. The run prints an
  estimate from an indicative rate table — confirm against current OpenAI
  pricing before quoting it

## File Structure
```
podcast_agent_engineering/
  CLAUDE.md                  <- this file
  generate_podcasts.ps1      <- entry point (run this)
  generate_podcasts.py       <- the 3 episode scripts (data only)
  generate_podcasts_hd.py    <- render engine: OpenAI / ElevenLabs / edge-tts
  output/                    <- generated MP4s (gitignored)
```
