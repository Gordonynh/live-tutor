"""Live answers. v0.1 (§9.2): no model; answers are the pre-authored qa branches of the lesson."""

from .brain import THRESHOLD, QaBrain, QaMatch, brain_factory, match_qa, normalize, score

__all__ = ["THRESHOLD", "QaBrain", "QaMatch", "brain_factory", "match_qa", "normalize", "score"]
