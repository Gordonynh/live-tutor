// The details drawer of one question (docs/V09-ARCH.md §7.3): the whole text, its topics (add / remove), difficulty
// (the estimate, or the teacher's own value), the same questions (they share one lesson) and the similar ones (with what
// differs), and the printed answer behind a fold. Edits go to `PATCH /questions/{id}`; the rows of the page are told
// what changed so they update at once.
import { useEffect, useRef, useState } from 'react';
import type { QuestionDetail, QuestionPatch, QuestionSummary, SimilarQuestion, TopicNode } from '@lt/contracts';
import { AnswerCheckMark, PrepBadge } from './QuestionRow';
import { QTYPE_TEXT, errorText, libraryApi } from './api';
import { topicOptions } from './Filters';

const DIFFICULTY = [
  { n: 1, text: '易' },
  { n: 2, text: '中' },
  { n: 3, text: '难' },
];

const SOURCE_TEXT = { rule: '规则', card: '题目卡', model: '模型', user: '手动' } as const;

export interface QuestionDrawerProps {
  id: number;
  onClose: () => void;
  /** open a question (this one, or a same / similar one) in the lesson panel */
  onOpenQuestion: (id: number) => void;
  /** a field of the question's row changed (topics, difficulty) */
  onChanged: (id: number, patch: Partial<QuestionSummary>) => void;
  /** the topic tree, if the page has it; the drawer asks for it otherwise */
  topics?: readonly TopicNode[] | null;
}

