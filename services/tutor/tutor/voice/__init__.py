"""Live session (WP5): WebSocket ``/ws/session`` with a pluggable brain.

    from tutor.voice import create_router
    app.include_router(create_router(lambda lesson_id: brain_for(lesson_id), tts_name=tts.name))
"""

from .asr import BROWSER_ASR, AsrPort
from .brain import AskContext, Brain, BrainFactory, EchoBrain
from .echo import ECHO_THRESHOLD, echo_similarity, is_echo, normalize
from .session import Session, create_router

__all__ = [
    "BROWSER_ASR", "ECHO_THRESHOLD", "AskContext", "AsrPort", "Brain", "BrainFactory", "EchoBrain",
    "Session", "create_router", "echo_similarity", "is_echo", "normalize",
]
