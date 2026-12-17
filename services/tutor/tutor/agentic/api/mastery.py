# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/api/routers/mastery_path.py and materialize_modules / generate_topic_draft of
# deeptutor/learning/topic_generation.py, DeepTutor 1.6.15. Kept: topic list / index / draft / create / detail /
# rename / delete, review settings, map edit, learner override, objective report, progress, events, sessions and the
# mode switch, skip question, redo; the board as the outline. Cut: books (init-modules, import-from-book), reading,
# notebooks, the websocket, the ask hint, topic sources. Added: building a path from the library topic tree, the due
# reviews, per-learner scope (X-Learner), the path lease as a 409 instead of cancelling a running turn.
"""Guided-learning REST routes (docs/V13-ARCH.md §1.3, §3.2, §4.7; WP13-7), prefix ``/api/mastery``.

The learner is the request's (``X-Learner``, else the default learner); every path belongs to one learner and another
learner's path is a 404. ``{pid}`` is a path id (``[A-Za-z0-9_-]``; anything else is a 400).

    GET    /topics                                 {topics: [TopicPayload]} active paths, newest first
    GET    /topics/index                           {topics: [{path_id, name, emoji, topic_id}]}
    GET    /topics/due                             {total, topics: [{path_id, name, emoji, due}]} due reviews
    GET    /topics/by-library/{topic_id}           {path_id | null}: the newest active path built from that topic
    POST   /topics/draft                           TopicDraft → {description, modules, module_limit, ...} (task model,
                                                   nothing stored; 502 draft_failed, 503 no_model)
    POST   /topics                                 TopicCreate → TopicPayload (modules optional: the outline can be
                                                   designed with the tutor in the path's first session)
    POST   /topics/from-library                    FromLibrary {topic_id, goal?, fresh?} → {topic, session_id,
                                                   created}: a path for a library topic (reused unless fresh) and a
                                                   mastery session on it (outline mode while it has no outline)
    GET    /topics/{pid}                           TopicPayload: name, metadata, next step, map, reviews, settings
    PATCH  /topics/{pid}                           {name} → {name, path_revision}; "" restores the derived name
    DELETE /topics/{pid}                           {status: ok}
    GET    /topics/{pid}/outline                   the outline as cards: modules, knowledge points with status,
                                                   mastery, next review, grid position
    PUT    /topics/{pid}/map                       {modules} → TopicPayload (ids kept when sent, a renamed point is a
                                                   new point; 422 with the reason)
    GET    /topics/{pid}/progress                  the path state with the open question's answer key removed
    GET    /topics/{pid}/events?after_revision=n   {events} (path events by revision)
    GET    /topics/{pid}/reviews                   {due: [...], upcoming: [...]} the review queue
    GET    /topics/{pid}/objectives/{kp}           {objective}: attempts (prompts without answer keys), evidence
    POST   /topics/{pid}/objectives/{kp}/override  {mastered, remark} → {map, path_revision}
    GET/PUT /topics/{pid}/review-settings          {desired_retention: 0.7…0.99, scope: path}
    GET    /topics/{pid}/sessions                  {sessions: [...]} conversations held on the path
    PUT    /topics/{pid}/sessions/{sid}/mode       {mode: plan | learn | review (or the engine's outline |
                                                   study)} → {session_id, mode, stage} (409 no_outline: learning
                                                   needs an outline)
    POST   /topics/{pid}/skip-question             {skipped, path_revision}
    POST   /topics/{pid}/redo                      {path_revision}: progress cleared, outline kept

A path being tutored right now (its lease is held by a turn) cannot be changed here: 409 ``path_busy``. Nothing here
logs question, answer or goal text.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..learning import policy as learning_policy
from ..learning.models import (KnowledgePoint, KnowledgeType, LearningModule, LearningProgress, MasteryInteraction,
                               MasteryTopic, TopicMetadata)
from ..learning.objective_relations import ObjectiveRelationError, RelationRefs, normalize_refs
from ..learning.service import LearningService
from ..learning.storage import LearningStore, PathLeaseConflictError
from .. import mastery_wiring as wiring

log = logging.getLogger("tutor.agentic")

PREFIX = "/api/mastery"
API_SESSION = "__path_api__"
#: The engine's mode names → ``TurnCreate.stage`` (the page's 规划 / 学习 / 复习).
STAGES = {"outline": "plan", "study": "learn", "review": "review"}
#: Regions in a drafted route when nothing argues for more, and the ceiling of a confirmed one.
DEFAULT_MODULE_LIMIT = 8
MAX_MODULE_LIMIT = 20
#: Waypoints one region may hold (an existing region may keep more).
MAX_OBJECTIVES_PER_MODULE = 7
MAX_MODULE_OBJECTIVE = 300
_ALLOWED_TYPES = {item.value for item in KnowledgeType}
_PATH_ID = re.compile(r"[A-Za-z0-9_-]{1,120}")
_TOPIC_ID = re.compile(r"[A-Za-z0-9_.\-]{1,80}")


class TopicGenerationError(RuntimeError):
    pass


# ---------------------------------------------------------------- request bodies


class KnowledgePointInput(BaseModel):
    id: str | None = None
    client_ref: str = ""
    name: str = Field(..., min_length=1, max_length=200)
    type: KnowledgeType = KnowledgeType.NOTION
    module_id: str = ""
    prerequisite_ids: list[str] = Field(default_factory=list)
    prerequisite_refs: list[str] = Field(default_factory=list)


class ModuleInput(BaseModel):
    id: str | None = None
    name: str = Field(..., min_length=1, max_length=200)
    order: int | None = None
    objective: str = Field(default="", max_length=MAX_MODULE_OBJECTIVE)
    pass_threshold: float = 0.7
    knowledge_points: list[KnowledgePointInput] = Field(default_factory=list)


class TopicDraft(BaseModel):
    """A route drafted by the task model from a library topic and / or a written goal."""

    topic_id: str | None = Field(None, max_length=80)
    name: str = Field(default="", max_length=120)
    goal: str = Field(default="", max_length=2_000)


class TopicCreate(BaseModel):
    name: str = Field(default="", max_length=120)
    goal: str = Field(default="", max_length=2_000)
    description: str = Field(default="", max_length=500)
    emoji: str = Field(default="🧭", max_length=16)
    topic_id: str | None = Field(None, max_length=80)
    modules: list[ModuleInput] = Field(default_factory=list, max_length=MAX_MODULE_LIMIT)


class FromLibrary(BaseModel):
    topic_id: str = Field(..., min_length=1, max_length=80)
    goal: str = Field(default="", max_length=2_000)
    fresh: bool = False


class EditTopicMap(BaseModel):
    modules: list[ModuleInput] = Field(..., min_length=1, max_length=MAX_MODULE_LIMIT)


class RenamePath(BaseModel):
    """An empty name restores the derived display name."""

    name: str = Field(default="", max_length=120)


class ReviewSettings(BaseModel):
    """A per-path recall target; higher values schedule shorter intervals."""

    desired_retention: float = Field(..., ge=0.7, le=0.99, allow_inf_nan=False)


class LearnerOverride(BaseModel):
    mastered: bool
    remark: str = Field(default="", max_length=500)


class SessionMode(BaseModel):
    mode: str = Field(..., max_length=32)


# ---------------------------------------------------------------- outline building (upstream topic_generation)


def _module_objective(raw_module: dict[str, Any]) -> str:
    value = raw_module.get("objective")
    return value.strip()[:MAX_MODULE_OBJECTIVE] if isinstance(value, str) and value.strip() else ""


def _new_entity_id(prefix: str, reserved: set[str]) -> str:
    """A durable id that cannot inherit evidence from a deleted row."""
    while True:
        candidate = f"{prefix}_{uuid.uuid4().hex[:12]}"
        if candidate not in reserved:
            reserved.add(candidate)
            return candidate


def materialize_modules(path_id: str, raw_modules: list[dict[str, Any]], *, strict: bool = False,
                        existing_module_ids: set[str] | None = None,
                        existing_objective_ids: set[str] | None = None,
                        existing_objective_counts: dict[str, int] | None = None,
                        discarded_modules: list[dict[str, Any]] | None = None,
                        module_limit: int = DEFAULT_MODULE_LIMIT) -> list[LearningModule]:
    """Validate and normalise a route while keeping existing entity identity.

    Drafts are forgiving (one malformed item among useful content is dropped); confirmed routes use ``strict`` so
    saving never reports success after silently dropping a region or a waypoint, the region limit included.
    Existing ids are accepted only when the caller proves they belong to this path; every new entity gets a
    collision-proof id so a deleted objective's evidence can never be reused."""
    cap = max(1, min(int(module_limit or DEFAULT_MODULE_LIMIT), MAX_MODULE_LIMIT))
    if strict and len(raw_modules) > cap:
        raise TopicGenerationError(f"A route may have at most {cap} regions; this one has {len(raw_modules)}")
    allowed_modules = set(existing_module_ids or ())
    allowed_objectives = set(existing_objective_ids or ())
    reserved_modules, reserved_objectives = set(allowed_modules), set(allowed_objectives)
    used_modules: set[str] = set()
    used_objectives: set[str] = set()
    modules: list[LearningModule] = []

    def discard(index: int, reason: str) -> None:
        if discarded_modules is not None:
            discarded_modules.append({"index": index + 1, "reason": reason})

    for module_index, raw_module in enumerate(raw_modules[:cap]):
        if not isinstance(raw_module, dict):
            if strict:
                raise TopicGenerationError(f"Route region {module_index + 1} is invalid")
            discard(module_index, "module is not an object")
            continue
        module_name = str(raw_module.get("name") or "").strip()[:200]
        if not module_name:
            if strict:
                raise TopicGenerationError(f"Route region {module_index + 1} needs a name")
            discard(module_index, "module name is missing")
            continue
        requested_module_id = str(raw_module.get("id") or "").strip()
        if requested_module_id in allowed_modules and requested_module_id not in used_modules:
            module_id = requested_module_id
            used_modules.add(module_id)
        elif existing_module_ids is None:
            module_id = f"{path_id}_m{module_index}"
            reserved_modules.add(module_id)
        else:
            module_id = _new_entity_id(f"{path_id}_m", reserved_modules)
        raw_kps = raw_module.get("knowledge_points")
        if not isinstance(raw_kps, list) or (strict and not raw_kps):
            if strict:
                raise TopicGenerationError(f"Route region {module_index + 1} needs at least one waypoint")
            discard(module_index, "knowledge_points is not a list")
            continue
        objective_limit = MAX_OBJECTIVES_PER_MODULE
        if module_id in allowed_modules and existing_objective_counts is not None:
            objective_limit = max(objective_limit, existing_objective_counts.get(module_id, 0))
        if strict and len(raw_kps) > objective_limit:
            raise TopicGenerationError(f"Route region {module_index + 1} may have at most {objective_limit} "
                                       f"waypoints; it has {len(raw_kps)}")
        points: list[KnowledgePoint] = []
        for kp_index, raw_kp in enumerate(raw_kps[:objective_limit]):
            if not isinstance(raw_kp, dict):
                if strict:
                    raise TopicGenerationError(f"Route region {module_index + 1} waypoint {kp_index + 1} is invalid")
                continue
            name = str(raw_kp.get("name") or "").strip()[:200]
            if len(name) < 2:
                if strict:
                    raise TopicGenerationError(f"Route region {module_index + 1} waypoint {kp_index + 1} needs a "
                                               "name")
                continue
            kp_type = str(raw_kp.get("type") or "notion").strip().lower()
            try:
                kp_type = KnowledgeType(kp_type).value  # legacy names are mapped by the enum
            except ValueError:
                if strict:
                    raise TopicGenerationError(f"Route region {module_index + 1} waypoint {kp_index + 1} has an "
                                               "invalid type") from None
                kp_type = KnowledgeType.NOTION.value
            requested = str(raw_kp.get("id") or "").strip()
            if requested in allowed_objectives and requested not in used_objectives:
                objective_id = requested
                used_objectives.add(objective_id)
            elif existing_objective_ids is None:
                objective_id = f"{module_id}_kp{kp_index}"
                reserved_objectives.add(objective_id)
            else:
                objective_id = _new_entity_id(f"{module_id}_kp", reserved_objectives)
            points.append(KnowledgePoint(id=objective_id, name=name, type=KnowledgeType(kp_type), module_id=module_id))
        if points:
            modules.append(LearningModule(id=module_id, name=module_name, order=len(modules), pass_threshold=0.7,
                                          objective=_module_objective(raw_module), knowledge_points=points))
        elif strict:
            raise TopicGenerationError(f"Route region {module_index + 1} needs at least one waypoint")
        else:
            discard(module_index, "module has no usable waypoints")
    if not strict and len(raw_modules) > cap:
        for module_index in range(cap, len(raw_modules)):
            discard(module_index, "module limit exceeded")
    if not modules:
        raise TopicGenerationError("The route contains no usable objectives")
    return modules


