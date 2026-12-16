-- 0005_exemplars: the v1.2 exemplar index (docs/V12-ARCH.md §9.1; WP12-3).
-- Run once by tutor.library.db.migrate (user_version 4 -> 5) in one transaction; every statement is IF NOT EXISTS, so
-- running the file again on a database that has the tables changes nothing. Works on a v0.9c / v1.0 / v1.1 library.db
-- (version 4).

-- 例课索引. Derived: `python -m tutor.library exemplars reindex` rebuilds the whole table at any time, and the prep
-- queue writes one row when a lesson ends ready (`exemplars.consider`). One row per lesson linked to a question.
-- state: ok | skip; why: the reason code of a skipped row (prep/exemplars/eligible.py REASONS), NULL when ok.
-- source: bank (a question-bank question) | chat (typed in chat) | photo (a photo or PDF sent in chat); only bank rows
-- can be ok (docs/V12-ARCH.md §14 decision 2). question_id: the question whose text is the problem (soft reference).
-- kinds / ops / topics / chapters / methods: JSON arrays (topics: [[leaf id, weight], ...]). problem: the question
-- text, at most 1 500 characters (bank rows only; '' otherwise). script_sha: first 16 hex of sha256(script.bs).
-- chars: the script's length without comments. depth: exemplar chain depth; uses: how many lessons used it (both
-- from the lessons' meta.json). toolchain: the compiler digest the row was checked under (another digest = stale).
-- indexed_at: ISO-8601 UTC time the row last changed. No learner data, ever.
CREATE TABLE IF NOT EXISTS exemplars (
    lesson_id   TEXT PRIMARY KEY,
    state       TEXT NOT NULL,                       -- ok | skip
    why         TEXT,
    source      TEXT,                                -- bank | chat | photo
    question_id INTEGER,
    tier        TEXT,                                -- exact | general
    kind        TEXT,
    kinds       TEXT NOT NULL DEFAULT '[]',
    ops         TEXT NOT NULL DEFAULT '[]',
    topics      TEXT NOT NULL DEFAULT '[]',
    chapters    TEXT NOT NULL DEFAULT '[]',
    methods     TEXT NOT NULL DEFAULT '[]',
    qtype       TEXT NOT NULL DEFAULT 'other',
    pkey        TEXT NOT NULL DEFAULT '',
    problem     TEXT NOT NULL DEFAULT '',
    script_sha  TEXT NOT NULL DEFAULT '',
    chars       INTEGER NOT NULL DEFAULT 0,
    depth       INTEGER NOT NULL DEFAULT 0,
    uses        INTEGER NOT NULL DEFAULT 0,
    quality     REAL NOT NULL DEFAULT 0,
    toolchain   TEXT NOT NULL DEFAULT '',
    indexed_at  TEXT
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_exemplars_state ON exemplars(state, tier);

-- 例课标记: the teacher's pin / ban. Not derived: reindex never touches it. A mark may name a lesson that has no row
-- (yet): it applies when the lesson is indexed.
CREATE TABLE IF NOT EXISTS exemplar_marks (
    lesson_id   TEXT PRIMARY KEY,
    mark        TEXT NOT NULL CHECK (mark IN ('pin', 'ban')),
    at          REAL NOT NULL
) WITHOUT ROWID;
