"""General-tier vet report (docs/V05-ARCH.md §2.4, §2.5, §9.1 WP5-H, acceptance 11): how many board
blocks are 「已核验」 / 「未核验」 and why, which sentences carry the faint dot (``Utt.vet = open``),
and where every number the tutor says comes from.

    scripts/py python fixtures/tools/vet_report.py report data/lessons/<id> [...] [--json]
    scripts/py python fixtures/tools/vet_report.py compile fixtures/scripts/p08.bs fixtures/problems/p08_*.md
    scripts/py python fixtures/tools/vet_report.py run [--case g05 ...] [--json] [--keep DIR]

``report``   one or more lesson packages (a folder with ``lesson.json`` and, when there, ``kernel.json``,
             ``material.json``, ``meta.json``) or bare ``lesson.json`` files.
``compile``  a hand-written script with the real compiler and kernel (``boardscript.compile`` +
             ``kernel.Kernel``) against the text material of its problem file; nothing is written.
``run``      the evaluation set ``fixtures/eval/general/*.case``: every case is prepared through the
             real prep pipeline (``tutor.prep.pipeline.prepare``) with the case's scripted model answers
             (``tutor.testing.scenarios_v05``, a ``FakeChat``; no network, no key), the real compiler and
             kernel and silent TTS, in a temporary data folder; then reported. Exit code 1 unless every
             case is ``ready`` with no unsourced spoken number.

What is counted (per lesson, and summed):

* **blocks**: ops that carry ``vet`` (the op that writes a block, or the first op that shows a figure);
  ``ok`` / ``open`` and the ``vet_why`` of the open ones. ``bad`` never reaches a lesson (the contract
  has no such value); ``run`` counts the vet diagnostics (``[核验]`` lines) the repair rounds received.
  A block the compiler leaves unmarked (plain words, a restatement of the problem's data, a term's definition:
  ``boardscript.general``, rule 4) is not counted, here or in the product; the report only reads the marks.
* **utts**: sentences, and those with ``Utt.vet = open``.
* **spoken numbers** (``boardscript.compiler.spoken_numbers`` + English words + Arabic digits in
  ``Utt.say``), each with the first source that has it: ``problem`` (the problem text; 0 and 1 are
  free), ``slot`` (a kernel fact of the lesson, in its exact / LaTeX / spoken form), ``board_ok`` (an
  ``ok`` block written earlier in the same stanza, in this sentence, or in an earlier stanza),
  ``board`` (a block without a mark, same places), ``board_open`` (only in ``open`` blocks) or
  ``unsourced``. Acceptance 11 wants no ``unsourced``; ``board_open`` sentences must be ``Utt.vet =
  open`` (rule G2), which the report checks too (``g2_unflagged``).

  Rule G2 is about *claims*, not blocks (V05-ARCH §2.5: 「说出的数只出现在 open 的断言里」): a block can be
  ``open`` for its words (``vet_why = text``: 「……，与公式结果相等」) or for one open link of a chain
  (``P=\frac{m}{n}`` unbound) while another claim of it was checked (``\frac{4}{10}=\frac{2}{5}`` ok), and a number of
  that ok claim backs a sentence like any ok block (the compiler's ``Block.ok_nums``). ``lesson.json`` only has the
  block's mark, so when a package has its ``script.bs`` the report compiles it again (``compile_detailed``: every
  claim and its verdict) and counts the numbers of the ok claims of a section and of the stanzas before it as
  ``board_ok`` (``claims_ok``). Without the script (a bare ``lesson.json``) it falls back to the block marks, which
  can only report more ``g2_unflagged``, never fewer. The problem's numbers are the compiler's too: Arabic digits and
  the numbers its text says in words (「三名男生」).

The numbers of a slot are found by value, not by position (a ``lesson.json`` no longer knows which
words came from a slot); a value that is both in the problem and a fact counts as ``problem``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import tempfile
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "fixtures" / "eval" / "general"
NUM = re.compile(r"\d+(?:\.\d+)?")
FREE = {"0", "1"}
SOURCES = ("problem", "slot", "board_ok", "board", "board_open", "unsourced")


# ---------------------------------------------------------------- numbers


def _nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def digits(text: str) -> set[str]:
    return {_canon(m.group()) for m in NUM.finditer(_nfkc(text))}


def _canon(v: str) -> str:
    """``3.0`` → ``3``, ``0.50`` → ``0.5``, ``007`` → ``7``: one spelling per value."""
    if "." in v:
        v = v.rstrip("0").rstrip(".")
        if "." not in v:
            return v.lstrip("0") or "0"
        head, _, tail = v.partition(".")
        return f"{head.lstrip('0') or '0'}.{tail}"
    return v.lstrip("0") or "0"


def said_numbers(say: str) -> list[tuple[str, str]]:
    """(as said, value) for every number in a sentence: Chinese numerals, English number words,
    number symbols and Arabic digits."""
    from boardscript.compiler import english_numbers, spoken_numbers, symbol_numbers

    out = [(w, _canon(v)) for w, v in [*spoken_numbers(say), *english_numbers(say), *symbol_numbers(say)]]
    out += [(m.group(), _canon(m.group())) for m in NUM.finditer(_nfkc(say))]
    return out


def content_numbers(texts: Iterable[str]) -> set[str]:
    """Numbers written on the board: Arabic digits anywhere, Chinese numerals in plain text."""
    from boardscript.compiler import spoken_numbers

    out: set[str] = set()
    for t in texts:
        out |= digits(t)
        out |= {_canon(v) for _, v in spoken_numbers(t)}
    return out


def op_texts(op: dict[str, Any]) -> list[str]:
    """The written content of one op (dict form of a contract op)."""
    k = op.get("k")
    if k == "text":
        return [r.get("s", "") for r in [*(op.get("runs") or []), *(op.get("gloss") or [])]]
    if k == "math":
        return [op.get("tex", "")]
    if k == "tab":
        return [r.get("s", "") for row in op.get("rows") or [] for cell in row for r in cell]
    if k == "line.mark":
        return [r.get("s", "") for r in op.get("gloss") or []]
    return []


def fact_numbers(kernel: dict[str, Any]) -> set[str]:
    """Every number in a kernel fact (exact, LaTeX, spoken, and the degree forms), like the compiler's
    ``_known_numbers``."""
    from boardscript.compiler import spoken_numbers

    out: set[str] = set()
    for result in kernel.values():
        for fact in (result.get("facts") or {}).values():
            for form in (fact, fact.get("deg")):
                if isinstance(form, dict):
                    out |= digits(f"{form.get('exact', '')} {form.get('latex', '')}")
                    out |= {_canon(v) for _, v in spoken_numbers(form.get("spoken") or "")}
    return out


# ---------------------------------------------------------------- one lesson


@dataclass
class Report:
    name: str
    tier: str = "exact"
    status: str = "ready"
    dual: str | None = None
    blocks: Counter = field(default_factory=Counter)  # ok / open
    open_why: Counter = field(default_factory=Counter)
    by_kind: Counter = field(default_factory=Counter)  # "<k>:<vet>"
    utts: int = 0
    utts_open: int = 0
    numbers: Counter = field(default_factory=Counter)  # source -> count
    unsourced: list[str] = field(default_factory=list)  # "<utt id> 「word」"
    g2_unflagged: list[str] = field(default_factory=list)  # board_open numbers in a sentence without Utt.vet
    warnings: list[str] = field(default_factory=list)
    vet_diagnostics: int = 0  # [核验] lines sent back to the model (run only)
    repairs: int = 0  # repair rounds (run only)
    message: str | None = None

    @property
    def open_ratio(self) -> float | None:
        n = self.blocks["ok"] + self.blocks["open"]
        return round(self.blocks["open"] / n, 3) if n else None

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["open_ratio"] = self.open_ratio
        for k in ("blocks", "open_why", "by_kind", "numbers"):
            d[k] = dict(d[k])
        return d


def report_lesson(lesson: dict[str, Any], *, problem: str | None = None, kernel: dict[str, Any] | None = None,
                  name: str | None = None, claims_ok: dict[tuple[str, str], set[str]] | None = None) -> Report:
    """Count one lesson (``Lesson.model_dump(mode="json")``). ``claims_ok``: ``("stanza" | "qa", section id)`` → the
    numbers of the claims the vet layer marked ok in that section (``ok_claim_numbers``), when the script is at hand."""
    rep = Report(name or lesson.get("id", "?"), tier=lesson.get("tier", "exact"))
    rep.warnings = list(lesson.get("warnings") or [])
    for fig in (lesson.get("figs") or {}).values():
        if isinstance(fig, dict) and fig.get("kind") == "calc" and fig.get("dual"):
            rep.dual = fig["dual"]
    if problem is None:
        problem = "\n".join(m.get("text", "") for m in (lesson.get("materials") or {}).values() if isinstance(m, dict))
    known_problem = problem_numbers(problem or "")
    known_slot = fact_numbers(kernel or {})
    claims_ok = claims_ok or {}

    earlier: dict[str, set[str]] = {"ok": set(), "none": set(), "open": set(), "claims": set()}  # earlier stanzas
    sections = [("stanza", s) for s in lesson.get("stanzas") or []] + [("qa", q) for q in lesson.get("qas") or []]
    for kind, sec in sections:
        here: dict[str, set[str]] = {"ok": set(), "none": set(), "open": set(),
                                     "claims": set(claims_ok.get((kind, sec.get("id", "")), ()))}
        for utt in sec.get("utts") or []:
            rep.utts += 1
            rep.utts_open += utt.get("vet") == "open"
            for op in utt.get("ops") or []:
                vet = op.get("vet")
                if vet in ("ok", "open"):
                    rep.blocks[vet] += 1
                    rep.by_kind[f"{op.get('k')}:{vet}"] += 1
                    if vet == "open":
                        rep.open_why[op.get("vet_why") or "-"] += 1
                elif vet is not None:
                    rep.blocks[f"invalid:{vet}"] += 1  # cannot happen through the contract
                here["ok" if vet == "ok" else "open" if vet == "open" else "none"] |= content_numbers(op_texts(op))
            flagged = False
            for word, value in dict.fromkeys(said_numbers(utt.get("say", ""))):
                src = _source(value, known_problem, known_slot, here, earlier)
                rep.numbers[src] += 1
                if src == "unsourced":
                    rep.unsourced.append(f"{utt.get('id')} 「{word}」")
                if src == "board_open" and utt.get("vet") != "open" and rep.tier == "general":
                    flagged = True
            if flagged:
                rep.g2_unflagged.append(utt.get("id", "?"))
        if kind == "stanza":  # qa branches play on top of the lesson: they do not feed later stanzas
            for key in earlier:
                earlier[key] |= here[key]
    return rep


def _source(value: str, problem: set[str], slot: set[str], here: dict[str, set[str]], earlier: dict[str, set[str]]) -> str:
    if value in problem:
        return "problem"
    if value in slot:
        return "slot"
    if value in here["ok"] or value in earlier["ok"]:
        return "board_ok"
    if value in here["claims"] or value in earlier["claims"]:  # an ok claim inside an open block (rule G2 reads claims)
        return "board_ok"
    if value in here["none"] or value in earlier["none"]:
        return "board"
    if value in here["open"] or value in earlier["open"]:
        return "board_open"
    return "unsourced"


def load_package(path: Path) -> tuple[dict[str, Any], dict[str, Any], str | None, dict[str, Any]]:
    """(lesson, kernel, problem text, meta) of a package folder or a bare lesson.json."""
    path = Path(path)
    folder = path if path.is_dir() else path.parent
    lesson_file = path / "lesson.json" if path.is_dir() else path
    lesson = json.loads(lesson_file.read_text(encoding="utf-8"))

    def opt(name: str) -> Any:
        f = folder / name
        return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None

    kernel = opt("kernel.json") or {}
    material = opt("material.json")
    problem = material.get("material", {}).get("text") if isinstance(material, dict) else None
    return lesson, kernel, problem, opt("meta.json") or {}


def problem_numbers(problem: str) -> set[str]:
    """The numbers of the problem text the way the compiler reads them (``GeneralTier.problem_nums``): Arabic digits
    and the numbers said in words; 0 and 1 are free."""
    from boardscript.compiler import spoken_numbers

    return digits(problem) | {_canon(v) for _, v in spoken_numbers(_nfkc(problem))} | FREE


def ok_claim_numbers(script: str, problem: str | None) -> dict[tuple[str, str], set[str]] | None:
    """Compile ``script`` again with the real compiler and kernel (``compile_detailed``) and return, per section
    (``("stanza", "b3")``, ``("qa", "_fallback")``), the numbers of its claims the vet layer marked ``ok``; None when the
    script is not a general-tier lesson or does not compile here (then the report reads the block marks only)."""
    from boardscript import parse
    from boardscript.compiler import compile_detailed
    from kernel import Kernel
    from tutor.prep.materials import text_material

    try:
        parsed = parse(script)
        if getattr(parsed, "tier", None) != "general":
            return None
        index = text_material(problem).index if problem else None
        compiled = compile_detailed(script, Kernel(), index, problem_text=problem, strict_checks=False)
    except Exception:  # noqa: BLE001 - an eval tool: no claim marks, the block marks still count
        return None
    starts = sorted([(sec.line, "stanza", sec.id) for sec in parsed.stanzas] + [(sec.line, "qa", sec.id) for sec in parsed.qas])
    out: dict[tuple[str, str], set[str]] = {}
    for claim, verdict in compiled.vet:
        if verdict is None or verdict.state != "ok":
            continue
        sec = next(((kind, sid) for line, kind, sid in reversed(starts) if line <= claim.line), None)
        if sec is not None:  # claims of the model layer (before the first stanza) back no sentence by themselves
            out.setdefault(sec, set()).update(digits(" ".join(claim.parts)))
    return out


def report_package(path: Path) -> Report:
    lesson, kernel, problem, meta = load_package(path)
    folder = Path(path) if Path(path).is_dir() else Path(path).parent
    script = folder / "script.bs"
    claims = ok_claim_numbers(script.read_text(encoding="utf-8"), problem) \
        if lesson.get("tier") == "general" and script.is_file() else None
    rep = report_lesson(lesson, problem=problem, kernel=kernel, name=folder.name if Path(path).is_dir() else Path(path).name,
                        claims_ok=claims)
    rep.dual = rep.dual or meta.get("dual")
    return rep


# ---------------------------------------------------------------- compile a hand-written script


def problem_text(md: str) -> str:
    keep = [ln for ln in md.splitlines() if ln.strip() and not ln.lstrip().startswith(("#", "答案"))]
    return "\n".join(keep)


def compile_script(script: Path, problem_md: Path) -> Report:
    from boardscript import compile
    from kernel import Kernel
    from tutor.prep.materials import text_material

    problem = problem_text(problem_md.read_text(encoding="utf-8"))
    bundle = text_material(problem)
    kernel = Kernel()
    # not baked: timing does not change any count here
    src = script.read_text(encoding="utf-8")
    lesson = compile(src, kernel, bundle.index, problem_text=problem)
    data = lesson.model_dump(mode="json")
    facts = _solve_facts(src, kernel)
    claims = ok_claim_numbers(src, problem) if data.get("tier") == "general" else None
    return report_lesson(data, problem=problem, kernel=facts, name=script.stem, claims_ok=claims)


def _solve_facts(src: str, kernel: Any) -> dict[str, Any]:
    """The kernel results of the script's figures, for the ``slot`` source."""
    from boardscript import parse

    out: dict[str, Any] = {}
    for fb in parse(src).figs:
        try:
            out[fb.scene.name] = kernel.evaluate(fb.scene).model_dump(mode="json")
        except Exception:  # noqa: BLE001 - a figure that needs given facts (line1d) adds no numbers of its own
            continue
    return out