function SimilarList({ title, items, onOpen, testid }: { title: string; items: SimilarQuestion[]; onOpen: (id: number) => void; testid: string }) {
  if (!items.length) return null;
  return (
    <section className="qd-sec" data-testid={testid}>
      <h3>{title}</h3>
      <ul className="qd-sim">
        {items.map((s) => (
          <li key={s.id}>
            <button type="button" className="qd-sim-row" onClick={() => onOpen(s.id)} data-testid="similar-row" data-question={s.id}>
              <span className="qd-sim-head">
                <strong>
                  {s.paper_title} · 第 {s.label} 题
                </strong>
                <PrepBadge prep={s.prep} />
                {s.kind === 'near' && <span className="q-tag soft">{Math.round(s.score * 100)}% 相似</span>}
              </span>
              <span className="qd-sim-ex">{s.excerpt}</span>
              {!!s.diff?.length && (
                <span className="qd-diff">
                  不同：{s.diff.join('；')}
                </span>
              )}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function QuestionDrawer({ id, onClose, onOpenQuestion, onChanged, topics: given }: QuestionDrawerProps) {
  const [d, setD] = useState<QuestionDetail | null>(null);
  const [same, setSame] = useState<SimilarQuestion[]>([]);
  const [near, setNear] = useState<SimilarQuestion[]>([]);
  const [simRemark, setSimRemark] = useState('');
  const [tree, setTree] = useState<readonly TopicNode[] | null>(given ?? null);
  const [pick, setPick] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<{ text: string; source: string } | 'none' | null>(null);
  const [showAnswer, setShowAnswer] = useState(false);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let dead = false;
    setD(null);
    setSame([]);
    setNear([]);
    setSimRemark('');
    setAnswer(null);
    setShowAnswer(false);
    setError('');
    libraryApi
      .question(id)
      .then(async (q) => {
        if (dead) return;
        setD(q);
        if (q.same || q.near) {
          setSame(q.same ?? []);
          setNear(q.near ?? []);
          return;
        }
        try {
          const s = await libraryApi.similar(id);
          if (!dead) {
            setSame(s.same);
            setNear(s.near);
          }
        } catch {
          if (!dead) setSimRemark('相似题还没有算出来。');
        }
      })
      .catch((e) => !dead && setError(errorText(e)));
    return () => {
      dead = true;
    };
  }, [id]);

  useEffect(() => {
    if (given) return setTree(given);
    let dead = false;
    libraryApi
      .topics()
      .then((t) => !dead && setTree(t))
      .catch(() => !dead && setTree(null));
    return () => {
      dead = true;
    };
  }, [given]);

  useEffect(() => closeRef.current?.focus(), [id]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const patch = async (body: QuestionPatch): Promise<void> => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const nd = await libraryApi.patchQuestion(id, body);
      setD((cur) => ({ ...(cur ?? nd), ...nd, same: nd.same ?? cur?.same, near: nd.near ?? cur?.near }));
      onChanged(id, { topics: nd.topics ?? [], difficulty: nd.difficulty ?? null, difficulty_set: nd.difficulty_set ?? null, qtype: nd.qtype });
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const toggleAnswer = async (): Promise<void> => {
    if (showAnswer) return setShowAnswer(false);
    setShowAnswer(true);
    if (answer) return;
    try {
      const a = (await libraryApi.answer(id)).answer;
      setAnswer(a ? { text: a.text, source: a.source } : 'none');
    } catch (e) {
      setShowAnswer(false);
      setError(errorText(e));
    }
  };

  const have = new Set((d?.topics ?? []).map((t) => t.id));
  const options = topicOptions(tree).filter((o) => !have.has(o.id));

  return (
    <aside className="lib-drawer" role="dialog" aria-label="题目详情" data-testid="question-drawer" data-question={id}>
      <header className="qd-head">
        <h2>{d ? `${d.paper_title} · 第 ${d.label} 题` : '题目详情'}</h2>
        <button type="button" className="panel-close" ref={closeRef} onClick={onClose} aria-label="关闭详情" data-testid="drawer-close">
          <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
            <path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" fill="none" />
          </svg>
        </button>
      </header>
      <div className="qd-body">
        {error && (
          <p className="lib-error" role="alert">
            {error}
          </p>
        )}
        {!d && !error && (
          <p className="lib-remark" role="status">
            <i className="spin" aria-hidden="true" /> 加载中…
          </p>
        )}
        {d && (
          <>
            <div className="qd-meta">
              <span className="q-tag">{QTYPE_TEXT[d.qtype]}</span>
              {d.score != null && <span className="q-tag soft">{d.score} 分</span>}
              <PrepBadge prep={d.prep} reason={d.prep_reason} />
              <button type="button" className="lc-secondary qd-open" onClick={() => onOpenQuestion(d.id)} data-testid="drawer-open">
                打开这道题
              </button>
            </div>
            <p className="qd-text" data-testid="drawer-text">
              {d.text || d.excerpt}
            </p>

            <section className="qd-sec" data-testid="drawer-topics">
              <h3>考点</h3>
              <div className="qd-tags">
                {(d.topics ?? []).map((t) => (
                  <span key={t.id} className="q-tag topic" data-testid="topic-tag" data-topic={t.id} title={`来源：${SOURCE_TEXT[t.source]}`}>
                    {t.name}
                    <button type="button" aria-label={`去掉考点 ${t.name}`} disabled={busy} onClick={() => void patch({ tags_remove: [t.id] })} data-testid="topic-remove">
                      ×
                    </button>
                  </span>
                ))}
                {!d.topics?.length && <span className="lib-remark">还没有考点。</span>}
              </div>
              <div className="qd-add">
                <select value={pick} onChange={(e) => setPick(e.target.value)} aria-label="加一个考点" disabled={!options.length} data-testid="topic-pick">
                  <option value="">{options.length ? '加一个考点…' : tree ? '没有可加的考点' : '没有考点树'}</option>
                  {options.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.label}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="lc-secondary"
                  disabled={!pick || busy}
                  onClick={() => {
                    const t = pick;
                    setPick('');
                    void patch({ tags_add: [t] });
                  }}
                  data-testid="topic-add"
                >
                  加入
                </button>
              </div>
            </section>

            <section className="qd-sec" data-testid="drawer-difficulty">
              <h3>难度</h3>
              <div className="qd-diff-row" role="group" aria-label="难度">
                {DIFFICULTY.map((x) => (
                  <button key={x.n} type="button" className="lc-secondary" aria-pressed={d.difficulty === x.n && !!d.difficulty_set} disabled={busy} onClick={() => void patch({ difficulty: x.n })} data-testid={`diff-${x.n}`}>
                    {x.text}
                  </button>
                ))}
                {d.difficulty_set ? (
                  <button type="button" className="lib-link" disabled={busy} onClick={() => void patch({ difficulty: null })} data-testid="diff-clear">
                    用估计值
                  </button>
                ) : null}
              </div>
              <p className="lib-remark" data-testid="diff-text">
                {d.difficulty ? `${DIFFICULTY[d.difficulty - 1]?.text ?? ''}${d.difficulty_set ? '（手动设的）' : '（估计）'}` : '还没有估计'}
              </p>
            </section>

            <SimilarList title="同题（共用一节课）" items={same} onOpen={onOpenQuestion} testid="drawer-same" />
            <SimilarList title="相似题" items={near} onOpen={onOpenQuestion} testid="drawer-near" />
            {!same.length && !near.length && simRemark && <p className="lib-remark">{simRemark}</p>}
            {!same.length && !near.length && !simRemark && d.same && <p className="lib-remark">没有找到相同或相似的题。</p>}

            {d.answer_known && (
              <section className="qd-sec" data-testid="drawer-answer">
                <button type="button" className="lib-link" aria-expanded={showAnswer} onClick={() => void toggleAnswer()} data-testid="answer-toggle">
                  {showAnswer ? '收起卷面答案' : '显示卷面答案'}
                </button>{' '}
                <AnswerCheckMark check={d.answer_check} />
                {showAnswer && (
                  <p className="qd-text" data-testid="answer-text">
                    {answer === null ? '加载中…' : answer === 'none' ? '没有读到卷面答案。' : answer.text}
                    <span className="lib-remark"> 卷面答案也可能印错，只供对照。</span>
                  </p>
                )}
              </section>
            )}
          </>
        )}
      </div>
    </aside>
  );
}
