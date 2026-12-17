"""model-use builder's own tests of prep with a model (docs/V04-ARCH.md §4.1, §4.3, §4.4): prompt
files, the two-step writing with its repair loop and progress, error reasons, the response cache,
ReplayFirst's routing and the photo reading. The scripted model is ``tutor.testing.FakeChat``;
compiler and kernel are the golden stand-in (conftest), see test_model_use_e2e.py for the real ones."""

from __future__ import annotations

import asyncio
import json

import pytest

from contracts import LessonState
from tutor.modelport import ModelNotConfigured, ModelRequest, Msg
from tutor.modelport.provider import ProviderModel, ReplayFirst
from tutor.prep import failure, generate
from tutor.prep.generate import MAX_ATTEMPTS, assemble, fig_part, public_detail
from tutor.prep.pipeline import prepare
from tutor.prep.prompts import KIND_EXAMPLE, cheatsheet, example, guess_kind, prompt
from tutor.providers import ProviderError
from tutor.testing.fakes import FakeChat, FakeHub
from tutor.testing.scenarios_v05 import classify

# scheme@v1 (v0.5) for p01's fact table: the five kinds, one part per stanza of P01_FIVE below.
P01_SCHEME = json.dumps({
    "aim": "二面角 B-PC-D 有多大？",
    "parts": [
        {"id": "b1", "title": "审题", "brief": "看清图形和两问", "kind": "read", "facts": [], "poll": None},
        {"id": "b2", "title": "第一问", "brief": "证明 BD 垂直于平面 PAC", "kind": "idea",
         "facts": ["F.c1", "F.c4"], "poll": None},
        {"id": "b3", "title": "作出平面角", "brief": "过 B 作 PC 的垂线，找出二面角的平面角", "kind": "solve",
         "facts": ["F.c2", "F.c3", "F.pb", "F.pc"], "poll": None},
        {"id": "b4", "title": "计算", "brief": "用余弦定理算出平面角", "kind": "verify",
         "facts": ["F.be", "F.bd", "F.cosphi", "F.phi"], "poll": None},
        {"id": "b5", "title": "小结", "brief": "回顾找平面角的方法", "kind": "recap", "facts": ["F.phi"], "poll": None},
    ],
    "answer": "F.phi",
}, ensure_ascii=False)


def five(script: str) -> str:
    """A v0.4 script with the recap stanza a v0.5 scheme asks for (the golden toolchain only reads the header)."""
    head, sep, tail = script.partition("\nqa ")
    return head.rstrip() + "\n\nstanza b5 小结\n> 回顾一下找平面角的方法。\n\n" + sep.lstrip("\n") + tail if sep else script


def stepwise(**answers):
    """A FakeChat reply function answering by step (``classify`` reads the system prompt): ``answers[step]``
    is one answer or a list used in order (the last repeats); a step without answers gets ``answers["script"]``."""
    queues = {k: list(v) if isinstance(v, list) else [v] for k, v in answers.items()}
    used: dict[str, int] = {}

    def answer(req):
        step = classify(req.system)
        step = step if step in queues else "script"
        n = used.get(step, 0)
        used[step] = n + 1
        q = queues[step]
        return q[min(n, len(q) - 1)]

    return answer


def unknown(p01_text: str) -> str:
    return p01_text + "\n（本题为测试用改写）"  # not the fixture's problem_key


def writer(chat: FakeChat, **roles) -> ProviderModel:
    return ProviderModel(FakeHub({"lesson_writer": ("conn", "m"), **roles}, chat=chat))


async def run(deps, lesson_id: str, **kw) -> tuple[LessonState, list[LessonState]]:
    states: list[LessonState] = []
    final = await prepare(lesson_id, deps, on_state=states.append, **kw)
    return final, states


# ------------------------------------------------------------------ prompt files


