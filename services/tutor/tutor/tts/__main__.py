"""Manual check:  scripts/py python -m tutor.tts "先看题目。" -o /tmp/a.mp3"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from . import EdgeTts, TtsError, coverage


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m tutor.tts")
    ap.add_argument("text", help="text to speak, or @file to read it from a file")
    ap.add_argument("-o", "--out", type=Path, help="write the MP3 here")
    ap.add_argument("--voice", default=None)
    args = ap.parse_args()
    text = Path(args.text[1:]).read_text("utf-8") if args.text.startswith("@") else args.text
    try:
        r = asyncio.run((EdgeTts(args.voice) if args.voice else EdgeTts()).synthesize(text))
    except TtsError as e:
        print(f"tts failed: {e}", file=sys.stderr)
        return 1
    for w in r.words:
        print(f"{w.t0:6d} {w.t1:6d}  {w.text}")
    print(f"dur {r.dur} ms, {len(r.audio)} bytes, {len(r.words)} words, coverage {coverage(text, r.words):.1%}")
    if args.out:
        args.out.write_bytes(r.audio)
    return 0


if __name__ == "__main__":
    sys.exit(main())
