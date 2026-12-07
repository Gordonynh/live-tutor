"""Stand-alone session server with the EchoBrain, for working on the page without the full app:

    scripts/py python -m tutor.voice --lesson fixtures/golden/p01.lesson.json --port 7860
"""

from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from contracts import Lesson

from . import EchoBrain, create_router


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m tutor.voice")
    ap.add_argument("--lesson", type=Path, help="lesson.json, enables echo detection and resume positions")
    ap.add_argument("--port", type=int, default=7860)
    args = ap.parse_args()
    lesson = Lesson.model_validate_json(args.lesson.read_text("utf-8")) if args.lesson else None
    app = FastAPI(title="live-tutor voice (echo)")
    app.include_router(create_router(lambda lesson_id: EchoBrain(lesson)))
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
