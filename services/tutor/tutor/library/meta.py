"""Paper and question metadata that is worked out, not read off the page (docs/V09-ARCH.md §4.3; WP9-F).

Deterministic, no model, no network. ``apply(conn, question_ids)`` fills what is still empty and never overwrites what a
person set:

* paper: ``subject`` (title and file words first, then a keyword vote over the questions), ``year``, ``exam`` (卷别),
  ``region`` — only while the column is NULL, so ``PATCH /papers`` always wins;
* question: ``qtype`` only while it is ``other``; ``difficulty_est`` always (1 易 2 中 3 难, by position inside the
  section — ``difficulty_set`` is the user's value and wins when shown).

The pure functions (``detect_subject``, ``detect_year``, ``detect_exam``, ``guess_qtype``, ``estimate_difficulty``)
are what the tests pin down. Nothing here logs more than counts.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence

# ---------------------------------------------------------------- subject

# Words in a title or file name that name the subject. Longer words first so 「道德与法治」 is not cut short.
_TITLE_WORDS: tuple[tuple[str, str], ...] = (
    ("思想政治", "politics"), ("道德与法治", "politics"), ("政治", "politics"),
    ("数学", "math"), ("物理", "physics"), ("化学", "chem"), ("生物", "bio"), ("语文", "chinese"),
    ("英语", "english"), ("历史", "history"), ("地理", "geo"),
)

# Keyword vote for a text that has no title word (the chat paper, an untitled upload). (word, weight).
_VOTE: dict[str, tuple[tuple[str, float], ...]] = {
    "math": (("函数", 1.0), ("方程", 0.6), ("不等式", 1.2), ("数列", 1.5), ("向量", 1.2), ("导数", 1.5), ("三角形", 0.8),
             ("sin", 0.8), ("cos", 0.8), ("tan", 0.6), ("log", 0.8), ("△abc", 0.8), ("集合", 1.0), ("椭圆", 1.5),
             ("双曲线", 1.5), ("抛物线", 1.2), ("二面角", 2.0), ("棱锥", 1.5), ("棱柱", 1.5), ("概率", 0.8), ("概率分布", 0.8),
             ("复数", 1.5), ("x^2", 0.8), ("f(x)", 1.2), ("求证", 0.5), ("证明", 0.4), ("数学期望", 1.5), ("分布列", 1.5)),
    "physics": (("加速度", 1.5), ("电场", 1.5), ("磁场", 1.5), ("电流", 1.0), ("电阻", 1.0), ("动能", 1.5), ("势能", 1.5),
                ("牛顿", 1.5), ("m/s", 1.5), ("kg", 1.0), ("摩擦力", 1.5), ("斜面", 1.0), ("电压", 1.0), ("功率", 1.0),
                ("光电效应", 2.0), ("波长", 1.0), ("振动", 1.0), ("匀强", 1.0), ("动量", 1.5), ("角速度", 1.5), ("磁感应", 2.0),
                ("电动势", 1.5), ("折射", 1.0), ("g取10", 1.5)),
    "chem": (("mol", 1.5), ("溶液", 1.0), ("离子", 1.0), ("反应", 0.8), ("化学", 1.5), ("方程式", 0.8), ("氧化", 1.2),
             ("还原", 1.0), ("电解", 1.2), ("催化剂", 1.2), ("平衡", 0.6), ("烃", 1.0), ("有机", 1.5), ("沉淀", 1.2),
             ("→", 0.6), ("↑", 1.0), ("↓", 1.0), ("naoh", 2.0), ("h2so4", 2.0), ("hcl", 2.0), ("cl2", 1.5), ("co2", 1.0),
             ("原子序数", 1.5), ("核外电子", 1.5), ("滴定", 1.5), ("酸碱", 1.0), ("ph", 0.8)),
    "bio": (("基因", 2.0), ("染色体", 2.0), ("细胞", 1.5), ("基因型", 2.0), ("显性", 1.5), ("隐性", 1.5), ("遗传", 1.5),
            ("酶", 1.0), ("光合", 1.5), ("呼吸作用", 1.5), ("dna", 2.0), ("rna", 1.5), ("蛋白质", 1.0), ("生态系统", 1.5),
            ("种群", 1.2), ("激素", 1.2), ("神经", 1.0), ("免疫", 1.5), ("杂交", 1.2), ("表现型", 1.5), ("生物", 0.8)),
    "chinese": (("阅读下面", 1.5), ("文言文", 2.0), ("作者", 0.6), ("修辞", 1.5), ("古诗", 1.5), ("作文", 1.5), ("词语", 0.8),
                ("成语", 1.2), ("病句", 2.0), ("默写", 1.5)),
    "english": (("reading", 1.2), ("passage", 1.5), ("choose the", 1.5), ("according to", 1.0), ("which of", 0.8),
                ("the following", 1.0)),
    "history": (("朝代", 1.2), ("战争", 0.6), ("改革", 0.6), ("清政府", 1.5), ("资本主义", 1.0), ("条约", 1.2), ("新文化运动", 2.0)),
    "geo": (("气候", 1.2), ("地形", 1.2), ("经纬度", 1.5), ("等高线", 2.0), ("河流", 1.0), ("人口", 0.6), ("洋流", 2.0),
            ("季风", 1.5), ("城市化", 1.2)),
    "politics": (("社会主义", 1.2), ("经济生活", 1.5), ("宪法", 1.2), ("市场经济", 1.5), ("民主", 0.8), ("人民代表大会", 1.5)),
}
_MIN_VOTE = 3.0  # a vote must reach this to name a subject
_TEXT_LIMIT = 600  # characters per question read for the vote
_VOTE_QUESTIONS = 40


def _fold(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "").lower())


def subject_from_title(title: str | None) -> str | None:
    """The subject a title or file name states (``2025 新课标Ⅰ卷 数学`` → ``math``), else None. When it names several the
    one that comes first in the text wins (「数学物理联考」 is rare enough)."""
    t = unicodedata.normalize("NFKC", title or "")
    best: tuple[int, str] | None = None
    for word, subject in _TITLE_WORDS:
        i = t.find(word)
        if i >= 0 and (best is None or i < best[0]):
            best = (i, subject)
    return best[1] if best else None


def vote_subject(texts: Iterable[str]) -> str | None:
    """The subject whose keywords the texts hit the most, or None when no subject reaches ``_MIN_VOTE``."""
    score: Counter[str] = Counter()
    for text in texts:
        t = _fold(text)[:_TEXT_LIMIT]
        if not t:
            continue
        for subject, words in _VOTE.items():
            for word, weight in words:
                if word in t:
                    score[subject] += weight
    if not score:
        return None
    subject, top = score.most_common(1)[0]
    if top < _MIN_VOTE:
        return None
    # a tie is no vote
    if sum(1 for v in score.values() if v >= top - 1e-9) > 1:
        return None
    return subject


def detect_subject(title: str | None, texts: Iterable[str] = ()) -> str | None:
    return subject_from_title(title) or vote_subject(texts)


# ---------------------------------------------------------------- year, exam, region

_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_YEAR_RANGE = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*[-—–~至到/]\s*((?:19|20)\d{2})(?!\d)")
_COHORT = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*届")


def detect_year(title: str | None) -> int | None:
    """``2025 新课标Ⅰ卷`` → 2025; ``2024-2025学年`` → 2025 (the year the exam is sat); ``2026届高三`` → 2026."""
    t = unicodedata.normalize("NFKC", title or "")
    m = _YEAR_RANGE.search(t)
    if m and 0 < int(m.group(2)) - int(m.group(1)) <= 1:
        return int(m.group(2))
    m = _COHORT.search(t) or _YEAR.search(t)
    return int(m.group(1)) if m else None


_ROMAN = {"1": "Ⅰ", "2": "Ⅱ", "3": "Ⅲ", "一": "Ⅰ", "二": "Ⅱ", "三": "Ⅲ", "I": "Ⅰ", "II": "Ⅱ", "III": "Ⅲ",
          "Ⅰ": "Ⅰ", "Ⅱ": "Ⅱ", "Ⅲ": "Ⅲ", "甲": "甲", "乙": "乙", "丙": "丙"}
_PROVINCES = ("北京", "天津", "上海", "重庆", "浙江", "江苏", "山东", "广东", "海南", "河北", "湖南", "湖北", "福建", "辽宁",
              "安徽", "江西", "四川", "河南", "山西", "陕西", "贵州", "云南", "吉林", "黑龙江", "甘肃", "广西", "内蒙古",
              "新疆", "宁夏", "青海", "西藏")


def detect_exam(title: str | None) -> str | None:
    """The 卷别 a title names (NFKC turns Ⅰ into I, so both spellings read), in one canonical spelling: 「新课标Ⅰ卷」「新高考Ⅱ卷」「全国甲卷」「北京卷」…; None if it
    names none."""
    t = unicodedata.normalize("NFKC", title or "")
    for m in re.finditer(r"(新课标|新高考|全国)\s*(III|II|I|Ⅲ|Ⅱ|Ⅰ|[123]|[一二三]|[甲乙丙])?\s*卷", t):
        base, tag = m.group(1), m.group(2)
        return f"{base}{_ROMAN.get(tag or '', '')}卷"
    for prov in _PROVINCES:
        if re.search(prov + r"\s*(?:市|省)?\s*(?:高考|卷)", t) or (prov + "卷") in t:
            return f"{prov}卷"
    return None


def detect_region(title: str | None, exam: str | None = None) -> str | None:
    t = unicodedata.normalize("NFKC", title or "")
    if exam and exam[:2] in _PROVINCES:
        return exam[:2]
    for prov in _PROVINCES:
        if prov in t:
            return prov
    if exam and exam[:2] in ("新课", "新高", "全国"):
        return "全国"
    return None


# ---------------------------------------------------------------- question type

_MULTI = re.compile(r"多选|不止一项|有多项|多项符合|至少有?两项|全部选对|有.{0,3}项.{0,6}符合|选对.{0,6}得")
_JUDGE = re.compile(r"判断.{0,6}(正误|对错)|(正确|错误)的打|[（(]\s*[√×]\s*[）)]|对或错|是否正确[？?]?$")
_BLANK = re.compile(r"_{2,}|＿{2,}|…{2,}|（\s{2,}）|\(\s{2,}\)|____|填空")
_ANSWER = re.compile(r"(?:^|\n)\s*[（(]\s*[1-9一二三]\s*[）)]|求证|证明|解答|求.{0,20}(的|之)(值|范围|方程|大小|概率|最大|最小)|写出|计算|讨论|说明理由")


def guess_qtype(text: str, n_options: int = 0, section_hint: str | None = None) -> str:
    """One of the ``QType`` words from the text alone; ``other`` when nothing says. A section name that names a type
    (``section_hint``: 「填空题」) wins over the text."""
    hint = section_hint or ""
    for word, qtype in (("多选", "multi"), ("选择", "choice"), ("填空", "blank"), ("判断", "judge"), ("解答", "answer"),
                        ("计算", "answer"), ("简答", "answer"), ("综合", "answer")):
        if word in hint[:14]:
            return qtype
    t = text or ""
    if n_options >= 2 or re.search(r"(?:^|\s)[A-D][.、．]\s*\S.*?\s[B-D][.、．]", t):
        return "multi" if _MULTI.search(t) else "choice"
    if _JUDGE.search(t):
        return "judge"
    if _BLANK.search(t):
        return "blank"
    if _ANSWER.search(t):
        return "answer"
    return "other"


# ---------------------------------------------------------------- difficulty

def estimate_difficulty(index: int, count: int, qtype: str = "answer") -> int:
    """The estimate for question ``index`` of ``count`` in one section: the first third 易 (1), the middle 中 (2), the
    last third 难 (3); in a section of free-response questions (≥ 4) the last two are always 难. A lone question is
    中 (3 when it is a free-response one)."""
    if count <= 1:
        return 3 if qtype == "answer" else 2
    if qtype == "answer" and count >= 4 and index >= count - 2:
        return 3
    pos = (index + 0.5) / count
    return 1 if pos < 1 / 3 else 2 if pos < 2 / 3 else 3


# ---------------------------------------------------------------- applying to the database

def _chunks(ids: Sequence[int], n: int = 500) -> Iterable[list[int]]:
    for i in range(0, len(ids), n):
        yield list(ids[i:i + n])


def paper_ids_of(conn: sqlite3.Connection, question_ids: Iterable[int]) -> list[str]:
    ids = list(dict.fromkeys(question_ids))
    out: dict[str, None] = {}
    for chunk in _chunks(ids):
        marks = ",".join("?" * len(chunk))
        for r in conn.execute(f"SELECT DISTINCT paper_id FROM questions WHERE id IN ({marks})", chunk):
            out[r[0]] = None
    return list(out)


def paper_subject(conn: sqlite3.Connection, paper_id: str) -> str | None:
    """The stored subject of a paper (NULL for the chat paper and when nothing could be told)."""
    r = conn.execute("SELECT subject FROM papers WHERE id = ?", (paper_id,)).fetchone()
    return r[0] if r else None


def apply(conn: sqlite3.Connection, question_ids: Iterable[int]) -> None:
    """Fill the metadata of the papers the questions belong to and the difficulty estimate of every question of those
    papers (a position depends on its neighbours). Idempotent; never overwrites a value somebody set."""
    for pid in paper_ids_of(conn, question_ids):
        _apply_paper(conn, pid)


def _apply_paper(conn: sqlite3.Connection, pid: str) -> None:
    paper = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
    if paper is None:
        return
    rows = conn.execute("SELECT q.id, q.ord, q.qtype, q.section_ord, q.text, q.difficulty_est,"
                        " (SELECT COUNT(*) FROM question_opts o WHERE o.question_id = q.id) AS nopt"
                        " FROM questions q WHERE q.paper_id = ? ORDER BY q.ord", (pid,)).fetchall()
    sets: dict[str, object] = {}
    is_chat = paper["source"] == "chat"
    if paper["subject"] is None and not is_chat:
        # a vote over the questions waits until the import is over (the first question alone would settle it)
        texts = (r["text"] or "" for r in rows[:_VOTE_QUESTIONS]) if paper["status"] != "importing" else ()
        subject = detect_subject(paper["title"], texts)
        if subject:
            sets["subject"] = subject
    if paper["year"] is None and not is_chat:
        year = detect_year(paper["title"])
        if year:
            sets["year"] = year
    exam = paper["exam"]
    if exam is None and not is_chat:
        exam = detect_exam(paper["title"])
        if exam:
            sets["exam"] = exam
    if paper["region"] is None and not is_chat:
        region = detect_region(paper["title"], exam)
        if region:
            sets["region"] = region
    if sets:
        marks = ", ".join(f"{k} = ?" for k in sets)
        conn.execute(f"UPDATE papers SET {marks} WHERE id = ?", (*sets.values(), pid))
    # question types the splitter could not tell
    section_names = {r["ord"]: r["label"] for r in
                     conn.execute("SELECT ord, label FROM sections WHERE paper_id = ?", (pid,))}
    qtypes: dict[int, str] = {}
    for r in rows:
        qtype = r["qtype"] or "other"
        if qtype == "other":
            guessed = guess_qtype(r["text"] or "", r["nopt"], section_names.get(r["section_ord"]))
            if guessed != "other":
                conn.execute("UPDATE questions SET qtype = ? WHERE id = ?", (guessed, r["id"]))
                qtype = guessed
        qtypes[r["id"]] = qtype
    # difficulty estimate by position inside the section (a paper without sections is one section)
    groups: dict[int | None, list[sqlite3.Row]] = {}
    for r in rows:
        groups.setdefault(r["section_ord"], []).append(r)
    for members in groups.values():
        n = len(members)
        for i, r in enumerate(members):
            est = estimate_difficulty(i, n, qtypes[r["id"]])
            if r["difficulty_est"] != est:
                conn.execute("UPDATE questions SET difficulty_est = ? WHERE id = ?", (est, r["id"]))


def difficulty_of(difficulty_est: int | None, difficulty_set: int | None) -> tuple[int | None, bool]:
    """``(difficulty, difficulty_set)`` as ``QuestionSummary`` carries them: the user's value if there is one."""
    if difficulty_set:
        return int(difficulty_set), True
    return (int(difficulty_est) if difficulty_est else None), False