# ---------------------------------------------------------------- run the evaluation set


def _offline_materials(golden_dir: Path):
    import httpx

    from tutor.prep.materials import MaterialSource

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    return MaterialSource("http://ingest.invalid", golden_dir, client=httpx.AsyncClient(transport=httpx.MockTransport(down)))


async def run_case(case: Any, data_dir: Path) -> Report:
    """Prepare one evaluation case through the real pipeline with its scripted answers."""
    from tutor.modelport.provider import ProviderModel
    from tutor.prep.pipeline import PrepDeps, prepare
    from tutor.prep.toolchain import load_toolchain
    from tutor.testing.fakes import FakeChat, FakeHub
    from tutor.testing.scenarios_v05 import from_case
    from tutor.tts import SilentTts

    sc = from_case(case)
    chat = FakeChat(sc.chat)
    hub = FakeHub({"lesson_writer": ("eval", "scripted"), "answerer": ("eval", "scripted")}, chat=chat)
    lessons = data_dir / "lessons"
    lessons.mkdir(parents=True, exist_ok=True)
    deps = PrepDeps(model=ProviderModel(hub), toolchain=load_toolchain(), tts=SilentTts(),
                    materials=_offline_materials(lessons), lessons_dir=lessons, package_meta=True)
    final = await prepare(case.id, deps, text=case.problem)
    folder = lessons / case.id
    if final.status == "ready" and (folder / "lesson.json").is_file():
        rep = report_package(folder)
    else:
        rep = Report(case.id, tier=final.tier or "?")
    rep.name, rep.status, rep.message = case.id, final.status if final.status != "failed" else f"failed:{final.reason}", final.message
    rep.dual = rep.dual or final.dual
    for req in chat.calls:
        if any(m.role == "assistant" for m in req.messages):
            rep.repairs += 1
            rep.vet_diagnostics += len(vet_lines(req.messages[-1].text))
    return rep


