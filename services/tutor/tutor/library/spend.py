"""Cost accounting of the prep queue (docs/V09-ARCH.md §6.4; WP9-G).

A finished lesson's ``meta.json`` has ``usage`` (the model token totals of its prep, counts only) and ``model`` (who
wrote it, ``<connection>:<model>``). Its cost is

- **yuan**, when the user entered a price for that model (``ModelOverride.price``, per million tokens: input, output,
  cache read (default 0.1 × input), cache write (default 1.25 × input)), else
- **weighted tokens** (``wtok``): ``input + 5 × output + 0.1 × cache read + 1.25 × cache write`` (the weights of
  ``PrepBudget``'s own accounting). Costs of the two units are never added: a day can hold both when a price was
  entered midway.

The ledger is ``spend`` (migration 0003: one row per day, scope and ref, ``amount`` added to). A job's cost is also in
``prep_jobs.cost_json``. The estimate for a batch is the median of the last ``HISTORY`` finished jobs of the current
unit that called a model (a job answered from the lesson cache costs nothing and is left out), 0.3 yuan or 100000 wtok
when there is no history. Nothing here logs question text.

v1.0 (docs/V10-ARCH.md §6.3; WP10-C): scope ``memory`` (ref = learner id) is the optional memory consolidation, priced
at the ``task`` model; its own daily cap per learner (``LearnerSettings.daily_cap``) defaults to
``DEFAULT_MEMORY_CAP`` (0.5 yuan or 100 000 wtok) and is read with ``scope_total``. Its spend also counts in the
day total of the prep cap.

v1.3 (docs/V13-ARCH.md §4.1; WP13-0): scopes ``chat`` (ref = chat session id) and ``mastery`` (ref = mastery path
id) are the agent loop's turns and their side calls, priced at the model of the role that served each call. They share
one daily cap, "tutoring" (``agent_cap``: 3 yuan unless the user set one), read with ``agent_total``.
Prep keeps its own cap: ``day_total`` / ``today`` leave the agent scopes out.

v1.4 (docs/V14-ARCH.md §4.1, §8.2; WP14-0): scope ``practice`` (ref = practice session id) is the question pipeline of a
practice session (a set, a follow-up); it shares the tutoring cap with ``chat`` and ``mastery``. The pipeline run by
the chat tool ``practice_questions`` is part of a chat turn and counts as ``chat``.

V13-FIX2 (docs/handoff/V13-FIX2.md §5; docs/DEPLOY.md): without a price for the answerer the spend is counted in wtok,
and the default cap in wtok is about 3 yuan at that model's list input price: ``AGENT_WTOK_PRICES`` (a static table,
yuan per million input tokens, by model name), ``3 / price`` million wtok. A wtok is one input token's worth at the
model's own input price (output weighs 5, as on the small models of the table), so the cap means the same money for
every model class. An unknown model counts as a small model (``SMALL_MODEL_CNY_PER_M``): 3 000 000 wtok. The cap never
drops below v1.3's fixed 300 000 wtok (``AGENT_WTOK_FLOOR``), so the large models (Opus, Fable) keep what they had and
may spend more than 3 yuan a day without a price. That fixed cap was about 0.03 USD on Claude Haiku 5.5 (V13-EVAL hit
it after 22 turns).
"""

from __future__ import annotations

import json
import logging
import statistics
import time
from pathlib import Path
from typing import Callable, Mapping

from contracts.library import Cost
from contracts.settings import ModelPrice

from .db import LibraryDB

log = logging.getLogger("tutor.library")

