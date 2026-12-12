#!/usr/bin/env python3
"""Generate the v0.7 uplink test clips (fixtures/audio/*.wav and labels.json) on this machine.

Source and licence: every clip is synthetic adult Mandarin speech generated locally with the macOS
``say`` command (voices Tingting, zh_CN, and Meijia, zh_TW) and converted with ``afconvert``. No
recording of a person, no download, no minor's voice. Apple's macOS licence covers the system voices
for personal use on the Mac and does not allow redistributing their output, so the clips are NOT in
the repository (fixtures/audio/.gitignore): each developer machine generates its own, and the test
runners call ``--ensure`` first (scripts/test-all.sh, the vitest and Playwright global setups).

Silence around and between the phrases is digital zero added here, so the speech segments are known
by construction: each phrase is trimmed to its first / last sample above TRIM (about -54 dBFS) and
placed at a fixed offset. labels.json records those segments in samples and milliseconds (see
README.md for how they were checked); it is generated together with the clips, so a different macOS
voice version cannot leave labels and audio out of step.

    scripts/py python fixtures/audio/make_fixtures.py           # (re)write the clips (macOS only)
    scripts/py python fixtures/audio/make_fixtures.py --ensure  # write them only if any is missing;
                                                                # without macOS say: say so, exit 0
    scripts/py python fixtures/audio/make_fixtures.py --check   # rebuild in a temp dir and compare labels

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRIM = 66  # |sample| above this (Int16) counts as speech when trimming the say output

# name -> (rate, [("silence", ms) | ("say", voice, text)])
CLIPS: dict[str, tuple[int, list[tuple]]] = {
    "ask-tingting.wav": (16000, [
        ("silence", 1200), ("say", "Tingting", "老师，为什么二面角是这个角？"), ("silence", 1500)]),
    "two-meijia.wav": (16000, [
        ("silence", 1000), ("say", "Meijia", "等一下。"), ("silence", 1500),
        ("say", "Meijia", "我没听懂这一步。"), ("silence", 1200)]),
    "answer-tingting.wav": (16000, [
        ("silence", 1000), ("say", "Tingting", "负一"), ("silence", 1000)]),
    "ask-tingting-48k.wav": (48000, [
        ("silence", 800), ("say", "Tingting", "这一步是怎么来的？"), ("silence", 1000)]),
}


def synth(voice: str, text: str, rate: int, tmp: Path) -> list[int]:
    aiff, wav = tmp / "say.aiff", tmp / "say.wav"
    subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEI16@{rate}", "-c", "1", str(aiff), str(wav)], check=True)
    with wave.open(str(wav), "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == rate
        raw = w.readframes(w.getnframes())
    pcm = list(struct.unpack(f"<{len(raw) // 2}h", raw))
    loud = [i for i, s in enumerate(pcm) if abs(s) > TRIM]
    return pcm[loud[0]: loud[-1] + 1]


def build(out: Path) -> dict:
    labels: dict = {
        "source": "generated locally with macOS say (Tingting zh_CN, Meijia zh_TW) + afconvert; synthetic adult voices",
        "licence": "generated locally with macOS say; no third-party recording; no minors' voices",
        "trim_threshold_int16": TRIM,
        "clips": {},
    }
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for name, (rate, parts) in CLIPS.items():
            pcm: list[int] = []
            segs = []
            for part in parts:
                if part[0] == "silence":
                    pcm.extend([0] * (rate * part[1] // 1000))
                else:
                    _, voice, text = part
                    speech = synth(voice, text, rate, tmp)
                    segs.append({"voice": voice, "text": text, "start": len(pcm), "end": len(pcm) + len(speech),
                                 "start_ms": round(len(pcm) * 1000 / rate, 1),
                                 "end_ms": round((len(pcm) + len(speech)) * 1000 / rate, 1)})
                    pcm.extend(speech)
            with wave.open(str(out / name), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(struct.pack(f"<{len(pcm)}h", *pcm))
            labels["clips"][name] = {"rate": rate, "samples": len(pcm),
                                     "ms": round(len(pcm) * 1000 / rate, 1), "speech": segs}
    return labels


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="rebuild in a temp dir and compare the labels")
    ap.add_argument("--ensure", action="store_true", help="build only if a clip or labels.json is missing")
    args = ap.parse_args()
    if args.ensure and all((HERE / n).is_file() for n in [*CLIPS, "labels.json"]):
        return 0
    if not shutil.which("say") or not shutil.which("afconvert"):
        if args.ensure:
            print("fixtures/audio: macOS say / afconvert not available; tests that need the clips are skipped",
                  file=sys.stderr)
            return 0
        print("needs macOS say and afconvert", file=sys.stderr)
        return 2
    if args.check:
        with tempfile.TemporaryDirectory() as td:
            fresh = build(Path(td))
        old = json.loads((HERE / "labels.json").read_text("utf-8"))
        same = fresh["clips"] == old["clips"]
        print("labels match" if same else "labels differ (voice data changed?)")
        return 0 if same else 1
    labels = build(HERE)
    (HERE / "labels.json").write_text(json.dumps(labels, ensure_ascii=False, indent=2) + "\n", "utf-8")
    total = sum(p.stat().st_size for p in HERE.glob("*.wav"))
    print(f"wrote {len(CLIPS)} clips, {total} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
