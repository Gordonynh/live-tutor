"""Build a TtsPort for the ``tts`` role (v0.4, docs/V04-ARCH.md §5.1). Called by ``ProviderHub.tts()``
and by the voice settings routes.

Dispatch (first match):

| connection                                                   | adapter                         | words      |
|--------------------------------------------------------------|---------------------------------|------------|
| ``kind == "anthropic"``                                      | none: no speech API → error     | —          |
| 百炼 (preset ``dashscope`` or an ``*.aliyuncs.com`` host), ``cosyvoice-*`` | ``vendor_dashscope.DashScopeTts`` (WebSocket) | engine |
| 豆包语音 (host ``openspeech.bytedance.com``, or preset ``volcengine`` with ``seed-tts*`` / ``seed-icl*`` / ``volc.*``) | ``vendor_volcengine.VolcengineTts`` (SSE) | engine |
| MiniMax (preset ``minimax`` or a minimax host), ``speech-*`` | ``vendor_minimax.MiniMaxTts``    | none       |
| any other ``openai`` connection                              | ``openai_compat.OpenAICompatTts`` (``/audio/speech``) | none |

"none" means ``AlignedTts`` (when the ``align`` role is set) or bake's interpolation gives the timings.
"""

from __future__ import annotations

from contracts import RoleBinding, TtsPort

from ..providers.base import ResolvedConnection
from .speech_http import speech_error


def make_tts(conn: ResolvedConnection, binding: RoleBinding) -> TtsPort:
    """``name`` of the result is ``"<connection id>:<model>:<voice>"`` (it keys the TTS cache, so a
    different voice never reuses another voice's audio; a non-default speed adds ``@<speed>x``).
    Raises ProviderError for a connection without speech (``anthropic``)."""
    if conn.kind == "anthropic":
        raise speech_error("unsupported", public="Anthropic 接口没有语音合成，请用 OpenAI 兼容的连接")
    model, voice, speed = binding.model, binding.voice, binding.speed
    from . import vendor_dashscope, vendor_minimax, vendor_volcengine
    from .openai_compat import OpenAICompatTts

    if vendor_dashscope.is_dashscope_tts(conn, model):
        return vendor_dashscope.DashScopeTts(conn, model, voice, speed=speed)
    if vendor_volcengine.is_volcengine_tts(conn, model):
        return vendor_volcengine.VolcengineTts(conn, model, voice, speed=speed)
    if vendor_minimax.is_minimax_tts(conn, model):
        return vendor_minimax.MiniMaxTts(conn, model, voice, speed=speed)
    return OpenAICompatTts(conn, model, voice, speed=speed)
