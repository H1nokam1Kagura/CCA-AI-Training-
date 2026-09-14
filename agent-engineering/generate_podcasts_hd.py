#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
generate_podcasts_hd.py  —  Narration engine for "Agent Engineering, Demystified".

Reads LESSONS from the sibling generate_podcasts.py (content only) and renders
one audio file per episode. Re-runnable: finished episodes are skipped.

Backends (in quality order):
  openai     - OpenAI TTS HD  (best value; see cost estimate at end of run)
  elevenlabs - ElevenLabs     (highest quality, separate billing)
  edge       - edge-tts       (free, local fallback, noticeably flatter)

Usage:
  python generate_podcasts_hd.py --provider openai    --api-key sk-...
  python generate_podcasts_hd.py --provider elevenlabs --api-key sk_...
  python generate_podcasts_hd.py --provider edge       # no key needed

Voices:
  openai:     onyx (deep/authoritative), echo, fable, alloy, nova, shimmer
  elevenlabs: Adam (default), or pass --voice-id <id>
  edge:       en-US-GuyNeural, en-US-AndrewNeural (more natural than Guy)
"""

import argparse
import asyncio
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import urllib.error

# ── Config ────────────────────────────────────────────────────────────────────
SKIP_EXISTING  = True

# Delivery steering. Only gpt-4o-mini-tts reads this; the tts-1 family ignores
# it and takes a fixed speed instead.
DEFAULT_INSTRUCTIONS = (
    "Read as a technical podcast host: measured, confident and warm, never breathless. "
    "Slow slightly for definitions and numbered lists. Pause at paragraph breaks. "
    "Land the emphasis on contrasts and on the closing line of each section."
)

FFMPEG_EQ = (
    "equalizer=f=120:width_type=o:width=2:g=1,"
    "equalizer=f=3500:width_type=o:width=2:g=-0.5,"
    "equalizer=f=8000:width_type=o:width=2:g=0.5,"
    "acompressor=threshold=0.08:ratio=3:attack=10:release=80:makeup=1,"
    "loudnorm=I=-16:TP=-1.5:LRA=11"
)

# ── Load LESSONS from sibling generate_podcasts.py ───────────────────────────
def load_lessons():
    sibling = os.path.join(os.path.dirname(__file__), "generate_podcasts.py")
    if not os.path.exists(sibling):
        print("ERROR: generate_podcasts.py not found in the same folder.")
        sys.exit(1)
    spec = importlib.util.spec_from_file_location("gp", sibling)
    mod  = importlib.util.module_from_spec(spec)
    # Stub out the imports that aren't needed
    import types
    sys.modules.setdefault("edge_tts", types.ModuleType("edge_tts"))
    try:
        spec.loader.exec_module(mod)
    except Exception:
        pass  # we only need LESSONS, ignore runtime errors
    return mod.LESSONS


# ── TTS Backends ──────────────────────────────────────────────────────────────

def _join_mp3(parts: list) -> bytes:
    """Concatenate MP3 chunks into one clean stream.

    A raw b"".join() of separate API responses leaves an ID3 header mid-file,
    which some players treat as end-of-stream and which makes the reported
    duration wrong. ffmpeg's concat demuxer rebuilds a single stream instead.
    Falls back to byte concatenation when ffmpeg is absent.
    """
    if len(parts) == 1:
        return parts[0]

    import shutil
    import tempfile

    tmpdir = tempfile.mkdtemp(prefix="tts_join_")
    try:
        files = []
        for i, blob in enumerate(parts):
            f = os.path.join(tmpdir, "part_%03d.mp3" % i)
            with open(f, "wb") as fh:
                fh.write(blob)
            files.append(f)

        listing = os.path.join(tmpdir, "concat.txt")
        with open(listing, "w", encoding="utf-8") as fh:
            for f in files:
                fh.write("file '%s'\n" % f.replace("\\", "/"))

        joined = os.path.join(tmpdir, "joined.mp3")
        try:
            r = subprocess.run(
                ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", listing,
                 "-c", "copy", joined],
                capture_output=True, timeout=180,
            )
            if r.returncode == 0 and os.path.exists(joined):
                with open(joined, "rb") as fh:
                    return fh.read()
            print("\n         WARN: ffmpeg concat failed, using byte join", end="")
        except FileNotFoundError:
            pass   # no ffmpeg — byte join is the documented fallback
        return b"".join(parts)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _split_text(text: str, max_chars: int = 4000) -> list:
    """Split text into chunks <= max_chars, breaking on sentence boundaries.

    Chunks are balanced, not greedily filled. Filling each chunk to the cap
    leaves a short orphan at the end (a 12,178-char episode splits 3975 / 3981
    / 3894 / 268), which puts a synthesis seam immediately before the closing
    paragraph and gives that fragment its own run-in prosody. Splitting to
    ceil(len / cap) chunks of even size keeps the same chunk count with every
    seam at a natural sentence break.
    """
    if len(text) <= max_chars:
        return [text]

    n_chunks = -(-len(text) // max_chars)          # ceil division
    target   = len(text) / n_chunks

    chunks, current = [], ""
    for sentence in re.split(r'(?<=[.!?])\s+', text):
        # Close the current chunk once it reaches the balanced target, provided
        # there are still chunks left to fill; the cap remains a hard limit.
        over_target = current and len(current) >= target and len(chunks) < n_chunks - 1
        if not over_target and len(current) + len(sentence) + 1 <= max_chars:
            current = (current + " " + sentence).lstrip()
        else:
            if current:
                chunks.append(current)
            # sentence itself longer than max_chars — hard split on spaces
            while len(sentence) > max_chars:
                split_at = sentence.rfind(" ", 0, max_chars)
                if split_at == -1:
                    split_at = max_chars
                chunks.append(sentence[:split_at])
                sentence = sentence[split_at:].lstrip()
            current = sentence
    if current:
        chunks.append(current)
    return chunks


def _tts_openai_chunk(text: str, api_key: str, voice: str, model: str,
                      instructions: str = "") -> bytes:
    url  = "https://api.openai.com/v1/audio/speech"
    body = {
        "model": model,
        "input": text,
        "voice": voice,
        "response_format": "mp3",
    }
    if model.startswith("tts-1"):
        # `speed` is a tts-1 family parameter; the gpt-4o TTS models steer pace
        # through `instructions` instead.
        body["speed"] = 0.95
    elif instructions:
        body["instructions"] = instructions
    payload = json.dumps(body).encode()
    req = urllib.request.Request(
        url,
        data    = payload,
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type":  "application/json",
        },
        method="POST",
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            err = e.read().decode(errors="replace")   # not `body` — that is the request
            if e.code == 429 and attempt < 3:
                wait = 2 ** (attempt + 2)
                print(f"         Rate limited, waiting {wait}s...", end="", flush=True)
                time.sleep(wait)
            else:
                raise RuntimeError(f"OpenAI TTS HTTP {e.code}: {err[:300]}")
    raise RuntimeError("OpenAI TTS: max retries exceeded")


def tts_openai(text: str, api_key: str, voice: str, model: str,
               instructions: str = "") -> bytes:
    """Call OpenAI TTS, chunking text over the request limit. Returns MP3 bytes."""
    chunks = _split_text(text)
    parts  = [_tts_openai_chunk(c, api_key, voice, model, instructions) for c in chunks]
    return _join_mp3(parts)


def tts_elevenlabs(text: str, api_key: str, voice_id: str) -> bytes:
    """Call ElevenLabs TTS API, return MP3 bytes."""
    url     = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    payload = json.dumps({
        "text": text,
        "model_id": "eleven_multilingual_v2",
        "voice_settings": {
            "stability":        0.45,
            "similarity_boost": 0.75,
            "style":            0.30,
            "use_speaker_boost": True,
        },
    }).encode()
    req = urllib.request.Request(
        url,
        data    = payload,
        headers = {
            "xi-api-key":   api_key,
            "Content-Type": "application/json",
            "Accept":       "audio/mpeg",
        },
        method="POST",
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            if e.code == 429 and attempt < 3:
                wait = 2 ** (attempt + 2)
                print(f"         Rate limited, waiting {wait}s...", end="", flush=True)
                time.sleep(wait)
            else:
                raise RuntimeError(f"ElevenLabs TTS HTTP {e.code}: {body[:200]}")
    raise RuntimeError("ElevenLabs TTS: max retries exceeded")


async def tts_edge(text: str, voice: str) -> bytes:
    """Call edge-tts, return MP3 bytes via temp file."""
    import tempfile
    try:
        import edge_tts
    except ImportError:
        print("Installing edge-tts...")
        subprocess.run([sys.executable, "-m", "pip", "install", "edge-tts", "-q"], check=True)
        import edge_tts

    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
        tmp = f.name
    try:
        comm = edge_tts.Communicate(text, voice)
        await comm.save(tmp)
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def mp3_to_mp4(mp3_bytes: bytes, out_path: str, apply_eq: bool) -> bool:
    """Encode raw TTS MP3 bytes to the final deliverable.

    Target is inferred from out_path's extension:
      .mp4  AAC 192k in MP4 — the default for this repo's own output/
      .mp3  MP3 24 kHz mono 160k — matches the CCA series files already
            published in the CCA-AI-Training- player, so both series decode
            identically in the same <audio> element

    The MP3 path re-encodes rather than passing the API bytes through, because
    the EQ/loudnorm chain has to be applied for the two series to sit at the
    same loudness. Without ffmpeg the raw bytes are saved unprocessed.
    """
    # Write temp MP3
    tmp_mp3 = out_path.replace(".mp4", "_tmp.mp3").replace(".mp3", "_tmp.mp3")
    with open(tmp_mp3, "wb") as f:
        f.write(mp3_bytes)

    want_mp3 = out_path.endswith(".mp3")
    try:
        af_flag = ["-af", FFMPEG_EQ] if apply_eq else []
        if want_mp3:
            codec = ["-c:a", "libmp3lame", "-b:a", "160k", "-ar", "24000", "-ac", "1"]
        else:
            codec = ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
        cmd = ["ffmpeg", "-y", "-i", tmp_mp3] + af_flag + codec + [out_path]
        r = subprocess.run(cmd, capture_output=True, timeout=180)
        return r.returncode == 0 and os.path.exists(out_path)
    except FileNotFoundError:
        # ffmpeg not installed — save the unprocessed API bytes as MP3
        mp3_out = out_path.replace(".mp4", ".mp3")
        if os.path.abspath(mp3_out) != os.path.abspath(tmp_mp3):
            os.rename(tmp_mp3, mp3_out)
        return True
    except Exception as e:
        print(f"\n         ffmpeg error: {e}")
        return False
    finally:
        try:
            os.remove(tmp_mp3)
        except OSError:
            pass


# ── Main ──────────────────────────────────────────────────────────────────────

async def run(args):
    output_dir = args.output_dir or os.environ.get("OUTPUT_DIR", os.path.join(os.path.dirname(__file__), "output"))
    os.makedirs(output_dir, exist_ok=True)

    try:
        ffmpeg_ok = subprocess.run(
            ["ffmpeg", "-version"], capture_output=True
        ).returncode == 0
    except FileNotFoundError:
        ffmpeg_ok = False
    # Without ffmpeg there is no encoder, so MP4 is not on the table whatever
    # was asked for.
    out_ext = ".mp3" if (args.format == "mp3" or not ffmpeg_ok) else ".mp4"

    print(f"\nProvider:  {args.provider.upper()}")
    print(f"Voice:     {args.voice}")
    if args.provider == "openai":
        print(f"Model:     {args.model}")
    print(f"Output:    {output_dir}")
    if not ffmpeg_ok:
        fmt_desc = "MP3, unprocessed (ffmpeg not found)"
    elif out_ext == ".mp3":
        fmt_desc = "MP3 24 kHz mono 160k (CCA player-compatible)"
    else:
        fmt_desc = "MP4 (AAC 192k)"
    print(f"Format:    {fmt_desc}")
    print(f"EQ:        {'on (podcast loudnorm)' if args.eq else 'off'}")
    if args.provider == "openai" and args.instructions and not args.model.startswith("tts-1"):
        print(f"Delivery:  {args.instructions[:60]}...")
    print()

    lessons = load_lessons()
    total   = len(lessons)
    ok_count = 0
    failed  = []

    for i, lesson in enumerate(lessons, 1):
        slug      = lesson["slug"]
        num       = lesson["num"]
        out_path  = os.path.join(output_dir, f"Episode_{num:02d}_{slug}{out_ext}")

        if SKIP_EXISTING and os.path.exists(out_path) and os.path.getsize(out_path) > 10_000:
            print(f"[{i:02d}/{total}] SKIP  {os.path.basename(out_path)}")
            ok_count += 1
            continue

        title = lesson["title"]
        print(f"[{i:02d}/{total}] {title[:56]}...", end="", flush=True)
        t0 = time.time()

        text = lesson["text"].strip()

        try:
            if args.provider == "openai":
                mp3 = tts_openai(text, args.api_key, args.voice, args.model,
                                 args.instructions)
            elif args.provider == "elevenlabs":
                mp3 = tts_elevenlabs(text, args.api_key, args.voice)
            else:  # edge
                mp3 = await tts_edge(text, args.voice)

            saved = mp3_to_mp4(mp3, out_path, args.eq)

            # If ffmpeg wasn't available, the output path became .mp3
            actual = out_path if os.path.exists(out_path) else out_path.replace(".mp4", ".mp3")
            kb   = os.path.getsize(actual) // 1024
            secs = time.time() - t0
            print(f"  OK  {kb:,} KB  {secs:.1f}s")
            ok_count += 1

        except Exception as e:
            print(f"  FAIL  {e}")
            failed.append(num)

        await asyncio.sleep(0.3)   # polite pause between API calls

    print()
    print("=" * 60)
    print(f"Done: {ok_count}/{total} episodes")
    if failed:
        print(f"Failed: {failed}  -- re-run to retry")
    print(f"Output: {output_dir}")
    print("=" * 60)

    # Cost estimate
    if args.provider == "openai":
        total_chars = sum(len(l["text"]) for l in lessons)
        # Indicative USD per million input characters. Verify against current
        # OpenAI pricing before quoting a figure to anyone.
        rate = {"tts-1-hd": 30.0, "tts-1": 15.0, "gpt-4o-mini-tts": 12.0}.get(args.model, 30.0)
        cost = total_chars / 1_000_000 * rate
        print(f"\nEstimated API cost: ${cost:.2f}  ({total_chars:,} chars @ {args.model}, "
              f"~${rate:.0f}/M chars — indicative, not a quote)")
    elif args.provider == "elevenlabs":
        total_chars = sum(len(l["text"]) for l in lessons)
        print(f"\nEstimated character usage: {total_chars:,}")


def main():
    p = argparse.ArgumentParser(
        description="Render the Agent Engineering, Demystified episodes to audio.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python generate_podcasts_hd.py --provider openai --api-key sk-abc123
  python generate_podcasts_hd.py --provider openai --api-key sk-abc123 --voice echo
  python generate_podcasts_hd.py --provider elevenlabs --api-key sk_abc123
  python generate_podcasts_hd.py --provider edge --voice en-US-AndrewNeural
  python generate_podcasts_hd.py --provider openai --model gpt-4o-mini-tts
  python generate_podcasts_hd.py --provider openai --episodes 2
        """,
    )
    p.add_argument("--provider",   default="openai",
                   choices=["openai", "elevenlabs", "edge"],
                   help="TTS provider (default: openai)")
    p.add_argument("--api-key",    default=os.environ.get("OPENAI_API_KEY") or os.environ.get("ELEVENLABS_API_KEY", ""),
                   help="API key (or set OPENAI_API_KEY / ELEVENLABS_API_KEY env var)")
    p.add_argument("--voice",      default=None,
                   help="Voice name/ID (provider-specific, see defaults below)")
    p.add_argument("--model",      default="tts-1-hd",
                   choices=["tts-1-hd", "tts-1", "gpt-4o-mini-tts"],
                   help="OpenAI model: tts-1-hd (proven default), tts-1 "
                        "(faster/cheaper), gpt-4o-mini-tts (accepts --instructions)")
    p.add_argument("--instructions", default=DEFAULT_INSTRUCTIONS,
                   help="Delivery steering, gpt-4o-mini-tts only; the tts-1 "
                        "family ignores it and uses a fixed speed of 0.95")
    p.add_argument("--output-dir", default=None,
                   help="Output directory (default: ./output/ next to this script)")
    p.add_argument("--format",     default="mp4", choices=["mp4", "mp3"],
                   help="mp4 = AAC 192k (default); mp3 = 24 kHz mono 160k, "
                        "matching the CCA series files in the player repo")
    p.add_argument("--no-eq",      dest="eq", action="store_false", default=True,
                   help="Skip ffmpeg EQ / loudnorm processing")
    p.add_argument("--episodes",   nargs="+", type=int, default=None,
                   help="Only regenerate specific episode numbers, e.g. --episodes 1 3 5")
    args = p.parse_args()

    # Default voices per provider
    if args.voice is None:
        args.voice = {
            "openai":     "onyx",              # Deep, authoritative, clear
            "elevenlabs": "pNInz6obpgDQGcFmaJgB",  # Adam — natural male
            "edge":       "en-US-AndrewNeural",    # Better than GuyNeural
        }[args.provider]

    if args.provider in ("openai", "elevenlabs") and not args.api_key:
        p.error(f"--api-key required for provider '{args.provider}' (or set env var)")

    # Filter episodes if --episodes specified
    if args.episodes:
        global load_lessons
        original_load = load_lessons
        def filtered_load():
            return [l for l in original_load() if l["num"] in args.episodes]
        load_lessons = filtered_load

    asyncio.run(run(args))


if __name__ == "__main__":
    main()