def _module_payloads(modules: list[ModuleInput]) -> list[dict[str, Any]]:
    return [module.model_dump(mode="json") for module in modules]


def _relation_refs(inputs: list[ModuleInput], modules: list[LearningModule]) -> dict[str, RelationRefs]:
    refs: dict[str, RelationRefs] = {}
    for input_module, module in zip(inputs, modules, strict=True):
        for input_point, point in zip(input_module.knowledge_points, module.knowledge_points, strict=True):
            refs[point.id] = RelationRefs(
                client_ref=input_point.client_ref.strip(),
                prerequisite_refs=normalize_refs([*input_point.prerequisite_refs, *input_point.prerequisite_ids],
                                                 label="prerequisite"))
    return refs


def _provisional_name(goal: str, limit: int = 32) -> str:
    """A card-sized name from the goal's opening clause, for a goal nobody named."""
    head = re.split(r"[\n。.!?！？;；]", str(goal or "").strip(), maxsplit=1)[0].strip()
    return head if len(head) <= limit else head[:limit].rstrip() + "…"


# ---------------------------------------------------------------- read models


def _review_queue(progress: LearningProgress, *, now: float) -> list[dict[str, Any]]:
    from ..learning.scheduler import SpacedRepetitionScheduler, review_sort_key

    scheduler = SpacedRepetitionScheduler()
    names = {kp.id: kp.name for module in progress.modules for kp in module.knowledge_points}
    return [
        {
            "id": task.id,
            "knowledge_point_id": task.knowledge_point_id,
            "knowledge_point_name": names.get(task.knowledge_point_id, ""),
            "knowledge_type": task.knowledge_type.value,
            "due_at": task.due_at,
            "priority": task.priority,
            "due": task.due_at <= now,
            "forgetting_risk": round(task.forgetting_risk, 3),
            "reason": task.reason,
            "stability": round(task.state.stability, 3),
            "retrievability": round(scheduler.retrievability(task.state, now=now), 3),
            "desired_retention": task.state.desired_retention,
            "lapse_count": task.state.lapse_count,
            "recent_failure": bool(task.state.consecutive_wrong or any(
                error.knowledge_point_id == task.knowledge_point_id and error.status in ("active", "retrying")
                for error in progress.error_records)),
        }
        for task in sorted(progress.review_queue, key=lambda item: review_sort_key(item, now=now))
    ]


