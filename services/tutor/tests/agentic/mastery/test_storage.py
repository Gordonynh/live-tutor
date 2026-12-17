# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/learning/tests/test_storage.py, DeepTutor 1.6.15. Legacy JSON import, reading records and
# atomic-write tests cut; topic tests assert sources are not kept and topic_id / rule_tags are.
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import time

import pytest

from tutor.agentic.learning.models import (
    InteractionStatus,
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    LearningProgress,
    MasteryInteraction,
    PendingQuestion,
    RepetitionState,
    TopicMetadata,
    TopicSource,
    TopicSourceKind,
)
from tutor.agentic.learning.storage import (
    LearningConflictError,
    LearningStore,
    LearningStoreError,
    PathLeaseConflictError,
    _initialized_db_paths,
)


@pytest.fixture
def store(tmp_path):
    return LearningStore(root=tmp_path)


# ── save / load ──────────────────────────────────────────────────────────


class TestSaveLoad:
    def test_save_and_load(self, store):
        lp = LearningProgress(book_id="book1")
        lp.mastery_levels["kp1"] = 0.75
        store.save(lp)
        loaded = store.load("book1")
        assert loaded is not None
        assert loaded.book_id == "book1"
        assert loaded.mastery_levels["kp1"] == 0.75

    def test_enum_roundtrip(self, store):
        lp = LearningProgress(book_id="book1")
        lp.knowledge_types["kp1"] = KnowledgeType.MEMORY
        store.save(lp)
        loaded = store.load("book1")
        assert loaded.knowledge_types["kp1"] == KnowledgeType.MEMORY

    def test_repetition_state_roundtrip(self, store):
        lp = LearningProgress(book_id="book1")
        state = RepetitionState(interval_index=2, next_review_at=time.time() + 86400)
        lp.repetition_states["kp1"] = state
        store.save(lp)
        loaded = store.load("book1")
        assert loaded.repetition_states["kp1"].interval_index == 2
        assert loaded.repetition_states["kp1"].stability == 0.0

    def test_learning_evidence_roundtrip(self, store):
        from tutor.agentic.learning.models import LearningEvidence

        lp = LearningProgress(book_id="book1")
        lp.learning_evidence.append(
            LearningEvidence(
                knowledge_point_id="kp1",
                assessment_type="quiz",
                result="incorrect",
                quality=0.0,
            )
        )
        lp.repetition_states["kp1"] = RepetitionState(
            interval_index=1,
            next_review_at=time.time() + 86400,
            stability=4.0,
            retrievability=0.8,
            desired_retention=0.9,
            review_count=2,
            lapse_count=1,
            last_review_at=time.time(),
        )
        store.save(lp)
        loaded = store.load("book1")
        assert loaded.learning_evidence[0].result == "incorrect"
        assert loaded.repetition_states["kp1"].stability == 4.0
        assert loaded.repetition_states["kp1"].lapse_count == 1

    def test_learning_evidence_is_projected_and_queryable(self, store):
        from tutor.agentic.learning.models import LearningEvidence

        progress = LearningProgress(book_id="evidence-index")
        progress.learning_evidence = [
            LearningEvidence(
                knowledge_point_id="kp1",
                assessment_type="quiz",
                result="incorrect",
                quality=0.0,
            ),
            LearningEvidence(
                knowledge_point_id="kp2",
                assessment_type="review",
                result="correct",
                quality=1.0,
            ),
        ]
        store.save(progress)

        assert store.count_learning_evidence("evidence-index") == 2
        evidence = store.list_learning_evidence("evidence-index", "kp1")
        assert len(evidence) == 1
        assert evidence[0].result == "incorrect"
        with sqlite3.connect(store.db_path) as conn:
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM mastery_learning_evidence WHERE path_id = ?",
                    ("evidence-index",),
                ).fetchone()[0]
                == 2
            )

    def test_evidence_projection_appends_without_rewriting_history(self, store):
        from tutor.agentic.learning.models import LearningEvidence

        progress = LearningProgress(book_id="append-only-evidence")
        progress.learning_evidence = [
            LearningEvidence(knowledge_point_id="kp1", result="incorrect", quality=0.0)
        ]
        store.save(progress)
        with sqlite3.connect(store.db_path) as conn:
            conn.execute(
                """
                CREATE TRIGGER reject_existing_evidence_update
                BEFORE UPDATE ON mastery_learning_evidence
                WHEN OLD.path_id = 'append-only-evidence'
                BEGIN SELECT RAISE(ABORT, 'history rewrite'); END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER reject_existing_evidence_delete
                BEFORE DELETE ON mastery_learning_evidence
                WHEN OLD.path_id = 'append-only-evidence'
                BEGIN SELECT RAISE(ABORT, 'history delete'); END
                """
            )

        progress = store.load("append-only-evidence")
        progress.learning_evidence.append(
            LearningEvidence(knowledge_point_id="kp1", result="correct", quality=1.0)
        )
        store.save(progress)

        assert [event.result for event in store.list_learning_evidence("append-only-evidence")] == [
            "correct",
            "incorrect",
        ]

    def test_unrelated_path_save_does_not_write_historical_evidence(self, store):
        from tutor.agentic.learning.models import LearningEvidence

        progress = LearningProgress(book_id="unchanged-evidence")
        progress.learning_evidence = [
            LearningEvidence(knowledge_point_id="kp1", quality=0.5, timestamp=float(index))
            for index in range(100)
        ]
        store.save(progress)
        with sqlite3.connect(store.db_path) as conn:
            conn.execute(
                """
                CREATE TRIGGER reject_unchanged_evidence_write
                BEFORE INSERT ON mastery_learning_evidence
                WHEN NEW.path_id = 'unchanged-evidence'
                BEGIN SELECT RAISE(ABORT, 'unrelated write touched evidence'); END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER reject_unchanged_evidence_update
                BEFORE UPDATE ON mastery_learning_evidence
                WHEN NEW.path_id = 'unchanged-evidence'
                BEGIN SELECT RAISE(ABORT, 'unrelated write touched evidence'); END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER reject_unchanged_evidence_delete
                BEFORE DELETE ON mastery_learning_evidence
                WHEN OLD.path_id = 'unchanged-evidence'
                BEGIN SELECT RAISE(ABORT, 'unrelated write touched evidence'); END
                """
            )
        progress.name = "renamed"
        store.save(progress)
        assert store.load("unchanged-evidence").name == "renamed"
        assert store.count_learning_evidence("unchanged-evidence") == 100

    def test_explicit_evidence_projection_rebuild_repairs_missing_rows(self, store):
        from tutor.agentic.learning.models import LearningEvidence

        progress = LearningProgress(book_id="rebuild-evidence")
        progress.learning_evidence = [
            LearningEvidence(knowledge_point_id="kp1", timestamp=float(index)) for index in range(3)
        ]
        store.save(progress)
        with sqlite3.connect(store.db_path) as conn:
            conn.execute(
                "DELETE FROM mastery_learning_evidence WHERE path_id = ? AND ordinal = 1",
                ("rebuild-evidence",),
            )
        assert store.count_learning_evidence("rebuild-evidence") == 2
        store.rebuild_learning_evidence_projection("rebuild-evidence")
        assert store.count_learning_evidence("rebuild-evidence") == 3
        assert [event.timestamp for event in store.list_learning_evidence("rebuild-evidence")] == [
            2.0,
            1.0,
            0.0,
        ]

    def test_changed_retention_and_late_evidence_replay_after_restart(self, store, tmp_path):
        from tutor.agentic.learning.models import LearningEvidence
        from tutor.agentic.learning.scheduler import SpacedRepetitionScheduler

        start = 1_700_000_000.0
        scheduler = SpacedRepetitionScheduler()
        progress = LearningProgress(book_id="late-srs")
        progress.knowledge_types["kp1"] = KnowledgeType.NOTION
        state = scheduler.get_initial_state(KnowledgeType.NOTION, now=start)
        first = LearningEvidence(
            evidence_id="guided-first",
            knowledge_point_id="kp1",
            timestamp=start,
            result="correct",
            quality=1.0,
        )
        second = LearningEvidence(
            evidence_id="guided-second",
            knowledge_point_id="kp1",
            timestamp=start + 7 * 86400,
            result="incorrect",
            quality=0.0,
        )
        for event in (first, second):
            progress.learning_evidence.append(event)
            scheduler.schedule_review(state, KnowledgeType.NOTION, event)
        progress.repetition_states["kp1"] = state
        store.save(progress)

        changed = LearningStore(root=tmp_path).load("late-srs")
        assert changed is not None
        scheduler.set_desired_retention(changed, 0.97, now=second.timestamp)
        store.save(changed)

        reopened = LearningStore(root=tmp_path).load("late-srs")
        assert reopened is not None
        late = LearningEvidence(
            evidence_id="late-book-attempt",
            knowledge_point_id="kp1",
            timestamp=start + 86400,
            source="book",
            result="correct",
            quality=1.0,
        )
        reopened.learning_evidence.append(late)
        scheduler.schedule_review(reopened.repetition_states["kp1"], KnowledgeType.NOTION, late)
        reopened.review_queue = scheduler.build_review_queue(reopened, now=second.timestamp)
        store.save(reopened)

        restarted = LearningStore(root=tmp_path).load("late-srs")
        assert restarted is not None
        replayed = scheduler.replay(
            KnowledgeType.NOTION,
            restarted.learning_evidence,
            desired_retention=restarted.desired_retention,
        )
        assert restarted.repetition_states["kp1"].model_dump() == replayed.model_dump()
        assert [item.evidence_id for item in restarted.learning_evidence] == [
            "guided-first",
            "guided-second",
            "late-book-attempt",
        ]
        assert restarted.review_queue[0].evidence_id == "late-book-attempt"

    def test_updated_at_auto_updates(self, store):
        lp = LearningProgress(book_id="book1")
        old_updated = lp.updated_at
        time.sleep(0.01)
        store.save(lp)
        loaded = store.load("book1")
        assert loaded.updated_at >= old_updated

    def test_version_increments_on_each_save(self, store):
        lp = LearningProgress(book_id="book1")
        assert lp.version == 0
        store.save(lp)
        assert store.load("book1").version == 1
        store.save(lp)
        assert store.load("book1").version == 2

    def test_save_overwrites_previous(self, store):
        lp = LearningProgress(book_id="book1")
        lp.mastery_levels["kp1"] = 0.2
        store.save(lp)
        lp.mastery_levels["kp1"] = 0.9
        store.save(lp)
        assert store.load("book1").mastery_levels["kp1"] == 0.9

    def test_stale_snapshot_is_rejected_instead_of_losing_progress(self, store):
        store.save(LearningProgress(book_id="book1"))
        first = store.load("book1")
        second = store.load("book1")
        assert first is not None and second is not None

        first.mastery_levels["kp-a"] = 0.8
        store.save(first)
        second.qualitative_mastery["kp-b"] = True

        with pytest.raises(LearningConflictError) as conflict:
            store.save(second)

        assert conflict.value.expected == 1
        assert conflict.value.actual == 2
        loaded = store.load("book1")
        assert loaded is not None
        assert loaded.mastery_levels == {"kp-a": 0.8}
        assert loaded.qualitative_mastery == {}

    def test_transaction_serializes_concurrent_mutations(self, store):
        store.save(LearningProgress(book_id="book1"))

        def update(key: str) -> None:
            def mutate(tx):
                tx.progress.mastery_levels[key] = 0.5
                time.sleep(0.02)
                tx.touch()
                tx.emit("mastery.changed", {"knowledge_point_id": key})

            store.mutate("book1", mutate)

        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(update, ["kp-a", "kp-b"]))

        loaded = store.load("book1")
        assert loaded is not None
        assert loaded.mastery_levels == {"kp-a": 0.5, "kp-b": 0.5}
        assert loaded.version == 3


