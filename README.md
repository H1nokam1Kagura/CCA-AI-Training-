# CCA AI Training — Podcast Player & Exam Prep

Interactive podcast player and quiz system for the **Claude Certified Architect (CCA)** exam.
16 audio episodes, 8 module quizzes, AI-generated remedial lessons, and a downloadable
knowledge-profile certificate that feeds directly into Claude for personalised further study.

Alongside it sits a second, shorter series — **Agent Engineering, Demystified** (3 episodes) —
which covers the same territory as commentary rather than exam prep. Both series are listed in
the player; the Agent Engineering episodes have no quizzes and do not affect the certificate.

## Quick Start

The player runs as a local HTML file — it needs a web server (not `file://`) for audio to work.

```powershell
# Clone the repo
git clone https://github.com/H1nokam1Kagura/CCA-AI-Training-.git
cd CCA-AI-Training-

# Start local server and open in browser
python -m http.server 8000
# Open http://localhost:8000
```

## What's Inside

| File | Purpose |
|------|---------|
| `index.html` | Podcast player — episodes, quizzes, certificate |
| `Lesson_01_*.mp3 … Lesson_16_*.mp3` | TTS-HD audio for the 16 CCA episodes |
| `generate_podcasts_v2.py` | CCA episode content source (text, voice, speed) |
| `Episode_01_*.mp3 … Episode_03_*.mp3` | Audio for the Agent Engineering series |
| `agent-engineering/` | Scripts and generator for that series |
| `normalize_loudness.py` | Brings every MP3 here to one loudness (see below) |

All 19 MP3s are MP3 / 24 kHz / mono / 160 kbps at **−16 LUFS, true peak ≤ −1 dBTP**,
so nothing jumps in volume when you move between episodes or between the two series.

## CCA Episode List

| # | Title | Tag |
|---|-------|-----|
| 01 | Why People Fail the CCA Exam | Foundations |
| 02 | Agentic Error Handling | Error Control |
| 03 | Two Critical Failure Modes | Error Control |
| 04 | MCP Manifest & RPC Enforcement | MCP Layer |
| 05 | Claude.md as Control Layer | Policy Layer |
| 06 | Claude.md vs Skill.md — Policy vs Behavior | Policy Layer |
| 07 | Hub-and-Spoke Architecture | Architecture |
| 08 | Three Failures in Slow Motion | Architecture |
| 09 | Goal Decomposition in the Hub | Architecture |
| 10 | Memory, Caching & State | State Mgmt |
| 11 | Managing the Context Window | Context Design |
| 12 | The Boundary Problem | Unstructured |
| 13 | Extraction Failure Taxonomy | Unstructured |
| 14 | Predicting Goals & Defining Elements | Unstructured |
| 15 | Designing Task Schemas | Unstructured |
| 16 | Validating Unstructured Outputs | Validation |

## Player Features

- Play/pause, skip ±5s, 0.75×–2× speed control
- Episode progress tracking (persists via localStorage)
- **8 module quizzes** — unlock after both episodes in a pair are played
- **AI remedial lessons** after each quiz (requires Anthropic API key via ⚙ settings)
- **Knowledge-profile certificate** after all 8 quizzes — downloadable HTML with a
  pre-built Claude prompt you can paste into Claude.ai or Claude Desktop for a
  personalised study plan targeting your exact gaps

## Keyboard Shortcuts

| Key | Action |
|-----|--------|
| Space | Play / Pause |
| ← → | Skip ±5s |
| ↑ ↓ | Previous / Next episode |
| J / L | Skip −15s / +30s |
| S | Cycle speed |
| ? | Show shortcut help |

## Regenerating Audio

If you modify episode content in `generate_podcasts_v2.py`, regenerate the MP3s:

```powershell
pip install openai
python generate_audio.py --ep 1 2 3    # specific episodes
python generate_audio.py               # all 16 (~$5.40 at tts-1-hd)
```

Requires `OPENAI_API_KEY` set as an environment variable or in a `.env` file.

## Second series — Agent Engineering, Demystified

Three episodes on what building an autonomous agent actually is once the mythology is
stripped away. Standalone — no quizzes, no exam framing, and no dependency on the CCA set.

