-- 0006_generated: generated practice questions (docs/V14-ARCH.md §4.5; WP14-0).
-- Run once by tutor.library.db.migrate (user_version 5 -> 6) in one transaction; every statement is IF NOT EXISTS, so
-- running the file again on a database that has the tables changes nothing. Works on a v1.2 / v1.3 library.db
-- (version 5). Nothing existing changes: a generated set is a paper with papers.source = 'gen' (the column is not
-- CHECKed, 0001), its questions, options and tags go into the usual tables.

-- 出题批次: one row per generated set (one gen paper each). id 'gb' + 12 hex. learner_id: soft reference into
-- learner.db, set to NULL when the learner is deleted (the questions stay; they are no personal data). session_id: the
-- practice or chat session that asked for it (soft reference into sessions.db). mode: custom | mimic. topic: the topic
-- as the student wrote it (kept on this machine only, never logged). topic_ids_json: JSON array of topic ids.
-- point_ref: '<path_id>/<point_id>' of a guided-learning knowledge point, NULL otherwise. mimic_of_json: JSON array
-- of the reference question ids. requested / completed / failed: question counts. prompt_sha: first 16 hex of the
-- pipeline prompt pack's sha256. model: '<connection>:<model>' that wrote it.
CREATE TABLE IF NOT EXISTS gen_batches (
    id              TEXT PRIMARY KEY,
    paper_id        TEXT REFERENCES papers(id) ON DELETE CASCADE,
    learner_id      TEXT,
    session_id      TEXT,
    mode            TEXT NOT NULL DEFAULT 'custom',  -- custom | mimic
    topic           TEXT NOT NULL DEFAULT '',
    topic_ids_json  TEXT NOT NULL DEFAULT '[]',
    point_ref       TEXT,
    mimic_of_json   TEXT NOT NULL DEFAULT '[]',
    requested       INTEGER NOT NULL DEFAULT 0,
    completed       INTEGER NOT NULL DEFAULT 0,
    failed          INTEGER NOT NULL DEFAULT 0,
    prompt_sha      TEXT NOT NULL DEFAULT '',
    model           TEXT NOT NULL DEFAULT '',
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gen_batches_paper ON gen_batches(paper_id);
CREATE INDEX IF NOT EXISTS idx_gen_batches_learner ON gen_batches(learner_id);
CREATE INDEX IF NOT EXISTS idx_gen_batches_session ON gen_batches(session_id, created_at);

-- 生成题答案: the key of a generated question. Server-only data like `answers`: never in the search index (qfts),
-- never in QuestionDetail / QuestionSummary (except the key shown once this learner answered it), never in a question
-- material, never sent to the lesson writer. up_type: the pipeline's type (choice | true_false | fill_in_blank |
-- short_answer | written). verify: an equation that holds only when the answer is right ('' = none).
-- verified: ok | open | none. grader: choice | judge | model. issues_json: JSON array of issue codes left after the
-- repair (a stored question normally has none). ref_question_id: mimic: the reference question (soft reference).
CREATE TABLE IF NOT EXISTS gen_keys (
    question_id      INTEGER PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
    up_type          TEXT NOT NULL,
    answer           TEXT NOT NULL DEFAULT '',
    explanation      TEXT NOT NULL DEFAULT '',
    verify           TEXT NOT NULL DEFAULT '',
    verified         TEXT NOT NULL DEFAULT 'none',   -- ok | open | none
    grader           TEXT NOT NULL,                  -- choice | judge | model
    issues_json      TEXT NOT NULL DEFAULT '[]',
    ref_question_id  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_gen_keys_ref ON gen_keys(ref_question_id);
