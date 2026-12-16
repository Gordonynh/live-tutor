"""WP12-4 (docs/V12-ARCH.md §5, §6): cutting an exemplar lesson into the stanza / fig / outline blocks, rendering the
``<exemplars>`` block with ``exemplar.v1.md``, and the prompt registry left as it was. No model, no database."""

from __future__ import annotations

import hashlib
import re

import pytest

from tutor.prep import pipeline
from tutor.prep.config import repo_root
from tutor.prep.exemplars import cut as cu
from tutor.prep.exemplars.eligible import MIN_STANZAS, PROBLEM_CHARS, STANZA_BUDGET, kept_stanzas
from tutor.prep.exemplars.features import parse_script
from tutor.prep.prompts import HERE, MARKERS, prompt
from tutor.testing.scenarios_v05 import load_cases

ROOT = repo_root()
SCRIPTS = ROOT / "fixtures" / "scripts"
CASES = load_cases()
P08 = (SCRIPTS / "p08.bs").read_text(encoding="utf-8")
G02 = CASES["g02"]

HEAD = "lesson t 测试\ntier general\naim 求和\nuse D1\n\nfig W calc\n  let a1 = 3\n  ask s = value(a1)\n  check s == 3"


def stanza(sid: str, body_chars: int, title: str = "段") -> str:
    """A stanza of about ``body_chars`` characters of speech."""
    return f"stanza {sid} {title}\nbrief 讲{sid}\n> {'讲' * body_chars}\n@1 jot derive := $x$"


def script_of(*parts: str) -> str:
    return "\n\n".join((HEAD, *parts))


def all_scripts() -> list[tuple[str, str]]:
    out = [(p.stem, p.read_text(encoding="utf-8")) for p in sorted(SCRIPTS.glob("*.bs"))]
    return out + [(cid, CASES[cid].script) for cid in sorted(CASES)]


# ---------------------------------------------------------------- the stanza block


def test_stanza_cut_of_a_real_lesson():
    c = cu.cut_stanza(G02.script, G02.problem)
    assert c is not None and c.step == "stanza"
    assert c.stanzas == ("b1", "b2", "b3", "b4", "b5", "b6") and c.qas == ()  # only _fallback / _filler: reserved
    assert c.problem == G02.problem and c.chars <= STANZA_BUDGET
    assert c.script.startswith("lesson g02 等比数列求和\ntier general") and "fig W calc" in c.script
    assert "qa _fallback" not in c.script and "qa _filler" not in c.script


@pytest.mark.parametrize("budget", [600, 1000, 1500, 2200, STANZA_BUDGET, 5000])
def test_stanza_count_matches_kept_stanzas(budget):
    """The index's too_long check (eligible.kept_stanzas) and the cut keep the same stanzas: every fixture script."""
    for name, text in all_scripts():
        problem = f"{name} 的题目" * 9
        for vet in ({}, {"b2": False}, {"b1": False, "b3": False}):
            c = cu.cut_stanza(text, problem, vet, budget)
            kept = kept_stanzas(text, problem, vet, budget)
            assert (len(c.stanzas) if c else 0) == (kept if kept >= MIN_STANZAS else 0), (name, vet, budget)


def test_stanza_budget_cap_and_whole_stanzas():
    text = script_of(*(stanza(f"b{i}", 700) for i in range(1, 9)))
    c = cu.cut_stanza(text, "题目")
    assert c is not None and c.chars <= STANZA_BUDGET
    secs = {s.id: s.text for s in parse_script(text).sections}
    assert len(c.stanzas) == 3
    assert c.chars + 2 + len(secs["b4"]) > STANZA_BUDGET  # a fourth would not fit
    for sid in c.stanzas:
        assert secs[sid] in c.script  # whole, never a part of a stanza
    assert "stanza b4" not in c.script


def test_stanza_cut_stops_at_the_first_that_does_not_fit():
    """A later, shorter stanza is not taken once one did not fit (the same walk as kept_stanzas)."""
    text = script_of(stanza("b1", 900), stanza("b2", 900), stanza("b3", 1500), stanza("b4", 50))
    c = cu.cut_stanza(text, "题目")
    assert c.stanzas == ("b1", "b2")


def test_stanza_cut_skips_unverified():
    text = script_of(*(stanza(f"b{i}", 100) for i in range(1, 5)))
    c = cu.cut_stanza(text, "题目", {"b1": True, "b2": False, "b3": True, "b4": True})
    assert c.stanzas == ("b1", "b3", "b4") and "stanza b2" not in c.script and "讲b2" not in c.script


