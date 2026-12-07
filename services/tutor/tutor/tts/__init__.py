"""TTS behind ``contracts.ports.TtsPort`` (WP5).

    from tutor.tts import EdgeTts, FallbackTts, SilentTts, TtsError

    tts = FallbackTts(EdgeTts())            # edge-tts; a sentence it cannot voice comes back silent
    r = await tts.synthesize("先看题目。")    # TtsResult{audio, mime, dur, words[TtsWord{text,t0,t1}]}
"""

from contracts.ports import TtsPort, TtsResult, TtsWord

from .align import align_words, coverage
from .base import TtsError, TtsUnavailable
from .edge import DEFAULT_VOICE, EdgeTts
from .fallback import FallbackTts
from .mp3 import mp3_duration_ms
from .silent import SilentTts, interp_times

__all__ = [
    "DEFAULT_VOICE", "EdgeTts", "FallbackTts", "SilentTts", "TtsError", "TtsPort", "TtsResult",
    "TtsUnavailable", "TtsWord", "align_words", "coverage", "interp_times", "mp3_duration_ms",
]