HISTORY = 20  # finished jobs the per-lesson estimate is the median of
DEFAULT_PER_LESSON = {"cny": 0.3, "wtok": 100_000.0}
DEFAULT_DAILY_CAP = {"cny": 30.0, "wtok": 5_000_000.0}
BATCH_CAP_FACTOR = 1.5  # a batch may spend 1.5 × its estimate
OUT_WEIGHT, CACHE_READ_WEIGHT, CACHE_WRITE_WEIGHT = 5.0, 0.1, 1.25
SCOPES = ("job", "split", "tag", "vision", "memory", "chat", "mastery", "practice")
DEFAULT_MEMORY_CAP = {"cny": 0.5, "wtok": 100_000.0}  # per learner and day (v1.0)
AGENT_SCOPES = ("chat", "mastery", "practice")  # v1.3: the tutoring cap, apart from the prep cap (v1.4: + practice)
DEFAULT_AGENT_CAP = {"cny": 3.0, "wtok": 3_000_000.0}  # per day, the agent scopes together (v1.3; wtok: V13-FIX2)
# V13-FIX2: list input prices, yuan per million tokens (USD at 7.2), checked 2026-12-16; first matching name wins.
# Only used to size the no-price cap; enter a price in the settings for real accounting.
USD_CNY = 7.2
AGENT_WTOK_PRICES: tuple[tuple[str, float], ...] = (
    ("haiku-4", 1.00 * USD_CNY),  # Claude Haiku 4.5: 1 USD
    ("haiku", 0.10 * USD_CNY),  # Claude Haiku 5.5: 0.10 USD
    ("sonnet", 2.00 * USD_CNY),  # Claude Sonnet 5.5 / 5: 2 USD
    ("opus", 4.00 * USD_CNY),  # Claude Opus 5.5: 4 USD
    ("fable", 8.00 * USD_CNY),  # Claude Fable 5.2: 8 USD
    ("qwen-flash", 0.15), ("qwen-turbo", 0.3), ("qwen-plus", 0.8), ("qwen-max", 2.4),  # DashScope list prices
    ("deepseek", 2.0),
)
SMALL_MODEL_CNY_PER_M = 1.0  # an unknown model: priced like a small model
AGENT_WTOK_FLOOR = 300_000.0  # never below v1.3's fixed cap (Opus / Fable would get 7 or 4 turns otherwise)


def agent_wtok_cap(model: str | None) -> float:
    """V13-FIX2: the default daily tutoring cap in wtok for ``model`` (about ``DEFAULT_AGENT_CAP["cny"]`` yuan at its
    list input price, see ``AGENT_WTOK_PRICES``); a model not in the table counts as a small model."""
    name = (model or "").lower()
    price = next((p for key, p in AGENT_WTOK_PRICES if key in name), SMALL_MODEL_CNY_PER_M)
    return max(AGENT_WTOK_FLOOR, round(DEFAULT_AGENT_CAP["cny"] / price * 1_000_000, -4))

UsageT = Mapping[str, int | float]


def weighted_tokens(usage: UsageT) -> float:
    """``input + 5 × output + 0.1 × cache read + 1.25 × cache write``."""
    return (float(usage.get("input_tokens", 0)) + OUT_WEIGHT * float(usage.get("output_tokens", 0))
            + CACHE_READ_WEIGHT * float(usage.get("cache_read_tokens", 0))
            + CACHE_WRITE_WEIGHT * float(usage.get("cache_write_tokens", 0)))


def yuan(usage: UsageT, price: ModelPrice) -> float:
    """The cost of ``usage`` in yuan at ``price`` (yuan per million tokens)."""
    cache_read = price.cache_read if price.cache_read is not None else CACHE_READ_WEIGHT * price.input
    cache_write = price.cache_write if price.cache_write is not None else CACHE_WRITE_WEIGHT * price.input
    total = (float(usage.get("input_tokens", 0)) * price.input + float(usage.get("output_tokens", 0)) * price.output
             + float(usage.get("cache_read_tokens", 0)) * cache_read
             + float(usage.get("cache_write_tokens", 0)) * cache_write)
    return total / 1_000_000


def cost_of(usage: UsageT, price: ModelPrice | None) -> Cost:
    """Yuan when ``price`` is known, else weighted tokens."""
    if price is not None:
        return Cost(amount=yuan(usage, price), unit="cny")
    return Cost(amount=weighted_tokens(usage), unit="wtok")


