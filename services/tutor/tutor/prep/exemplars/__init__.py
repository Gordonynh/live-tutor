"""Exemplar lessons for prep (docs/V12-ARCH.md): already prepared, verified lessons of similar problems shown to the
writer next to the hand-written example.

WP12-2: ``features`` (both sides' retrieval features, ``METHOD_WORDS``, the ``ops`` signature), ``eligible`` (which
lessons may be exemplars, with reason codes, §4) and ``source`` (the ``ExemplarSource`` protocol, ``ExemplarRow``,
``FolderExemplars``). Retrieval and cutting (WP12-4) live in ``retrieve`` / ``cut``.

Importing this package touches no disk and no database; nothing in it ever opens a learner's data.
"""

from .eligible import REASONS, Verdict, toolchain_digest
from .features import METHOD_WORDS, RETRIEVER, Features, LessonFeatures, lesson_features, ops_signature, query_features
from .source import ExemplarRow, ExemplarSource, FolderExemplars, build_row, freshen

__all__ = ["METHOD_WORDS", "REASONS", "RETRIEVER", "ExemplarRow", "ExemplarSource", "Features", "FolderExemplars",
           "LessonFeatures", "Verdict", "build_row", "freshen", "lesson_features", "ops_signature", "query_features",
           "toolchain_digest"]
