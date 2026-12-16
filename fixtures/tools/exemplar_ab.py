"""Paired comparison of eval runs with and without exemplar lessons (docs/V12-ARCH.md §10.3–§10.5, WP12-0).

    scripts/py python fixtures/tools/exemplar_ab.py R0.json R1.json [R2.json R3.json]
    scripts/py python fixtures/tools/exemplar_ab.py --control R0.json --exemplar R1.json --json --out ab.json

Reads 2–4 result files of ``fixtures/tools/eval_run.py`` (``--json --out`` or ``.results/eval-<date>.json``). The arm of a
positional file is its ``exemplars.mode`` (``--exemplars none`` → ``off`` = control; ``stanza`` / ``all`` = exemplar; a
file without the field, written before v1.2 or without the flag, counts as control); ``--control`` / ``--exemplar`` name
the arm explicitly. Only the cases of one engine (``--engine``, default ``harness``) are compared. No model call, no
network; the files hold only numbers, codes and ids, and so does the output.

Per arm (its rounds pooled): stanza first-pass rate (stanzas without a repair round / all stanzas), stanza + qa repair
rounds per case, coverage (cases whose ``exemplars.state`` is ``used``) and the guard numbers of §10.4. Paired (the case
ids both arms ran): the first-pass difference exemplar − control and the difference of stanza + qa repairs per case, each
with a case-level bootstrap interval (cases resampled with replacement, every round of a drawn case goes with it; fixed
seed, so the same files give the same interval). Verdict (§10.5): ``harmful`` when a guard fails, ``pass`` when the
first-pass difference is at least +8 points and repairs per case are not higher, else ``uncertain``.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import random
import sys
from collections import Counter
from pathlib import Path
from typing import Any

PASS_GAIN = 0.08  # §10.5: first-pass difference that switches the default on
OPEN_SLACK = 0.03  # §10.4 guards
TEACHING_SLACK = 2
COST_FACTOR = 1.05
FIRST_MS_SLACK = 1500.0
COPY_MAX = 0.15
UNSOURCED = "2:number_unsourced"
BOOT = 2000
SEED = 12
ALPHA = 0.05


def _eval_run():
    """``fixtures/tools/eval_run.py`` (its price table and percentile rule)."""
    name = "_lt_eval_run"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("eval_run.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- reading


def arm_of(data: dict[str, Any]) -> str:
    """``control`` or ``exemplar`` from a result file's ``exemplars.mode``."""
    mode = (data.get("exemplars") or {}).get("mode") or "off"
    return "control" if mode == "off" else "exemplar"


