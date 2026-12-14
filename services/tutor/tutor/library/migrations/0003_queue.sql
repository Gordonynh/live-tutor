-- 0003_queue: the v0.9b batch prep queue and the spend ledger (docs/V09-ARCH.md §6; WP9-E0).
-- Times are REAL seconds since the epoch.

-- 批: one POST /api/library/prep. cap: the batch cap the user confirmed (1.5 x the estimate); NULL = none.
CREATE TABLE IF NOT EXISTS prep_batches (
    id           TEXT PRIMARY KEY,                   -- 'pb' + 12 hex
    cap_amount   REAL,
    cap_unit     TEXT,                               -- cny | wtok
    total        INTEGER NOT NULL DEFAULT 0,         -- rows queued in it
    est_json     TEXT,                               -- the PrepEstimate it was confirmed against
    created_at   REAL NOT NULL
);

-- 队列. One row per lesson to prepare. question_id: the question that asked first (others that share the lesson are
-- found through questions.lesson_id); SET NULL when it is deleted. lesson_id / material_id: the lesson and its
-- question material; text: the question text for a text-only job (no material). priority: 0 chat / 「现在就听」,
-- 1 opened in the library, 2 batch. attempts: automatic retries done. next_at: earliest start (retry back-off).
-- reason: LessonState.reason of the last failure, or 'budget' / 'user'. est_json / cost_json: a Cost each.
CREATE TABLE IF NOT EXISTS prep_jobs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id  INTEGER REFERENCES questions(id) ON DELETE SET NULL,
    lesson_id    TEXT,
    material_id  TEXT,
    text         TEXT,
    priority     INTEGER NOT NULL DEFAULT 2,
    state        TEXT NOT NULL DEFAULT 'queued',     -- queued | running | done | failed | cancelled
    attempts     INTEGER NOT NULL DEFAULT 0,
    next_at      REAL,
    reason       TEXT,
    batch_id     TEXT REFERENCES prep_batches(id) ON DELETE SET NULL,
    est_json     TEXT,
    cost_json    TEXT,
    created_at   REAL NOT NULL,
    started_at   REAL,
    ended_at     REAL
);
-- One live row per lesson and per material: a second request (same question twice, two questions with the same
-- material, a double click) joins the row that is there. The insert uses INSERT ... ON CONFLICT DO NOTHING and reads
-- the winner back.
CREATE UNIQUE INDEX IF NOT EXISTS uq_prep_jobs_lesson ON prep_jobs(lesson_id)
    WHERE lesson_id IS NOT NULL AND state IN ('queued', 'running');
CREATE UNIQUE INDEX IF NOT EXISTS uq_prep_jobs_material ON prep_jobs(material_id)
    WHERE material_id IS NOT NULL AND state IN ('queued', 'running');
-- The scheduler's pick: best priority, then oldest, among the queued rows that are due.
CREATE INDEX IF NOT EXISTS idx_prep_jobs_pick ON prep_jobs(state, priority, id);
CREATE INDEX IF NOT EXISTS idx_prep_jobs_batch ON prep_jobs(batch_id);
CREATE INDEX IF NOT EXISTS idx_prep_jobs_question ON prep_jobs(question_id);
CREATE INDEX IF NOT EXISTS idx_prep_jobs_ended ON prep_jobs(ended_at);

-- 花费账. One row per day, kind of spender and thing: the amount is added to (UPSERT). scope: 'job' (ref = prep_jobs.id,
-- the lesson writer), 'split' (ref = import batch id: model-assisted splitting), 'tag' (ref = import batch id or
-- 'reindex': model tagging), 'vision' (ref = 'q<question id>' or paper id: reading question images). day: local date
-- 'YYYY-MM-DD'. unit: cny | wtok (a day can hold both when a price was added midway; sums never mix units).
-- The batch total is the sum of its jobs (join prep_jobs.batch_id), so there are no batch rows here and the day total is
-- simply SUM(amount) over the day.
CREATE TABLE IF NOT EXISTS spend (
    day     TEXT NOT NULL,
    scope   TEXT NOT NULL,
    ref     TEXT NOT NULL,
    amount  REAL NOT NULL DEFAULT 0,
    unit    TEXT NOT NULL,                           -- cny | wtok
    PRIMARY KEY (day, scope, ref, unit)
) WITHOUT ROWID;