def _read_projection(progress: LearningProgress, *, now: float) -> LearningProgress:
    """A fresh review queue for reads, without persisting hydration or time drift."""
    from ..learning.scheduler import SpacedRepetitionScheduler

    projected = progress.model_copy(deep=True)
    projected.review_queue = SpacedRepetitionScheduler().build_review_queue(projected, now=now)
    return projected


def _topic_payload_from_snapshot(progress: LearningProgress, topic: MasteryTopic, session_count: int,
                                 active: MasteryInteraction | None) -> dict[str, Any]:
    moment = time.time()
    projected = _read_projection(progress, now=moment)
    return {
        "path_id": progress.book_id,
        "name": learning_policy.path_display_name(progress),
        "metadata": topic.metadata.model_dump(mode="json"),
        "path_revision": progress.version,
        "next": learning_policy.next_objective(projected, now=moment,
                                               pending_session_id=active.session_id if active else "").to_dict(),
        "map": learning_policy.map_summary(projected, now=moment),
        "reviews": _review_queue(projected, now=moment),
        "review_settings": {"desired_retention": progress.desired_retention, "scope": "path"},
        "learner_profile": (progress.learner_profile.model_dump(mode="json")
                            if progress.learner_profile is not None and not progress.learner_profile.is_empty()
                            else None),
        "session_count": session_count,
        "updated_at": progress.updated_at,
    }