def test_the_prompt_files_load_and_check_their_placeholders():
    # v0.5: fig, script and repair are at v2; scheme@v1 and dual@v1 are new; the v1 files stay readable
    # 讲法修订: scheme@v2 (verify only with a real check), script@v3 (no skipped steps); v1 / v2 stay readable
    # 读题只看关键: scheme@v3, script@v4 (the read part picks out the givens, never reads the stem); v2 / v3 stay readable
    # 展开图 (2026-12): fig@v3, scheme@v4, script@v5 (a shortest path on a solid's surface draws the net)
    # 展开图太早 / 留余地 / 角用度 (2026-12): scheme@v5, script@v6; scheme@v4, script@v5 stay readable
    # 题目卡片 (prep harness phase 2): fig@v4, scheme@v6 (fig@v3 / scheme@v5 plus an empty-by-default {{card_rules}}), analyze@v1
    # 修复原因 2026-12-13: script@v7 (SCRIPT_MODE general), scheme@v7 (no computed number in a brief); the v6 files stay
    # 2026-12-13 item 20: fig@v5 (an ask for every intermediate quantity the board writes); fig@v4 stays
    # prep harness phase 4 (item 23): review@v1 (step F, record-only remarks on each pushed stanza)
    # 圆柱、圆锥 (2026-12): fig@v6, scheme@v8, script@v8 (solids of revolution and their lateral nets); the old files stay
    # §11 item 28: fig@v7, scheme@v9, stanza@v8 (cone nets: the arc gives the central angle, no lateral area)
    latest = {"fig": 7, "script": 8, "repair": 2, "scheme": 9, "dual": 1, "live": 4, "vision": 1, "analyze": 1,
              "review": 1}  # v0.6: live@v2; v1.0: live@v3 (the <learner> block); v1.1: live@v4 (drawing)
    for name, v in latest.items():
        p = prompt(name)
        assert p.id == f"{name}@v{v}" and p.body.strip()
    for name in ("fig", "script", "repair", "scheme"):
        assert prompt(name, 1).id == f"{name}@v1"
    assert prompt("script", 2).id == "script@v2"
    assert prompt("script", 3).id == "script@v3" and prompt("scheme", 2).id == "scheme@v2"
    assert prompt("script", 4).id == "script@v4" and prompt("scheme", 3).id == "scheme@v3" and prompt("fig", 2).id == "fig@v2"
    for name in ("fig", "scheme", "script", "stanza"):  # the net rule is in every writing prompt
        assert "net" in prompt(name).body
    fig = prompt("fig")
    with pytest.raises(KeyError):
        fig.render(cheatsheet="x")  # rules and example missing
    with pytest.raises(KeyError):
        fig.render(cheatsheet="x", rules="y", example="z", card_rules="", extra="w")
    text = fig.render(cheatsheet="【速查】", rules="【规则】", example="【例子】", card_rules="")
    assert "【速查】" in text and "{{" not in text


def test_cheatsheet_comes_from_the_parser_whitelists():
    from boardscript import parser
    from boardscript.compiler import QA_VERBS

    sheet = cheatsheet()
    assert all(t in sheet for t in parser.TEMPLATES | parser.MEASURES | parser.VERBS | QA_VERBS)
    assert "【呈现层】" not in cheatsheet("model") and "【模型层】" not in cheatsheet("present")


def test_examples_by_kind(root):
    assert guess_kind("如图，在四棱锥 P-ABCD 中") == "solid3d" and guess_kind("某常染色体隐性遗传病") == "pedigree"
    figs = example(root / "fixtures/scripts", "solid3d", figs_only=True)
    assert figs.startswith("lesson p01") and "fig F solid3d" in figs and "stanza" not in figs
    assert "qa _fallback" in example(root / "fixtures/scripts", "pedigree")
    assert set(KIND_EXAMPLE.values()) <= {p.stem for p in (root / "fixtures/scripts").glob("*.bs")}


# ------------------------------------------------------------------ text handling


