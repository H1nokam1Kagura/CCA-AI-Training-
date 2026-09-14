#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
normalize_loudness.py — bring every episode MP3 in this repo to one loudness.

Why this exists
---------------
The 16 CCA episodes were published between -23.9 and -27.5 LUFS, and the
3 Agent Engineering episodes were rendered at -16.4 LUFS. In a single player
that is an 8-11 LU jump when you cross from one series to the other, and the
CCA set is not internally consistent either: 3.6 LU of spread within the
series. This normalises all of them to -16 LUFS integrated, true peak at or
below -1 dBTP, the usual podcast delivery target.

Measured gain, not loudnorm
---------------------------
loudnorm is the obvious tool and it does not work on this material. Several of
these files pair quiet speech with a near-0 dBFS transient, so the linear
correction loudnorm wants would clip; it silently falls back to dynamic mode
and lands over a decibel light. Instead each file is measured, then re-encoded
with a flat gain and a limiter, which moves integrated loudness by exactly the
gain applied.

Limiting happens on 4x oversampled audio
----------------------------------------
alimiter caps SAMPLE peak, and capping sample peak does not cap TRUE peak. An
earlier version of this script limited to -1.5 dBFS at 24 kHz and produced
files measuring up to +2.2 dBTP — the inter-sample peaks between those samples
go higher than the samples themselves, and the MP3 encoder adds overshoot on
top. Resampling to 96 kHz before the limiter puts those inter-sample peaks onto
real samples where the limiter can act on them.

Both loudness and true peak are acceptance criteria: a re-encode that misses
either is not installed, and the original is left untouched. Verify any file
independently with:

    ffmpeg -i <file> -filter_complex ebur128=peak=true -f null -

Format is preserved: MP3, 24 kHz, mono, 160 kbps.

Usage
-----
    python normalize_loudness.py --dry-run      # measure only, change nothing
    python normalize_loudness.py                # normalise in place
    python normalize_loudness.py --file X.mp3   # one file