def load(path: Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("tool") != "eval_run" or not isinstance(data.get("cases"), list):
        raise SystemExit(f"{path}: not an eval_run result file")
    return data


def cases_of(data: dict[str, Any], engine: str | None) -> list[dict[str, Any]]:
    return [c for c in data["cases"] if c.get("engine") == engine]


def sq_repairs(case: dict[str, Any]) -> int:
    rep = case.get("repairs") or {}
    return int(rep.get("stanza", 0)) + int(rep.get("qa", 0))


def sq_cost(case: dict[str, Any], price: tuple[float, ...]) -> float:
    keys = _eval_run().TOKEN_KEYS
    st = case.get("step_tokens") or {}
    return sum(int((st.get(step) or {}).get(k, 0)) * p for step in ("stanza", "qa") for k, p in zip(keys, price)) / 1e6


# ---------------------------------------------------------------- one arm


def arm_summary(rounds: list[list[dict[str, Any]]], price: tuple[float, ...]) -> dict[str, Any]:
    """Pooled numbers of one arm (``rounds``: the cases of each of its files)."""
    pct = _eval_run()._pct
    runs = [c for r in rounds for c in r]
    n, k = len(runs), max(len(rounds), 1)
    fps = [c["unit_first_pass"] for c in runs if c.get("unit_first_pass")]
    units, first = sum(f["units"] for f in fps), sum(f["first_pass"] for f in fps)
    ok = sum(int((c.get("vet") or {}).get("ok", 0)) for c in runs)
    opn = sum(int((c.get("vet") or {}).get("open", 0)) for c in runs)
    firsts = [c["first_unit_ms"] for c in runs if c.get("first_unit_ms") is not None]
    copies = [c["copy_ratio"] for c in runs if c.get("copy_ratio") is not None]
    causes: Counter[str] = Counter()
    for c in runs:
        causes.update(c.get("repair_causes") or {})
    return {
        "rounds": len(rounds), "cases": n,
        "units": units, "first_pass": first, "first_pass_rate": round(first / units, 4) if units else None,
        "sq_repairs_per_case": round(sum(map(sq_repairs, runs)) / n, 4) if n else None,
        "ready": sum(c.get("status") == "ready" for c in runs),
        "answer_hit": sum(c.get("answer_hit") is True for c in runs),
        "passed": sum(bool(c.get("passed")) for c in runs),
        "open_ratio": round(opn / (ok + opn), 4) if ok + opn else None,
        "teaching_diags_per_round": round(sum(int(c.get("teaching_diags") or 0) for c in runs) / k, 3),
        "unsourced_repairs_per_round": round(causes.get(UNSOURCED, 0) / k, 3),
        "sq_usd_per_case": round(sum(sq_cost(c, price) for c in runs) / n, 5) if n else None,
        "first_unit_ms_p50": pct(firsts, 0.5),
        "copy_ratio_max": max(copies) if copies else None,
        "covered": sum((c.get("exemplars") or {}).get("state") == "used" for c in runs),
    }


# ---------------------------------------------------------------- paired


def _by_case(rounds: list[list[dict[str, Any]]]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for r in rounds:
        for c in r:
            got = out.setdefault(c["id"], {"units": 0, "first_pass": 0, "repairs": 0, "runs": 0})
            fp = c.get("unit_first_pass") or {}
            got["units"] += int(fp.get("units", 0))
            got["first_pass"] += int(fp.get("first_pass", 0))
            got["repairs"] += sq_repairs(c)
            got["runs"] += 1
    return out


def _diffs(ids: list[str], ctl: dict[str, dict[str, int]], ex: dict[str, dict[str, int]]) -> tuple[float | None, float | None]:
    """(pooled first-pass rate exemplar − control, stanza + qa repairs per case exemplar − control) over ``ids``
    (a case id drawn twice counts twice)."""
    def rate(side: dict[str, dict[str, int]]) -> float | None:
        u = sum(side[i]["units"] for i in ids)
        return sum(side[i]["first_pass"] for i in ids) / u if u else None

    def per_case(side: dict[str, dict[str, int]]) -> float | None:
        n = sum(side[i]["runs"] for i in ids)
        return sum(side[i]["repairs"] for i in ids) / n if n else None

    a, b = rate(ex), rate(ctl)
    c, d = per_case(ex), per_case(ctl)
    return (None if a is None or b is None else a - b), (None if c is None or d is None else c - d)


def _interval(values: list[float], alpha: float = ALPHA) -> list[float] | None:
    if not values:
        return None
    s = sorted(values)
    lo = s[max(0, min(len(s) - 1, math.floor(alpha / 2 * len(s))))]
    hi = s[max(0, min(len(s) - 1, math.ceil((1 - alpha / 2) * len(s)) - 1))]
    return [round(lo, 4), round(hi, 4)]


def paired(ctl_rounds: list[list[dict[str, Any]]], ex_rounds: list[list[dict[str, Any]]], *, boot: int = BOOT,
           seed: int = SEED, alpha: float = ALPHA) -> dict[str, Any]:
    """Differences exemplar − control over the case ids both arms ran, with case-level bootstrap intervals."""
    ctl, ex = _by_case(ctl_rounds), _by_case(ex_rounds)
    ids = sorted(set(ctl) & set(ex))
    fp, rep = _diffs(ids, ctl, ex)
    rng = random.Random(seed)
    fps, reps = [], []
    for _ in range(boot if ids else 0):
        draw = [rng.choice(ids) for _ in ids]
        a, b = _diffs(draw, ctl, ex)
        if a is not None:
            fps.append(a)
        if b is not None:
            reps.append(b)
    return {
        "cases": ids, "only_control": sorted(set(ctl) - set(ex)), "only_exemplar": sorted(set(ex) - set(ctl)),
        "first_pass_diff": None if fp is None else round(fp, 4), "first_pass_ci": _interval(fps, alpha),
        "sq_repairs_diff": None if rep is None else round(rep, 4), "sq_repairs_ci": _interval(reps, alpha),
        "boot": boot, "seed": seed, "alpha": alpha,
    }


# ---------------------------------------------------------------- guards and verdict


def _guard(name: str, ctl: Any, ex: Any, ok: bool | None, rule: str) -> dict[str, Any]:
    return {"guard": name, "control": ctl, "exemplar": ex, "ok": ok, "rule": rule}


def guards(c: dict[str, Any], e: dict[str, Any]) -> list[dict[str, Any]]:
    """§10.4's guard rails; ``ok`` None when a side has no number (not judged)."""
    def le(a: Any, b: Any) -> bool | None:
        return None if a is None or b is None else a <= b + 1e-9

    every = (c["ready"] == c["answer_hit"] == c["passed"] == c["cases"]
             and e["ready"] == e["answer_hit"] == e["passed"] == e["cases"])
    return [
        _guard("ready_hit_passed", f"{c['ready']}/{c['answer_hit']}/{c['passed']} of {c['cases']}",
               f"{e['ready']}/{e['answer_hit']}/{e['passed']} of {e['cases']}", every, "every case ready, hit, passed"),
        _guard("open_ratio", c["open_ratio"], e["open_ratio"],
               le(e["open_ratio"], None if c["open_ratio"] is None else c["open_ratio"] + OPEN_SLACK), "<= control + 3 pts"),
        _guard("teaching_diags", c["teaching_diags_per_round"], e["teaching_diags_per_round"],
               le(e["teaching_diags_per_round"], c["teaching_diags_per_round"] + TEACHING_SLACK), "per round <= control + 2"),
        _guard("number_unsourced", c["unsourced_repairs_per_round"], e["unsourced_repairs_per_round"],
               le(e["unsourced_repairs_per_round"], c["unsourced_repairs_per_round"]), "per round <= control"),
        _guard("sq_cost", c["sq_usd_per_case"], e["sq_usd_per_case"],
               le(e["sq_usd_per_case"], None if c["sq_usd_per_case"] is None else c["sq_usd_per_case"] * COST_FACTOR),
               "stanza + qa per case <= control x 1.05"),
        _guard("first_stanza_p50", c["first_unit_ms_p50"], e["first_unit_ms_p50"],
               le(e["first_unit_ms_p50"], None if c["first_unit_ms_p50"] is None else c["first_unit_ms_p50"] + FIRST_MS_SLACK),
               "<= control + 1.5 s"),
        _guard("copy_ratio", c["copy_ratio_max"], e["copy_ratio_max"],
               None if e["copy_ratio_max"] is None else e["copy_ratio_max"] <= COPY_MAX, "every case <= 15%"),
    ]


def verdict(pair: dict[str, Any], rails: list[dict[str, Any]]) -> str:
    if any(g["ok"] is False for g in rails):
        return "harmful"
    fp, rep = pair["first_pass_diff"], pair["sq_repairs_diff"]
    if fp is not None and fp >= PASS_GAIN - 1e-9 and rep is not None and rep <= 1e-9:
        return "pass"
    return "uncertain"


def compare(control: list[dict[str, Any]], exemplar: list[dict[str, Any]], *, engine: str | None = "harness",
            price: tuple[float, ...] | None = None, boot: int = BOOT, seed: int = SEED) -> dict[str, Any]:
    """The whole comparison of parsed result files (``control`` / ``exemplar``: one dict per file)."""
    if not control or not exemplar:
        raise SystemExit("exemplar_ab: needs at least one control and one exemplar result file")
    price = tuple(price or _eval_run().PRICE)
    ctl_rounds = [cases_of(d, engine) for d in control]
    ex_rounds = [cases_of(d, engine) for d in exemplar]
    if not any(ctl_rounds) or not any(ex_rounds):
        raise SystemExit(f"exemplar_ab: no cases of engine {engine!r} in one of the arms")
    c, e = arm_summary(ctl_rounds, price), arm_summary(ex_rounds, price)
    pair = paired(ctl_rounds, ex_rounds, boot=boot, seed=seed)
    rails = guards(c, e)
    return {"tool": "exemplar_ab", "engine": engine, "arms": {"control": c, "exemplar": e}, "paired": pair,
            "guards": rails, "verdict": verdict(pair, rails)}


# ---------------------------------------------------------------- output


def text_table(out: dict[str, Any]) -> str:
    def pct(v: float | None) -> str:
        return "-" if v is None else f"{100 * v:.1f}"

    c, e, p = out["arms"]["control"], out["arms"]["exemplar"], out["paired"]
    rows = [f"exemplar_ab  engine={out['engine']}  files: {', '.join(out.get('files', {}).get('control', []))} | "
            f"{', '.join(out.get('files', {}).get('exemplar', []))}",
            f"{'arm':<9} {'rounds':>6} {'cases':>5} {'units':>5} {'1st pass':>9} {'sq rep/case':>11} {'covered':>7}"]
    for name, a in (("control", c), ("exemplar", e)):
        rows.append(f"{name:<9} {a['rounds']:>6} {a['cases']:>5} {a['units']:>5} {pct(a['first_pass_rate']):>8}% "
                    f"{str(a['sq_repairs_per_case']):>11} {a['covered']:>4}/{a['cases']}")
    ci = p["first_pass_ci"]
    rci = p["sq_repairs_ci"]
    rows.append(f"paired on {len(p['cases'])} cases: first pass {'-' if p['first_pass_diff'] is None else f'{100 * p['first_pass_diff']:+.1f}'} pts "
                f"[{'-' if not ci else f'{100 * ci[0]:+.1f}, {100 * ci[1]:+.1f}'}]  stanza+qa repairs/case "
                f"{'-' if p['sq_repairs_diff'] is None else f'{p['sq_repairs_diff']:+.2f}'} "
                f"[{'-' if not rci else f'{rci[0]:+.2f}, {rci[1]:+.2f}'}]  ({p['boot']} draws, seed {p['seed']})")
    if p["only_control"] or p["only_exemplar"]:
        rows.append(f"unpaired: control only {p['only_control']}  exemplar only {p['only_exemplar']}")
    for g in out["guards"]:
        mark = {True: "ok", False: "FAIL", None: "n/a"}[g["ok"]]
        rows.append(f"  {mark:<4} {g['guard']:<18} control {g['control']}  exemplar {g['exemplar']}  ({g['rule']})")
    rows.append(f"verdict: {out['verdict']}")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*", type=Path, help="result files; arm from each file's exemplars.mode")
    ap.add_argument("--control", action="append", type=Path, default=[], help="a control result file (repeatable)")
    ap.add_argument("--exemplar", action="append", type=Path, default=[], help="an exemplar result file (repeatable)")
    ap.add_argument("--engine", default="harness", help="the engine whose cases are compared (default harness)")
    ap.add_argument("--boot", type=int, default=BOOT, help="bootstrap draws (default %(default)s)")
    ap.add_argument("--seed", type=int, default=SEED, help="bootstrap seed (default %(default)s)")
    ap.add_argument("--price", help="USD per million tokens: input,output,cache_read,cache_write (default eval_run's)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a table")
    ap.add_argument("--out", type=Path, help="also write the JSON here")
    args = ap.parse_args(argv)
    paths = {"control": list(args.control), "exemplar": list(args.exemplar)}
    loaded: dict[str, list[dict[str, Any]]] = {"control": [load(p) for p in paths["control"]],
                                                "exemplar": [load(p) for p in paths["exemplar"]]}
    for path in args.files:
        data = load(path)
        arm = arm_of(data)
        loaded[arm].append(data)
        paths[arm].append(path)
    total = sum(len(v) for v in loaded.values())
    if not 2 <= total <= 4:
        ap.error(f"wants 2 to 4 result files, got {total}")
    price = None
    if args.price:
        try:
            price = tuple(float(x) for x in args.price.split(","))
            assert len(price) == 4
        except (ValueError, AssertionError):
            ap.error("--price wants four numbers: input,output,cache_read,cache_write")
    out = compare(loaded["control"], loaded["exemplar"], engine=args.engine, price=price, boot=args.boot, seed=args.seed)
    out["files"] = {k: [p.name for p in v] for k, v in paths.items()}  # file names, not paths
    text = json.dumps(out, ensure_ascii=False, indent=1)
    print(text if args.json else text_table(out))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