def local_day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def day_start(ts: float) -> float:
    """Local midnight at or before ``ts``."""
    lt = time.localtime(ts)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def read_usage(folder: Path) -> tuple[dict[str, int], str | None]:
    """``(usage, model label)`` of a prepared lesson's ``meta.json`` (empty when there is none: a hand-written
    lesson, a lesson answered from the cache)."""
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, None
    if not isinstance(meta, dict):
        return {}, None
    usage = meta.get("usage")
    clean: dict[str, int] = {}
    if isinstance(usage, dict):
        for k, v in usage.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                clean[k] = int(v)
    model = meta.get("model")
    return clean, model if isinstance(model, str) else None


class Spend:
    """The ledger and the estimate. ``current_price``: the price of the model that writes lessons now (None: none
    entered, so wtok); ``price_of(label)``: the price of the model a finished lesson says wrote it."""

    def __init__(self, db: LibraryDB, *, current_price: Callable[[], ModelPrice | None] = lambda: None,
                 price_of: Callable[[str | None], ModelPrice | None] = lambda label: None,
                 clock: Callable[[], float] = time.time) -> None:
        self.db = db
        self.current_price = current_price
        self.price_of = price_of
        self.clock = clock

    # ---------------------------------------------------------------- units and caps

    @property
    def unit(self) -> str:
        return "cny" if self.current_price() is not None else "wtok"

    @property
    def priced(self) -> bool:
        return self.unit == "cny"

    def daily_cap(self) -> Cost:
        """The daily cap in the current unit: the one the user set when it is in that unit, else the default."""
        unit = self.unit
        stored_unit = self.db.meta_get("daily_cap_unit")
        raw = self.db.meta_get("daily_cap_amount")
        if raw is not None and stored_unit == unit:
            try:
                return Cost(amount=float(raw), unit=unit)  # type: ignore[arg-type]
            except ValueError:
                pass
        return Cost(amount=DEFAULT_DAILY_CAP[unit], unit=unit)  # type: ignore[arg-type]

    def set_daily_cap(self, amount: float) -> Cost:
        unit = self.unit
        self.db.meta_set("daily_cap_amount", repr(float(amount)))
        self.db.meta_set("daily_cap_unit", unit)
        return Cost(amount=float(amount), unit=unit)  # type: ignore[arg-type]

    # ---------------------------------------------------------------- ledger

    def job_cost(self, folder: Path) -> Cost:
        """The cost of the lesson in ``folder`` as its ``meta.json`` says (zero without usage)."""
        usage, label = read_usage(folder)
        if not usage:
            return Cost(amount=0.0, unit=self.unit)  # type: ignore[arg-type]
        return cost_of(usage, self.price_of(label))

    def add(self, scope: str, ref: str, cost: Cost, now: float | None = None) -> None:
        """Add ``cost`` to the ledger row of today (UPSERT)."""
        if cost.amount <= 0:
            return
        day = local_day(self.clock() if now is None else now)
        with self.db.connect() as conn:
            conn.execute("INSERT INTO spend (day, scope, ref, amount, unit) VALUES (?, ?, ?, ?, ?) "
                         "ON CONFLICT(day, scope, ref, unit) DO UPDATE SET amount = amount + excluded.amount",
                         (day, scope, str(ref), cost.amount, cost.unit))

    def day_total(self, unit: str | None = None, now: float | None = None) -> float:
        """Everything spent today under the prep cap (every scope but ``AGENT_SCOPES``) in ``unit`` (the current
        one)."""
        day = local_day(self.clock() if now is None else now)
        marks = ", ".join("?" for _ in AGENT_SCOPES)
        with self.db.connect() as conn:
            row = conn.execute("SELECT COALESCE(SUM(amount), 0) AS s FROM spend WHERE day = ? AND unit = ? "
                               f"AND scope NOT IN ({marks})", (day, unit or self.unit, *AGENT_SCOPES)).fetchone()
        return float(row["s"])

    def agent_total(self, unit: str, now: float | None = None) -> float:
        """v1.3: today's tutoring spend (``chat`` + ``mastery``; v1.4 + ``practice``) in ``unit``."""
        return sum(self.scope_total(scope, unit, now=now) for scope in AGENT_SCOPES)

    def agent_cap(self, unit: str, model: str | None = None) -> Cost:
        """v1.3: the daily tutoring cap in ``unit`` (the unit of the ``answerer`` model's price): the one the user set
        when it is in that unit, else ``DEFAULT_AGENT_CAP`` (yuan) or, in wtok, :func:`agent_wtok_cap` of ``model``
        (the answerer's model id; V13-FIX2)."""
        raw = self.db.meta_get("agent_cap_amount")
        if raw is not None and self.db.meta_get("agent_cap_unit") == unit:
            try:
                return Cost(amount=float(raw), unit=unit)  # type: ignore[arg-type]
            except ValueError:
                pass
        if unit == "wtok":
            return Cost(amount=agent_wtok_cap(model), unit="wtok")
        return Cost(amount=DEFAULT_AGENT_CAP[unit], unit=unit)  # type: ignore[arg-type]

    def set_agent_cap(self, amount: float, unit: str) -> Cost:
        self.db.meta_set("agent_cap_amount", repr(float(amount)))
        self.db.meta_set("agent_cap_unit", unit)
        return Cost(amount=float(amount), unit=unit)  # type: ignore[arg-type]

    def scope_total(self, scope: str, unit: str, ref: str | None = None, now: float | None = None) -> float:
        """Today's spend of one scope (and one ref) in ``unit`` (v1.0: ``memory`` per learner)."""
        day = local_day(self.clock() if now is None else now)
        sql, args = "SELECT COALESCE(SUM(amount), 0) AS s FROM spend WHERE day = ? AND unit = ? AND scope = ?", \
            [day, unit, scope]
        if ref is not None:
            sql, args = sql + " AND ref = ?", args + [str(ref)]
        with self.db.connect() as conn:
            row = conn.execute(sql, args).fetchone()
        return float(row["s"])

    def today(self, now: float | None = None) -> Cost:
        unit = self.unit
        return Cost(amount=self.day_total(unit, now), unit=unit)  # type: ignore[arg-type]

    def batch_spent(self, batch_id: str, unit: str | None = None) -> float:
        """What the jobs of a batch have cost so far (their ``job`` ledger rows)."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(s.amount), 0) AS t FROM spend s JOIN prep_jobs j ON s.scope = 'job' "
                "AND s.ref = CAST(j.id AS TEXT) WHERE j.batch_id = ? AND s.unit = ?",
                (batch_id, unit or self.unit)).fetchone()
        return float(row["t"])

    # ---------------------------------------------------------------- estimate

    def per_lesson(self) -> tuple[Cost, int]:
        """``(estimate, history)``: the median cost of the last ``HISTORY`` finished jobs that called a model, in the
        current unit; the default (history 0) without any."""
        unit = self.unit
        with self.db.connect() as conn:
            rows = conn.execute("SELECT cost_json FROM prep_jobs WHERE state = 'done' AND cost_json IS NOT NULL "
                                "ORDER BY ended_at DESC, id DESC LIMIT 400").fetchall()
        amounts: list[float] = []
        for r in rows:
            try:
                c = json.loads(r["cost_json"])
            except ValueError:
                continue
            if isinstance(c, dict) and c.get("unit") == unit and float(c.get("amount", 0)) > 0:
                amounts.append(float(c["amount"]))
                if len(amounts) == HISTORY:
                    break
        if not amounts:
            return Cost(amount=DEFAULT_PER_LESSON[unit], unit=unit), 0  # type: ignore[arg-type]
        return Cost(amount=statistics.median(amounts), unit=unit), len(amounts)  # type: ignore[arg-type]