_DIAG = re.compile(r"<diagnostics>\n?(.*?)</diagnostics>", re.S)


def vet_lines(repair_prompt: str) -> list[str]:
    """The ``[核验]`` diagnostics of one repair prompt (only inside ``<diagnostics>``: the prompt's own
    instructions mention the tag too)."""
    m = _DIAG.search(repair_prompt)
    return [ln for ln in (m.group(1) if m else "").splitlines() if "[核验]" in ln]


def warning_codes(warnings: list[str]) -> list[str]:
    """``fig_fallback: …`` → ``fig_fallback``; rule warnings (``第12行 [规则G4] …``) → ``G4``."""
    out = []
    for w in warnings:
        m = re.match(r"^([a-z_]+):", w) or re.search(r"\[规则(G\d|\d)\]", w)
        out.append(m.group(1) if m else "other")
    return out


def run_cases(ids: list[str] | None = None, keep: Path | None = None) -> list[Report]:
    from tutor.testing.scenarios_v05 import load_cases

    cases = load_cases(str(CASES))
    chosen = [cases[i] for i in ids] if ids else list(cases.values())
    out: list[Report] = []
    with tempfile.TemporaryDirectory(prefix="lt-vet-") as tmp:
        base = Path(keep) if keep else Path(tmp)
        for case in chosen:
            out.append(asyncio.run(run_case(case, base)))
    return out