def test_fig_part_and_assemble(p01_script):
    figs = fig_part("```bs\n" + p01_script + "\n```")
    assert "lesson p01" in figs
    assert "fig F solid3d" in figs and "stanza" not in figs and "```" not in figs
    assert fig_part("fig F solid3d\n  solid cube").startswith("lesson gen 讲题\nuse D1\n")
    body = "stanza b1 x\n> 好。\nqa _fallback\n> 好。"
    whole = assemble(figs, "lesson p01 again\nuse D1\n" + body)
    assert whole.count("lesson ") == 1 and whole.index("fig F") < whole.index("stanza b1")
    assert assemble(figs, p01_script).strip() == p01_script.strip()  # a whole script is taken as it is


def test_progress_detail_never_carries_problem_text(p01_text):
    diag = '第25行 [规则4] 引文 ~"PA⊥底面ABCD" 在材料里找不到；如图，在四棱锥P-ABCD中，底面ABCD是边长为2的正方形'
    out = public_detail(diag, p01_text)
    assert "PA⊥底面ABCD" not in out and "底面ABCD是边长为2的正方形" not in out and out.startswith("第25行")
    assert len(public_detail("第1行 " + "很长" * 300, p01_text)) <= 200


# ------------------------------------------------------------------ the two steps


async def test_a_good_first_answer_needs_three_calls_and_reports_its_steps(deps, p01_text, p01_script):
    chat = FakeChat(stepwise(fig=p01_script, scheme=P01_SCHEME, script=five(p01_script)))
    deps.model = writer(chat)
    deps.package_meta = True
    final, states = await run(deps, "g1", text=unknown(p01_text))
    assert final.status == "ready" and final.model == "conn:m"
    assert [classify(c.system) for c in chat.calls] == ["fig", "scheme", "script"]  # v0.5 adds the scheme
    assert "lesson、use 和 fig 块" in chat.calls[0].messages[0].text
    assert "{=F.be}" in chat.calls[1].messages[0].text  # the facts of the fig step reach the scheme …
    assert "<kernel_facts>" in chat.calls[2].messages[0].text and "{=F.be}" in chat.calls[2].messages[0].text  # … and the script
    assert "二面角 B-PC-D 有多大" in chat.calls[2].messages[0].text  # the script step is given the scheme
    steps = [(s.status, s.progress.step, s.progress.attempt) for s in states if s.progress]
    assert steps == [("model", "fig", 1), ("script", "compile", 1), ("model", "scheme", 1), ("model", "script", 1),
                     ("script", "compile", 1), ("tts", "tts", 1)]
    assert all(s.model == "conn:m" for s in states[1:])
    assert final.tier == "exact" and all(s.tier == "exact" for s in states if s.progress and s.progress.step != "fig"
                                         and s.progress.step != "compile")
    folder = deps.lessons_dir / "g1"
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    assert meta["model"] == "conn:m"
    assert meta["prompts"] == {"fig": "fig@v7", "scheme": "scheme@v9", "script": "script@v8"}
    assert json.loads((folder / "material.json").read_text(encoding="utf-8"))["material"]["kind"] == "text"


async def test_a_script_that_never_compiles_fails_after_bounded_repairs(deps, p01_text):
    chat = FakeChat("lesson p99 坏脚本\n")
    deps.model = writer(chat)
    final, states = await run(deps, "bad", text=unknown(p01_text))
    assert (final.status, final.reason, final.model) == ("failed", "script_error", "conn:m")
    # v0.5: the fig step fails 4 times and falls back to the general tier (fig_fallback); that tier's
    # script never compiles either: 4 more answers, then script_error. The scheme step in between is
    # dropped after its 2 repair rounds.
    steps = [classify(c.system) for c in chat.calls]
    assert steps == ["fig"] * MAX_ATTEMPTS + ["scheme"] * 3 + ["script"] * MAX_ATTEMPTS and MAX_ATTEMPTS == 4
    repairs = [s.progress.attempt for s in states if s.progress and s.progress.step == "repair"]
    assert repairs == [2, 3, 4, 2, 3, 2, 3, 4]  # fig, scheme, script
    assert final.tier == "general"
    assert final.message == failure.STUDENT["script_error"]  # no compiler text on screen
    assert "仍未通过编译" not in final.progress.detail and final.progress.detail  # under the last step seen
    last = chat.calls[-1]
    assert [m.role for m in last.messages] == ["user", "assistant", "user"]
    assert "没有通过编译" in last.messages[-1].text and "| tier general" in last.messages[-1].text