# ── load nonexistent ─────────────────────────────────────────────────────


class TestLoadNonexistent:
    def test_returns_none(self, store):
        assert store.load("nonexistent") is None


# ── exists ───────────────────────────────────────────────────────────────


class TestExists:
    def test_true_after_save(self, store):
        store.save(LearningProgress(book_id="book1"))
        assert store.exists("book1") is True

    def test_false_when_missing(self, store):
        assert store.exists("nonexistent") is False


# ── delete ───────────────────────────────────────────────────────────────


class TestDelete:
    def test_removes_progress_row(self, store, tmp_path):
        store.save(LearningProgress(book_id="book1"))
        assert store.db_path.exists()
        store.delete("book1")
        assert store.load("book1") is None
        assert not (tmp_path / "book1.json").exists()

    def test_delete_nonexistent_no_error(self, store):
        store.delete("nonexistent")  # should not raise

    def test_delete_only_targets_named_book(self, store):
        store.save(LearningProgress(book_id="keep"))
        store.save(LearningProgress(book_id="drop"))
        store.delete("drop")
        assert store.exists("keep") is True
        assert store.exists("drop") is False


# ── path traversal ───────────────────────────────────────────────────────


class TestPathTraversal:
    def test_rejects_slash(self, store):
        with pytest.raises(ValueError, match="Invalid book_id"):
            store.load("../settings/foo")

    def test_rejects_backslash(self, store):
        with pytest.raises(ValueError, match="Invalid book_id"):
            store.load("a\\b")

    def test_rejects_dotdot(self, store):
        with pytest.raises(ValueError, match="Invalid book_id"):
            store.load("..")

    def test_rejects_colon(self, store):
        with pytest.raises(ValueError, match="Invalid book_id"):
            store.load("D:foo")

    def test_rejects_in_save(self, store):
        with pytest.raises(ValueError, match="Invalid book_id"):
            store.save(LearningProgress(book_id="../evil"))

    def test_rejects_in_delete(self, store):
        with pytest.raises(ValueError, match="Invalid book_id"):
            store.delete("../evil")

    def test_rejects_in_exists(self, store):
        with pytest.raises(ValueError, match="Invalid book_id"):
            store.exists("../evil")


