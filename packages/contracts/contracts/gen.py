"""Generate ``schema/*.json`` and ``ts/index.ts`` from the pydantic models.

    python -m contracts.gen            # write
    python -m contracts.gen --check    # exit 1 if the generated files are stale
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import models_json_schema

import contracts as c
from contracts import agent, anchor, common, kernel, learner, lesson, library, rest, session, settings

PKG = Path(__file__).resolve().parent.parent
SCHEMA_DIR = PKG / "schema"
TS_FILE = PKG / "ts" / "index.ts"

# Top-level documents: file stem -> type.
ROOTS: dict[str, Any] = {
    "lesson": c.Lesson,
    "utt": c.Utt,
    "anchor-index": c.AnchorIndex,
    "scene": c.Scene,
    "any-scene": c.AnyScene,
    "kernel-result": c.KernelResult,
    "up-msg": c.UpMsg,
    "down-msg": c.DownMsg,
    "material-detail": c.MaterialDetail,
    "lesson-create": c.LessonCreate,
    "lesson-state": c.LessonState,
    # v0.4 settings API (docs/V04-ARCH.md §6)
    "provider-settings": c.ProviderSettings,
    "connection-in": c.ConnectionIn,
    "detect-result": c.DetectResult,
    "roles-update": c.RolesUpdate,
    "trial-request": c.TrialRequest,
    "trial-result": c.TrialResult,
    "voice-list": c.VoiceList,
    "voice-preview-request": c.VoicePreviewRequest,
    "timing-preview": c.TimingPreview,
    # v0.5 prep scheme (docs/V05-ARCH.md §3.2): strict JSON written by the model
    "lesson-scheme": c.LessonScheme,
    # prep harness step A (docs/PREP-HARNESS.md §3): strict JSON written by the task model, card.json of a lesson
    "problem-card": c.ProblemCard,
    # v0.6 named SSE event of the prep stream (docs/V05-ARCH.md §3.5)
    "stanza-ready": c.StanzaReady,
    # chat sessions (docs/handoff/CHAT.md)
    "chat-session-list": c.ChatSessionList,
    "chat-session-detail": c.ChatSessionDetail,
    "chat-session-create": c.ChatSessionCreate,
    "chat-session-patch": c.ChatSessionPatch,
    "chat-message-create": c.ChatMessageCreate,
    # v0.9a question library (docs/V09-ARCH.md §9.3; WP9-0).
    "page-layout": c.PageLayout,
    "split-plan": c.SplitPlan,
    "import-batch": c.ImportBatch,
    "import-progress": c.ImportProgress,
    "paper-list": c.PaperList,
    "paper-detail": c.PaperDetail,
    "question-page": c.QuestionPage,
    "question-detail": c.QuestionDetail,
    "question-open": c.QuestionOpen,
    "question-state": c.QuestionState,
    "probe-result": c.ProbeResult,
    # v0.9b search, topics and the prep queue (WP9-E0)
    "question-query": c.QuestionQuery,
    "question-patch": c.QuestionPatch,
    "topic-node": c.TopicNode,
    "prep-request": c.PrepRequest,
    "prep-estimate": c.PrepEstimate,
    "prep-queued": c.PrepQueued,
    "queue-state": c.QueueState,
    "queue-patch": c.QueuePatch,
    "queue-cancel": c.QueueCancel,
    # v0.9c review edits (WP9-I0)
    "split-edit-request": c.SplitEditRequest,
    "split-edit-apply": c.SplitEditApply,
    # v1.0 learner profile and memory (docs/V10-ARCH.md §8.3; WP10-0)
    "learner": c.Learner,
    "learner-overview": c.LearnerOverview,
    "topic-stat-list": list[c.TopicStat],
    "evidence-page": c.EvidencePage,
    "memory-entry-list": list[c.MemoryEntry],
    "consolidate-run": c.ConsolidateRun,
    "recommendation-list": list[c.Recommendation],
    "learner-export": c.LearnerExport,
    # v1.3 agent turns (docs/V13-ARCH.md §4.4; WP13-0)
    "agent-event": c.AgentEvent,
    "turn-create": c.TurnCreate,
    "ask-reply": c.AskReply,
    "quiz-reply": c.QuizReply,
    "session-lesson-create": c.SessionLessonCreate,
    # v1.4 practice (docs/V14-ARCH.md §4.2; WP14-0)
    "practice-request": c.PracticeRequest,
}

# Named non-model types, emitted as TS aliases (order matters: earlier names are reused by later ones).
ALIASES: dict[str, Any] = {
    "Quad": c.Quad,
    "Vec3": c.Vec3,
    "Pair": c.Pair,
    "TimeSpan": c.TimeSpan,
    "TextRole": c.TextRole,
    "MarkRel": c.MarkRel,
    "MatStyle": c.MatStyle,
    "MarkStyle": c.MarkStyle,
    "BoardVet": c.BoardVet,
    "VetWhy": c.VetWhy,
    "VetState": c.VetState,
    "TabStyle": c.TabStyle,
    "DiagramKind": c.DiagramKind,
    "LabelSide": c.LabelSide,
    "SchemeKind": c.SchemeKind,
    "CardFigure": c.CardFigure,
    "CardAskKind": c.CardAskKind,
    "ClaimKind": c.ClaimKind,
    "PollKind": c.PollKind,
    "PlayState": c.PlayState,
    "PollOutcome": c.PollOutcome,
    "PollPlay": c.PollPlay,
    "NoticeCode": c.NoticeCode,
    "LessonStatus": c.LessonStatus,
    "ChatStatus": c.ChatStatus,
    "AgentMode": c.AgentMode,
    "MasteryStage": c.MasteryStage,
    "TurnIntent": c.TurnIntent,
    "AskMark": c.AskMark,
    "DoneReason": c.DoneReason,
    "AgentErrorCode": c.AgentErrorCode,
    "Grader": c.Grader,
    "QuizOutcome": c.QuizOutcome,
    "MarkState": c.MarkState,
    "PracticeMode": c.PracticeMode,
    "PracticeQType": c.PracticeQType,
    "PracticeDifficulty": c.PracticeDifficulty,
    "ConnKind": c.ConnKind,
    "Capability": c.Capability,
    "Role": c.Role,
    "RoleSource": c.RoleSource,
    "ProviderErrorCode": c.ProviderErrorCode,
    "CapEvidence": c.CapEvidence,
    "Rect": c.Rect,
    "QType": c.QType,
    "Subject": c.Subject,
    "PaperSource": c.PaperSource,
    "PaperStatus": c.PaperStatus,
    "QuestionPrep": c.QuestionPrep,
    "TextSource": c.TextSource,
    "LineKind": c.LineKind,
    "SplitAuthor": c.SplitAuthor,
    "SplitFlag": c.SplitFlag,
    "ImportStatus": c.ImportStatus,
    "ImportItemState": c.ImportItemState,
    "ImportStep": c.ImportStep,
    "AnswerSource": c.AnswerSource,
    "TagSource": c.TagSource,
    "TopicKind": c.TopicKind,
    "QuestionSort": c.QuestionSort,
    "SearchMode": c.SearchMode,
    "CostUnit": c.CostUnit,
    "QueuePauseReason": c.QueuePauseReason,
    "PrepJobState": c.PrepJobState,
    "AnswerCheck": c.AnswerCheck,
    "KeyStatus": c.KeyStatus,
    "MarkTarget": c.MarkTarget,
    "LearnerStyle": c.LearnerStyle,
    "EvidenceKind": c.EvidenceKind,
    "CheckOutcome": c.CheckOutcome,
    "AskAnswerBy": c.AskAnswerBy,
    "SelfValue": c.SelfValue,
    "TopicState": c.TopicState,
    "EntrySection": c.EntrySection,
    "EntrySource": c.EntrySource,
    "EntryStatus": c.EntryStatus,
    "EntryRefKind": c.EntryRefKind,
    "ConsolidateStatus": c.ConsolidateStatus,
    "Term": c.Term,
    "FactKind": c.FactKind,
    "AnyFig": c.AnyFig,
    "AnyScene": c.AnyScene,
    "Op": c.Op,
    "Evidence": c.Evidence,
    "MemoryOp": c.MemoryOp,
    "SplitEdit": c.SplitEdit,
    "UpMsg": c.UpMsg,
    "DownMsg": c.DownMsg,
    "AgentCard": c.AgentCard,
    "AgentEvent": c.AgentEvent,
}

# Python-only models (ports) are not exported.
SKIP = {"TtsWord", "TtsResult", "SttResult", "Model", "OpBase"}


def _models() -> list[type[BaseModel]]:
    out = []
    for name in c.__all__:
        obj = getattr(c, name)
        if isinstance(obj, type) and issubclass(obj, BaseModel) and name not in SKIP:
            out.append(obj)
    return out


def _dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


class TsEmitter:
    def __init__(self) -> None:
        self.alias_ts: dict[str, str] = {}  # rendered expansion -> alias name
        self.alias_docs: set[str] = set()
        # (rendered expansion, description) -> alias name: tells apart aliases with the same expansion
        # (TimeSpan and Rect are both four numbers)
        self.alias_exact: dict[tuple[str, str], str] = {}

    def type(self, s: dict[str, Any]) -> str:
        out = self._type(s)
        exact = self.alias_exact.get((out, s.get("description") or ""))
        return exact or self.alias_ts.get(out, out)

    def _type(self, s: dict[str, Any]) -> str:
        if "$ref" in s:
            return s["$ref"].rsplit("/", 1)[-1]
        if "const" in s:
            return json.dumps(s["const"], ensure_ascii=False)
        if "enum" in s:
            return " | ".join(json.dumps(v, ensure_ascii=False) for v in s["enum"])
        for key in ("anyOf", "oneOf"):
            if key in s:
                return " | ".join(self.type(x) for x in s[key])
        t = s.get("type")
        if t == "null":
            return "null"
        if t == "string":
            return "string"
        if t in ("integer", "number"):
            return "number"
        if t == "boolean":
            return "boolean"
        if t == "array":
            if "prefixItems" in s:
                return "[" + ", ".join(self.type(x) for x in s["prefixItems"]) + "]"
            item = self.type(s.get("items", {}))
            return f"({item})[]" if " | " in item else f"{item}[]"
        if t == "object":
            extra = s.get("additionalProperties")
            if isinstance(extra, dict):
                return f"Record<string, {self.type(extra)}>"
            raise ValueError(f"inline object not supported: {s}")
        raise ValueError(f"unsupported schema: {s}")

    @staticmethod
    def doc(text: str | None, indent: str = "") -> str:
        if not text:
            return ""
        lines = [ln.rstrip() for ln in text.replace("*/", "* /").strip().splitlines()]
        if len(lines) == 1:
            return f"{indent}/** {lines[0]} */\n"
        body = "".join(f"{indent} * {ln}\n" if ln else f"{indent} *\n" for ln in lines)
        return f"{indent}/**\n{body}{indent} */\n"

    def interface(self, name: str, s: dict[str, Any]) -> str:
        req = set(s.get("required", []))
        out = self.doc(s.get("description")) + f"export interface {name} {{\n"
        for prop, ps in s.get("properties", {}).items():
            if ps.get("description") not in self.alias_docs:
                out += self.doc(ps.get("description"), "  ")
            out += f"  {prop}{'' if prop in req else '?'}: {self.type(ps)};\n"
        return out + "}\n"


def build() -> dict[Path, str]:
    files: dict[Path, str] = {}
    for stem, tp in ROOTS.items():
        files[SCHEMA_DIR / f"{stem}.schema.json"] = _dump(TypeAdapter(tp).json_schema())

    _, combined = models_json_schema([(m, "validation") for m in _models()])
    defs: dict[str, Any] = combined["$defs"]

    em = TsEmitter()
    parts = [
        "// GENERATED by `pnpm gen:contracts` from packages/contracts/contracts/*.py. Do not edit.\n",
        f"export const CONTRACT_VERSION = {c.CONTRACT_VERSION};\n"
        f"export const COLUMN_W = {c.COLUMN_W};\n"
        f"export const PAPER_MAX_BYTES = {c.PAPER_MAX_BYTES};\n"
        f"export const PAPER_MAX_PAGES = {c.PAPER_MAX_PAGES};\n"
        f"export const REVIEW_BELOW = {c.REVIEW_BELOW};\n"
        f"export const ASSIST_CONFIDENCE = {c.ASSIST_CONFIDENCE};\n"
        f"export const SPLIT_KEEP = {c.SPLIT_KEEP};\n"
        f"export const SPLIT_EDITS_MAX = {c.SPLIT_EDITS_MAX};\n"
        f"export const WORDS_MAX = {c.WORDS_MAX};\n"
        f"export const ENTRY_TEXT_MAX = {c.ENTRY_TEXT_MAX};\n"
        f"export const LEARNER_NAME_MAX = {c.LEARNER_NAME_MAX};\n",
    ]
    for mod in (common, lesson, anchor, kernel, session, rest, settings, library, learner, agent):
        body = (mod.__doc__ or "").strip().replace("*/", "* /")
        parts.append(f"/*\n{mod.__name__}\n\n{body}\n*/\n")
    for name, tp in ALIASES.items():
        schema = TypeAdapter(tp).json_schema()
        rendered = em.type(schema)
        expansion = em._type(schema)
        if expansion in em.alias_ts and (schema.get("description") or "") not in em.alias_docs:
            rendered = expansion  # same expansion as an earlier alias but a different meaning: its own type
        parts.append(em.doc(schema.get("description")) + f"export type {name} = {rendered};\n")
        em.alias_ts.setdefault(rendered, name)
        em.alias_exact[(rendered, schema.get("description") or "")] = name
        em.alias_docs.add(schema.get("description") or "")
    for name in sorted(defs):
        parts.append(em.interface(name, defs[name]))
    files[TS_FILE] = "\n".join(parts)
    return files


def main(argv: list[str] | None = None) -> int:
    check = "--check" in (argv if argv is not None else sys.argv[1:])
    stale = []
    for path, text in build().items():
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(PKG.parent.parent)}")
    if stale:
        print("stale generated files (run `pnpm gen:contracts`):", *stale, sep="\n  ")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
