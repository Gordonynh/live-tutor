"""WP9-G: cost accounting (docs/V09-ARCH.md §6.4; acceptance 6 of §10.2): yuan from the user's price to 0.01 yuan,
weighted tokens without one, the estimate = median of the last 20 finished jobs, the ledger and the daily cap."""

from __future__ import annotations

import json

import pytest
from contracts.library import Cost
from contracts.settings import ModelPrice

from tutor.library.db import LibraryDB
from tutor.library.spend import (DEFAULT_DAILY_CAP, DEFAULT_PER_LESSON, HISTORY, Spend, cost_of, day_start, local_day,
                                 read_usage, weighted_tokens, yuan)

USAGE = {"input_tokens": 120_000, "output_tokens": 30_000, "cache_read_tokens": 400_000, "cache_write_tokens": 50_000}
PRICE = ModelPrice(input=2, output=8, cache_read=0.2, cache_write=2.5)


@pytest.fixture
def db(tmp_path):
    d = LibraryDB(tmp_path / "library.db")
    d.ensure()
    return d


class Clock:
    def __init__(self, t: float = 1_765_700_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def done_row(db, cost: Cost | None, ended: float, batch: str | None = None, lesson: str = "l1") -> int:
    with db.connect() as conn:
        cur = conn.execute("INSERT INTO prep_jobs (lesson_id, priority, state, cost_json, created_at, ended_at, batch_id)"
                           " VALUES (?, 2, 'done', ?, ?, ?, ?)",
                           (lesson, None if cost is None else cost.model_dump_json(), ended, ended, batch))
        return int(cur.lastrowid)


def test_weighted_tokens_formula():
    # input + 5 x output + 0.1 x cache read + 1.25 x cache write
    assert weighted_tokens(USAGE) == pytest.approx(120_000 + 5 * 30_000 + 0.1 * 400_000 + 1.25 * 50_000)
    assert weighted_tokens({}) == 0
    assert weighted_tokens({"input_tokens": 7}) == 7


def test_yuan_matches_a_hand_calculation_to_a_cent():
    # 0.12 M x 2 + 0.03 M x 8 + 0.4 M x 0.2 + 0.05 M x 2.5 = 0.24 + 0.24 + 0.08 + 0.125 = 0.685
    assert yuan(USAGE, PRICE) == pytest.approx(0.685, abs=0.01)
    c = cost_of(USAGE, PRICE)
    assert (c.unit, round(c.amount, 2)) == ("cny", 0.69)


def test_cache_prices_default_to_the_fractions_of_input():
    price = ModelPrice(input=4, output=16)  # cache read 0.1 x 4 = 0.4, cache write 1.25 x 4 = 5
    # 0.12 x 4 + 0.03 x 16 + 0.4 x 0.4 + 0.05 x 5 = 0.48 + 0.48 + 0.16 + 0.25
    assert yuan(USAGE, price) == pytest.approx(1.37, abs=0.01)


def test_without_a_price_it_is_weighted_tokens():
    c = cost_of(USAGE, None)
    assert c.unit == "wtok" and c.amount == pytest.approx(weighted_tokens(USAGE))


def test_job_cost_reads_meta_and_the_price_of_the_writing_model(db, tmp_path):
    folder = tmp_path / "l1"
    folder.mkdir()
    (folder / "meta.json").write_text(json.dumps({"model": "c9:deepseek-chat", "usage": USAGE}), encoding="utf-8")
    seen: list = []

    def price_of(label):
        seen.append(label)
        return PRICE if label == "c9:deepseek-chat" else None

    priced = Spend(db, current_price=lambda: PRICE, price_of=price_of)
    cost = priced.job_cost(folder)
    assert seen == ["c9:deepseek-chat"] and (cost.unit, round(cost.amount, 2)) == ("cny", 0.69)
    plain = Spend(db)  # no price anywhere
    assert plain.job_cost(folder).unit == "wtok" and plain.unit == "wtok" and not plain.priced
    assert plain.job_cost(tmp_path / "nowhere").amount == 0  # no meta.json: nothing to charge
    assert read_usage(folder) == (USAGE, "c9:deepseek-chat")


def test_ledger_adds_up_by_day_and_never_mixes_units(db):
    clock = Clock()
    sp = Spend(db, current_price=lambda: PRICE, clock=clock)
    sp.add("job", "1", Cost(amount=0.5, unit="cny"))
    sp.add("job", "1", Cost(amount=0.25, unit="cny"))  # the same row: added to
    sp.add("split", "ib0001", Cost(amount=0.1, unit="cny"))
    sp.add("job", "2", Cost(amount=9000, unit="wtok"))  # a day with both units (a price was entered midway)
    sp.add("job", "3", Cost(amount=0, unit="cny"))  # nothing to book
    assert sp.today().unit == "cny" and sp.today().amount == pytest.approx(0.85)
    assert sp.day_total("wtok") == 9000
    with db.connect() as conn:
        rows = conn.execute("SELECT scope, ref, amount, unit FROM spend ORDER BY scope, ref, unit").fetchall()
    assert [(r["scope"], r["ref"], r["amount"], r["unit"]) for r in rows] == [
        ("job", "1", 0.75, "cny"), ("job", "2", 9000, "wtok"), ("split", "ib0001", 0.1, "cny")]
    clock.t += 86400 * 1.5  # tomorrow starts from zero
    assert sp.today().amount == 0 and sp.day_total("cny", clock.t - 86400 * 1.5) == pytest.approx(0.85)


def test_batch_spent_is_the_sum_of_its_jobs(db):
    sp = Spend(db, current_price=lambda: PRICE)
    with db.connect() as conn:
        conn.execute("INSERT INTO prep_batches (id, total, created_at) VALUES ('pb1', 2, 0), ('pb2', 1, 0)")
    a, b, c = (done_row(db, None, 1.0, batch, f"l{i}") for i, batch in enumerate(["pb1", "pb1", "pb2"]))
    sp.add("job", str(a), Cost(amount=0.4, unit="cny"))
    sp.add("job", str(b), Cost(amount=0.6, unit="cny"))
    sp.add("job", str(c), Cost(amount=5, unit="cny"))
    sp.add("split", str(a), Cost(amount=99, unit="cny"))  # another scope with the same ref is not a job
    assert sp.batch_spent("pb1") == pytest.approx(1.0) and sp.batch_spent("pb2") == 5
    assert sp.batch_spent("pb1", "wtok") == 0


def test_estimate_is_the_median_of_the_last_twenty(db):
    sp = Spend(db, current_price=lambda: PRICE)
    per, history = sp.per_lesson()
    assert (per.amount, per.unit, history) == (DEFAULT_PER_LESSON["cny"], "cny", 0)  # no history: 0.3 yuan
    assert Spend(db).per_lesson()[0] == Cost(amount=DEFAULT_PER_LESSON["wtok"], unit="wtok")
    for i in range(5):  # old, expensive: out of the last 20
        done_row(db, Cost(amount=1000 + i, unit="cny"), ended=float(i))
    for i in range(20):  # the last 20: 1 .. 20 yuan
        done_row(db, Cost(amount=i + 1, unit="cny"), ended=100.0 + i)
    done_row(db, Cost(amount=0, unit="cny"), ended=500.0)  # answered from the lesson cache: no model call
    done_row(db, Cost(amount=7777, unit="wtok"), ended=501.0)  # another unit
    done_row(db, None, ended=502.0)
    per, history = sp.per_lesson()
    assert history == HISTORY == 20 and per.unit == "cny" and per.amount == pytest.approx(10.5)  # median of 1..20
    assert Spend(db).per_lesson() == (Cost(amount=7777, unit="wtok"), 1)


def test_the_median_of_a_short_history(db):
    sp = Spend(db, current_price=lambda: PRICE)
    for i, amount in enumerate([0.2, 0.9, 0.4]):
        done_row(db, Cost(amount=amount, unit="cny"), ended=float(i))
    per, history = sp.per_lesson()
    assert (per.amount, history) == (0.4, 3)


def test_daily_cap_defaults_per_unit_and_is_stored_in_the_unit_it_was_set_in(db):
    priced, plain = Spend(db, current_price=lambda: PRICE), Spend(db)
    assert priced.daily_cap() == Cost(amount=30, unit="cny") == Cost(amount=DEFAULT_DAILY_CAP["cny"], unit="cny")
    assert plain.daily_cap() == Cost(amount=5_000_000, unit="wtok")
    assert priced.set_daily_cap(12.5) == Cost(amount=12.5, unit="cny")
    assert priced.daily_cap().amount == 12.5
    assert plain.daily_cap().amount == 5_000_000  # a yuan cap says nothing about tokens
    plain.set_daily_cap(2_000_000)
    assert plain.daily_cap() == Cost(amount=2_000_000, unit="wtok") and priced.daily_cap().amount == 30


def test_local_day_and_midnight():
    t = 1_765_700_000.0
    mid = day_start(t)
    assert mid <= t < mid + 90_000 and local_day(mid) == local_day(t)