def test_fewer_than_two_stanzas_not_used():
    one = script_of(stanza("b1", 100))
    assert cu.cut_stanza(one, "题目") is None
    two = script_of(stanza("b1", 100), stanza("b2", 100))
    assert cu.cut_stanza(two, "题目") is not None
    assert cu.cut_stanza(two, "题目", {"b2": False}) is None  # one clean stanza left
    big = script_of(stanza("b1", 1400), stanza("b2", 1700))
    assert cu.cut_stanza(big, "题目") is None  # the second does not fit


def test_qa_at_most_two_non_reserved():
    qas = [f"qa q{i} 问{i} | 问法{i}\n> 答{i}。" for i in range(1, 5)]
    text = script_of(stanza("b1", 100), stanza("b2", 100), "qa _fallback\n> 记下来。", *qas, "qa _filler\n> 嗯。")
    c = cu.cut_stanza(text, "题目")
    assert c.qas == ("q1", "q2")
    assert "qa q1" in c.script and "qa q2" in c.script and "qa q3" not in c.script
    assert "_fallback" not in c.script and "_filler" not in c.script
    assert c.script.index("stanza b2") < c.script.index("qa q1")  # stanzas first, then qa


def test_qa_only_within_the_budget():
    big_qa = "qa q1 长问题\n> " + "答" * 1200
    text = script_of(stanza("b1", 900), stanza("b2", 900), big_qa, "qa q2 短问题\n> 短答。")
    c = cu.cut_stanza(text, "题目")
    assert c.qas == ("q2",) and c.chars <= STANZA_BUDGET  # q1 does not fit: skipped, q2 does


def test_p08_qa():
    c = cu.cut_stanza(P08, "已知等差数列")
    assert c is not None and set(c.qas) <= {"q1", "q2", "q3"} and len(c.qas) <= 2
    assert "_fallback" not in c.script


def test_comments_stripped():
    text = "# 一行注释\n" + script_of("# 段前注释\n" + stanza("b1", 50), stanza("b2", 50) + "\n  # 缩进的注释")
    c = cu.cut_stanza(text, "题目")
    assert c is not None and not any(ln.lstrip().startswith("#") for ln in c.script.splitlines())
    p08 = cu.cut_stanza(P08, "题目")
    assert "预期" not in p08.script and not re.search(r"^\s*#", p08.script, re.M)


def test_problem_cut_to_200():
    long = "已知" + "甲" * 300
    c = cu.cut_stanza(G02.script, long)
    assert c.problem == long[:PROBLEM_CHARS] + "…" and len(c.problem) == PROBLEM_CHARS + 1
    assert cu.cut_stanza(G02.script, "  短题目 \n").problem == "短题目"


def test_marker_stanza_skipped_and_marker_header_refused():
    marker = MARKERS["stanza"]
    text = script_of(stanza("b1", 50), f"stanza b2 段\n> {marker}", stanza("b3", 50))
    c = cu.cut_stanza(text, "题目")
    assert c.stanzas == ("b1", "b3")
    assert cu.cut_stanza(text.replace("aim 求和", f"aim {MARKERS['qa']}"), "题目") is None
    assert cu.cut_stanza(G02.script, f"题目 {MARKERS['fig']}") is None
    qa = script_of(stanza("b1", 50), stanza("b2", 50), f"qa q1 问\n> {MARKERS['repair']}", "qa q2 问\n> 答。")
    assert cu.cut_stanza(qa, "题目").qas == ("q2",)


# ---------------------------------------------------------------- the fig and outline blocks


def test_fig_cut():
    c = cu.cut_fig(G02.script, G02.problem)
    assert c is not None and c.step == "fig" and c.chars <= cu.FIG_BUDGET
    assert c.script.startswith("lesson g02") and "fig W calc" in c.script and "check a6 == 96" in c.script
    assert "stanza" not in c.script and "qa " not in c.script


def test_fig_cut_whole_blocks_within_1200():
    fig2 = "fig V calc\n" + "\n".join(f"  let v{i} = {i}" for i in range(80))
    fig3 = "fig U calc\n  let u = 1"
    text = HEAD + "\n\n" + fig2 + "\n\n" + fig3 + "\n\n" + stanza("b1", 50)
    c = cu.cut_fig(text, "题目")
    assert "fig W calc" in c.script and "fig V calc" not in c.script and "fig U calc" not in c.script
    assert c.chars <= cu.FIG_BUDGET
    huge = HEAD.replace("  let a1 = 3", "\n".join(f"  let a{i} = {i}" for i in range(200)))
    assert cu.cut_fig(huge, "题目") is None  # not even the first fig block fits


def test_fig_cut_keeps_header_lines():
    head, figs = cu.front_parts(parse_script(P08).front)
    assert head.startswith("lesson") and figs and all(f.startswith("fig ") for f in figs)