| # | Title | Runtime |
|---|-------|---------|
| 01 | The Machine Learning Mirror — prompts are weights, workflows are architectures | 13.2 min |
| 02 | The Hidden Tax — context economics and the compression engine | 12.9 min |
| 03 | The Independence Boundary — evaluation, governance, unforgiving environments | 11.5 min |

Scripts and generator live in `agent-engineering/`; re-render with:

```powershell
cd agent-engineering
.\generate_podcasts.ps1 -Format mp3        # writes the player-compatible MP3s
```

These appear in the player under their own sidebar heading, numbered `AE 01`–`AE 03`.

Adding them was not a matter of appending to `EPISODES`. The sidebar used to be built by
`for (i = 0; i < 8; i++)` pairing `EPISODES[i*2]`/`EPISODES[i*2+1]` with `QUIZ_DATA[i]`,
and three call sites looked a quiz up as `QUIZ_DATA[Math.floor((num-1)/2)]` without a
bounds check. A naive append left episode 17 invisible in the sidebar yet reachable from
the next/previous controls, and opening it threw
`TypeError: Cannot read properties of undefined (reading 'eps')` — verified against the
old file, not assumed. Four changes fixed it:

- the sidebar iterates `SERIES`, and within a quizzed series iterates `QUIZ_DATA` and
  each quiz's own `eps`, so module count is never a literal;
- `quizForEp(ep)` returns `null` for an episode with no quiz, and the three call sites
  (`renderEpPanel`, `showEndedCard`, `markPlayed`) handle `null`;
- `prevEp`/`nextEp` walk by array index rather than assuming `num === index + 1`;
- "series complete" is judged against the last episode *of that series*.

Episode `num` stays globally unique (17–19) because it keys `played` state and DOM ids —
renumbering per series would collide with the 1–16 already in visitors' `localStorage`
and silently reset their progress. Display numbering is per series via `epLabel()`.

The 8 CCA quizzes, their unlock rules and the certificate gate are untouched.

## Loudness

The 16 CCA episodes were published between −23.9 and −27.5 LUFS — a 3.6 LU spread
within the series, and 8–11 LU below the usual podcast target. `normalize_loudness.py`
brings everything to −16 LUFS / −1.5 dBTP.

It measures each file and re-encodes it with a flat gain plus a limiter, rather than
using `loudnorm`. loudnorm is the obvious tool and it does not work here: several of
these files pair quiet speech with a near-0 dBFS transient (Lesson 01 is −23.9 LUFS
with a −0.8 dBFS peak), so the linear correction it wants would clip, it falls back to
dynamic mode without saying so, and lands over a decibel light. A flat gain moves
integrated loudness by exactly the gain applied, and the gain is iterated — always
re-encoding from the original — until the result is within 0.15 LU. Each published
file is therefore one encode generation off its original however many attempts that
took.

Two details in there are load-bearing, and both were found by measuring the output
rather than trusting the filter:

- **`alimiter` runs with `level=disabled`.** That option defaults to *on* and
  auto-levels output up to the limit, which stops the ceiling being a ceiling: with it
  enabled, sweeping the ceiling −1.5 → −9 dB left true peak pinned at 0.0 dBTP and made
  the file progressively *louder*, −16.3 → −12.4 LUFS.
- **Limiting happens on 4× oversampled audio.** `alimiter` caps sample peak, and
  capping sample peak does not cap true peak — limiting at −1.5 dBFS at 24 kHz produced
  files measuring up to **+2.2 dBTP**, since the inter-sample peaks go higher than the
  samples and the MP3 encoder adds overshoot. Resampling to 96 kHz first puts those
  peaks onto real samples the limiter can act on.

Both loudness and true peak are acceptance criteria: a re-encode missing either is not
installed and the original is left untouched.

```powershell
python normalize_loudness.py --dry-run    # measure only, change nothing
python normalize_loudness.py              # normalise in place
```

It skips files already within 0.5 LU of target, so re-running costs nothing and adds no
further lossy generation. Pre-normalisation audio remains in git history.

## License

Apache 2.0
