#!/usr/bin/env python3
"""Name guard: fail when a name in this repository matches the table of reserved names.

Background (MVP-ARCH §11): protocol, grammar and interface names here must not
use any name from a table of reserved names. The table below stores them only as
SHA-256 digests of the normalised names, never the names themselves, so the plain names never
enter the repository. Each entry carries the name to use instead, so a failure tells you what to write.

What is checked: every identifier-like chunk (letters, digits, ``_``, ``-``) in every text file
under ROOTS, including comments, strings, JSON keys and CSS classes. A chunk is split into words
at ``_``, ``-``, camelCase and letter/digit boundaries; every run of up to MAX_RUN consecutive
words is lower-cased, joined and hashed. So ``fooBar``, ``foo_bar`` and ``FOO-BAR`` are the same
name, and a listed word is found inside ``currentFoo`` or ``foo_of`` as well.

Exemptions: a listed word that is unavoidable (a third-party API member, say) is allowed on a
line that carries ``names-ok: <reason>``. Keep them rare; wrap the foreign name once instead of
exempting every use. Exempted lines are counted in the summary.

    scripts/py python scripts/check-names.py            # check the repository
    scripts/py python scripts/check-names.py --digest   # read names on stdin, print table rows
    scripts/py python scripts/check-names.py --root DIR  # check another tree (testing)

Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Directories and files that define or document our names. docs/GITHUB-SURVEY.md is a survey of
# third-party projects in plain English and is not a specification, so it is left out.
ROOTS = ["apps", "packages", "services", "fixtures", "scripts", "config", "docs/V02-ARCH.md", "docs/V03-ARCH.md",
         "docs/V04-ARCH.md", "docs/V05-ARCH.md", "docs/V09-ARCH.md", "docs/V10-ARCH.md", "docs/V11-ARCH.md",
         "docs/V12-ARCH.md", "docs/V13-ARCH.md", "docs/V14-ARCH.md",
         "docs/GLOSSARY-V05.md", ".env.example", "README.md", "docs/MVP-ARCH.md", "docs/handoff"]
SKIP_DIRS = {"node_modules", "dist", "build", ".venv", "__pycache__", ".pytest_cache", ".vite",
             "test-results", "playwright-report", ".results", "__screenshots__", ".git"}
SKIP_FILES = {"uv.lock", "pnpm-lock.yaml", "package-lock.json"}  # third-party package names
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".mp3", ".wav", ".ogg",
                 ".onnx", ".wasm", ".woff", ".woff2", ".ttf", ".otf", ".zip", ".gz", ".pyc"}
MAX_RUN = 4
PRAGMA = re.compile(r"names-ok:\s*\S")

# digest of the normalised name -> what to write instead.
# Sources: collisions reviewed in the design phase, the v0.1 review (defect 2), and
# regular inflections of those stems. Add rows with --digest; never add the plain name.
DENY: dict[str, str] = {
    # --- unit of the lesson script and of the display list
    "f9eeb63bf773f4b0854dae2f22b7c57a8cd129443f1712c46e7344e3b05f1149": "stanza",
    "d5803722f3983afbfa30b24a1ea991d1b2cb78805311b360128269ef495105af": "stanzas",
    # --- getter of the audible clock
    "144fc80531d9ab9a3199d87429d09408d2c2d8b157747790d5fc79a0dadd69a9": "another getter name (earPos, say; the runtime uses Clock.now)",
    # --- material mark style
    "476994559e873a621c524b49c195ad4d14876ac168022ae43c0b3fe2868d82ef": "shade",
    "d96f4e52222206088f734750f744de3ad773e94c3d03b06459ef8c6090f5c202": "shades",
    # --- error-cause enum values (not used in v0.1)
    "0b6f395ca14ac202374d5cff678b71157d0bef7e00c3045e9b80aab4ffb85276": "polarity",
    "e259202cf023eab7796e37ae870c07f3034381e23084c6ee8907675b62c22fdd": "polarity",
    "da5e11efa36720a4211ac89acf1479952e99b35636f006a70bcede07495289d6": "notion",
    "d78523ad4a6a736cef7d6dba788a47916ca7253bc956ec5395691de076089136": "notions",
    # --- board text verb / text role
    "edb465624291e4053c6c5ea4b7eb320dec773e10a57d26b95dcf0564f8e310f8": "remark (text role) or jot (verb)",
    "ab5aa97074c454a0632057e704220d9a6678fbf773a0a5806fc09b8173b07309": "remarks",
    # --- lowering the playback volume while the student may be speaking
    "2d2370db2447ff8cf4f3accd68c85aa119a9c893effd200a9b69176e9fc5eb98": "dip",
    "c1bbfe449f1639e45aa3b4f75eb861e608b9e466b61da04cc256dad0e86775cb": "dips",
    "ecbdf6cb6870aa9304d138f89e9afe81e090e348668bbd7ce6d98724eb073337": "dipped",
    "26dfbee46f404c0e5da1d7c165e3f0488fdb497f46d716e209ae7e0fb38693b5": "dipping",
    "11c54d5683832ae72384079dbb54e7aab98d91571b87b4093ab3f7ac8749bd97": "dip with volume 1",
    "09120f9c1b943000b4fbf02e52e217f18800107941ac1548eb036b24a10cc510": "dip with volume 1",
    "018960801bffe16d15c70a62c06e043452ac4bfe902672d82b1bea5f9a47d5e9": "dip with volume 1",
    "31ecdc4dd9e7d829a72a745bf951b7d966c0487a58fa2756f02ae1dbf8f1288d": "dip with volume 1",
    # --- first frame of a session
    "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824": "greet",
}

CHUNK = re.compile(r"[A-Za-z0-9_\-]+")
WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")


def digest(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()


def normalise(name: str) -> str:
    return re.sub(r"[_\-\s]", "", name).lower()


def words_of(chunk: str) -> list[str]:
    return [w.lower() for w in WORD.findall(chunk)]


_seen: dict[str, str | None] = {}


def lookup(name: str) -> str | None:
    """Replacement hint when the normalised name is listed, else None."""
    if name not in _seen:
        _seen[name] = DENY.get(digest(name))
    return _seen[name]


def hits_in(line: str) -> list[tuple[str, str]]:
    """(chunk, hint) for every listed name on the line."""
    out = []
    for chunk in CHUNK.findall(line):
        words = words_of(chunk)
        found = None
        for n in range(1, min(MAX_RUN, len(words)) + 1):
            for i in range(len(words) - n + 1):
                found = found or lookup("".join(words[i:i + n]))
        if found:
            out.append((chunk.strip("-_"), found))
    return out


def files_under(root: Path):
    for entry in ROOTS:
        top = root / entry
        if top.is_file():
            yield top
            continue
        if not top.is_dir():
            continue
        for path in sorted(top.rglob("*")):
            rel = path.relative_to(root)
            if not path.is_file() or path.is_symlink():
                continue
            if any(part in SKIP_DIRS or part.endswith(".egg-info") for part in rel.parts[:-1]):
                continue
            if path.name in SKIP_FILES or path.suffix.lower() in SKIP_SUFFIXES:
                continue
            yield path


def check(root: Path) -> int:
    bad: list[str] = []
    n_files = n_exempt = 0
    for path in files_under(root):
        data = path.read_bytes()
        if b"\0" in data[:4096]:
            continue  # binary
        n_files += 1
        rel = path.relative_to(root)
        for no, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
            found = hits_in(line)
            if not found:
                continue
            if PRAGMA.search(line):
                n_exempt += 1
                continue
            for chunk, hint in found:
                bad.append(f"{rel}:{no}: `{chunk}` is in the name table; use: {hint}")
    for line in bad:
        print(line)
    status = "FAILED" if bad else "ok"
    print(f"check-names: {status}: {n_files} files, {len(DENY)} table rows, "
          f"{len(bad)} hits, {n_exempt} exempted lines (names-ok)")
    if bad:
        print("Rename the name (see the hint), or, for a third-party API member only, mark the "
              "line with `names-ok: <reason>`.")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, default=REPO, help="tree to check (default: this repo)")
    ap.add_argument("--digest", action="store_true",
                    help="read names from stdin (one per line) and print DENY rows")
    args = ap.parse_args()
    if args.digest:
        for raw in sys.stdin:
            if raw.strip():
                print(f'    "{digest(normalise(raw.strip()))}": "",')
        return 0
    return check(args.root.resolve())


if __name__ == "__main__":
    sys.exit(main())
