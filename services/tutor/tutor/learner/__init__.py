"""Learner profile and long-term memory (docs/V10-ARCH.md; v1.0).

Everything about one person lives in ``data/learner.db`` (``db.LearnerDB``), apart from the library and the lesson
cache: lessons stay shared and no learner data ever reaches a lesson-writing prompt (§0.1). Layers: evidence → topic
stats → memory entries (§4). WP10-0 ships the database and ids; the later work packages add the evidence sink and
REST (WP10-A), stats and recommendations (WP10-B), entries and consolidation (WP10-C) and the ``<learner>`` block of
live answers (WP10-D). Nothing in this package logs a question's words, an entry's or profile's text, or question
text.
"""

from .db import DB_NAME, DEFAULT_NAME, LearnerDB, MigrationError

__all__ = ["DB_NAME", "DEFAULT_NAME", "LearnerDB", "MigrationError"]