# ── list_all ──────────────────────────────────────────────────────────────


class TestListAll:
    def test_list_all_empty(self, store):
        assert store.list_all() == []

    def test_list_all_multiple(self, store):
        store.save(LearningProgress(book_id="a"))
        store.save(LearningProgress(book_id="b"))
        ids = store.list_all()
        assert sorted(ids) == ["a", "b"]

    def test_list_all_after_delete(self, store):
        store.save(LearningProgress(book_id="x"))
        store.save(LearningProgress(book_id="y"))
        store.delete("x")
        assert store.list_all() == ["y"]

    def test_list_all_ignores_dotfiles(self, store, tmp_path):
        store.save(LearningProgress(book_id="visible"))
        (tmp_path / ".hidden.json").write_text("{}", encoding="utf-8")
        assert store.list_all() == ["visible"]


class TestTopicMetadata:
    def test_topic_metadata_roundtrips_and_sources_are_not_kept(self, store):
        """live-tutor keeps no topic sources (V13-ARCH §4.5); the library topic and its rule tags are kept."""
        store.save(LearningProgress(book_id="path-1", name="Linear Algebra"))
        metadata = TopicMetadata(
            path_id="path-1",
            goal="Understand vectors and linear maps",
            description="A visual route through first-year linear algebra.",
            emoji="🧭",
            map_seed=42,
            topic_id="func.monotonic",
            rule_tags={"kp1": ["rule.derivative_test"]},
        )
        sources = [
            TopicSource(
                id="source-book",
                kind=TopicSourceKind.BOOK,
                source_id="book-1",
                label="Linear Algebra Remarks",
                position=0,
            ),
            TopicSource(
                id="source-kb",
                kind=TopicSourceKind.KNOWLEDGE_BASE,
                source_id="kb-1",
                label="Course KB",
                position=1,
                metadata={"engine": "llamaindex"},
            ),
        ]

        store.put_topic(metadata, sources)

        topic = store.get_topic("path-1")
        assert topic is not None
        assert topic.metadata.goal == "Understand vectors and linear maps"
        assert topic.metadata.emoji == "🧭"
        assert topic.metadata.topic_id == "func.monotonic"
        assert topic.metadata.rule_tags == {"kp1": ["rule.derivative_test"]}
        assert topic.sources == []
        assert store.list_events("path-1")[-1].event_type == "topic.updated"

    def test_existing_path_gets_stable_synthesized_topic_metadata(self, store):
        store.save(LearningProgress(book_id="legacy-path", name="Legacy"))

        first = store.get_topic("legacy-path")
        second = store.get_topic("legacy-path")

        assert first is not None and second is not None
        assert first.metadata.path_id == "legacy-path"
        assert first.metadata.map_seed == second.metadata.map_seed
        assert first.sources == []

    def test_topic_snapshots_batch_active_topics_with_counts_and_sources(self, store):
        for path_id in ("active-path", "archived-path"):
            store.save(LearningProgress(book_id=path_id, name=path_id))
        store.put_topic(
            TopicMetadata(path_id="active-path", goal="Learn"),
            [
                TopicSource(
                    id="source-1",
                    kind=TopicSourceKind.BOOK,
                    label="Course book",
                )
            ],
        )
        store.put_topic(
            TopicMetadata(path_id="archived-path", status="archived"),
            [],
        )
        store.bind_session("active-path", "session-a")
        store.bind_session("active-path", "session-b")

        snapshots = store.list_topic_snapshots()

        assert len(snapshots) == 1
        progress, topic, session_count, active_interaction = snapshots[0]
        assert progress.book_id == "active-path"
        assert topic.sources == []
        assert session_count == 2
        assert active_interaction is None


