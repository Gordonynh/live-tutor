"""The vet layer (核验层, docs/V05-ARCH.md §2.4): checks the claims a general-tier lesson writes on the
board against the lesson's basis, with SymPy, before anything reaches a student.

    from kernel.vet import run
    verdicts = run(basis, claims, budget_ms=20000)     # contracts.VetBasis, list[contracts.Claim]

``run`` keeps the five promises of ``contracts.VetPort.vet``:

1. exactly one ``VetVerdict`` per claim, in the order of ``claims``;
2. it never raises for a claim: what cannot be read or decided is ``open`` with a ``why``;
3. ``budget_ms`` bounds the whole call; each claim also has its own limit (``claim_ms``: 400 ms in
   prep, 300 ms live; by default 300 when ``budget_ms`` ≤ 800, else 400); a claim not reached in time
   or cut off is ``open`` / ``timeout`` — a timeout is never ``bad``;
4. a claim whose ``prev`` is not an earlier claim of the same call is ``open`` / ``premise``;
5. verdicts are cached by (basis fingerprint, normalised claim text and the chain above it); a
   timeout is not cached.

Case branches (2026-12-13, ``_case_branches``): an inequality solved case by case writes one line per case
(``x-2>0`` 且 ``x-3>0`` → ``x>3``; ``x-2<0`` 且 ``x-3<0`` → ``x<2``). Each line alone holds only on part of the calc
solution set, so the head rule calls it 「这里的解是 x∈(3, +∞)，演算的解是 …」 and the second one, as a step of the first,
「和上一步不等价」. After the whole call: ``bad`` claims in one unknown whose solution set is a non-empty proper subset of
the same calc / prove set C, and whose sets together make up C, are the branches of one case split → ``ok`` (the
kernel has checked that every branch lies in C and that no solution of C is missing); a line right after the last
branch whose set is C (the union 「x<2 或 x>3」 written as a step) is ``ok`` too. A partial set that nothing completes
(a solution genuinely lost) stays ``bad``. Done on the verdicts of this call only, never cached.

Names the board defines (2026-12-13, ``defs``): after the whole call, the claims that use a name the board itself
defines (``N = C_5^3 = 10``, ``P_1 = …``) are judged again with its value; an ``open`` claim becomes ``ok`` when every
such name it uses is confirmed against the basis (see ``defs``). Never a new ``bad``, never cached apart from the
claims' own verdicts.

Conditions (2026-12-13, ``Claim.when``): a relation the board states under a condition (「$n\\ge2$ 时 $a_n=…$」, a bracket
``(n\\geq2)`` after it) is checked for every value of the condition's one unknown (``claims.judge_when``); the condition is
never a claim, a given or an anchor. Conditions the basis makes true are dropped; a conditional claim anchors no chain.

Segments (2026-12-13): capital letters the problem or a figure names as points make ``AB`` one name (``latex_in``), bound
by the problem's own lengths or a fact, else unbound; a diagram's length labels are definitions for ``defs``.

Modules: ``latex_in`` (LaTeX → SymPy), ``binds`` (bindings and basis relations), ``claims`` (table
2.4.4), ``chain`` (derivation steps, premise anchoring), ``sample`` (seeded points), ``defs`` (the board's names). The problem text
in the basis is used only in memory and never logged.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict

import sympy as sp

from contracts import Claim, VetBasis, VetVerdict

from ..errors import KernelTimeout
from ..guard import call_with_timeout
from . import binds, chain, claims, defs
from .chain import BROKEN, Ctx
from .latex_in import Group, VetOpen, read

PREP_CLAIM_MS = 400
LIVE_CLAIM_MS = 300
CACHE_SIZE = 4096
ENV_CACHE = 16
ENV_S = 5.0  # at most this long to build the bindings of one basis

_lock = threading.Lock()
_cache: OrderedDict = OrderedDict()
_envs: OrderedDict = OrderedDict()
_warm = False
stats = {"hits": 0, "misses": 0, "timeouts": 0}


def warm() -> None:
    """Load SymPy's solvers once, outside any claim's time limit (the first ``solveset`` /
    ``simplify`` of a process takes several hundred ms)."""
    global _warm
    if _warm:
        return
    import sympy as sp

    x = sp.Symbol("x", real=True)
    sp.solveset(x**2 - 1, x, sp.S.Reals)
    sp.solveset(sp.Lt(x**2, 1), x, sp.S.Reals)
    sp.simplify(sp.sin(x) ** 2 + sp.cos(x) ** 2 - 1)
    sp.N(sp.sqrt(2), 40)
    read("x^2-4x+3=(x-1)(x-3)")
    _warm = True


def env_for(basis: VetBasis) -> binds.Env:
    fp = binds.fingerprint(basis)
    with _lock:
        env = _envs.get(fp)
        if env is not None:
            _envs.move_to_end(fp)
            return env
    env = binds.build(basis)
    with _lock:
        _envs[fp] = env
        while len(_envs) > ENV_CACHE:
            _envs.popitem(last=False)
    return env


def clear_cache() -> None:
    with _lock:
        _cache.clear()
        _envs.clear()
        for k in stats:
            stats[k] = 0


def _norm(c: Claim) -> tuple:
    return (c.kind, c.join, c.ref, tuple(" ".join(p.split()) for p in c.parts), tuple(" ".join(w.split()) for w in c.when))


def _judge(c: Claim, env: binds.Env, prev: Ctx | None, has_prev: bool, chained: bool) -> claims.Out:
    """One claim; raises VetOpen for what cannot be read."""
    if c.kind == "set":
        return claims.judge_set(c.parts[0] if c.parts else "", c.ref, env)
    if c.kind == "func":
        return claims.judge_func(c.parts[0] if c.parts else "", c.ref, env)
    if not c.parts:
        raise VetOpen("parse", "no parts")
    segs_per_part = [read(p, env) for p in c.parts]
    if c.when:
        got = _judge_when(c, segs_per_part, env)
        if got is not None:
            return got
    if len(c.parts) > 1:
        if any(len(s) != 1 for s in segs_per_part):
            raise VetOpen("parse", "derivation arrows inside a joined claim")
        return claims.judge_rel(Group(c.join, [s[0] for s in segs_per_part]), env, prev, has_prev, chained)
    segs = segs_per_part[0]
    # ⇒ inside one piece: an internal chain; the claim gets its worst step
    out_all: list[claims.Out] = []
    ctx, hp = prev, has_prev
    for k, seg in enumerate(segs):
        out = claims.judge_rel(seg, env, ctx, hp, chained or len(segs) > 1)
        out_all.append(out)
        if out.ctx != claims.PASS:
            ctx = out.ctx
        hp = True
    rank = {"bad": 2, "open": 1, "ok": 0}
    worst = max(out_all, key=lambda o: rank[o.state])
    final_ctx = ctx if len(segs) > 1 else out_all[0].ctx
    sides = [s for o in out_all for s in o.sides]
    return claims.Out(worst.state, worst.why, worst.counter, sides, final_ctx)


def _judge_when(c: Claim, segs_per_part: list, env: binds.Env) -> claims.Out | None:
    """A claim stated under conditions (``Claim.when``, ``claims.judge_when``): every derivation segment of it must hold
    for every value the conditions allow; the claim gets its worst segment. None: the conditions are true constants once
    the basis is bound, judge the claim as if it had none."""
    conds = []
    for w in c.when:
        got = read(w, env)
        if len(got) != 1:
            raise VetOpen("parse", "condition with derivation arrows")
        conds.append(got[0])
    fixed = claims.constant_condition(conds)
    if fixed is True:  # the basis makes the condition true (「若 $a_1=3$」, a1 = 3): the claim is judged as without it
        return None
    if fixed is False:
        raise VetOpen("premise", "the condition contradicts the basis")
    if len(c.parts) > 1:
        if any(len(s) != 1 for s in segs_per_part):
            raise VetOpen("parse", "derivation arrows inside a joined claim")
        return claims.judge_when(Group(c.join, [s[0] for s in segs_per_part]), conds, env)
    outs = [claims.judge_when(seg, conds, env) for seg in segs_per_part[0]]
    rank = {"bad": 2, "open": 1, "ok": 0}
    worst = max(outs, key=lambda o: rank[o.state])
    sides = [s for o in outs for s in o.sides]
    ctx = claims.PASS if worst.state == "ok" else BROKEN
    return claims.Out(worst.state, worst.why, worst.counter, sides, ctx)


def run(basis: VetBasis | dict, claim_list: list[Claim] | list[dict], budget_ms: int,
        *, claim_ms: int | None = None) -> list[VetVerdict]:
    """Judge ``claim_list`` against ``basis`` (see the module docstring for the guarantees)."""
    t0 = time.monotonic()
    claim_list = [c if isinstance(c, Claim) else Claim.model_validate(c) for c in claim_list]
    deadline = t0 + max(0, budget_ms) / 1000
    per = (claim_ms or (LIVE_CLAIM_MS if budget_ms <= 800 else PREP_CLAIM_MS)) / 1000
    env_why = "parse"
    try:
        basis = basis if isinstance(basis, VetBasis) else VetBasis.model_validate(basis)
        warm()
        # building the bindings solves the basis relations: it counts against the call's budget
        env = call_with_timeout(lambda: env_for(basis), max(0.001, min(ENV_S, deadline - time.monotonic())), "vet basis")
    except KernelTimeout:
        env, env_why = None, "timeout"
    except Exception:  # noqa: BLE001 - an unreadable basis checks nothing
        env = None
    out, results = _judge_all(claim_list, env, env_why, deadline, per)
    if env is not None:
        try:
            _case_branches(claim_list, results, out, env, deadline)
        except Exception:  # noqa: BLE001 - promise 2; the verdicts stay as judged
            pass
        try:
            defs.apply(claim_list, out, env, lambda e: _judge_all(claim_list, e, env_why, deadline, per)[0])
        except Exception:  # noqa: BLE001 - promise 2; the verdicts stay as judged
            pass
    return out


def _judge_all(claim_list: list[Claim], env: binds.Env | None, env_why: str, deadline: float,
               per: float) -> tuple[list[VetVerdict], list]:
    """Every claim against ``env``, in order (the chain contexts flow from a claim to the ones that name it ``prev``):
    the verdicts, and what each came from (None: decided before judging)."""
    referenced = {c.prev for c in claim_list if c.prev}
    ctxs: dict[str, object] = {}
    tainted: set[str] = set()  # claims at or below a timeout in their chain: never cached
    keys: dict[str, tuple] = {}
    out: list[VetVerdict] = []
    results: list[claims.Out | None] = []  # what each verdict came from (None: decided before judging)
    for c in claim_list:
        results.extend([None] * (len(out) - len(results)))
        has_prev = c.prev is not None
        if has_prev and c.prev not in ctxs:
            out.append(VetVerdict(claim=c.id, state="open", why="premise"))
            ctxs[c.id], keys[c.id] = BROKEN, (_norm(c), None)
            continue
        prev_ctx = ctxs.get(c.prev) if has_prev else None
        if prev_ctx == "none":
            prev_ctx = None
        key = (_norm(c), keys.get(c.prev) if has_prev else None)
        keys[c.id] = key
        chained = has_prev or c.id in referenced
        if env is None:
            out.append(VetVerdict(claim=c.id, state="open", why=env_why))
            ctxs[c.id] = BROKEN
            continue
        ck = (env.fp, key, chained)
        with _lock:
            hit = _cache.get(ck)
            if hit is not None:
                _cache.move_to_end(ck)
                stats["hits"] += 1
        if hit is None:
            left = deadline - time.monotonic()
            if left <= 0:
                stats["timeouts"] += 1
                tainted.add(c.id)
                out.append(VetVerdict(claim=c.id, state="open", why="timeout"))
                ctxs[c.id] = BROKEN
                continue
            try:
                res = call_with_timeout(lambda: _judge(c, env, prev_ctx, has_prev, chained), min(per, left), "vet claim")
                cacheable = True
            except KernelTimeout:
                res, cacheable = claims.Out("open", why="timeout", ctx=BROKEN), False
                stats["timeouts"] += 1
            except VetOpen as e:
                res, cacheable = claims.Out("open", why=e.why, ctx=BROKEN), True
            except RecursionError:
                res, cacheable = claims.Out("open", why="parse", ctx=BROKEN), True
            except Exception:  # noqa: BLE001 - promise 2: never raise for a claim
                res, cacheable = claims.Out("open", why="parse", ctx=BROKEN), True
            if has_prev and c.prev in tainted:
                cacheable = False
            if not cacheable:
                tainted.add(c.id)
            if cacheable:
                with _lock:
                    stats["misses"] += 1
                    _cache[ck] = res
                    while len(_cache) > CACHE_SIZE:
                        _cache.popitem(last=False)
            hit = res
        res = hit
        if res.ctx == claims.PASS:
            ctxs[c.id] = ctxs.get(c.prev, "none") if has_prev else "none"
        else:
            ctxs[c.id] = res.ctx
        out.append(_verdict(c.id, res))
        results.append(res)
    results.extend([None] * (len(out) - len(results)))
    return out, results


def _truth(res: claims.Out | None):
    """(unknown, solution set) of a judged one-unknown relation, or None."""
    ctx = None if res is None else res.ctx
    if not isinstance(ctx, Ctx) or ctx.broken or len(ctx.syms) != 1 or ctx.truth is None:
        return None
    return ctx.syms[0], ctx.truth


def _case_branches(claim_list: list[Claim], results: list, out: list[VetVerdict], env: binds.Env, deadline: float) -> None:
    """Bad claims that are the branches of one case split → ok (module docstring, "Case branches")."""
    groups: dict[tuple, list[int]] = {}
    sets: dict[tuple, object] = {}
    for i, v in enumerate(out):
        if v.state != "bad" or time.monotonic() > deadline:
            continue
        got = _truth(results[i])
        if got is None:
            continue
        sym, t = got
        if t == sp.S.EmptySet:
            continue
        for k, r in enumerate(env.refs_for(sym)):
            if r.src not in ("calc", "prove") or r.model or r.truth is None:
                continue
            if chain.compare(t, r.truth)[0] == "lost":  # t ⊊ C: holds on part of the solution set
                groups.setdefault((sym, k), []).append(i)
                sets[(sym, k)] = r.truth
                break
    fixed: set[str] = set()
    for key, idx in groups.items():
        if len(idx) < 2:
            continue
        union = sp.Union(*[_truth(results[i])[1] for i in idx])
        if chain.compare(union, sets[key])[0] != "equal":
            continue
        for i in idx:
            out[i] = VetVerdict(claim=out[i].claim, state="ok", sides=out[i].sides)
            fixed.add(claim_list[i].id)
        # the union written as the next step of the last branch: compared with that branch, it looked wider
        for j in range(idx[-1] + 1, len(out)):
            c, got = claim_list[j], _truth(results[j])
            if c.prev not in fixed or got is None or out[j].state == "ok":
                break
            if got[0] != key[0] or chain.compare(got[1], sets[key])[0] != "equal":
                break
            out[j] = VetVerdict(claim=out[j].claim, state="ok", sides=out[j].sides)
            fixed.add(c.id)


def _verdict(cid: str, res: claims.Out) -> VetVerdict:
    if res.state == "ok":
        return VetVerdict(claim=cid, state="ok", sides=res.sides)
    if res.state == "bad":
        return VetVerdict(claim=cid, state="bad", counter=res.counter or "不成立", sides=res.sides)
    return VetVerdict(claim=cid, state="open", why=res.why or "parse", sides=res.sides)


__all__ = ["run", "warm", "clear_cache", "env_for", "stats"]
