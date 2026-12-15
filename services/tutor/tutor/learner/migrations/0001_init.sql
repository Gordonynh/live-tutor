-- 0001_init: the v1.0 learner record (docs/V10-ARCH.md §7.1; WP10-0).
-- Run by tutor.learner.db.migrate inside one transaction, which then sets PRAGMA user_version = 1.
-- Enumerated text columns take the values of the Literal types in packages/contracts/contracts/learner.py; they are
-- not CHECKed here so later versions can add values without rebuilding tables.
-- Times are REAL seconds since the epoch. Booleans are INTEGER 0 / 1. *_json columns hold JSON text.
-- Nothing in this file is about a question's text: questions are referenced by library id only.

-- Key-value: default_learner (learner id), evidence_seq (the last seq given).
CREATE TABLE IF NOT EXISTS meta (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
INSERT OR IGNORE INTO meta (key, value) VALUES ('evidence_seq', '0');

-- 学习者. id 'lr' + 12 hex. The default learner 「我」 is created by tutor.learner.db on first open and named in
-- meta('default_learner'). profile / prefs / settings: LearnerProfile, LearnerPrefs, LearnerSettings ('{}' = all
-- defaults).
CREATE TABLE IF NOT EXISTS learners (
    id             TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL,
    profile_json   TEXT NOT NULL DEFAULT '{}',
    prefs_json     TEXT NOT NULL DEFAULT '{}',
    settings_json  TEXT NOT NULL DEFAULT '{}'
);

-- 证据 (layer 0). id: a ULID. seq: a number that only grows (the consolidation cursor); it is given by the trigger
-- below from meta('evidence_seq') when an insert leaves it NULL, so it is never reused after a delete or VACUUM.
-- (learner_id, conn, kind, ref) is the idempotency key: write with INSERT OR IGNORE; rows without conn (self) never
-- collide. Columns used for filtering are real columns; the rest of the kind's fields are in data_json.
-- words: the question's words (ask only; NULL when keep_words is off). Never audio, answers or question text.
CREATE TABLE IF NOT EXISTS evidence (
    id           TEXT PRIMARY KEY,
    seq          INTEGER UNIQUE,
    learner_id   TEXT NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    ts           REAL NOT NULL,
    kind         TEXT NOT NULL,                     -- study | play | ask | check | self
    session_id   TEXT,                              -- chat session (soft reference into sessions.db)
    conn         TEXT,                              -- lesson connection
    ref          TEXT NOT NULL,                     -- poll id | turn | 'play' | 'study' | own id (self)
    lesson_id    TEXT,
    question_id  INTEGER,                           -- soft reference into library.db
    subject      TEXT,
    topics_json  TEXT NOT NULL DEFAULT '[]',        -- [{topic_id, weight}] snapshot, at most 5
    stanza       TEXT,
    stanza_kind  TEXT,                              -- read | idea | solve | verify | recap
    poll_id      TEXT,
    outcome      TEXT,                              -- check: right | reveal | timeout | skipped; self: the value
    quality      REAL,                              -- check and self only
    ms           INTEGER,                           -- check: answer_ms; play: listen_ms
    data_json    TEXT NOT NULL DEFAULT '{}',        -- the other fields of the kind
    words        TEXT,
    UNIQUE (learner_id, conn, kind, ref)
);
CREATE INDEX IF NOT EXISTS idx_evidence_learner_ts ON evidence(learner_id, ts);
CREATE INDEX IF NOT EXISTS idx_evidence_learner_question ON evidence(learner_id, question_id);

CREATE TRIGGER IF NOT EXISTS evidence_seq AFTER INSERT ON evidence WHEN NEW.seq IS NULL
BEGIN
    UPDATE meta SET value = CAST(value AS INTEGER) + 1 WHERE key = 'evidence_seq';
    UPDATE evidence SET seq = (SELECT CAST(value AS INTEGER) FROM meta WHERE key = 'evidence_seq')
        WHERE id = NEW.id;
END;

-- Evidence by topic: one row per topic of evidence.topics_json; deleted with its evidence.
CREATE TABLE IF NOT EXISTS evidence_topic (
    evidence_id  TEXT NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
    topic_id     TEXT NOT NULL,
    weight       REAL NOT NULL,
    PRIMARY KEY (evidence_id, topic_id)
);
CREATE INDEX IF NOT EXISTS idx_evidence_topic_topic ON evidence_topic(topic_id);

-- 考点统计 (layer 1): deterministic, rebuildable from evidence except base_json (counts and review state folded in
-- from evidence the retention period deleted).
CREATE TABLE IF NOT EXISTS topic_stats (
    learner_id   TEXT NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    topic_id     TEXT NOT NULL,
    studied      INTEGER NOT NULL DEFAULT 0,
    lessons      INTEGER NOT NULL DEFAULT 0,
    listen_ms    INTEGER NOT NULL DEFAULT 0,
    graded       INTEGER NOT NULL DEFAULT 0,
    mastery      REAL,
    stability    REAL,
    difficulty   REAL,
    risk         REAL,
    due_at       REAL,
    asks_30d     INTEGER NOT NULL DEFAULT 0,
    replays_30d  INTEGER NOT NULL DEFAULT 0,
    skips        INTEGER NOT NULL DEFAULT 0,
    last_ts      REAL,
    base_json    TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (learner_id, topic_id)
);
CREATE INDEX IF NOT EXISTS idx_topic_stats_due ON topic_stats(learner_id, due_at);

-- 记忆条目 (layer 2). id 'm_' + ULID. refs_json: [{kind: ev|topic|user, id}]. A rule entry is updated in place by
-- its rule_key (and stays hidden by it); NULL keys never collide.
CREATE TABLE IF NOT EXISTS entries (
    id          TEXT PRIMARY KEY,
    learner_id  TEXT NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    section     TEXT NOT NULL,                      -- goals | style | habits | stuck
    text        TEXT NOT NULL,
    source      TEXT NOT NULL,                      -- user | rule | model
    rule_key    TEXT,
    refs_json   TEXT NOT NULL DEFAULT '[]',
    status      TEXT NOT NULL DEFAULT 'active',     -- active | hidden | orphan
    run_id      TEXT,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL,
    UNIQUE (learner_id, rule_key)
);
CREATE INDEX IF NOT EXISTS idx_entries_learner ON entries(learner_id, section, created_at);

-- 整理记录. id 'run_' + ULID. seq_from (exclusive) .. seq_to (inclusive): evidence read. ops_json: [MemoryOp];
-- cost_json: Cost or NULL. The newest 50 per learner are kept.
CREATE TABLE IF NOT EXISTS runs (
    id           TEXT PRIMARY KEY,
    learner_id   TEXT NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    started_at   REAL NOT NULL,
    finished_at  REAL,
    status       TEXT NOT NULL,                     -- queued | running | done | failed | cancelled
    seq_from     INTEGER,
    seq_to       INTEGER,
    ops_json     TEXT NOT NULL DEFAULT '[]',
    cost_json    TEXT,
    reason       TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_learner ON runs(learner_id, started_at DESC);
