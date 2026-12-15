"""Synthetic learners for the v1.0 memory evaluation (docs/V10-ARCH.md §10.1; WP10-F).

Deterministic and seeded; no model is ever called. A synthetic learner has a hidden ability θ ∈ [0, 1] and a
forgetting stability for each of K = 40 math topics, studies questions of a synthetic question bank and leaves
evidence in **the same format as the product** (``contracts.Evidence``: study / play / ask / check / self). The
replay in ``memory_eval.py`` feeds these rows through the product's evidence writer and statistics.

    scripts/py python fixtures/tools/learner_sim.py --profile typical --learners 2 --lessons 5     # print a trace
    scripts/py python fixtures/tools/learner_sim.py --profile typical --out /tmp/traces            # one JSON each

The model (every constant is in a profile, ``fixtures/learners/profiles/<name>.json``; see the README there):

* ``θ0 ~ Beta(a, b)`` per topic; learning rate ``α ~ U(alpha)`` per learner.
* Studying a question: for every tag ``(t, w)`` of the question, ``θ_t += α · w · (1 - θ_t)``; the topic's
  stability (days) is multiplied by ``stability_growth`` and its clock is reset.
* Retention of a studied topic ``R = exp(-Δdays / S_t)`` (1 for a topic never studied: prior knowledge);
  effective ability ``e_t = θ_t · (floor + (1 - floor) · R)``. A question's ability is the tag-weighted mean.
* Checks per lesson drawn from ``checks`` (probabilities of 0, 1, 2, 3 polls: mostly 0, §0 item 6). A poll is
  right at try 1 with probability ``e``, else right at try 2 with ``hint_factor · e``, else revealed; with
  probability ``check_timeout`` it times out; after two timeouts in a row the remaining polls are skipped.
  Quality per §3.2 (1.0 / 0.6 / 0.0 / 0.1 / None).
* Asks: Poisson counts per stanza; in the idea and solve stanzas the rate grows with ``1 - e``.
* Replays: Poisson(``base + slope · (1 - e)``); read stanza skipped, playback rate, self rating (noisy) as given.

The ground truth (θ after every lesson) is kept next to the evidence, never inside it.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
PROFILES_DIR = ROOT / "fixtures" / "learners" / "profiles"
EPOCH = 1767571200.0  # 2026-01-05 00:00:00 UTC: first lesson day of every synthetic learner
DAY = 86400.0
K_TOPICS = 40
BANK_SIZE = 400
SUBJECT = "math"
STANZAS = (("b0", "read"), ("b1", "idea"), ("b2", "solve"), ("b3", "verify"), ("b4", "recap"))  # b0 = the reading
QUALITY = {"right1": 1.0, "right2": 0.6, "reveal": 0.0, "timeout": 0.1}  # §3.2
SELF_QUALITY = {"understood": 0.7, "unsure": 0.2, "known": 0.8}
WORDS = ("为什么要这样设", "这一步是怎么来的", "这里能不能换个方法", "为什么要分类讨论", "这个条件有什么用",
         "再讲一遍这一步", "答案怎么算出来的", "这条辅助线怎么想到的")
_CROCK = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


# ---------------------------------------------------------------- ids


def ulid(ts: float, rng: random.Random) -> str:
    """A ULID (26 Crockford base-32 characters) from a time and a seeded generator: time-ordered like
    ``tutor.learner.ids.new_evidence_id`` but reproducible."""
    n = (int(ts * 1000) << 80) | rng.getrandbits(80)
    out = []
    for _ in range(26):
        out.append(_CROCK[n & 31])
        n >>= 5
    return "".join(reversed(out))


def learner_id(seed: int, profile: str, index: int) -> str:
    r = random.Random(f"lid/{seed}/{profile}/{index}")
    return "lr" + "".join(r.choice("0123456789abcdef") for _ in range(12))


# ---------------------------------------------------------------- profiles


@dataclass
class Profile:
    name: str
    raw: dict[str, Any]

    def __getitem__(self, key: str) -> Any:
        return self.raw[key]


def load_profile(name_or_path: str | Path) -> Profile:
    p = Path(name_or_path)
    if not p.suffix:
        p = PROFILES_DIR / f"{name_or_path}.json"
    raw = json.loads(p.read_text(encoding="utf-8"))
    checks = raw["checks"]
    if abs(sum(checks) - 1) > 1e-9:
        raise ValueError(f"{p.name}: checks must sum to 1")
    return Profile(raw["name"], raw)


def profile_names() -> list[str]:
    return sorted(p.stem for p in PROFILES_DIR.glob("*.json"))


# ---------------------------------------------------------------- question bank


@dataclass
class Question:
    id: int
    tags: list[tuple[str, float]]  # (topic id, weight), primary first
    difficulty: int  # 1..3
    lesson_id: str | None  # a lesson is ready (opening it costs nothing)
    paper_id: str
    near: list[int] = field(default_factory=list)
    same: list[int] = field(default_factory=list)

    @property
    def primary(self) -> str:
        return self.tags[0][0]


@dataclass
class Bank:
    topics: list[str]  # the K topics, in topic-tree order
    questions: list[Question]

    def by_id(self) -> dict[int, Question]:
        return {q.id: q for q in self.questions}

    def with_primary(self, topics: set[str]) -> list[Question]:
        return [q for q in self.questions if q.primary in topics]


def math_topics(k: int = K_TOPICS) -> list[str]:
    """K leaves of the math topic tree, spread evenly over it in tree (chapter) order."""
    from tutor.library import tags

    leaves = list(tags.trees()[SUBJECT].leaves)
    if len(leaves) < k:
        raise ValueError(f"the math tree has {len(leaves)} leaves, fewer than {k}")
    return [leaves[(i * len(leaves)) // k] for i in range(k)]


def make_bank(seed: int = 0, k: int = K_TOPICS, n: int = BANK_SIZE) -> Bank:
    """A synthetic math bank with V09's question metadata: topic tags with weights, difficulty 1–3, a ready lesson
    for some, papers of 20 questions, ``near`` links between questions of one primary topic and a few ``same``
    pairs (duplicates)."""
    rng = random.Random(f"bank/{seed}")
    topics = math_topics(k)
    qs: list[Question] = []
    for i in range(n):
        ti = i % k
        tags = [(topics[ti], 1.0)]
        if rng.random() < 0.5:
            j = min(k - 1, max(0, ti + rng.choice((-3, -2, -1, 1, 2, 3))))
            if j != ti:
                tags.append((topics[j], round(rng.uniform(0.5, 0.8), 1)))
        if rng.random() < 0.15:
            j = rng.randrange(k)
            if all(topics[j] != t for t, _ in tags):
                tags.append((topics[j], round(rng.uniform(0.3, 0.6), 1)))
        qid = i + 1
        lesson = f"ls{qid:06d}" if rng.random() < 0.4 else None
        qs.append(Question(qid, tags, rng.choice((1, 2, 2, 3)), lesson, f"pp{(i // 20):012x}"))
    by_primary: dict[str, list[Question]] = {}
    for q in qs:
        by_primary.setdefault(q.primary, []).append(q)
    for group in by_primary.values():
        for q in group:
            for other in rng.sample(group, min(len(group), rng.choice((0, 1, 2)) + 1)):
                if other.id != q.id and other.id not in q.near and other.id not in q.same:
                    q.near.append(other.id)
        if len(group) >= 2 and rng.random() < 0.2:
            a, b = rng.sample(group, 2)
            if b.id in a.near:
                a.near.remove(b.id)
            a.same.append(b.id)
    return Bank(topics, qs)


# ---------------------------------------------------------------- learner


def _poisson(rng: random.Random, lam: float) -> int:
    if lam <= 0:
        return 0
    l, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= l:
            return k
        k += 1


def _pick(rng: random.Random, table: list[list[float]] | list[float]) -> Any:
    """A weighted choice: ``[[value, p], …]``, or a list of probabilities (the value is the index)."""
    r, acc = rng.random(), 0.0
    items = [(i, p) for i, p in enumerate(table)] if not isinstance(table[0], list) else [(v, p) for v, p in table]
    for v, p in items:
        acc += p
        if r < acc:
            return v
    return items[-1][0]


@dataclass
class Lesson:
    n: int  # 1-based lesson number
    ts: float
    question_id: int
    evidence: list[dict[str, Any]]
    theta_after: dict[str, float]


class SimLearner:
    """One synthetic learner. ``lesson(q, ts)`` returns the evidence of studying ``q`` at ``ts`` and then learns."""

    def __init__(self, profile: Profile, bank: Bank, seed: int, index: int) -> None:
        self.profile = profile
        self.bank = bank
        self.lid = learner_id(seed, profile.name, index)
        self.rng = random.Random(f"learner/{seed}/{profile.name}/{index}")
        self.ids = random.Random(f"ids/{seed}/{profile.name}/{index}")
        self.pick_rng = random.Random(f"pick/{seed}/{profile.name}/{index}")
        p, r = profile.raw, self.rng
        self.alpha = r.uniform(*p["alpha"])
        self.theta = {t: r.betavariate(p["theta0"]["a"], p["theta0"]["b"]) for t in bank.topics}
        self.stab = {t: r.uniform(*p["stability0_days"]) for t in bank.topics}
        self.last: dict[str, float] = {}
        span = p["course_topics"]
        start = r.randrange(len(bank.topics) - span + 1)
        self.course = set(bank.topics[start:start + span])
        self.ts = EPOCH + r.uniform(8, 20) * 3600
        self.n = 0
        self.timeouts_in_row = 0

    def clone(self) -> SimLearner:
        return copy.deepcopy(self)

    # -- the hidden state

    def retention(self, topic: str, ts: float) -> float:
        if topic not in self.last:
            return 1.0
        return math.exp(-max(0.0, ts - self.last[topic]) / DAY / self.stab[topic])

    def effective(self, topic: str, ts: float) -> float:
        f = self.profile["retention_floor"]
        return self.theta.get(topic, 0.0) * (f + (1 - f) * self.retention(topic, ts))

    def ability(self, q: Question, ts: float) -> float:
        tw = sum(w for _, w in q.tags)
        return sum(self.effective(t, ts) * w for t, w in q.tags) / tw

    def learn(self, q: Question, ts: float) -> None:
        g = self.profile["stability_growth"]
        for t, w in q.tags:
            th = self.theta.setdefault(t, 0.0)
            self.theta[t] = th + self.alpha * w * (1 - th)
            if t in self.last:
                self.stab[t] = self.stab.get(t, 5.0) * g
            self.last[t] = ts

    # -- time

    def next_ts(self) -> float:
        gap = self.pick_rng.choice(self.profile["gap_days"])
        return self.ts + gap * DAY + self.pick_rng.uniform(-2, 2) * 3600

    # -- choosing a question when no strategy is given: random within the learner's course

    def random_in_course(self) -> Question:
        pool = self.bank.with_primary(self.course)
        return self.pick_rng.choice(pool)

    def random_in_subject(self) -> Question:
        return self.pick_rng.choice(self.bank.questions)

    # -- a lesson

    def _ev(self, kind: str, ts: float, conn: str | None, ref: str | None, q: Question,
            sid: str, **fields: Any) -> dict[str, Any]:
        eid = ulid(ts, self.ids)
        row = {"id": eid, "kind": kind, "learner_id": self.lid, "ts": round(ts, 3), "session_id": sid,
               "conn": conn, "ref": ref if ref is not None else eid, "lesson_id": q.lesson_id or f"ls{q.id:06d}",
               "question_id": q.id, "subject": SUBJECT,
               "topics": [{"topic_id": t, "weight": w} for t, w in q.tags[:5]], "quality": None}
        row.update(fields)
        return row

    def lesson(self, q: Question, ts: float | None = None) -> Lesson:
        p, r = self.profile.raw, self.rng
        ts = self.ts if ts is None or ts < self.ts else ts
        self.n += 1
        e = self.ability(q, ts)
        conn = "c" + "".join(self.ids.choice("0123456789abcdef") for _ in range(12))
        sid = "s" + "".join(self.ids.choice("0123456789abcdef") for _ in range(12))
        out: list[dict[str, Any]] = []
        clock = ts
        out.append(self._ev("study", clock, conn, "study", q, sid, paper_id=q.paper_id, loose=False))

        stanzas = [s for s in STANZAS if s[1] != "verify" or r.random() < 0.5]
        read_skipped = r.random() < p["read_skip"]
        seen = [s for s, _ in stanzas if not (read_skipped and s == "b0")]
        n_checks = _pick(r, p["checks"])
        poll_at = [r.choice(("b1", "b2")) for _ in range(n_checks)]
        turn = 0
        polls_done = 0
        self.timeouts_in_row = 0
        a = p["asks"]
        for sid_, kind in stanzas:
            if sid_ == "b0" and read_skipped:
                continue
            clock += r.uniform(40, 120)
            if kind == "idea":
                lam = a["idea_base"] + a["idea_slope"] * (1 - e)
            elif kind == "solve":
                lam = a["solve_base"] + a["solve_slope"] * (1 - e)
            else:
                lam = a["other"]
            for _ in range(_poisson(r, lam)):
                clock += r.uniform(5, 30)
                words = r.choice(WORDS) if r.random() < p["keep_words"] else None
                out.append(self._ev("ask", clock, conn, str(turn), q, sid, turn=turn, stanza=sid_, stanza_kind=kind,
                                    in_poll=False, answer_by=_pick(r, [["qa", 0.6], ["model", 0.3], ["fallback", 0.1]]),
                                    mode="voice" if r.random() < 0.7 else "typed", words=words))
                turn += 1
            for at in poll_at:
                if at != sid_:
                    continue
                polls_done += 1
                clock += r.uniform(10, 60)
                out.append(self._check(q, clock, conn, sid, f"p{polls_done}", sid_, kind, e))
        listen = int((clock - ts) * 1000 * r.uniform(0.6, 0.9))
        replays = _poisson(r, p["replays"]["base"] + p["replays"]["slope"] * (1 - e))
        finished = r.random() < p["finish"]
        rate = _pick(r, p["rates"])
        clock += r.uniform(5, 20)
        out.append(self._ev("play", clock, conn, "play", q, sid, seen=seen if finished else seen[:-1] or seen,
                            furthest=seen[-1] if finished else (seen[:-1] or seen)[-1], finished=finished,
                            replays=replays, skipped=["b0"] if read_skipped else [], read_skipped=read_skipped,
                            rate=rate, listen_ms=listen))
        if r.random() < p["self_rate"]:
            clock += r.uniform(2, 10)
            noisy = e + r.gauss(0, p["self_noise"])
            value = "understood" if noisy >= p["self_cut"] else "unsure"
            out.append(self._ev("self", clock, None, None, q, sid, value=value, quality=SELF_QUALITY[value]))
        self.learn(q, ts)
        self.ts = max(clock, ts) + 60
        return Lesson(self.n, ts, q.id, out, dict(self.theta))

    def _check(self, q: Question, ts: float, conn: str, sid: str, poll: str, stanza: str, kind: str,
               e: float) -> dict[str, Any]:
        p, r = self.profile.raw, self.rng
        pk = "choice" if r.random() < 0.5 else "open"
        common = dict(poll_id=poll, stanza=stanza, stanza_kind=kind, poll_kind=pk)
        if self.timeouts_in_row >= 2:
            return self._ev("check", ts, conn, poll, q, sid, outcome="skipped", tries=0, answer_ms=None, pick=None,
                            **common)
        if r.random() < p["check_timeout"]:
            self.timeouts_in_row += 1
            return self._ev("check", ts, conn, poll, q, sid, outcome="timeout", tries=0, answer_ms=None, pick=None,
                            quality=QUALITY["timeout"], **common)
        self.timeouts_in_row = 0
        ms = int(r.lognormvariate(math.log(12000), 0.5))
        pick = (lambda: r.choice("ABCD")) if pk == "choice" else (lambda: None)
        if r.random() < e:
            return self._ev("check", ts, conn, poll, q, sid, outcome="right", tries=1, answer_ms=ms, pick=pick(),
                            quality=QUALITY["right1"], **common)
        if r.random() < p["hint_factor"] * e:
            return self._ev("check", ts, conn, poll, q, sid, outcome="right", tries=2, answer_ms=ms, pick=pick(),
                            quality=QUALITY["right2"], **common)
        return self._ev("check", ts, conn, poll, q, sid, outcome="reveal", tries=2, answer_ms=ms, pick=pick(),
                        quality=QUALITY["reveal"], **common)


Picker = Callable[[SimLearner], Question]


def run(learner: SimLearner, lessons: int, picker: Picker | None = None) -> list[Lesson]:
    """``lessons`` lessons, each on the question ``picker`` chooses (default: random within the course)."""
    out = []
    for _ in range(lessons):
        q = (picker or SimLearner.random_in_course)(learner)
        out.append(learner.lesson(q, learner.next_ts()))
    return out


@dataclass
class Trace:
    profile: str
    seed: int
    learner_id: str
    course: list[str]
    lessons: list[Lesson]

    @property
    def evidence(self) -> list[dict[str, Any]]:
        return [ev for l in self.lessons for ev in l.evidence]

    def to_json(self) -> dict[str, Any]:
        return {"v": 1, "profile": self.profile, "seed": self.seed, "learner_id": self.learner_id,
                "course": self.course,
                "lessons": [{"n": l.n, "ts": round(l.ts, 3), "question_id": l.question_id,
                             "evidence": [e["id"] for e in l.evidence],
                             "theta_after": {t: round(v, 4) for t, v in l.theta_after.items()}} for l in self.lessons],
                "evidence": self.evidence}


def generate(profile: Profile | str, *, seed: int = 7, learners: int | None = None, lessons: int | None = None,
             bank: Bank | None = None) -> tuple[Bank, list[Trace]]:
    prof = load_profile(profile) if isinstance(profile, str) else profile
    bank = bank or make_bank(seed)
    traces = []
    for i in range(learners if learners is not None else prof["learners"]):
        sim = SimLearner(prof, bank, seed, i)
        ls = run(sim, lessons if lessons is not None else prof["lessons"])
        traces.append(Trace(prof.name, seed, sim.lid, sorted(sim.course), ls))
    return bank, traces


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--profile", default="typical", help=f"one of {', '.join(profile_names())} or a JSON path")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--learners", type=int)
    ap.add_argument("--lessons", type=int)
    ap.add_argument("--out", type=Path, help="write <learner id>.json per learner here (default: print the first)")
    a = ap.parse_args(argv)
    _, traces = generate(a.profile, seed=a.seed, learners=a.learners, lessons=a.lessons)
    if a.out:
        a.out.mkdir(parents=True, exist_ok=True)
        for t in traces:
            (a.out / f"{t.learner_id}.json").write_text(json.dumps(t.to_json(), ensure_ascii=False, indent=1),
                                                        encoding="utf-8")
        print(f"{len(traces)} traces → {a.out}")
    else:
        json.dump(traces[0].to_json(), sys.stdout, ensure_ascii=False, indent=1)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
