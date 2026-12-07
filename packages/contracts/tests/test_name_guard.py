"""scripts/check-names.py: the tokeniser, the exemption marker and the table itself.

The table holds digests only, so the tests swap in a table of harmless words (``foo`` …).
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture()
def guard():
    spec = importlib.util.spec_from_file_location("check_names", REPO / "scripts" / "check-names.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def toy(guard, monkeypatch):
    """The guard with a toy table: ``foo`` -> bar, ``quxnow`` -> zed."""
    monkeypatch.setattr(guard, "DENY", {guard.digest("foo"): "bar", guard.digest("quxnow"): "zed"})
    monkeypatch.setattr(guard, "_seen", {})
    return guard


def test_words_are_split_at_case_digit_and_separator_boundaries(guard):
    assert guard.words_of("currentFooId") == ["current", "foo", "id"]
    assert guard.words_of("FOO_GAP-ms2") == ["foo", "gap", "ms", "2"]
    assert guard.words_of("HTTPServer") == ["http", "server"]
    assert guard.normalise("Qux_Now") == guard.normalise("qux-now") == "quxnow"


@pytest.mark.parametrize("line", [
    "foo", "Foo", "FOO", '{"t": "foo"}', "x.foo = 1", "seekFoo(fooId)", "self._foo_of[utt.id]",
    ".foo.on { color: red }", "lt-role-foo", "FOO_GAP", "quxNow()", "self.qux_now", "last-qux-now-ms", "f-o-o",
])
def test_listed_names_are_found_in_any_spelling(toy, line):
    assert toy.hits_in(line)


@pytest.mark.parametrize("line", ["food", "tofoo", "fo o", "qux now", "quxnowadays", "bar zed", "讲稿 f.o.o"])
def test_other_words_pass(toy, line):
    assert toy.hits_in(line) == []


def test_hint_names_the_replacement(toy):
    assert toy.hits_in("const fooId = quxNow()") == [("fooId", "bar"), ("quxNow", "zed")]


def test_check_walks_the_tree_skips_vendored_code_and_honours_the_marker(toy, tmp_path, capsys):
    (tmp_path / "apps/web/src").mkdir(parents=True)
    (tmp_path / "apps/web/node_modules/dep").mkdir(parents=True)
    (tmp_path / "packages").mkdir()
    (tmp_path / "apps/web/src/a.ts").write_text("const ok = 1;\nexport const foo = 2;\n", encoding="utf-8")
    (tmp_path / "apps/web/node_modules/dep/index.js").write_text("exports.foo = 1;\n", encoding="utf-8")
    (tmp_path / "packages/b.py").write_text("x = lib.foo(1)  # names-ok: third-party API\n", encoding="utf-8")
    (tmp_path / "packages/pic.png").write_bytes(b"\x89PNG foo")
    (tmp_path / "packages/uv.lock").write_text('name = "foo"\n', encoding="utf-8")
    assert toy.check(tmp_path) == 1
    out = capsys.readouterr().out
    assert "apps/web/src/a.ts:2: `foo` is in the name table; use: bar" in out
    assert "1 hits, 1 exempted lines" in out
    assert "node_modules" not in out and "pic.png" not in out and "uv.lock" not in out

    (tmp_path / "apps/web/src/a.ts").write_text("const ok = 1;\n", encoding="utf-8")
    assert toy.check(tmp_path) == 0


def test_a_marker_needs_a_reason(toy, tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/x.sh").write_text("foo  # names-ok:\n", encoding="utf-8")
    assert toy.check(tmp_path) == 1


def test_table_is_digests_only_and_its_hints_are_not_listed(guard):
    assert len(guard.DENY) >= 20
    for key, hint in guard.DENY.items():
        assert re.fullmatch(r"[0-9a-f]{64}", key)
        assert hint
        for word in re.findall(r"[A-Za-z]+", hint):
            assert guard.lookup(guard.normalise(word)) is None, f"hint word {word!r} is itself listed"
    # the names this repository chose instead
    for word in ["stanza", "stanzas", "dip", "dipped", "greet", "remark", "headline", "shade", "jot"]:
        assert guard.lookup(word) is None


def test_this_repository_is_clean(guard, capsys):
    assert guard.check(REPO) == 0, capsys.readouterr().out
