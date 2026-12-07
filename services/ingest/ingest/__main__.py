"""Debug CLI: `scripts/py-ingest python -m ingest <image-or-pdf>` prints the model digest."""

import sys
from pathlib import Path

from .index import build, summary


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    built = build(Path(sys.argv[1]).read_bytes())
    print(summary(built.index, built.kind))
    return 0


if __name__ == "__main__":
    sys.exit(main())