async def test_the_script_step_is_repaired_on_its_own(deps, p01_text, p01_script):
    body = five(p01_script)[p01_script.index("stanza b1"):]
    no_fallback = body[:body.index("qa _fallback")]
    # fig ok; scheme ok; script without _fallback; fixed
    chat = FakeChat(stepwise(fig=p01_script, scheme=P01_SCHEME, script=[no_fallback, body]))
    deps.model = writer(chat)

    def golden_needs_fallback(src, materials, *, problem_text=None, strict=True, _inner=deps.toolchain.compile):
        if "stanza b1" in src and "qa _fallback" not in src:
            from tutor.prep.toolchain import ScriptError
            raise ScriptError(["第30行 缺少 qa _fallback（每课必须有一条兜底回答）"])
        return _inner(src, materials, problem_text=problem_text, strict=strict)

    deps.toolchain.compile = golden_needs_fallback
    final, states = await run(deps, "s2", text=unknown(p01_text))
    assert final.status == "ready", final.message
    repair = [s.progress for s in states if s.progress and s.progress.step == "repair"]
    assert len(repair) == 1 and repair[0].attempt == 2 and "缺少 qa _fallback" in repair[0].detail
    assert len(chat.calls) == 4 and chat.calls[3].messages[1].text.startswith("stanza b1") \
        and "qa _fallback" not in chat.calls[3].messages[1].text


@pytest.mark.parametrize("code, reason", [("auth", "model_auth"), ("forbidden", "model_auth"),
                                          ("rate_limited", "model_rate_limited"), ("quota", "model_rate_limited"),
                                          ("timeout", "model_timeout"), ("unreachable", "model_unreachable"),
                                          ("server", "model_error"), ("refused", "model_error"),
                                          ("not_found", "model_error")])
async def test_provider_errors_map_to_reasons(deps, p01_text, code, reason):
    deps.model = writer(FakeChat(ProviderError(code, "公开的说明", detail="upstream body with secret")))
    final, _ = await run(deps, f"e-{code}", text=unknown(p01_text))
    assert (final.status, final.reason, final.message) == ("failed", reason, failure.STUDENT[reason])
    assert final.progress.detail == "公开的说明" and "secret" not in final.model_dump_json()


async def test_a_model_that_hangs_is_a_timeout(deps, p01_text, monkeypatch):
    async def hang(req):  # prep streams its answers (FIX4 #2)
        await asyncio.sleep(5)
        yield "x"

    chat = FakeChat("x")
    chat.stream = hang  # type: ignore[method-assign]
    monkeypatch.setattr(generate, "STEP_TIMEOUT_S", 0.05)
    monkeypatch.setattr(generate, "_ask", lambda model, req: asyncio.wait_for(model.complete(req), 0.1))
    deps.model = writer(chat)
    final, _ = await run(deps, "slow", text=unknown(p01_text))
    assert (final.status, final.reason) == ("failed", "model_timeout")


async def test_no_writer_is_v03_model_not_configured(deps, p01_text):
    deps.model = ReplayFirst(deps.model, ProviderModel(FakeHub({})))
    final, states = await run(deps, "n1", text=unknown(p01_text))
    assert [s.status for s in states] == ["ocr", "model", "failed"]
    assert final.reason == "model_not_configured" and "很像，但不是同一道题" in final.message


