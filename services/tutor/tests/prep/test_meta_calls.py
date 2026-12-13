"""Phase 0 of the prep harness (docs/PREP-HARNESS.md §8, §9): one accounting row per model call in ``meta.json``
(``calls``), the ``LT_PREP_ENGINE`` setting, and the ``task`` provider role with its fallbacks (§4.1)."""

from __future__ import annotations

import asyncio
import json

from contracts import ModelInfo

from tutor.modelport import ModelRequest, Msg
from tutor.modelport.provider import CALLS, ProviderModel, call_row, step_of
from tutor.prep.config import load_settings, prep_engine
from tutor.prep.pipeline import PrepDeps, prepare
from tutor.prep.toolchain import load_toolchain
from tutor.providers.base import ResolvedConnection
from tutor.providers.prefs import Candidate, task_model
from tutor.testing import scenarios_v05 as v05
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.tts import SilentTts

from .test_v06_stream import offline

G01 = v05.load_cases()["g01"]
ROW_KEYS = {"step", "unit", "repair", "prompt", "model", "result", "first_ms", "ms", "attempt",
            "input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens"}


def test_a_streamed_prep_writes_one_row_per_call_into_meta(tmp_path):
    sc = v05.from_case(G01)
    hub = FakeHub({"lesson_writer": ("eval", "scripted"), "answerer": ("eval", "scripted")}, chat=FakeChat(sc.chat))
    deps = PrepDeps(model=ProviderModel(hub), toolchain=load_toolchain(), tts=SilentTts(), materials=offline(tmp_path),
                    lessons_dir=tmp_path, package_meta=True, stream=True)
    final = asyncio.run(prepare("lx", deps, text=G01.problem))
    assert final.status == "ready"
    meta = json.loads((tmp_path / "lx" / "meta.json").read_text())
    rows = meta["calls"]
    assert [r["step"] for r in rows] == ["fig", "scheme", "dual", "script"]
    assert all(ROW_KEYS <= set(r) and r["result"] == "ok" and r["attempt"] == 1 and not r["repair"] for r in rows)
    assert all(r["est"] and r["input_tokens"] > 0 and r["output_tokens"] > 0 for r in rows)  # FakeChat reports no usage
    assert meta["usage"]["calls"] == 4  # the totals of 553de48 are still there
    text = json.dumps(rows, ensure_ascii=False)
    assert G01.problem[:12] not in text and "stanza" not in text  # counts and ids only


def test_rows_name_step_unit_attempt_and_failures():
    token = CALLS.set([])
    try:
        req = ModelRequest(role="script", system="s", messages=[Msg(role="user", content="u" * 30)], prompt="stanza@v1",
                           unit="b2")
        call_row(req, label="c:m", usage={"input_tokens": 9, "output_tokens": 4}, result="ok", out_chars=3)
        rep = req.model_copy(update={"role": "repair", "prompt": "repair@v2+stanza@v1"})
        row = call_row(rep, label="c:m", usage={}, result="truncated")
        assert (row["step"], row["unit"], row["attempt"], row["repair"], row["output_tokens"]) == ("stanza", "b2", 2, True, 0)
        assert step_of(ModelRequest(role="script", system="", messages=[], prompt="fig@v2", step="analyze")) == "analyze"
        assert len(CALLS.get()) == 2
    finally:
        CALLS.reset(token)


def test_prep_engine_setting(monkeypatch):
    assert [prep_engine(v) for v in (None, "", "harness", "HARNESS+fallback", "nope")] == \
        ["legacy", "legacy", "harness", "harness+fallback", "legacy"]
    monkeypatch.setenv("LT_PREP_ENGINE", "harness")
    assert load_settings().prep_engine == "harness"


def _cands(*specs: tuple[str, str, str | None, list[str]]) -> list[Candidate]:
    out = []
    for ci, (kind, base, preset, ids) in enumerate(specs):
        conn = ResolvedConnection(id=f"c{ci}", name=f"c{ci}", kind=kind, base_url=base, preset=preset)  # type: ignore[arg-type]
        out += [Candidate(conn=conn, model=ModelInfo(id=i, caps=["chat"]), conn_index=ci, model_index=mi)
                for mi, i in enumerate(ids)]
    return out


ANTH = ("anthropic", "https://gw.example/v1", "custom_anthropic", ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"])
BAILIAN = ("openai", "https://dashscope.aliyuncs.com/compatible-mode/v1", "dashscope",
           ["qwen4-max", "qwen3.7-flash", "qwen3.8-omni-flash", "qwen3.8-flash", "qwen3.7-flash-2026-07-15"])


def test_task_prefers_a_small_anthropic_model_then_a_fast_qwen_then_none():
    c, why = task_model(_cands(BAILIAN, ANTH))
    assert (c.conn.id, c.model.id) == ("c1", "claude-haiku-5-5") and "Anthropic" in why
    c, why = task_model(_cands(BAILIAN, ("anthropic", "https://gw.example", None, ["claude-opus-5-5"])))
    assert (c.conn.id, c.model.id) == ("c0", "qwen3.8-flash") and "百炼" in why
    assert task_model(_cands(("openai", "https://api.deepseek.com", "deepseek", ["deepseek-chat"]))) is None


def test_task_falls_back_to_the_lesson_writer(tmp_path):
    from contracts import ConnectionIn, RoleAssign, RoleBinding

    from tutor.providers import ProviderHub

    hub = ProviderHub(tmp_path / "providers.json", env={})
    conn = hub.upsert(None, ConnectionIn(name="ds", kind="openai", base_url="https://api.deepseek.com", api_key="k",
                                         models=[{"id": "deepseek-chat", "caps": ["chat"]}]))
    hub.assign([RoleAssign(role="lesson_writer", binding=RoleBinding(connection=conn.id, model="deepseek-chat"))])
    st = next(s for s in hub.view().roles if s.role == "task")
    assert st.binding is not None and st.binding.model == "deepseek-chat" and st.source == "auto" and "备课模型" in st.reason
    # a hub that does not know the role at all (FakeHub): ProviderModel serves analyze / review with the writer
    pm = ProviderModel(FakeHub({"lesson_writer": ("eval", "scripted")}))
    assert pm.label("analyze") == "eval:scripted" and pm.label("review") == "eval:scripted"
