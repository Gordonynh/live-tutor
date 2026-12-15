# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/memory/document.py (Document / Entry, footnote citations shared in first-appearance
# order, the <!--m_…--> anchor, parse / serialize). Changed: only for the Markdown export (the truth is learner.db);
# fixed Chinese section titles, citation labels after the ref, markers written ``[^1][^2]`` (the parser still
# reads ``[^1], [^2]``), no legacy entry-keyed format.
"""The Markdown of a learner's memory (docs/V10-ARCH.md §0 item 9, §4.5; WP10-C)::

    # 学习记忆：我

    ## 常见卡点

    - 『二面角』：近 30 天检查题 4 次对 1 次[^1][^2] <!--m_01J…-->

    ---

    [^1]: ev:01J… 12-03 · 检查题 · 看了答案
    [^2]: topic:math.solid.dihedral 二面角

Footnote labels are integers in first-appearance order; two entries citing the same thing share one. The text after
the citation on a footnote line is a label for people and is ignored by ``parse``. ``render_markdown(LearnerExport)``
is what ``export.to_markdown`` calls (hidden entries are left out); ``parse(serialize(doc)) == doc``.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from contracts.learner import LearnerExport

from .entries import KIND_NAMES, SELF_NAMES, STANZA_NAMES

SECTION_TITLES = {"goals": "目标与背景", "style": "讲法偏好", "habits": "学习习惯", "stuck": "常见卡点"}
SECTION_KEYS = {v: k for k, v in SECTION_TITLES.items()}

_ENTRY_ID_RE = r"m_[0-9A-HJKMNP-TV-Z]{26}"
_TITLE_RE = re.compile(r"^#\s+(.+?)\s*$")
_SECTION_RE = re.compile(r"^##\s+(.+?)\s*$")
_BULLET_RE = re.compile(
    rf"^\s*-\s+(?P<text>.*?)(?P<markers>(?:\s*,?\s*\[\^[^\]]+\])*)\s*<!--\s*(?P<id>{_ENTRY_ID_RE})\s*-->\s*$")
_FOOTNOTE_RE = re.compile(r"^\[\^(?P<label>[^\]]+)\]:\s*(?P<ref>\S+)(?:\s+.*)?$")
_MARKER_RE = re.compile(r"\[\^([^\]]+)\]")


@dataclass
class Entry:
    id: str
    section: str
    text: str
    refs: list[str] = field(default_factory=list)


@dataclass
class Document:
    title: str = ""
    sections: list[tuple[str, list[Entry]]] = field(default_factory=list)

    def all_entries(self) -> list[Entry]:
        return [e for _, entries in self.sections for e in entries]

    def find(self, entry_id: str) -> Entry | None:
        return next((e for e in self.all_entries() if e.id == entry_id), None)

    def section_entries(self, name: str) -> list[Entry]:
        for section, entries in self.sections:
            if section == name:
                return entries
        new: list[Entry] = []
        self.sections.append((name, new))
        return new


def parse(md: str) -> Document:
    """Sections come back as keys (``stuck``) when their title is one of ``SECTION_TITLES``."""
    lines = [ln.rstrip() for ln in md.splitlines()]
    ref_by_label: dict[str, str] = {}
    for line in lines:
        m = _FOOTNOTE_RE.match(line)
        if m:
            ref_by_label[m.group("label")] = m.group("ref")
    doc = Document()
    current: list[Entry] | None = None
    section: str | None = None
    for line in lines:
        if not doc.title and (m := _TITLE_RE.match(line)):
            doc.title = m.group(1).strip()
            continue
        if m := _SECTION_RE.match(line):
            title = m.group(1).strip()
            section = SECTION_KEYS.get(title, title)
            current = doc.section_entries(section)
            continue
        m = _BULLET_RE.match(line)
        if m and current is not None and section is not None:
            refs: list[str] = []
            for marker in _MARKER_RE.findall(m.group("markers") or ""):
                ref = ref_by_label.get(marker)
                if ref is not None and ref not in refs:
                    refs.append(ref)
            current.append(Entry(id=m.group("id"), section=section, text=m.group("text").rstrip(), refs=refs))
    return doc


def serialize(doc: Document, labels: dict[str, str] | None = None) -> str:
    """``labels``: text shown after a citation on its footnote line (one line, no ``]``)."""
    labels = labels or {}
    order: list[str] = []
    index: dict[str, int] = {}
    for entry in doc.all_entries():
        for ref in entry.refs:
            if ref not in index:
                index[ref] = len(order) + 1
                order.append(ref)
    out: list[str] = []
    if doc.title:
        out += [f"# {doc.title}", ""]
    for section, entries in doc.sections:
        if not entries:
            continue
        out += [f"## {SECTION_TITLES.get(section, section)}", ""]
        for e in entries:
            text = " ".join(e.text.split())
            markers = "".join(f"[^{index[r]}]" for r in e.refs if r in index)
            out.append(f"- {text}{markers} <!--{e.id}-->")
        out.append("")
    if order:
        out += ["---", ""]
        for i, ref in enumerate(order, 1):
            label = " ".join(labels.get(ref, "").replace("]", "）").split())
            out.append(f"[^{i}]: {ref} {label}".rstrip())
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def _ev_label(ev) -> str:
    parts = [time.strftime("%Y-%m-%d", time.localtime(ev.ts))]
    kind = getattr(ev, "stanza_kind", None)
    if kind in STANZA_NAMES:
        parts.append(STANZA_NAMES[kind])
    parts.append(KIND_NAMES.get(ev.kind, ev.kind))
    if ev.kind == "check":
        parts.append({"right": "答对" if ev.tries <= 1 else f"第 {ev.tries} 次答对", "reveal": "看了答案",
                      "timeout": "超时", "skipped": "跳过"}.get(ev.outcome, ""))
    elif ev.kind == "self":
        parts.append(SELF_NAMES.get(ev.value, ""))
    return " · ".join(p for p in parts if p)


def render_markdown(data: LearnerExport) -> str:
    """The entries of an export, grouped by section in the fixed order (hidden ones left out), with footnotes."""
    doc = Document(title=f"学习记忆：{data.learner.name}")
    for key in SECTION_TITLES:
        rows = [e for e in data.entries if e.section == key and e.status != "hidden"]
        if rows:
            doc.sections.append((key, [Entry(e.id, key, e.text, ["user" if r.kind == "user" else f"{r.kind}:{r.id}"
                                                                  for r in e.refs]) for e in rows]))
    evs = {e.id: e for e in data.evidence}
    labels: dict[str, str] = {"user": "学习者自述"}
    for entry in doc.all_entries():
        for ref in entry.refs:
            kind, _, rid = ref.partition(":")
            if kind == "ev":
                labels[ref] = _ev_label(evs[rid]) if rid in evs else "已删除"
            elif kind == "topic":
                try:
                    from .stats import topic_name

                    labels[ref] = topic_name(rid)
                except Exception:  # noqa: BLE001
                    labels[ref] = ""
    return serialize(doc, labels)


__all__ = ["Document", "Entry", "SECTION_TITLES", "parse", "render_markdown", "serialize"]