def _topic_payload(store: LearningStore, path_id: str) -> dict[str, Any]:
    progress = store.load(path_id)
    if progress is None:
        raise HTTPException(404, detail="no_path")
    topic = store.get_topic(path_id, progress=progress)
    if topic is None:  # pragma: no cover - a loaded path always has (synthesised) metadata
        raise HTTPException(404, detail="no_path")
    active = store.get_active_interaction(path_id) if progress.pending_question is not None else None
    return _topic_payload_from_snapshot(progress, topic, len(store.list_session_ids(path_id)), active)


def _outline(progress: LearningProgress) -> dict[str, Any]:
    """Every knowledge point as a card with its status, next review and a grid position (upstream's board)."""
    moment = time.time()
    projected = _read_projection(progress, now=moment)
    summary = learning_policy.map_summary(projected, now=moment)
    due_by_kp = {task.knowledge_point_id: task.due_at for task in projected.review_queue}
    cards: list[dict[str, Any]] = []
    modules: list[dict[str, Any]] = []
    for module in summary["modules"]:
        module_cards = []
        for index, kp in enumerate(module["knowledge_points"]):
            card = {"id": kp["id"], "name": kp["name"], "type": kp["type"], "module_id": module["id"],
                    "module_name": module["name"], "status": kp["status"], "mastery_level": kp["mastery"],
                    "next_review_at": due_by_kp.get(kp["id"]), "position": {"column": module["order"], "row": index}}
            cards.append(card)
            module_cards.append(card)
        modules.append({"id": module["id"], "name": module["name"], "order": module["order"],
                        "objective": module.get("objective", ""), "mastered": module["mastered"],
                        "total": module["total"], "cards": module_cards})
    return {"path_id": progress.book_id, "name": summary["name"], "path_revision": progress.version,
            "next": learning_policy.next_objective(projected, now=moment).to_dict(), "cards": cards,
            "modules": modules}


# ---------------------------------------------------------------- the router


