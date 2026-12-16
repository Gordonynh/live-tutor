-- 0004_review: v0.9c review edits and the printed-answer check (docs/V09-ARCH.md §3.7, §5.3; WP9-I0).
-- Run once by tutor.library.db.migrate (user_version 3 -> 4) in one transaction; a second run finds version 4 and does
-- nothing, so the ALTER below never meets its own column. Works on a v0.9b / v1.0 / v1.1 library.db (all at version 3).

-- 答案对照: AnswerCheck agree | differ | unknown. NULL = not compared (no printed answer, no ready lesson, or the lesson
-- changed since). Shown to the user only; never copied into a lesson. Existing rows start NULL.
ALTER TABLE questions ADD COLUMN answer_check TEXT;

-- 修订保留: what made a review (author user) or model-pass (author model) revision of split_revisions: the revision it
-- was made from (undo goes back to it) and, for user revisions, the SplitEdit list applied (JSON array, in order; '[]'
-- for the model pass). The rule split's first revision has no row here. The plan itself stays in
-- split_revisions.plan_json (a SplitPlan, which also carries base_rev). Keeping SPLIT_KEEP (20) revisions per paper is
-- done by deleting the older split_revisions rows (never the current one, papers.split_rev); their rows here go with
-- them through the cascade.
CREATE TABLE IF NOT EXISTS split_edits (
    paper_id    TEXT NOT NULL,
    rev         INTEGER NOT NULL,
    base_rev    INTEGER NOT NULL,                    -- soft reference: that revision may have been pruned
    edits_json  TEXT NOT NULL DEFAULT '[]',
    created_at  REAL NOT NULL,
    PRIMARY KEY (paper_id, rev),
    FOREIGN KEY (paper_id, rev) REFERENCES split_revisions(paper_id, rev) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_split_edits_base ON split_edits(paper_id, base_rev);
