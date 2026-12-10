"""In-process fakes of the v0.4 provider layer, so the model-use and voice builders can work before
(and independently of) the real ProviderHub. Same interface as ``tutor.providers.ProviderHub``'s
resolution half (docs/handoff/V04-DESIGN.md §3.1).

    chat = FakeChat(lambda req: "> 好。")
    hub = FakeHub({"answerer": ("fake", "fake-chat")}, chat=chat)
    r = hub.resolve("answerer"); client = hub.chat_client(r.connection)
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence

from contracts import RoleBinding, SttPort, TtsPort

from ..providers.base import ChatRequest, ChatResult, ProviderError, ResolvedConnection, ResolvedRole

Reply = str | Exception | Callable[[ChatRequest], str]


class FakeChat:
    """``replies``: one per call (the last repeats), an Exception to raise, or a function of the request.
    ``stream`` yields the reply in ``chunk``-character deltas. Every request is kept in ``calls``."""

    name = "fake"

    def __init__(self, replies: Reply | Sequence[Reply], chunk: int = 3) -> None:
        self.replies = list(replies) if isinstance(replies, (list, tuple)) else [replies]
        self.chunk = chunk
        self.calls: list[ChatRequest] = []

    def _next(self, req: ChatRequest) -> str:
        self.calls.append(req)
        r = self.replies[min(len(self.calls), len(self.replies)) - 1]
        if isinstance(r, Exception):
            raise r
        return r(req) if callable(r) else r

    async def chat(self, req: ChatRequest) -> ChatResult:
        return ChatResult(text=self._next(req), finish="stop", model=req.model)

    async def stream(self, req: ChatRequest) -> AsyncIterator[str]:
        text = self._next(req)
        for i in range(0, len(text), self.chunk):
            yield text[i:i + self.chunk]

    async def aclose(self) -> None:
        return None


class FakeHub:
    """``roles``: role → (connection id, model). Every connection is an openai-kind fake."""

    def __init__(self, roles: dict[str, tuple[str, str]] | None = None, *, chat: FakeChat | None = None,
                 tts: TtsPort | None = None, stt: SttPort | None = None, aligner: SttPort | None = None) -> None:
        self.roles = dict(roles or {})
        self.chat = chat or FakeChat("好。")
        self._tts, self._stt, self._aligner = tts, stt, aligner

    def connection(self, conn_id: str) -> ResolvedConnection | None:
        return ResolvedConnection(id=conn_id, name=conn_id, kind="openai", base_url="http://fake.test/v1", api_key="k")

    def resolve(self, role: str) -> ResolvedRole | None:
        if role not in self.roles:
            return None
        conn_id, model = self.roles[role]
        return ResolvedRole(role=role, connection=self.connection(conn_id),  # type: ignore[arg-type]
                            binding=RoleBinding(connection=conn_id, model=model), source="settings")

    def chat_client(self, conn: ResolvedConnection) -> FakeChat:
        return self.chat

    def tts(self) -> TtsPort | None:
        return self._tts

    def stt(self) -> SttPort | None:
        return self._stt

    def aligner(self) -> SttPort | None:
        return self._aligner


__all__ = ["FakeChat", "FakeHub", "ProviderError"]
