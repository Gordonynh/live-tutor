// The filter strip under the search bar (docs/V09-ARCH.md §7.2): 学科, 年份 (from – to), 卷别, 题型, 考点, 状态, 有图, 有
// 答案, the sort when there is a search, and the 按卷 | 按题 switch. v1.4 (WP14-4): 来源 (generated questions only, or
// none of them). Every control writes into the shared `FindState` (the
// URL). Under 760 px the strip is a bottom sheet behind a 「筛选」 button (the CSS does it; the markup is the same).
import { useState } from 'react';
import type { QType, QuestionPrep, QuestionSort, Subject, TopicNode } from '@lt/contracts';
import { PREP_TEXT, QTYPE_TEXT, SUBJECT_TEXT } from './api';
import { filterCount, type FindState } from './search';

export interface TopicOption {
  id: string;
  label: string;
}

/** The tree flattened for a `<select>`: children indented under their parent. */
export function topicOptions(roots: readonly TopicNode[] | null | undefined): TopicOption[] {
  const out: TopicOption[] = [];
  const walk = (n: TopicNode, depth: number): void => {
    out.push({ id: n.id, label: `${'　'.repeat(depth)}${n.name}${n.count ? `（${n.count}）` : ''}` });
    for (const c of n.children ?? []) walk(c, depth + 1);
  };
  for (const r of roots ?? []) walk(r, 0);
  return out;
}

const SORT_TEXT: Record<QuestionSort, string> = { relevance: '相关度', paper: '按卷与题号', recent: '最近导入' };

export interface FiltersProps {
  state: FindState;
  onChange: (next: FindState) => void;
  topics: readonly TopicNode[] | null;
  /** 卷别 values seen in the library */
  exams: readonly string[];
  /** 「按题」 is the shown view (a search or filter is set, or chosen) */
  questionView: boolean;
  onView: (byQuestion: boolean) => void;
}

const thisYear = new Date().getFullYear();