def test_outline_cut():
    c = cu.cut_outline(G02.script, G02.problem)
    assert c is not None and c.step == "outline" and c.chars <= cu.OUTLINE_BUDGET
    lines = c.script.splitlines()
    assert lines[0] == "stanza b1 读题：已知首项和公比，求第六项和前六项和"
    assert lines[1] == "stanza b2 思路：写出通项公式和求和公式" and len(lines) == 6


def test_outline_cut_with_scheme_roles():
    import json

    scheme = json.loads(CASES["g02"].scheme)
    c = cu.cut_outline(G02.script, G02.problem, scheme)
    assert c.script.splitlines()[1] == "stanza b2 思路 [idea]：写出通项公式和求和公式"


def test_outline_cut_within_budget_and_minimum():
    text = script_of(*(stanza(f"b{i}", 10, title="很长的段标题" * 8) for i in range(1, 12)))
    c = cu.cut_outline(text, "题" * 250)
    assert c is not None and c.chars <= cu.OUTLINE_BUDGET and 2 <= len(c.script.splitlines()) < 11
    assert cu.cut_outline(script_of(stanza("b1", 10)), "题目") is None
    assert cu.cut_outline(text, "题目", budget=120) is None


def test_cut_dispatch():
    assert cu.cut("stanza", G02.script, G02.problem) == cu.cut_stanza(G02.script, G02.problem)
    assert cu.cut("fig", G02.script, G02.problem) == cu.cut_fig(G02.script, G02.problem)
    assert cu.cut("outline", G02.script, G02.problem) == cu.cut_outline(G02.script, G02.problem)
    with pytest.raises(ValueError):
        cu.cut("scheme", G02.script, G02.problem)


# ---------------------------------------------------------------- rendering


@pytest.mark.parametrize("step", ["stanza", "fig", "outline"])
def test_render_has_no_marker(step):
    c = cu.cut(step, P08, "已知等差数列{a_n}的首项为2，公差为3。")
    block = cu.render([c])
    assert block.startswith("<exemplars>\n") and block.endswith("</exemplars>")
    assert cu.LEAD[step] in block and '<exemplar n="1">' in block
    assert block.index("<exemplar_problem>") < block.index("<exemplar_script>")
    assert not [m for m in MARKERS.values() if m in block]
    assert c.script in block and c.problem in block


def test_render_every_fixture_has_no_marker():
    for name, text in all_scripts():
        for step in ("stanza", "fig", "outline"):
            c = cu.cut(step, text, f"{name} 的题目")
            if c is not None:
                block = cu.render([c])
                assert not [m for m in MARKERS.values() if m in block], (name, step)


def test_render_two_outline_lessons_and_errors():
    a = cu.cut_outline(G02.script, "甲题")
    b = cu.cut_outline(P08, "乙题")
    block = cu.render([a, b])
    assert '<exemplar n="1">' in block and '<exemplar n="2">' in block and block.count(cu.LEAD["outline"]) == 1
    assert cu.render([]) == ""
    with pytest.raises(ValueError):
        cu.render([a, cu.cut_fig(P08, "题")])


def test_render_deterministic():
    one = cu.render([cu.cut_stanza(G02.script, G02.problem)])
    two = cu.render([cu.cut_stanza(G02.script, G02.problem)])
    assert one == two


# ---------------------------------------------------------------- the prompt file and the registry


def test_exemplar_prompt_reads_by_file_name():
    p = prompt("exemplar")
    assert p.id == "exemplar@v1" and p.role == "lesson_writer" and p.inputs == ("lessons",)
    assert set(re.findall(r"\{\{(\w+)\}\}", p.body)) == set(p.inputs)
    assert (HERE / "exemplar.v1.md").is_file() and prompt("exemplar", 1) == p
    with pytest.raises(KeyError):
        p.render()
    assert not [m for m in MARKERS.values() if m in p.body]


def test_prompt_digests_unchanged():
    """exemplar is in neither CACHE_PROMPTS nor HARNESS_PROMPTS: no lesson key changes (§6.4)."""
    assert "exemplar" not in pipeline.CACHE_PROMPTS + pipeline.HARNESS_PROMPTS
    for names in (pipeline.CACHE_PROMPTS, pipeline.CACHE_PROMPTS + pipeline.HARNESS_PROMPTS):
        assert not [k for k in pipeline.prompt_digests(names) if k.startswith("exemplar")]
    assert set(pipeline.prompt_digests()) == {"dual@v1", "fig@v7", "prompts", "repair@v2", "scheme@v9", "script@v8",
                                              "vision@v1"}


def test_prompts_module_unchanged():
    path = HERE / "__init__.py"
    assert hashlib.sha256(path.read_bytes()).hexdigest()[:16] == "714c68c6afc39cb7"


def test_cut_version():
    assert cu.CUT == "c1" and cu.STEPS == ("fig", "outline", "stanza")
    assert cu.BUDGETS == {"fig": 1200, "outline": 600, "stanza": 3000}
