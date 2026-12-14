-- 0001_init: the v0.9a question library (docs/V09-ARCH.md §4.2; WP9-0).
-- Run by tutor.library.db.migrate inside one transaction, which then sets PRAGMA user_version = 1.
-- Left for later migrations: qfts, qband, similar (0002_search, v0.9b), prep_jobs, spend (0003_queue, v0.9b).
-- Enumerated text columns take the values of the Literal types in packages/contracts/contracts/library.py; they are
-- not CHECKed here so later milestones can add values without rebuilding tables.
-- Times are REAL seconds since the epoch. Booleans are INTEGER 0 / 1.

-- 卷. id 'pp' + 12 hex. sha: of the PDF file, of the sorted file shas of a photo group, of the pasted text
-- (UTF-8); NULL for the chat paper 「零散题目」 (NULLs never collide under UNIQUE).
CREATE TABLE IF NOT EXISTS papers (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL DEFAULT '',
    title_set   INTEGER NOT NULL DEFAULT 0,
    source      TEXT NOT NULL,                       -- upload | text | chat
    subject     TEXT,
    year        INTEGER,
    region      TEXT,
    exam        TEXT,
    grade       TEXT,
    sha         TEXT UNIQUE,
    page_count  INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'importing',   -- importing | ready | review | partial | failed
    split_rev   INTEGER NOT NULL DEFAULT 0,          -- 0 = not split yet
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_papers_updated ON papers(updated_at DESC, id);
CREATE INDEX IF NOT EXISTS idx_papers_source ON papers(source);

-- 源文件. A file belongs to one paper (a second upload of it is a duplicate import item).
CREATE TABLE IF NOT EXISTS source_files (
    sha       TEXT PRIMARY KEY,
    paper_id  TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    ord       INTEGER NOT NULL,                      -- order within the paper (page order of a photo group)
    kind      TEXT NOT NULL,                         -- pdf | photo | text
    name      TEXT NOT NULL DEFAULT '',              -- display only; never logged or indexed
    bytes     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_source_files_paper ON source_files(paper_id, ord);

-- 页. n from 0 across the paper. confidence: the split confidence of the page (below 0.8 = 待校对).
CREATE TABLE IF NOT EXISTS pages (
    paper_id     TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    n            INTEGER NOT NULL,
    file_sha     TEXT,
    file_page    INTEGER,
    w            INTEGER NOT NULL DEFAULT 0,
    h            INTEGER NOT NULL DEFAULT 0,
    text_source  TEXT,                               -- pdf_text | ocr
    confidence   REAL,
    status       TEXT NOT NULL DEFAULT 'pending',    -- pending | done | failed
    reason       TEXT,
    ms           INTEGER,                            -- time to read the page
    PRIMARY KEY (paper_id, n)
);

-- 大题.
CREATE TABLE IF NOT EXISTS sections (
    paper_id    TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    ord         INTEGER NOT NULL,
    label       TEXT NOT NULL DEFAULT '',
    qtype       TEXT,
    score_each  REAL,
    PRIMARY KEY (paper_id, ord)
);

-- 题. AUTOINCREMENT: an id is never reused after a delete (sessions.question_id is a soft reference into here).
-- text: the question text before normalising, answers never included. qkey: first 16 hex of sha256(problem_key(text)).
-- prep: cached QuestionPrep (LessonStore is the truth). mh: MinHash 64 x u32 (v0.9b).
CREATE TABLE IF NOT EXISTS questions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id        TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    ord             INTEGER NOT NULL,
    label           TEXT NOT NULL DEFAULT '',
    section_ord     INTEGER,
    qtype           TEXT NOT NULL DEFAULT 'other',   -- choice | multi | blank | answer | judge | other
    score           REAL,
    text            TEXT NOT NULL DEFAULT '',
    qkey            TEXT,
    fig_hash        TEXT,
    has_figure      INTEGER NOT NULL DEFAULT 0,
    material_id     TEXT,
    lesson_id       TEXT,
    prep            TEXT NOT NULL DEFAULT 'none',    -- none | queued | paused | running | ready | failed
    prep_reason     TEXT,
    answer_known    INTEGER NOT NULL DEFAULT 0,
    difficulty_est  INTEGER,                         -- 1..3, estimated
    difficulty_set  INTEGER,                         -- 1..3, set by the user (wins)
    mh              BLOB,
    split_rev       INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    UNIQUE (paper_id, ord)
);
CREATE INDEX IF NOT EXISTS idx_questions_lesson ON questions(lesson_id);
CREATE INDEX IF NOT EXISTS idx_questions_material ON questions(material_id);
CREATE INDEX IF NOT EXISTS idx_questions_qkey ON questions(qkey);
CREATE INDEX IF NOT EXISTS idx_questions_prep ON questions(prep);

-- 小问: a character range [c0, c1) of questions.text.
CREATE TABLE IF NOT EXISTS question_parts (
    question_id  INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    ord          INTEGER NOT NULL,
    label        TEXT NOT NULL,
    c0           INTEGER NOT NULL,
    c1           INTEGER NOT NULL,
    PRIMARY KEY (question_id, ord)
);

-- 选项.
CREATE TABLE IF NOT EXISTS question_opts (
    question_id  INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    label        TEXT NOT NULL,
    text         TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (question_id, label)
);

-- 卷面答案. Never in the search index, never in a question material, never sent to the lesson writer.
CREATE TABLE IF NOT EXISTS answers (
    question_id  INTEGER PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
    text         TEXT NOT NULL,
    source       TEXT NOT NULL                       -- key_section | inline
);

-- 标签 (topics; filled from v0.9b). A user's removal is a row with weight 0 so reindex does not add it back.
CREATE TABLE IF NOT EXISTS tags (
    question_id  INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    topic_id     TEXT NOT NULL,
    source       TEXT NOT NULL,                      -- rule | card | model | user
    weight       REAL NOT NULL DEFAULT 1,
    PRIMARY KEY (question_id, topic_id, source)
);
CREATE INDEX IF NOT EXISTS idx_tags_topic ON tags(topic_id);

-- 切分修订: plan_json is a SplitPlan.
CREATE TABLE IF NOT EXISTS split_revisions (
    paper_id    TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    rev         INTEGER NOT NULL,
    author      TEXT NOT NULL,                       -- rule | model | user
    plan_json   TEXT NOT NULL,
    created_at  REAL NOT NULL,
    PRIMARY KEY (paper_id, rev)
);

-- 导入任务. id 'ib' + 12 hex; options_json is ImportOptions.
CREATE TABLE IF NOT EXISTS import_batches (
    id            TEXT PRIMARY KEY,
    status        TEXT NOT NULL DEFAULT 'open',      -- open | running | done | cancelled
    options_json  TEXT NOT NULL DEFAULT '{}',
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);

-- 导入项. paper_id is set once the paper row exists; deleting the paper clears it (the record stays).
CREATE TABLE IF NOT EXISTS import_items (
    batch_id      TEXT NOT NULL REFERENCES import_batches(id) ON DELETE CASCADE,
    ord           INTEGER NOT NULL,
    kind          TEXT NOT NULL,                     -- pdf | photo | text
    name          TEXT NOT NULL DEFAULT '',          -- display only; never logged or indexed
    bytes         INTEGER NOT NULL DEFAULT 0,
    group_key     TEXT,                              -- photo group (ImportItem.group)
    file_sha      TEXT NOT NULL,
    paper_id      TEXT REFERENCES papers(id) ON DELETE SET NULL,
    state         TEXT NOT NULL DEFAULT 'queued',    -- queued | running | done | partial | duplicate | failed | cancelled
    step          TEXT,                              -- pages | layout | split | crop | store
    pages_done    INTEGER NOT NULL DEFAULT 0,
    pages_total   INTEGER NOT NULL DEFAULT 0,
    questions     INTEGER NOT NULL DEFAULT 0,
    reason        TEXT,
    duplicate_of  TEXT,                              -- paper id (soft reference)
    PRIMARY KEY (batch_id, ord)
);
CREATE INDEX IF NOT EXISTS idx_import_items_state ON import_items(state);
CREATE INDEX IF NOT EXISTS idx_import_items_paper ON import_items(paper_id);

-- 键值: queue switches, caps, price snapshots, one-time import flags, ...
CREATE TABLE IF NOT EXISTS meta (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
