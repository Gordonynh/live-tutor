-- 0002_search: the v0.9b search and de-duplication tables (docs/V09-ARCH.md §4.5, §4.6; WP9-E0).
-- All three are DERIVED: `python -m tutor.library reindex` rebuilds them from questions.text, so they may be dropped
-- and refilled at any time. Needs FTS5 with contentless_delete (SQLite >= 3.43); db.migrate checks this first.

-- 全文索引. rowid = questions.id. Contentless: it keeps the index, not the text (questions.text is the text).
-- The columns hold text the application has already normalised (normalize.py) and cut itself:
--   body  the question text, every run of Han characters cut into overlapping bigrams ("单调递增" -> "单调 调递 递增";
--         a run of one character stays one token), alphanumeric runs one token, tokens separated by one space;
--   tags  names and aliases of the question's topics, cut the same way (user-removed tags excluded);
--   src   paper title, year and exam name, cut the same way.
-- unicode61 then only splits on spaces and punctuation; it never has to know Chinese. Answers never go in here.
-- Delete a question's row with DELETE FROM qfts WHERE rowid = ? (contentless_delete = 1). There is NO trigger: the
-- reindex swaps the table by renaming (qfts_new -> qfts), which would orphan a trigger. Search joins qfts to questions,
-- so a stray row never shows up; reindex --check reports strays.
CREATE VIRTUAL TABLE IF NOT EXISTS qfts USING fts5(
    body, tags, src,
    tokenize = 'unicode61 remove_diacritics 0',
    content = '',
    contentless_delete = 1
);

-- MinHash bands for near-question candidates (16 bands x 4 rows of the 64-value signature questions.mh).
-- bucket: the 4 rows of the band hashed to a 64-bit signed integer. (band, bucket) is the lookup.
CREATE TABLE IF NOT EXISTS qband (
    band         INTEGER NOT NULL,                   -- 0..15
    bucket       INTEGER NOT NULL,
    question_id  INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    PRIMARY KEY (band, bucket, question_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_qband_question ON qband(question_id);

-- 同题 / 相似题. Stored in BOTH directions (A->B and B->A), so "what is like A" is one indexed lookup and the
-- count for a row is COUNT(*) WHERE question_id = A AND kind = 'near'. score: text similarity 0..1 (same: 1).
-- diff: JSON array of up to 3 strings, 「『Aa』→『aa』」, read from question_id's side (the reverse row has the
-- arrows turned round); '[]' for kind same.
CREATE TABLE IF NOT EXISTS similar (
    question_id  INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    other_id     INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL,                      -- same | near
    score        REAL NOT NULL,
    diff         TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (question_id, other_id),
    CHECK (question_id <> other_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_similar_other ON similar(other_id);
CREATE INDEX IF NOT EXISTS idx_similar_kind ON similar(question_id, kind);