Each re-encode is one further lossy generation on the existing CCA files. The
gain is iterated but always re-encoded FROM THE ORIGINAL, so the installed file
is one generation off its original no matter how many attempts that took. The
originals remain in git history, and files already on target are skipped.
"""

import argparse
import glob
import os
import shutil
import subprocess
import sys
import tempfile

TARGET_I    = -16.0     # LUFS integrated
TARGET_TP   = -1.5      # dBTP aimed for
MAX_TP      = -1.0      # dBTP hard ceiling for acceptance
TOLERANCE   = 0.5       # LU; a file already this close is left alone
ACCEPT_I    = 0.5       # LU; refuse to install a miss larger than this
CONVERGED   = 0.15      # LU; good enough to stop iterating

MP3_ARGS = ["-c:a", "libmp3lame", "-b:a", "160k", "-ar", "24000", "-ac", "1"]


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=600)


def measure(path):
    """Return (integrated LUFS, true peak dBTP) for a file."""
    r = run(["ffmpeg", "-hide_banner", "-nostats", "-i", path,
             "-filter_complex", "ebur128=peak=true", "-f", "null", "-"])
    loudness = peak = None
    for line in reversed(r.stderr.splitlines()):
        s = line.strip()
        if peak is None and s.startswith("Peak:") and ("dBTP" in s or "dBFS" in s):
            peak = float(s.split()[1])
        if loudness is None and s.startswith("I:") and "LUFS" in s:
            loudness = float(s.split()[1])
        if loudness is not None and peak is not None:
            break
    return loudness, peak


def encode(src, dst, gain_db, ceiling_db):
    """Encode src -> dst with a flat gain and an oversampled true-peak limiter."""
    # level=disabled matters more than anything else here. alimiter's `level`
    # option defaults to ON and auto-levels the output UP to the limit, so with
    # it enabled the ceiling stops being a ceiling: sweeping -1.5 -> -9 dB left
    # true peak pinned at 0.0 dBTP and made the file progressively LOUDER
    # (-16.3 -> -12.4 LUFS). Disabled, the filter only attenuates peaks above
    # the limit, which is the job.
    limit = 10 ** (ceiling_db / 20.0)          # alimiter wants linear amplitude
    af = (f"volume={gain_db:.2f}dB,"
          f"aresample=96000,"
          f"alimiter=level_in=1:level_out=1:level=disabled:limit={limit:.4f},"
          f"aresample=24000")
    r = run(["ffmpeg", "-y", "-hide_banner", "-nostats", "-i", src,
             "-af", af] + MP3_ARGS + [dst])
    if r.returncode != 0 or not os.path.exists(dst) or not os.path.getsize(dst):
        raise RuntimeError(f"ffmpeg failed on {src}: {r.stderr[-400:]}")


def normalize(path, force=False):
    """Normalise one file in place. Returns (before_I, after_I, after_TP)."""
    before, before_tp = measure(path)
    if before is None:
        raise RuntimeError(f"could not measure {path}")

    if not force and abs(before - TARGET_I) <= TOLERANCE and before_tp <= MAX_TP:
        return before, before, before_tp      # on target; do not re-encode

    fd, tmp = tempfile.mkstemp(suffix=".mp3", dir=os.path.dirname(path) or ".")
    os.close(fd)
    best_path = tmp + ".best"
    try:
        gain    = TARGET_I - before
        ceiling = TARGET_TP
        best    = None                        # (error, I, TP)

        for _ in range(6):
            encode(path, tmp, gain, ceiling)
            got, tp = measure(tmp)
            if got is None or tp is None:
                raise RuntimeError(f"could not measure the re-encode of {path}")

            err = abs(got - TARGET_I)
            # Only a result that also respects the peak ceiling can be "best";
            # a loud-but-clipping encode is not a candidate.
            if tp <= MAX_TP and (best is None or err < best[0]):
                best = (err, got, tp)
                shutil.copyfile(tmp, best_path)
                if err <= CONVERGED:
                    break

            if tp > MAX_TP:
                ceiling -= (tp - TARGET_TP)    # pull the ceiling down past the over
            if err > CONVERGED:
                gain += TARGET_I - got         # correct by the loudness residual

        if best is None:
            raise RuntimeError(
                "no attempt satisfied the peak ceiling; original left untouched")
        err, got, tp = best
        if err > ACCEPT_I:
            raise RuntimeError(
                f"best attempt reached {got:.1f} LUFS, outside {ACCEPT_I} LU of "
                f"{TARGET_I}; original left untouched")
        shutil.move(best_path, path)
        return before, got, tp
    finally:
        for f in (tmp, best_path):
            if os.path.exists(f):
                os.remove(f)


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="measure only")
    p.add_argument("--file", default=None, help="normalise a single file")
    p.add_argument("--force", action="store_true",
                   help="re-encode even if already within tolerance")
    args = p.parse_args()

    if shutil.which("ffmpeg") is None:
        sys.exit("ERROR: ffmpeg not on PATH.")

    files = [args.file] if args.file else sorted(
        glob.glob("Lesson_*.mp3") + glob.glob("Episode_*.mp3"))
    if not files:
        sys.exit("ERROR: no Lesson_*.mp3 or Episode_*.mp3 found here.")

    print(f"Target: {TARGET_I} LUFS, true peak <= {MAX_TP} dBTP   files: {len(files)}")
    print(f"Mode:   {'DRY RUN (no writes)' if args.dry_run else 'normalise in place'}\n")

    changed = skipped = failed = 0
    for f in files:
        if args.dry_run:
            i, tp = measure(f)
            ok = abs(i - TARGET_I) <= TOLERANCE and tp <= MAX_TP
            print(f"  {f:<58} {i:>7.1f} LUFS  {tp:>5.1f} dBTP   "
                  f"{'on target' if ok else 'would normalise'}")
            continue
        try:
            before, after, tp = normalize(f, force=args.force)
        except Exception as e:
            print(f"  {f:<58} FAILED: {e}")
            failed += 1
            continue
        if before == after:
            print(f"  {f:<58} {before:>7.1f} LUFS  {tp:>5.1f} dBTP   skipped (on target)")
            skipped += 1
        else:
            print(f"  {f:<58} {before:>7.1f} -> {after:>6.1f} LUFS  {tp:>5.1f} dBTP")
            changed += 1

    if not args.dry_run:
        print(f"\nNormalised {changed}, skipped {skipped}, failed {failed}.")
        if failed:
            sys.exit(1)


if __name__ == "__main__":
    main()
