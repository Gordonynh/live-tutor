-- 0002_mastery: the tables of guided learning (mastery paths), docs/V13-ARCH.md §4.5; WP13-0.
-- Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
-- Source: deeptutor/learning/storage.py (LearningStore._ensure_initialized and _converge_single_membership): the
-- mastery_* tables, their indexes and the one-path-per-conversation unique index. Changes: every table has learner_id
-- (learners(id), deleted with the learner) instead of a per-workspace file; owner_session_id is in the CREATE (no
-- ALTER); mastery_topic_meta gains topic_id and rule_tags_json; mastery_topic_sources, reading_progress,
-- reading_activities and mastery_schema_migrations are left out (no materials, no reading; our numbered migrations
-- replace the upstream migration table). Reads and writes are tutor.agentic.learning.storage (WP13-3), which keeps the
-- upstream compare-and-swap on mastery_paths.revision.
-- Run by tutor.learner.db.migrate inside one transaction, which then sets PRAGMA user_version = 2.
-- session_id / turn_id are ids of data/sessions.db (soft references). Times are REAL seconds since the epoch.
-- *_json columns hold JSON text. Expected answers of posed questions are in mastery_interactions.question_json: no
-- route returns that column as stored.

-- A mastery path: the whole learning state (LearningProgress JSON); revision is the compare-and-swap counter.
-- owner_session_id: the conversation a scratch path belongs to ('' = none).
CREATE TABLE IF NOT EXISTS mastery_paths (
    path_id           TEXT PRIMARY KEY,
    learner_id        TEXT NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    state_json        TEXT NOT NULL,
    revision          INTEGER NOT NULL,
    created_at        REAL NOT NULL,
    updated_at        REAL NOT NULL,
    owner_session_id  TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_mastery_paths_learner ON mastery_paths(learner_id, updated_at DESC);

-- Membership, not history: at most one row per session (the unique index makes a conversation claimed by two paths
-- impossible).
CREATE TABLE IF NOT EXISTS mastery_path_sessions (
    path_id       TEXT NOT NULL REFERENCES mastery_paths(path_id) ON DELETE CASCADE,
    learner_id    TEXT NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    session_id    TEXT NOT NULL,
    created_at    REAL NOT NULL,
    last_seen_at  REAL NOT NULL,
    PRIMARY KEY (path_id, session_id)
);
CREATE INDEX IF NOT EXISTS idx_mastery_sessions_session ON mastery_path_sessions(session_id, last_seen_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_mastery_sessions_membership ON mastery_path_sessions(session_id);

-- A posed question and its answer / grade. status: registered | awaiting_input | answered | graded | skipped | … (the
-- upstream values); at most one open interaction per path.
CREATE TABLE IF NOT EXISTS mastery_interactions (
    interaction_id  TEXT PRIMARY KEY,
    path_id         TEXT NOT NULL REFERENCES mastery_paths(path_id) ON DELETE CASCADE,
    learner_id      TEXT NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    status          TEXT NOT NULL,
    question_json   TEXT NOT NULL,
    session_id      TEXT NOT NULL DEFAULT '',
    turn_id         TEXT NOT NULL DEFAULT '',
    user_answer     TEXT NOT NULL DEFAULT '',
    result_json     TEXT NOT NULL DEFAULT '{}',
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mastery_interactions_path ON mastery_interactions(path_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_mastery_one_active_interaction ON mastery_interactions(path_id)
    WHERE status IN ('registered', 'awaiting_input', 'answered');

-- The path's event log, by revision.
CREATE TABLE IF NOT EXISTS mastery_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    path_id       TEXT NOT NULL REFERENCES mastery_paths(path_id) ON DELETE CASCADE,
    learner_id    TEXT NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    revision      INTEGER NOT NULL,
    event_type    TEXT NOT NULL,
    payload_json  TEXT NOT NULL DEFAULT '{}',
    session_id    TEXT NOT NULL DEFAULT '',
    turn_id       TEXT NOT NULL DEFAULT '',
    created_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mastery_events_path_revision ON mastery_events(path_id, revision, id);

-- Projection of the path's evidence (one row per graded item, by ordinal), for the scheduler and the outline.
CREATE TABLE IF NOT EXISTS mastery_learning_evidence (
    path_id             TEXT NOT NULL REFERENCES mastery_paths(path_id) ON DELETE CASCADE,
    learner_id          TEXT NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    ordinal             INTEGER NOT NULL,
    knowledge_point_id  TEXT NOT NULL,
    timestamp           REAL NOT NULL,
    source              TEXT NOT NULL,
    assessment_type     TEXT NOT NULL,
    result              TEXT NOT NULL,
    quality             REAL,
    session_id          TEXT NOT NULL DEFAULT '',
    turn_id             TEXT NOT NULL DEFAULT '',
    evidence_json       TEXT NOT NULL,
    PRIMARY KEY (path_id, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_mastery_evidence_kp_time
    ON mastery_learning_evidence(path_id, knowledge_point_id, timestamp DESC);

-- The path lease: one turn at a time may change a path (two windows on one path).
CREATE TABLE IF NOT EXISTS mastery_path_leases (
    path_id      TEXT PRIMARY KEY REFERENCES mastery_paths(path_id) ON DELETE CASCADE,
    learner_id   TEXT NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    session_id   TEXT NOT NULL,
    turn_id      TEXT NOT NULL UNIQUE,
    acquired_at  REAL NOT NULL
);

-- Topic card of a path. topic_id: the library topic it was built from (NULL: built from a written goal);
-- rule_tags_json: knowledge point id -> library topic ids, computed once when the outline is built (the evidence of
-- guided learning goes to these topics, V13 §4.3).
CREATE TABLE IF NOT EXISTS mastery_topic_meta (
    path_id         TEXT PRIMARY KEY REFERENCES mastery_paths(path_id) ON DELETE CASCADE,
    learner_id      TEXT NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    goal            TEXT NOT NULL DEFAULT '',
    description     TEXT NOT NULL DEFAULT '',
    emoji           TEXT NOT NULL DEFAULT '🧭',
    map_seed        INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'active',
    topic_id        TEXT,
    rule_tags_json  TEXT NOT NULL DEFAULT '{}',
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mastery_topic_meta_topic ON mastery_topic_meta(learner_id, topic_id);
