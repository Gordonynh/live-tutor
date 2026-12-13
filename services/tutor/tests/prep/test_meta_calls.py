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
        ["harness+fallback", "harness+fallback", "harness", "harness+fallback", "harness+fallback"]
    monkeypatch.setenv("LT_PREP_ENGINE", "harness")
    assert load_settings().prep_engine == "harness"
    monkeypatch.setenv("LT_PREP_ENGINE", "legacy")
    assert load_settings().prep_engine == "legacy"
    monkeypatch.delenv("LT_PREP_ENGINE")
    assert load_settings().prep_engine == "harness+fallback"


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


def test_a_repair_row_names_the_rules_that_sent_it_back_and_no_text():
    from tutor.prep.causes import cause_of, repair_causes

    diags = ["第12行 [规则P3] poll k1 跟在 stanza b2 后面，可期望答案「29」在提问之前就已经出现了",
             "第9行 [讲法] 这一句说「解得」，可是这一句和下一句都没有把式子写上板：把这一步的式子写出来",
             "第9行 [规则1] 标签 #e1 重复定义（第3行已经用过）；每个标签全课唯一",
             "第7行 [规则1] 事实 W.zz 不存在；可用的事实：a10",
             "第4行 讲稿说了『三十一』，板上和题目里都没有这个数（通用档规则 G2：讲稿里的数要先写上板）",
             "第3行 [核验] 公式行「a_{10}=31」不成立", "第2行 [课纲] 这里应该是 stanza b3", "第5行 poll 的 id「k1」重复",
             "第1行 编译器处理不了这份脚本（KeyError）", "一句完全没见过的话「已知首项」"]
    got = repair_causes(diags)
    assert got == {"P3": 1, "讲法:跳步": 1, "1:tag_dup": 1, "1:slot_unknown": 1, "G2": 1, "核验": 1, "scheme_id": 1,
                   "poll_id_dup": 1, "compiler_crash": 1, "other": 1}
    assert cause_of("第3行 [讲法] 这一句把「首项是二」说了两遍：删掉重复的那一半。") == "讲法:重复"
    assert cause_of("第7行 [讲法] 留余地：这一句判断选项对错，却说「不一定」。") == "讲法:留余地"
    assert cause_of("第4行 [讲法] 展开图出现得太早：「审题」这一段用了展开图（F.net(EBC,ECD)）。") == "讲法:展开图太早"
    assert all(not any(w in k for w in ("29", "解得", "e1", "zz", "三十一", "首项")) for k in got)
    # 2026-12-13: the scheme step's findings, the vet layer's counters and a number said before it is written have kinds
    kinds = {"[课纲] parts[2].brief 不能超过 80 个字，现在是 82 个字": "scheme:long",
             "[课纲] parts[4].brief 里有题目原文没有的数 16：课纲里不写算出来的数": "scheme:number",
             "[课纲] 这些 ask 没有被任何一段用到：N.bd": "scheme:ask_unused",
             "[课纲] parts[2].facts：F.pa 不在内核事实里（写成「图名.名字」）": "scheme:fact_unknown",
             "[课纲] parts.0.kind：取值不在允许的范围里": "scheme:json", "[课纲] 不是一个合法的 JSON 对象": "scheme:json",
             "[课纲] answer：W.x 不是内核算出的量": "scheme:answer", "第2行 [课纲] 少了课纲里的段：b5": "scheme_id",
             "第3行 [核验] 公式行「3\\times4=13」不成立：左边等于 12，右边等于 13": "核验:arith",
             "第3行 [核验] 公式行「x=3」不成立：和上一步不等价，丢掉了解 x=1": "核验:step",
             "第3行 [核验] 公式行「…」不成立：这不是恒等变形：x=0 时左边等于 3，右边等于 9": "核验:rewrite",
             "第3行 [核验] 公式行「x=4」不成立：这里的解是 x=4，演算的解是 x=1 或 x=3": "核验:solutions",
             "第4行 [规则2] 讲稿说了『二十七』，板上和题目里都没有这个数：它在这一段后面的句子才写上板（…）": "2:said_early",
             "第4行 [规则2] 讲稿说了『二十七』，板上和题目里都没有这个数（通用档规则 G2：…）": "2:number_unsourced"}
    assert {d: cause_of(d) for d in kinds} == kinds
    # 2026-12-13 (§11 item 20): the qa structure, the dual reading, the board lint and the old ``other`` messages
    kinds = {"第40行 qa 分支里不能用 eq，只能用 grid / jot / mark / meas / pulse / show": "qa_shape:verb",
             "第40行 qa q3 有 4 句，问答分支只能有 1–3 句": "qa_shape:says",
             "第40行 qa q3 至少要有一个触发短语": "qa_shape:triggers",
             "第40行 下划线开头的 qa 只有 _fallback 和 _filler，且不带触发短语": "qa_shape:reserved",
             "第1行 缺少 qa _fallback（每课必须有一条兜底回答）": "qa_shape:fallback",
             "第5行 [双路] 另一次独立读题求出的所求和你的 calc 里 p（2/5）不一致。": "dual",
             "第9行 [版面] 公式排不出来（MathJax 解析失败），板上只会显示源码：$x$": "版面:math",
             "第9行 [版面] 这条式子太长，要缩到 0.60 倍才放得下（下限 0.7）：$x$；请拆开": "版面:long",
             "第9行 [版面] 表格太宽，字要缩到 0.50 倍（下限 0.7），最宽的是第1行第2列「x」": "版面:table",
             "第9行 [版面] 「x」是一个不能断开的整体，宽 900px，超过板面一行的 800px": "版面:wide",
             "第3行 看不懂这一行：「foo bar」": "syntax", "第3行 讲稿行（>）必须写在 stanza 或 qa 下面": "placement",
             "第3行 内核无法求解图「W」：KernelError": "kernel", "第3行 poll k1 要写 after=<段>：它跟在哪一段后面": "poll_shape",
             "第3行 名字「x」在这个 calc 块里已经用过": "dup", "第3行 b2.u1 这句话烘焙后长 21 秒（超过 18 秒），请拆成几句": "say_long",
             "第1行 没有 fig 块：请写出模型层": "no_fig"}
    assert {d: cause_of(d) for d in kinds} == kinds
    token = CALLS.set([])
    try:
        base = ModelRequest(role="script", system="s", messages=[Msg(role="user", content="u")], prompt="stanza@v2",
                            step="stanza", unit="b3")
        from tutor.prep.harness.stanza import repair_request

        rep = repair_request(base, "stanza b3 x", "  1| stanza b3 x", diags[:2], "stanza b3")
        assert rep.causes == {"P3": 1, "讲法:跳步": 1}
        row = call_row(rep, label="c:m", usage={"input_tokens": 1, "output_tokens": 1}, result="ok")
        assert row["causes"] == {"P3": 1, "讲法:跳步": 1} and row["repair"] and row["unit"] == "b3"
        assert "causes" not in call_row(base, label="c:m", usage={"input_tokens": 1}, result="ok")
    finally:
        CALLS.reset(token)