class TestSingleMembership:
    """A conversation is on exactly one path — the rule the topic screens read."""

    def test_moving_to_another_path_leaves_the_first_one(self, store):
        store.bind_session("topic-japanese", "session-1")

        store.bind_session("topic-english", "session-1")

        assert store.list_session_ids("topic-japanese") == []
        assert store.list_session_ids("topic-english") == ["session-1"]
        assert store.path_id_for_session("session-1") == "topic-english"

    def test_taking_the_lease_on_another_path_moves_the_membership(self, store):
        """``mastery_switch`` mid-turn goes through the lease, not bind_session."""
        store.bind_session("topic-japanese", "session-1")

        store.acquire_path_lease("topic-english", "session-1", "turn-1")

        assert store.list_session_ids("topic-japanese") == []
        assert store.path_id_for_session("session-1") == "topic-english"

    def test_a_path_still_holds_the_conversations_that_stayed(self, store):
        store.bind_session("topic-a", "session-1")
        store.bind_session("topic-a", "session-2")

        store.bind_session("topic-b", "session-2")

        assert store.list_session_ids("topic-a") == ["session-1"]
        assert store.list_session_ids("topic-b") == ["session-2"]

class TestPathSessionOwnership:
    def test_legacy_session_keyed_path_is_deleted_on_detach(self, store):
        store.save(LearningProgress(book_id="legacy-session"))

        assert store.detach_session("legacy-session") == ["legacy-session"]
        assert store.exists("legacy-session") is False

    def test_owned_path_is_deleted_only_after_its_last_session_detaches(self, store):
        store.bind_session("path-1", "owner", owns_path=True)
        store.bind_session("path-1", "guest")

        assert store.detach_session("owner") == []
        assert store.exists("path-1") is True
        assert store.list_session_ids("path-1") == ["guest"]

        assert store.detach_session("guest") == []
        assert store.exists("path-1") is True

    def test_owned_orphan_is_deleted_with_owning_session(self, store):
        store.bind_session("path-1", "owner", owns_path=True)

        assert store.detach_session("owner") == ["path-1"]
        assert store.exists("path-1") is False

    def test_explicit_path_survives_session_deletion(self, store):
        store.bind_session("path-1", "session-1", owns_path=False)

        assert store.detach_session("session-1") == []
        assert store.exists("path-1") is True

    def test_scratch_path_still_dies_with_its_creator_after_it_moved_on(self, store):
        """Ownership is the path's, so moving the conversation cannot orphan it."""
        store.bind_session("scratch", "owner", owns_path=True)
        store.bind_session("topic-a", "owner")

        assert store.detach_session("owner") == ["scratch"]
        assert store.exists("scratch") is False
        assert store.exists("topic-a") is True

    def test_a_built_path_outlives_the_conversation_that_created_it(self, store):
        store.bind_session("path-1", "owner", owns_path=True)
        progress = store.load("path-1")
        assert progress is not None
        progress.modules = [
            LearningModule(
                id="m1",
                name="Module 1",
                order=1,
                knowledge_points=[
                    KnowledgePoint(
                        id="kp1",
                        name="Objective 1",
                        type=KnowledgeType.NOTION,
                        module_id="m1",
                    )
                ],
            )
        ]
        store.save(progress)

        assert store.detach_session("owner") == []
        assert store.exists("path-1") is True


