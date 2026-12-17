// The scheme rail (v0.5, docs/V05-ARCH.md §8): top left of the lesson page, the lesson's core question
// (`Lesson.aim`) and its stanzas with their one-sentence briefs (`Stanza.brief`). The stanza being
// played is highlighted, earlier ones are ticked, and every stanza is a button that jumps there.
// Progress is not a message of its own: it is the stanza of the playing position (glossary §1).
//
// v1.0 fix (docs/V10-ARCH.md §5.3): when every topic of the lesson's question is mastered by the learner (`mastered`,
// from `GET /api/learners/{id}/lesson-mastery`), the recap stanzas get a quiet 「已掌握，可跳过」. Nothing is skipped and
// the stanza still plays when clicked; without learner data there is no marker.
//
// Only model-written lessons carry a scheme (v0.5 writes one for every model-written lesson, both
// tiers); the replayed hand-written lessons have neither `aim` nor briefs and keep the header buttons only.
import { useEffect, useRef } from 'react';
import type { Lesson } from '@lt/contracts';

/** The lesson has something for the rail to show. */
export function hasScheme(lesson: Lesson | null): boolean {
  return !!lesson && lesson.stanzas.length > 0 && (!!lesson.aim || lesson.stanzas.some((s) => !!s.brief));
}

export type PartState = 'done' | 'on' | 'todo';

// The scheme kinds read off a stanza's title, in the order the tutor reads them (`tutor/learner/evidence.py`
// `stanza_kinds`): the first group with a word in the title decides, `b0` is the reading.
const KIND_WORDS: [string, string[]][] = [
  ['read', ['读题', '审题']],
  ['idea', ['思路', '分析']],
  ['verify', ['检验', '验证']],
  ['recap', ['小结', '总结', '回顾']],
];

/** Ids of the lesson's recap stanzas (小结 / 总结 / 回顾), the ones §5.3 marks when the topics are mastered. */
export function recapStanzas(lesson: Lesson): Set<string> {
  const out = new Set<string>();
  for (const s of lesson.stanzas) {
    if (s.id === 'b0') continue;
    const kind = KIND_WORDS.find(([, words]) => words.some((w) => (s.title ?? '').includes(w)))?.[0];
    if (kind === 'recap') out.add(s.id);
  }
  return out;
}

/**
 * Each stanza's state for the playing stanza `current` (null: before the first one). After the last
 * sentence (`ended`) every stanza is done. A stanza id that is not in the lesson leaves all upcoming.
 */
export function partStates(lesson: Lesson, current: string | null, ended: boolean): PartState[] {
  if (ended) return lesson.stanzas.map(() => 'done');
  const at = current ? lesson.stanzas.findIndex((s) => s.id === current) : -1;
  return lesson.stanzas.map((_, i) => (at < 0 ? 'todo' : i < at ? 'done' : i === at ? 'on' : 'todo'));
}