# ---------------------------------------------------------------- output


def total(reports: list[Report]) -> Report:
    t = Report("total", tier="-")
    for r in reports:
        for k in ("blocks", "open_why", "by_kind", "numbers"):
            getattr(t, k).update(getattr(r, k))
        t.utts += r.utts
        t.utts_open += r.utts_open
        t.unsourced += [f"{r.name}: {u}" for u in r.unsourced]
        t.g2_unflagged += [f"{r.name}: {u}" for u in r.g2_unflagged]
        t.vet_diagnostics += r.vet_diagnostics
        t.repairs += r.repairs
    t.status = f"{sum(r.status == 'ready' for r in reports)}/{len(reports)} ready"
    return t


def text_table(reports: list[Report]) -> str:
    head = f"{'lesson':<10} {'status':<22} {'tier':<8} {'dual':<8} {'ok':>4} {'open':>5} {'open%':>6} " \
           f"{'utts':>5} {'u.open':>6} {'said':>5} {'unsrc':>5} {'repair':>6} {'[核验]':>6}  open why / warnings"
    rows = [head]
    for r in [*reports, total(reports)] if len(reports) > 1 else reports:
        ratio = "-" if r.open_ratio is None else f"{100 * r.open_ratio:.0f}%"
        why = " ".join(f"{k}:{v}" for k, v in sorted(r.open_why.items()))
        codes = [c for c in warning_codes(r.warnings) if c != "other"]
        if codes:
            why = (why + "  warn " + ",".join(codes)).strip()
        rows.append(f"{r.name:<10} {r.status[:22]:<22} {r.tier:<8} {str(r.dual or '-'):<8} {r.blocks['ok']:>4} "
                    f"{r.blocks['open']:>5} {ratio:>6} {r.utts:>5} {r.utts_open:>6} {sum(r.numbers.values()):>5} "
                    f"{len(r.unsourced):>5} {r.repairs:>6} {r.vet_diagnostics:>6}  {why}")
    sources = total(reports).numbers
    rows.append("spoken numbers by source: " + "  ".join(f"{s}:{sources[s]}" for s in SOURCES))
    for r in reports:
        for u in r.unsourced:
            rows.append(f"  unsourced  {r.name} {u}")
        for u in r.g2_unflagged:
            rows.append(f"  G2: board_open number in a sentence without Utt.vet  {r.name} {u}")
        if r.message and r.status != "ready":
            rows.append(f"  {r.name}: {r.message[:160]}")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report", help="report lesson packages or lesson.json files")
    r.add_argument("paths", nargs="+", type=Path)
    c = sub.add_parser("compile", help="compile a hand-written script against its problem text and report")
    c.add_argument("script", type=Path)
    c.add_argument("problem", type=Path)
    u = sub.add_parser("run", help="prepare the evaluation cases with their scripted answers and report")
    u.add_argument("--case", action="append", help="only this case id (repeatable)")
    u.add_argument("--keep", type=Path, help="write the lesson packages here instead of a temporary folder")
    for p in (r, c, u):
        p.add_argument("--json", action="store_true", help="JSON instead of a table")
    args = ap.parse_args(argv)

    if args.cmd == "report":
        reports = [report_package(p) for p in args.paths]
    elif args.cmd == "compile":
        reports = [compile_script(args.script, args.problem)]
    else:
        reports = run_cases(args.case, args.keep)
    if args.json:
        print(json.dumps({"lessons": [x.as_dict() for x in reports], "total": total(reports).as_dict()},
                         ensure_ascii=False, indent=1))
    else:
        print(text_table(reports))
    if args.cmd == "run":
        bad = [x for x in reports if x.status != "ready" or x.unsourced or x.blocks.get("invalid:bad")]
        return 1 if bad else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