def test_every_rule1_diagnostic_gets_a_kind():
    """The 2026-12-12 real check counted 12 bare ``1``: the rule-1 messages ``_PLAIN`` did not know. Each has a kind."""
    from tutor.prep.causes import cause_of

    cases = {
        "第8行 [规则1] 标签 #r1 重复定义（第3行已经用过）；每个标签全课唯一": "1:tag_dup",
        "第8行 [规则1] 标签 #r9 还没有定义：mark 只能指向前面已经写出的、带 #r9 的 jot 或 eq": "1:tag_unknown",
        "第8行 [规则1] #r1 在第5行已经擦掉了（wipe），mark 不能再用它": "1:tag_wiped",
        "第8行 [规则1] #c2 写在第5行换页（page）之前，那一页已经翻过去了，wipe 不能再用它": "1:tag_paged",
        "第8行 [规则1] #t1 是表格；mark 只能标 jot 或 eq 写出的块": "1:tag_table",
        "第8行 [规则1] qa 分支里的 mark 只能指向本分支写出的块，#c1 写在第5行": "1:tag_qa_scope",
        "第8行 [规则1] poll 的句子里的 mark 只能指向它跟着的那一段及以前写出的块、或这个 poll 的问题句写出的块，#c1 写在第5行":
            "1:tag_poll_scope",
        "第8行 [规则1] mark #c1 的提示点在这个块写出之前；把 mark 的提示点放到块的后面": "1:cue_order",
        "第8行 [规则1] 提示点 @2 没有出现在上面那句讲稿里": "1:cue_missing",
        "第8行 [规则1] 事实 W.zz 不存在；可用的事实：a10": "1:slot_unknown",
        "第8行 [规则1] W.a10 不是角（number），不能用 :deg": "1:slot_deg",
        "第8行 [规则1] 图「V」不存在": "1:fig_unknown",
        "第8行 [规则1] meas 标在线段上的值必须整个来自内核槽位（{=F.…}），不能手写": "1:meas",
        "第8行 [规则1] mark 后面要么是关系标记 F.rt(X,V,Y) …": "1:mark_ref",
        "第8行 [规则1] 锚点 D1.q9 不存在；可用：q1": "1:anchor",
        "第8行 [规则1] 图 W 里没有表 trend；有：无": "1:grid",
        "第8行 [规则1] F.XY 不是图中的实体（点、线段、face(…)、ang(…)、body）": "1:entity_unknown",
        "第8行 [规则1] 名字 k 还没有定义（先写 var / let / ask 行）": "1:name_unknown",
        "第8行 [规则1] 名字 a 重复定义": "1:name_dup",
        "第8行 [规则1] 一句没见过的话": "1:other",
    }
    assert {d: cause_of(d) for d in cases} == cases