export function Filters({ state, onChange, topics, exams, questionView, onView }: FiltersProps) {
  const [sheet, setSheet] = useState(false);
  const n = filterCount(state);
  const set = (patch: Partial<FindState>): void => onChange({ ...state, ...patch });
  const years = (cur: number | null | undefined): number[] => {
    const ys = Array.from({ length: thisYear - 2009 }, (_, i) => thisYear - i);
    return cur && !ys.includes(cur) ? [cur, ...ys] : ys;
  };
  const opts = topicOptions(topics);
  const topicKnown = !state.topic || opts.some((o) => o.id === state.topic);
  const clear = (): void => onChange({ find: state.find, sort: state.sort ?? null, by: state.by ?? null });

  return (
    <div className="lib-filters" data-testid="filters" data-open={sheet ? '1' : '0'}>
      <div className="lib-filters-top">
        <button type="button" className="lc-secondary lib-filter-btn" aria-expanded={sheet} onClick={() => setSheet((o) => !o)} data-testid="filter-toggle">
          筛选{n ? `（${n}）` : ''}
        </button>
        <div className="lib-view-switch" role="group" aria-label="显示方式">
          <button type="button" aria-pressed={!questionView} onClick={() => onView(false)} data-testid="view-papers">
            按卷
          </button>
          <button type="button" aria-pressed={questionView} onClick={() => onView(true)} data-testid="view-questions">
            按题
          </button>
        </div>
      </div>
      <div className={`lib-filter-sheet${sheet ? ' open' : ''}`} role="group" aria-label="筛选">
        <label>
          学科
          <select value={state.subject ?? ''} onChange={(e) => set({ subject: (e.target.value || null) as Subject | null, topic: null })} data-testid="f-subject">
            <option value="">全部</option>
            {(Object.keys(SUBJECT_TEXT) as Subject[]).map((s) => (
              <option key={s} value={s}>
                {SUBJECT_TEXT[s]}
              </option>
            ))}
          </select>
        </label>
        <label>
          年份自
          <select value={state.year_from ?? ''} onChange={(e) => set({ year_from: e.target.value ? Number(e.target.value) : null })} data-testid="f-year-from">
            <option value="">不限</option>
            {years(state.year_from).map((y) => (
              <option key={y} value={y}>
                {y}
              </option>
            ))}
          </select>
        </label>
        <label>
          至
          <select value={state.year_to ?? ''} onChange={(e) => set({ year_to: e.target.value ? Number(e.target.value) : null })} data-testid="f-year-to">
            <option value="">不限</option>
            {years(state.year_to).map((y) => (
              <option key={y} value={y}>
                {y}
              </option>
            ))}
          </select>
        </label>
        <label>
          卷别
          <select value={state.exam ?? ''} onChange={(e) => set({ exam: e.target.value || null })} data-testid="f-exam">
            <option value="">全部</option>
            {[...new Set([...(state.exam ? [state.exam] : []), ...exams])].map((x) => (
              <option key={x} value={x}>
                {x}
              </option>
            ))}
          </select>
        </label>
        <label>
          题型
          <select value={state.qtype ?? ''} onChange={(e) => set({ qtype: (e.target.value || null) as QType | null })} data-testid="f-qtype">
            <option value="">全部</option>
            {(Object.keys(QTYPE_TEXT) as QType[]).map((t) => (
              <option key={t} value={t}>
                {QTYPE_TEXT[t]}
              </option>
            ))}
          </select>
        </label>
        <label>
          考点
          <select value={state.topic ?? ''} onChange={(e) => set({ topic: e.target.value || null })} data-testid="f-topic" disabled={!opts.length && !state.topic}>
            <option value="">{opts.length || state.topic ? '全部' : '没有考点树'}</option>
            {!topicKnown && <option value={state.topic!}>{state.topic}</option>}
            {opts.map((o) => (
              <option key={o.id} value={o.id}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          状态
          <select value={state.prep ?? ''} onChange={(e) => set({ prep: (e.target.value || null) as QuestionPrep | null })} data-testid="f-prep">
            <option value="">全部</option>
            {(['none', 'queued', 'running', 'ready', 'failed'] as QuestionPrep[]).map((p) => (
              <option key={p} value={p}>
                {PREP_TEXT[p]}
              </option>
            ))}
          </select>
        </label>
        <label>
          来源
          <select
            value={state.generated === true ? 'gen' : state.generated === false ? 'paper' : ''}
            onChange={(e) => set({ generated: e.target.value === 'gen' ? true : e.target.value === 'paper' ? false : null })}
            data-testid="f-source"
          >
            <option value="">全部</option>
            <option value="gen">生成的题</option>
            <option value="paper">不含生成的题</option>
          </select>
        </label>
        <label className="lib-check">
          <input type="checkbox" checked={!!state.has_figure} onChange={(e) => set({ has_figure: e.target.checked })} data-testid="f-figure" />
          有图
        </label>
        <label className="lib-check">
          <input type="checkbox" checked={!!state.answer_known} onChange={(e) => set({ answer_known: e.target.checked })} data-testid="f-answer" />
          有答案
        </label>
        {state.find.trim() && (
          <label>
            排序
            <select value={state.sort ?? 'relevance'} onChange={(e) => set({ sort: e.target.value === 'relevance' ? null : (e.target.value as QuestionSort) })} data-testid="f-sort">
              {(Object.keys(SORT_TEXT) as QuestionSort[]).map((s) => (
                <option key={s} value={s}>
                  {SORT_TEXT[s]}
                </option>
              ))}
            </select>
          </label>
        )}
        {n > 0 && (
          <button type="button" className="lib-link" onClick={clear} data-testid="f-clear">
            清除筛选
          </button>
        )}
        <button type="button" className="lc-primary lib-sheet-done" onClick={() => setSheet(false)}>
          完成
        </button>
      </div>
    </div>
  );
}
