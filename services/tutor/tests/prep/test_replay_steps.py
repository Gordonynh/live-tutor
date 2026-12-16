"""``ProviderModel(read_steps=…)`` (docs/V12-ARCH.md §10.3, WP12-0): only the listed accounting steps read the response
cache, every step still writes it; without the parameter every step reads, as before."""

from __future__ import annotations

import asyncio

from tutor.modelport import ModelRequest, Msg
from tutor.modelport.provider import ProviderModel
from tutor.testing.fakes import FakeChat, FakeHub

ROLES = {"lesson_writer": ("fake", "fake-writer"), "task": ("fake", "fake-task")}


def _req(step: str | None, text: str = "题目", *, prompt: str | None = None, role: str = "script") -> ModelRequest:
    return ModelRequest(role=role, system="sys", messages=[Msg(role="user", content=text)],
                        prompt=prompt or (f"{step}@v1" if step else None), step=step)


def _model(tmp_path, read_steps=None, replies=("答一",)) -> tuple[ProviderModel, FakeChat, list[dict]]:
    chat = FakeChat(list(replies))
    model = ProviderModel(FakeHub(ROLES, chat=chat), cache_dir=tmp_path / "answers", read_steps=read_steps)
    rows: list[dict] = []
    model.on_call = rows.append
    return model, chat, rows


async def _stream(model: ProviderModel, req: ModelRequest) -> str:
    return "".join([d async for d in model.stream(req)])


def test_default_reads_every_step(tmp_path):
    model, chat, rows = _model(tmp_path)
    assert model.read_steps is None
    for step in ("fig", "stanza"):
        assert asyncio.run(model.complete(_req(step))) == "答一"
        assert asyncio.run(model.complete(_req(step))) == "答一"
    assert len(chat.calls) == 2  # one per step, the repeats came from the cache
    assert [r["result"] for r in rows] == ["ok", "cached", "ok", "cached"]


def test_only_listed_steps_read_but_every_step_writes(tmp_path):
    first, chat1, _ = _model(tmp_path, replies=("旧",))
    for step in ("fig", "scheme", "stanza", "qa"):
        asyncio.run(first.complete(_req(step)))
    assert len(chat1.calls) == 4 and len(list((tmp_path / "answers").glob("*.txt"))) == 4

    model, chat, rows = _model(tmp_path, read_steps=("fig", "scheme"), replies=("新",))
    assert model.read_steps == frozenset({"fig", "scheme"})
    got = {step: asyncio.run(model.complete(_req(step))) for step in ("fig", "scheme", "stanza", "qa")}
    assert got == {"fig": "旧", "scheme": "旧", "stanza": "新", "qa": "新"}
    assert len(chat.calls) == 2  # stanza and qa went to the provider
    assert [(r["step"], r["result"]) for r in rows] == [("fig", "cached"), ("scheme", "cached"), ("stanza", "ok"),
                                                        ("qa", "ok")]
    # stanza and qa were written again: a reader of every step now gets the new answers
    reader, chat3, _ = _model(tmp_path, replies=("不该问",))
    assert asyncio.run(reader.complete(_req("stanza"))) == "新" and asyncio.run(reader.complete(_req("qa"))) == "新"
    assert chat3.calls == []


def test_an_empty_filter_reads_nothing(tmp_path):
    model, chat, _ = _model(tmp_path, read_steps=(), replies=("甲", "乙"))
    assert asyncio.run(model.complete(_req("fig"))) == "甲"
    assert asyncio.run(model.complete(_req("fig"))) == "乙"
    assert len(chat.calls) == 2 and len(list((tmp_path / "answers").glob("*.txt"))) == 1


def test_a_repair_counts_for_the_step_whose_prompt_it_resends(tmp_path):
    """``step_of``: a legacy repair (``repair@v2+fig@v3``, no ``step``) reads with fig."""
    req = _req(None, prompt="repair@v2+fig@v3", role="repair")
    writer, _, _ = _model(tmp_path, replies=("修",))
    asyncio.run(writer.complete(req))
    fig_only, chat, _ = _model(tmp_path, read_steps={"fig"}, replies=("不该问",))
    assert asyncio.run(fig_only.complete(req)) == "修" and chat.calls == []
    other, chat2, _ = _model(tmp_path, read_steps={"stanza"}, replies=("再问",))
    assert asyncio.run(other.complete(req)) == "再问" and len(chat2.calls) == 1


def test_streamed_requests_follow_the_filter(tmp_path):
    writer, _, _ = _model(tmp_path, replies=("第一行\n第二行\n",))
    assert asyncio.run(_stream(writer, _req("script"))) == "第一行\n第二行\n"
    replay, chat, rows = _model(tmp_path, read_steps={"script"}, replies=("不该问",))
    assert asyncio.run(_stream(replay, _req("script"))) == "第一行\n第二行\n" and chat.calls == []
    assert rows[-1]["result"] == "cached"
    fresh, chat2, _ = _model(tmp_path, read_steps={"fig"}, replies=("新的\n",))
    assert asyncio.run(_stream(fresh, _req("script"))) == "新的\n" and len(chat2.calls) == 1


def test_live_is_never_cached_whatever_the_filter(tmp_path):
    hub = FakeHub({**ROLES, "answerer": ("fake", "fake-live")}, chat=FakeChat(["一", "二"]))
    model = ProviderModel(hub, cache_dir=tmp_path / "answers", read_steps={"live"})
    assert asyncio.run(model.complete(_req("live", role="live"))) == "一"
    assert asyncio.run(model.complete(_req("live", role="live"))) == "二"
    assert not (tmp_path / "answers").exists()