class MasteryApi:
    """The routes' state: ``learners`` (LearnerService), ``sessions`` (SessionStore), ``turns``
    (``mastery_wiring.MasteryTurns``: the learner db and the session-store seam)."""

    def __init__(self, learners: Any, sessions: Any, turns: wiring.MasteryTurns,
                 learner_of_request: Callable[[], str | None] | None = None) -> None:
        self.learners = learners
        self.sessions = sessions
        self.turns = turns
        self.learner_of_request = learner_of_request

    def learner(self) -> str:
        raw = self.learner_of_request() if self.learner_of_request is not None else None
        return self.learners.resolve(raw)

    @contextmanager
    def scope(self) -> Iterator[LearningStore]:
        """The request's learner as the guided-learning scope, and a store for it."""
        from ..learning.seams import learner_scope

        lid = self.learner()
        with learner_scope(self.turns.db_path, lid):
            yield LearningStore(self.turns.db_path, learner_id=lid)

    @staticmethod
    def path_id(raw: str) -> str:
        if not _PATH_ID.fullmatch(raw or ""):
            raise HTTPException(400, detail="bad_path_id")
        return raw

    @staticmethod
    def existing(store: LearningStore, path_id: str) -> None:
        if not store.exists(path_id):
            raise HTTPException(404, detail="no_path")

    @contextmanager
    def exclusive(self, store: LearningStore, path_id: str) -> Iterator[None]:
        """Exclude a tutoring turn (and another request) while the learner changes the path."""
        wiring.clear_stale_leases(store.db_path)
        op = f"api-{uuid.uuid4().hex}"
        try:
            store.acquire_path_lease(path_id, API_SESSION, op, bind_session=False)
        except PathLeaseConflictError:
            raise HTTPException(409, detail="path_busy") from None
        try:
            yield
        finally:
            store.release_path_lease(path_id, turn_id=op)

    # ------------------------------------------------------------ creating

    async def draft(self, body: TopicDraft) -> dict[str, Any]:
        """A route from the task model, not stored (upstream's generate_topic_draft over a library topic)."""
        from ..learning import prompts as learning_prompts
        from ..learning.seams import AuxUnavailable, complete_aux, has_aux_completion
        from ..utils.json_parser import parse_json_response

        info = wiring.topic_info(body.topic_id) if body.topic_id else None
        if body.topic_id and info is None:
            raise HTTPException(404, detail="no_topic")
        name = body.name.strip() or (info["name"] if info else "")
        goal = body.goal.strip() or (f"学会「{info['name']}」" if info else "")
        if not name and not goal:
            raise HTTPException(422, detail="no_goal")
        if not has_aux_completion():
            raise HTTPException(503, detail="no_model")
        examples = await asyncio.to_thread(self.turns.examples, info["id"]) if info and self.turns.examples else []
        leaves = [leaf["name"] for leaf in info["leaves"]] if info else []
        system, prompt = learning_prompts.topic_generation_prompts(
            "zh", name=(name or _provisional_name(goal))[:120], goal=goal[:2_000],
            examples_json=json.dumps({"leaves": leaves, "examples": examples}, ensure_ascii=False),
            module_limit=DEFAULT_MODULE_LIMIT)
        token = wiring.set_aux_ref("draft")
        try:
            raw = await complete_aux([{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                                     max_tokens=2_000, purpose="outline")
        except AuxUnavailable:
            raise HTTPException(503, detail="no_model") from None
        except Exception as exc:  # noqa: BLE001 - a provider failure is a 502 with a code
            log.warning("mastery draft failed (%s)", type(exc).__name__)
            raise HTTPException(502, detail="draft_failed") from None
        finally:
            wiring._aux_ref.reset(token)  # noqa: SLF001
        data = parse_json_response(raw, fallback=None)
        if not isinstance(data, dict) or not isinstance(data.get("modules"), list):
            raise HTTPException(502, detail="draft_failed")
        discarded: list[dict[str, Any]] = []
        try:
            modules = materialize_modules("draft", data["modules"], discarded_modules=discarded,
                                          module_limit=DEFAULT_MODULE_LIMIT)
        except TopicGenerationError:
            raise HTTPException(502, detail="draft_failed") from None
        if discarded:
            log.info("mastery draft: %d module(s) discarded", len(discarded))
        return {"description": str(data.get("description") or "").strip()[:500],
                "modules": [module.model_dump(mode="json") for module in modules],
                "topic_id": info["id"] if info else None, "discarded_module_count": len(discarded),
                "discarded_modules": discarded, "module_limit": DEFAULT_MODULE_LIMIT}

    async def create(self, body: TopicCreate) -> dict[str, Any]:
        info = wiring.topic_info(body.topic_id) if body.topic_id else None
        if body.topic_id and info is None:
            raise HTTPException(404, detail="no_topic")
        goal = body.goal.strip() or (f"学会「{info['name']}」" if info else "")
        if not goal:
            raise HTTPException(422, detail="no_goal")
        path_id = f"topic_{uuid.uuid4().hex}"
        modules: list[LearningModule] = []
        if body.modules:
            try:
                modules = materialize_modules(path_id, _module_payloads(body.modules), strict=True,
                                              module_limit=MAX_MODULE_LIMIT)
            except TopicGenerationError as exc:
                raise HTTPException(422, detail=str(exc)) from exc
        name = body.name.strip() or (info["name"] if info else "")
        if not name:
            from ..learning.topic_naming import suggest_topic_name

            token = wiring.set_aux_ref(path_id)
            try:
                name = await suggest_topic_name(goal) or _provisional_name(goal)
            finally:
                wiring._aux_ref.reset(token)  # noqa: SLF001
        with self.scope() as store:
            metadata = TopicMetadata(path_id=path_id, goal=goal, description=body.description.strip(),
                                     emoji=body.emoji.strip() or "🧭", map_seed=store._default_map_seed(path_id),
                                     topic_id=info["id"] if info else None)
            try:
                progress = await asyncio.to_thread(
                    LearningService(store).create_topic, path_id, name=name, modules=modules, metadata=metadata,
                    sources=[], relation_refs=_relation_refs(body.modules, modules) if modules else None)
            except ObjectiveRelationError as exc:
                raise HTTPException(422, detail=str(exc)) from exc
            await asyncio.to_thread(wiring.refresh_rule_tags, store, path_id)
            payload = await asyncio.to_thread(_topic_payload, store, path_id)
        log.info("mastery path %s created (%d modules, library topic %s)", path_id, len(modules),
                 info["id"] if info else "-")
        payload["path_revision"] = max(payload["path_revision"], progress.version)
        return payload

    async def from_library(self, body: FromLibrary) -> dict[str, Any]:
        """「带我学这个考点」: the learner's active path for the topic (or a new one) and a mastery session on it."""
        if not _TOPIC_ID.fullmatch(body.topic_id):
            raise HTTPException(400, detail="bad_topic_id")
        info = wiring.topic_info(body.topic_id)
        if info is None:
            raise HTTPException(404, detail="no_topic")
        path_id = None if body.fresh else await asyncio.to_thread(self._path_for_topic, info["id"])
        created = path_id is None
        if created:
            payload = await self.create(TopicCreate(name=info["name"], goal=body.goal, topic_id=info["id"],
                                                    emoji="📐"))
            path_id = payload["path_id"]
        else:
            with self.scope() as store:
                payload = await asyncio.to_thread(_topic_payload, store, path_id)
        session_id = await asyncio.to_thread(self._session_for, path_id, payload)
        return {"topic": payload, "session_id": session_id, "created": created}

    def _path_for_topic(self, topic_id: str) -> str | None:
        with self.scope() as store:
            with store._connect() as conn:  # noqa: SLF001 - one indexed lookup
                row = conn.execute(
                    "SELECT m.path_id FROM mastery_topic_meta m JOIN mastery_paths p ON p.path_id = m.path_id "
                    "WHERE m.learner_id = ? AND m.topic_id = ? AND m.status = 'active' ORDER BY p.updated_at DESC "
                    "LIMIT 1", (store.learner_id, topic_id)).fetchone()
        return str(row["path_id"]) if row is not None else None

    def _session_for(self, path_id: str, payload: dict[str, Any]) -> str:
        """The newest mastery session on the path, else a new one (outline mode while there is no outline)."""
        lid = self.learner()
        with self.scope() as store:
            for sid in store.list_session_ids(path_id):
                row = self.sessions.get(sid)
                if row is not None and row.get("mode") == "mastery":
                    return sid
        row = self.sessions.create(None, None, None, payload.get("name") or "导学", mode="mastery", path_id=path_id,
                                   learner_id=lid)
        has_outline = bool(payload.get("map", {}).get("counts", {}).get("total"))
        self.turns.seam.set_preferences(row["id"], {"mastery_session_mode": "study" if has_outline else "outline"})
        with self.scope() as store:
            store.bind_session(path_id, row["id"])
        return str(row["id"])

    # ------------------------------------------------------------ reading

    def topics(self) -> dict[str, Any]:
        with self.scope() as store:
            return {"topics": [_topic_payload_from_snapshot(*snap)
                               for snap in store.list_topic_snapshots(status="active")]}

    def index(self) -> dict[str, Any]:
        with self.scope() as store:
            return {"topics": [{"path_id": p.book_id, "name": learning_policy.path_display_name(p),
                                "emoji": t.metadata.emoji, "topic_id": t.metadata.topic_id}
                               for p, t, _n, _i in store.list_topic_snapshots(status="active")]}

    def due(self) -> dict[str, Any]:
        moment = time.time()
        rows = []
        with self.scope() as store:
            for progress, topic, _n, _i in store.list_topic_snapshots(status="active"):
                count = len(learning_policy.due_reviews(_read_projection(progress, now=moment), now=moment))
                if count:
                    rows.append({"path_id": progress.book_id, "name": learning_policy.path_display_name(progress),
                                 "emoji": topic.metadata.emoji, "due": count})
        return {"total": sum(r["due"] for r in rows), "topics": rows}

    def progress(self, path_id: str) -> dict[str, Any]:
        from ..learning.pending import public_pending_question

        with self.scope() as store:
            progress = store.load(path_id)
        if progress is None:
            raise HTTPException(404, detail="no_path")
        payload = progress.model_dump(mode="json")
        if progress.pending_question is not None:
            payload["pending_question"] = public_pending_question(progress.pending_question).to_dict()
        return payload

    def objective(self, path_id: str, kp_id: str) -> dict[str, Any]:
        """The evidence behind one objective; questions joined from the interaction log without answer keys."""
        from ..learning.pending import public_pending_question

        with self.scope() as store:
            progress, evidence, count = store.load_with_learning_evidence(path_id, kp_id, limit=20)
            if progress is None:
                raise HTTPException(404, detail="no_path")
            interactions = store.list_interactions(path_id)
        moment = time.time()
        progress = _read_projection(progress, now=moment)
        report = learning_policy.objective_report(progress, kp_id, now=moment)
        if report is None:
            raise HTTPException(404, detail="no_objective")
        prompts = {i.interaction_id: public_pending_question(i.question).prompt for i in interactions}
        for attempt in report["attempts"]:
            attempt["prompt"] = prompts.get(attempt["question_id"], "")
        report["evidence"] = [item.model_dump(mode="json") for item in evidence]
        report["evidence_count"] = count
        return {"path_id": path_id, "path_revision": progress.version, "objective": report}

    def reviews(self, path_id: str) -> dict[str, Any]:
        with self.scope() as store:
            progress = store.load(path_id)
        if progress is None:
            raise HTTPException(404, detail="no_path")
        moment = time.time()
        queue = _review_queue(_read_projection(progress, now=moment), now=moment)
        return {"path_id": path_id, "due": [r for r in queue if r["due"]],
                "upcoming": [r for r in queue if not r["due"]]}

    async def topic_sessions(self, path_id: str) -> dict[str, Any]:
        from ..learning.navigation import topic_sessions

        with self.scope() as store:
            if not await asyncio.to_thread(store.exists, path_id):
                raise HTTPException(404, detail="no_path")
            rows = await topic_sessions(path_id, store=store)
        return {"path_id": path_id, "sessions": rows}

    # ------------------------------------------------------------ changing

    def mutate(self, path_id: str, fn: Callable[[LearningStore], Any]) -> Any:
        with self.scope() as store:
            self.existing(store, path_id)
            with self.exclusive(store, path_id):
                return fn(store)

    def set_mode(self, path_id: str, session_id: str, body: SessionMode) -> dict[str, Any]:
        from ..capabilities.mastery.mode import MODES, admission_error, normalize_mode

        requested = wiring.engine_mode(body.mode)
        if requested not in MODES:
            raise HTTPException(422, detail="bad_mode")
        with self.scope() as store:
            progress = store.load(path_id)
            if progress is None:
                raise HTTPException(404, detail="no_path")
            lid = store.learner_id
        session = self.sessions.get(session_id)
        if session is None or self.learners.resolve(session.get("learner_id")) != lid:
            raise HTTPException(404, detail="no_session")
        if session.get("mode") != "mastery":
            raise HTTPException(409, detail="not_mastery")
        refusal = admission_error(requested, has_outline=any(m.knowledge_points for m in progress.modules))
        if refusal:
            raise HTTPException(409, detail="no_outline")
        prefs: dict[str, Any] = {"mastery_session_mode": requested}
        if not session.get("path_id"):
            prefs["mastery_path_id"] = path_id
        self.turns.seam.set_preferences(session_id, prefs)
        return {"session_id": session_id, "mode": normalize_mode(requested), "stage": STAGES[requested]}


def build_mastery_router(api: MasteryApi) -> APIRouter:
    router = APIRouter(prefix=PREFIX)
    pid = MasteryApi.path_id

    @router.get("/topics")
    def list_topics() -> dict[str, Any]:
        return api.topics()

    @router.get("/topics/index")
    def topic_index() -> dict[str, Any]:
        return api.index()

    @router.get("/topics/due")
    def due_reviews() -> dict[str, Any]:
        return api.due()

    @router.get("/topics/by-library/{topic_id}")
    def by_library(topic_id: str) -> dict[str, Any]:
        if not _TOPIC_ID.fullmatch(topic_id):
            raise HTTPException(400, detail="bad_topic_id")
        return {"path_id": api._path_for_topic(topic_id)}  # noqa: SLF001

    @router.post("/topics/draft")
    async def draft(body: TopicDraft) -> dict[str, Any]:
        return await api.draft(body)

    @router.post("/topics")
    async def create(body: TopicCreate) -> dict[str, Any]:
        return await api.create(body)

    @router.post("/topics/from-library")
    async def from_library(body: FromLibrary) -> dict[str, Any]:
        return await api.from_library(body)

    @router.get("/topics/{path_id}")
    def get_topic(path_id: str) -> dict[str, Any]:
        with api.scope() as store:
            return _topic_payload(store, pid(path_id))

    @router.patch("/topics/{path_id}")
    def rename(path_id: str, body: RenamePath) -> dict[str, Any]:
        progress = api.mutate(pid(path_id), lambda s: LearningService(s).rename_path(path_id, body.name))
        return {"status": "ok", "name": learning_policy.path_display_name(progress),
                "path_revision": progress.version}

    @router.delete("/topics/{path_id}")
    def delete(path_id: str) -> dict[str, Any]:
        api.mutate(pid(path_id), lambda s: s.delete(path_id))
        log.info("mastery path %s deleted", path_id)
        return {"status": "ok"}

    @router.get("/topics/{path_id}/outline")
    def outline(path_id: str) -> dict[str, Any]:
        with api.scope() as store:
            progress = store.load(pid(path_id))
        if progress is None:
            raise HTTPException(404, detail="no_path")
        return _outline(progress)

    @router.put("/topics/{path_id}/map")
    def edit_map(path_id: str, body: EditTopicMap) -> dict[str, Any]:
        def edit(store: LearningStore) -> None:
            progress = store.load(path_id)
            assert progress is not None
            try:
                modules = materialize_modules(
                    path_id, _module_payloads(body.modules), strict=True,
                    existing_module_ids={m.id for m in progress.modules},
                    existing_objective_ids={kp.id for m in progress.modules for kp in m.knowledge_points},
                    existing_objective_counts={m.id: len(m.knowledge_points) for m in progress.modules},
                    module_limit=MAX_MODULE_LIMIT)
                LearningService(store).replace_modules_for_path(path_id, modules, event_type="topic.map_edited",
                                                                relation_refs=_relation_refs(body.modules, modules))
            except (TopicGenerationError, ObjectiveRelationError) as exc:
                raise HTTPException(422, detail=str(exc)) from exc
            wiring.refresh_rule_tags(store, path_id)

        api.mutate(pid(path_id), edit)
        with api.scope() as store:
            return _topic_payload(store, path_id)

    @router.get("/topics/{path_id}/progress")
    def progress(path_id: str) -> dict[str, Any]:
        return api.progress(pid(path_id))

    @router.get("/topics/{path_id}/events")
    def events(path_id: str, after_revision: int = 0) -> dict[str, Any]:
        with api.scope() as store:
            api.existing(store, pid(path_id))
            rows = store.list_events(path_id, after_revision=max(0, after_revision))
        return {"path_id": path_id, "events": [e.model_dump(mode="json") for e in rows]}

    @router.get("/topics/{path_id}/reviews")
    def reviews(path_id: str) -> dict[str, Any]:
        return api.reviews(pid(path_id))

    @router.get("/topics/{path_id}/objectives/{kp_id}")
    def objective(path_id: str, kp_id: str) -> dict[str, Any]:
        return api.objective(pid(path_id), kp_id)

    @router.post("/topics/{path_id}/objectives/{kp_id}/override")
    def override(path_id: str, kp_id: str, body: LearnerOverride) -> dict[str, Any]:
        from ..learning.service import MasteryInteractionError

        def apply(store: LearningStore) -> LearningProgress:
            try:
                return LearningService(store).set_learner_mastery_override(path_id, kp_id, mastered=body.mastered,
                                                                           remark=body.remark)
            except MasteryInteractionError:
                raise HTTPException(404, detail="no_objective") from None

        progress = api.mutate(pid(path_id), apply)
        return {"status": "ok", "path_revision": progress.version, "map": learning_policy.map_summary(progress)}

    @router.get("/topics/{path_id}/review-settings")
    def get_review_settings(path_id: str) -> dict[str, Any]:
        with api.scope() as store:
            progress = store.load(pid(path_id))
        if progress is None:
            raise HTTPException(404, detail="no_path")
        return {"desired_retention": progress.desired_retention, "scope": "path"}

    @router.put("/topics/{path_id}/review-settings")
    def put_review_settings(path_id: str, body: ReviewSettings) -> dict[str, Any]:
        def update(tx: Any) -> None:
            from ..learning.scheduler import SpacedRepetitionScheduler

            if tx.progress.desired_retention == body.desired_retention and all(
                    state.desired_retention == body.desired_retention
                    for state in tx.progress.repetition_states.values()):
                return
            SpacedRepetitionScheduler().set_desired_retention(tx.progress, body.desired_retention)
            tx.touch()
            tx.emit("review.settings_changed", {"desired_retention": tx.progress.desired_retention})

        api.mutate(pid(path_id), lambda s: s.mutate(path_id, update))
        with api.scope() as store:
            return _topic_payload(store, path_id)

    @router.get("/topics/{path_id}/sessions")
    async def sessions(path_id: str) -> dict[str, Any]:
        return await api.topic_sessions(pid(path_id))

    @router.put("/topics/{path_id}/sessions/{session_id}/mode")
    def set_mode(path_id: str, session_id: str, body: SessionMode) -> dict[str, Any]:
        return api.set_mode(pid(path_id), session_id, body)

    @router.post("/topics/{path_id}/skip-question")
    def skip_question(path_id: str) -> dict[str, Any]:
        progress, skipped = api.mutate(pid(path_id), lambda s: LearningService(s).abandon_active_question(path_id))
        return {"status": "ok", "skipped": skipped, "path_revision": progress.version}

    @router.post("/topics/{path_id}/redo")
    def redo(path_id: str) -> dict[str, Any]:
        progress = api.mutate(pid(path_id), lambda s: LearningService(s).reset_path(path_id))
        return {"status": "ok", "path_revision": progress.version}

    return router


__all__ = ["MasteryApi", "PREFIX", "TopicGenerationError", "build_mastery_router", "materialize_modules"]