# ------------------------------------------------------------------ routing and cache


async def test_replay_first_routes_by_problem(replay, p01_text, root):
    chat = FakeChat("x")
    rf = ReplayFirst(replay, ProviderModel(FakeHub({"lesson_writer": ("conn", "m")}, chat=chat)))
    assert rf.pick(replay.problems["p01"]) is replay
    assert rf.pick(unknown(p01_text)) is rf.provider
    assert rf.pick(replay.problems["p07"], hint="p07") is rf.provider  # a fixture problem without a script
    assert rf.name == "replay+conn:m"
    assert ReplayFirst(replay, ProviderModel(FakeHub({}))).name == "replay"
    script = await rf.complete(ModelRequest(role="script", system="s",
                                            messages=[Msg(role="user", content=f"<problem>\n{replay.problems['p01']}\n</problem>")]))
    assert script.startswith("# p01") and not chat.calls


async def test_responses_are_cached_by_label_prompt_and_request(tmp_path):
    chat = FakeChat(lambda r: f"回答{len(chat.calls)}")
    hub = FakeHub({"lesson_writer": ("conn", "m"), "answerer": ("conn", "m")}, chat=chat)
    model = ProviderModel(hub, cache_dir=tmp_path / "cache")
    req = ModelRequest(role="script", system="s", prompt="fig@v1", messages=[Msg(role="user", content="题")])
    assert await model.complete(req) == "回答1" and await model.complete(req) == "回答1"
    assert len(chat.calls) == 1 and len(list((tmp_path / "cache").glob("*.txt"))) == 1
    assert await model.complete(req.model_copy(update={"prompt": "fig@v2"})) == "回答2"
    hub.roles["lesson_writer"] = ("conn", "other")
    assert await model.complete(req) == "回答3"  # another model is another key
    live = ModelRequest(role="live", system="s", messages=[Msg(role="user", content="题")])
    assert "".join([d async for d in model.stream(live)]) == "回答4"
    assert len(list((tmp_path / "cache").glob("*.txt"))) == 3  # live answers are never cached


async def test_a_missing_vision_role_is_model_not_configured():
    with pytest.raises(ModelNotConfigured):
        await writer(FakeChat("x")).complete(ModelRequest(role="vision", system="s", messages=[]))


async def test_the_photo_reading_is_only_a_hint(deps, p01_script):
    def answer(req):
        if req.messages[0].images:
            return "<text>如图，在四棱锥P-ABCD中……</text>\n<figure>一个四棱锥，底面是正方形</figure>"
        return p01_script

    chat = FakeChat(answer)
    deps.model = ProviderModel(FakeHub({"lesson_writer": ("conn", "m"), "vision": ("conn", "vl")}, chat=chat))
    final, states = await run(deps, "photo", material_id="d1")
    assert final.status == "ready", final.message
    assert [s.progress.step for s in states if s.progress][0] == "vision"
    seen, fig = chat.calls[0], chat.calls[1]
    assert seen.model == "vl" and seen.messages[0].images and seen.messages[0].images[0].mime == "image/png"
    assert "<photo_reading>" in fig.messages[0].text and "底面是正方形" in fig.messages[0].text
    assert "[D1.q1.L1]" in fig.messages[0].text  # the anchors still come from the OCR index
    assert final.lesson.materials["D1"].id == "d1"


async def test_a_failing_photo_reading_is_skipped(deps, p01_script):
    def answer(req):
        if req.messages[0].images:
            raise ProviderError("bad_request", "不支持图片")
        return p01_script

    deps.model = ProviderModel(FakeHub({"lesson_writer": ("conn", "m"), "vision": ("conn", "vl")}, chat=FakeChat(answer)))
    final, _ = await run(deps, "photo2", material_id="d1")
    assert final.status == "ready", final.message
