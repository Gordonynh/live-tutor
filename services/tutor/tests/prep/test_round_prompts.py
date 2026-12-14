"""圆柱、圆锥 (2026-12): what the prompts, the cheat sheet and the entity list say about solids of revolution and their
lateral nets (``solid cylinder|cone|frustum``, ``net F side PA``, ``F.net(PA)``)."""

from __future__ import annotations

import pytest

from tutor.live.board import entity_list
from tutor.prep.prompts import MARKERS, cheatsheet, prompt

kernel_mod = pytest.importorskip("kernel")


def C(fn, *args, **kw):
    return {"fn": fn, "args": list(args), "kw": kw}


def test_the_new_prompt_versions_teach_the_round_solids():
    fig, scheme, stanza, script = prompt("fig"), prompt("scheme"), prompt("stanza"), prompt("script")
    assert (fig.id, scheme.id, stanza.id, script.id) == ("fig@v7", "scheme@v9", "stanza@v8", "script@v8")
    assert "solid cone base=circle(O; r=1) apex=P slant=3" in fig.body and "net F side PA" in fig.body
    assert "沿母线 PA 剪开" in scheme.body
    for p in (stanza, script):
        assert "show F.net(PA)" in p.body and "N.PAA'" in p.body
    for p in (fig, scheme, stanza, script):  # every older rule is still there, the marker too
        old = prompt(p.name, p.version - 1)
        assert all(line in p.body for line in old.body.splitlines() if line.strip()) and MARKERS[p.name] in p.body


def test_the_cheat_sheet_knows_round_solids_and_side_nets():
    sheet = cheatsheet()
    for word in ("cylinder", "cone", "frustum", "rim=A(0),B(180)", "lateral", "slant", "arc", "net F side PA",
                 "F.net(PA)", "N.PAA'"):
        assert word in sheet, word
    assert "F.net(PA)" in cheatsheet("live")


def test_entity_list_of_a_cone_and_its_sector():
    k = kernel_mod.Kernel()
    cone = k.evaluate({"name": "F", "kind": "solid3d",
                       "solid": {"template": "cone", "args": {"base": C("circle", "O", r="1"), "apex": "P", "slant": "3",
                                                               "rim": [C("A", "0")]}, "line": 2},
                       "params": [], "lets": [], "segs": [], "asks": [], "proves": [], "checks": []})
    net = k.evaluate({"name": "N", "kind": "plane2d", "pts": [], "lets": [], "items": [], "asks": [], "proves": [],
                      "checks": [], "net": {"solid": "F", "faces": [], "cut": ["P", "A"], "axis": ["O", "P", "cone"],
                                            "names": [["P", "A", "A'"]], "line": 2,
                                            "coords": {"O": ["0", "0", "0"], "P": ["0", "0", "2*sqrt(2)"],
                                                       "A": ["1", "0", "0"]}}})
    text = entity_list({"F": cone, "N": net})
    assert "F.net(PA)" in text and "F.PA" in text and "F.OP" in text and "棱 " not in text and "面 F.face" not in text
    assert "扇形（侧面展开图） N.PAA'" in text and "N.A'" in text


def test_cone_nets_teach_the_arc_not_the_lateral_area():
    """§11 item 28 (lesson le3c927b2a7 went 「这里要用到侧面积」 S = πrl, then the angle from the area ratio): fig@v7,
    scheme@v9 and stanza@v8 steer the central angle to the arc (arc = base circumference 2πr, θ = 2πr / l) and keep
    lateral(body) out of a shortest-path model layer."""
    fig, scheme, stanza = prompt("fig"), prompt("scheme"), prompt("stanza")
    assert "ask hu = val(apa*pa)" in fig.body and "不要 `ask … = lateral(body)`" in fig.body
    assert "θ = 2πr / l" in scheme.body and "不要写「用侧面积求圆心角」" in scheme.body
    assert "\\theta=\\frac{2\\pi r}{l}" in stanza.body and "{=N.apa:rad}" in stanza.body
    assert "`AA'^2=PA^2+PA'^2`" in stanza.body  # the structural numbers the compiler now lets through