const CSS = `
.scheme-rail { flex: none; max-height: 30vh; display: flex; flex-direction: column; padding: 12px 14px 10px; min-height: 0; }
.scheme-rail .head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; margin: 0 0 4px; font-size: 12px; color: var(--muted); }
.scheme-rail .aim { margin: 0 0 8px; font-weight: 600; font-size: 15px; line-height: 1.45; color: var(--ink); }
.scheme-rail ol { list-style: none; margin: 0; padding: 0; overflow-y: auto; min-height: 0; scrollbar-width: thin; }
.scheme-rail li { position: relative; }
/* the line between two dots takes the colour of progress when the next part has been reached */
.scheme-rail li:not(:last-child)::before { content: ''; position: absolute; left: 13px; top: 24px; bottom: -4px; width: 1px; background: var(--line); }
.scheme-rail li.reached:not(:last-child)::before { background: var(--accent); }
.scheme-rail button { display: grid; grid-template-columns: 18px minmax(0, 1fr); column-gap: 10px; width: 100%; text-align: left; border: 0; background: transparent; padding: 5px 6px 5px 5px; border-radius: 10px; color: var(--muted); }
.scheme-rail button:hover { background: rgba(31, 42, 68, 0.05); }
.scheme-rail .dot { grid-row: 1 / span 2; justify-self: center; margin-top: 3px; width: 10px; height: 10px; border-radius: 50%; border: 1.5px solid #c9c3b5; background: var(--card); box-sizing: border-box; }
.scheme-rail .on .dot { background: var(--accent); border-color: var(--accent); box-shadow: 0 0 0 4px var(--accent-soft); }
.scheme-rail .done .dot { width: 16px; height: 16px; margin-top: 0; border: 0; background: var(--accent); display: grid; place-items: center; }
.scheme-rail .done .dot svg { display: block; }
.scheme-rail .title { font-size: 14px; line-height: 1.4; }
.scheme-rail .on .title { color: var(--ink); font-weight: 600; }
.scheme-rail .done .title { color: #9aa1b0; }
/* a brief takes at most two lines on the playing part, one line elsewhere */
.scheme-rail .brief { grid-column: 2; font-size: 12.5px; line-height: 1.45; color: var(--muted); display: -webkit-box; -webkit-line-clamp: 1; -webkit-box-orient: vertical; overflow: hidden; }
.scheme-rail .on .brief { -webkit-line-clamp: 2; }
.scheme-rail .done .brief { color: #a7adba; }
.scheme-rail .on .brief { color: var(--ink); opacity: 0.8; }
/* v1.0 §5.3: quiet, after the title; the stanza still plays */
.scheme-rail .mastered { margin-left: 6px; padding: 0 6px; border-radius: 8px; font-size: 11.5px; font-weight: 400; color: var(--muted); background: rgba(31, 42, 68, 0.05); white-space: nowrap; }
`;

const TICK = (
  <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
    <path d="M4.5 8.3l2.3 2.3 4.7-5" fill="none" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

const STATE_TEXT: Record<PartState, string> = { done: '已讲过', on: '正在讲', todo: '还没讲' };

export function SchemeRail({
  lesson,
  current,
  ended,
  onJump,
  mastered = false,
}: {
  lesson: Lesson;
  current: string | null;
  ended: boolean;
  onJump: (stanzaId: string) => void;
  /** every topic of the lesson's question is mastered: mark the recap stanzas */
  mastered?: boolean;
}) {
  const listRef = useRef<HTMLOListElement>(null);
  const states = partStates(lesson, current, ended);
  const skippable = mastered ? recapStanzas(lesson) : null;
  const at = states.indexOf('on');
  const n = lesson.stanzas.length;

  // keep the playing part in view when the list scrolls
  useEffect(() => {
    const list = listRef.current;
    const on = list?.querySelector<HTMLElement>('li.on');
    if (!list || !on) return;
    const [top, bottom] = [on.offsetTop - list.offsetTop, on.offsetTop - list.offsetTop + on.offsetHeight];
    if (top < list.scrollTop) list.scrollTop = Math.max(0, top - 4);
    else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight + 4;
  }, [at]);

  return (
    <nav className="card scheme-rail" aria-label="这节课的几段" data-testid="scheme-rail">
      <style href="lt-scheme-rail" precedence="default">
        {CSS}
      </style>
      <p className="head">
        <span>这节课要解决</span>
        <span data-testid="scheme-progress">{ended ? `共 ${n} 段 · 讲完了` : at >= 0 ? `第 ${at + 1} / 共 ${n} 段` : `共 ${n} 段`}</span>
      </p>
      {lesson.aim && (
        <p className="aim" data-testid="scheme-aim">
          {lesson.aim}
        </p>
      )}
      <ol ref={listRef}>
        {lesson.stanzas.map((s, i) => {
          const st = states[i]!;
          const reached = states[i + 1] !== undefined && states[i + 1] !== 'todo';
          const skip = !!skippable?.has(s.id);
          return (
            <li key={s.id} className={`${st}${reached ? ' reached' : ''}`} data-stanza={s.id} data-state={st}>
              <button
                className={st}
                onClick={() => onJump(s.id)}
                aria-current={st === 'on' ? 'step' : undefined}
                title={`${STATE_TEXT[st]}${skip ? ' · 这节课的考点你已掌握，这一段可以跳过' : ''} · 点一下跳到这一段`}
              >
                <span className="dot">{st === 'done' && TICK}</span>
                <span className="title">
                  {s.title}
                  {skip && (
                    <span className="mastered" data-testid="scheme-mastered">
                      已掌握，可跳过
                    </span>
                  )}
                </span>
                {s.brief && <span className="brief">{s.brief}</span>}
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