class TestPathLease:
    def test_only_one_turn_can_own_a_path(self, store):
        first = store.acquire_path_lease("path-1", "session-1", "turn-1")
        assert first.turn_id == "turn-1"

        with pytest.raises(PathLeaseConflictError) as conflict:
            store.acquire_path_lease("path-1", "session-2", "turn-2")

        assert conflict.value.lease.session_id == "session-1"
        assert store.release_path_lease("path-1", turn_id="turn-2") is False
        assert store.release_path_lease("path-1", turn_id="turn-1") is True
        assert store.acquire_path_lease("path-1", "session-2", "turn-2").turn_id == "turn-2"


class TestInteractionsAndEvents:
    def _interaction(self, interaction_id: str) -> MasteryInteraction:
        question = PendingQuestion(
            question_id=interaction_id,
            knowledge_point_id="kp-1",
            prompt="Question?",
            expected_answer="answer",
        )
        return MasteryInteraction(
            interaction_id=interaction_id,
            path_id="path-1",
            question=question,
        )

    def test_transaction_persists_interaction_and_redacted_event(self, store):
        def register(tx):
            interaction = self._interaction("question-1")
            tx.progress.pending_question = interaction.question
            tx.put_interaction(interaction)
            tx.emit(
                "interaction.registered",
                {"interaction_id": interaction.interaction_id, "prompt": "Question?"},
            )

        progress, _ = store.mutate("path-1", register, create=True)

        assert progress.version == 1
        persisted = store.get_active_interaction("path-1")
        assert persisted is not None
        assert persisted.status == InteractionStatus.REGISTERED
        events = store.list_events("path-1")
        assert [event.event_type for event in events] == [
            "path.created",
            "interaction.registered",
        ]
        assert "expected_answer" not in json.dumps(events[-1].payload)

    def test_partial_unique_index_rejects_two_active_questions(self, store):
        def register_two(tx):
            tx.put_interaction(self._interaction("question-1"))
            tx.put_interaction(self._interaction("question-2"))

        with pytest.raises(sqlite3.IntegrityError):
            store.mutate("path-1", register_two, create=True)

        assert store.exists("path-1") is False

    def test_interaction_id_cannot_be_reassigned_to_another_path(self, store):
        store.mutate(
            "path-1",
            lambda tx: tx.put_interaction(self._interaction("question-1")),
            create=True,
        )
        second = self._interaction("question-1")
        second.path_id = "path-2"

        with pytest.raises(ValueError, match="another path"):
            store.mutate(
                "path-2",
                lambda tx: tx.put_interaction(second),
                create=True,
            )

        assert store.exists("path-2") is False
        assert store.get_interaction("path-1", "question-1") is not None

    def test_terminal_interaction_cannot_be_reopened(self, store):
        interaction = self._interaction("question-1")
        interaction.status = InteractionStatus.GRADED
        store.mutate(
            "path-1",
            lambda tx: tx.put_interaction(interaction),
            create=True,
        )
        interaction.status = InteractionStatus.REGISTERED

        with pytest.raises(LearningStoreError, match="graded -> registered"):
            store.mutate(
                "path-1",
                lambda tx: tx.put_interaction(interaction),
            )

        persisted = store.get_interaction("path-1", "question-1")
        assert persisted is not None
        assert persisted.status == InteractionStatus.GRADED


# ── Reading learning records ─────────────────────────────────────────────


# ── atomic write ──────────────────────────────────────────────────────────


