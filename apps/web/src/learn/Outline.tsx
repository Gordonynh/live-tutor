// The outline beside a guided-learning conversation (WP13-9, docs/V13-ARCH.md §1.2, §7.2 `Outline`; drawn after
// DeepTutor's ModuleOutline / StudyOutline, rebuilt in our components): the modules in order, each knowledge point
// with its status colour (没学 / 在学 / 已掌握), its mastery and its next review; the engine's next step marked. A point
// that became mastered since the last read flashes once (CSS). In plan mode modules and points can be moved up and down
// (the map edit keeps ids, so progress stays with its point); in review mode only what is due is listed.
import type { MasteryStage } from '@lt/contracts';
import { STATUS_TEXT, draftIssues, ISSUE_TEXT, formatRelative, knowledgeTypeLabel, modulesOf, moveModule, movePoint, percent, type ModuleInput, type Outline as OutlineData } from '../agent/outline';
import { Ring } from './Ring';

export interface OutlineProps {
  outline: OutlineData;
  stage: MasteryStage;
  /** knowledge points that just became mastered */
  fresh?: ReadonlySet<string>;
  /** the knowledge point open in the detail panel */
  openId?: string | null;
  onOpen: (kpId: string) => void;
  /** plan mode: a reordered outline to save (`PUT …/map`); absent = no moving */
  onReorder?: (modules: ModuleInput[]) => void;
  /** the outline cannot be changed now (a turn runs) */
  busy?: boolean;
}

export function Outline({ outline, stage, fresh, openId, onOpen, onReorder, busy }: OutlineProps) {
  const modules = [...outline.modules].sort((a, b) => a.order - b.order);
  const nextId = outline.next?.knowledge_point_id ?? null;
  const canMove = stage === 'plan' && !!onReorder && !busy;
  const body = canMove ? modulesOf(outline) : [];
  const save = (next: ModuleInput[]): void => {
    if (onReorder && draftIssues(next).length === 0) onReorder(next);
  };
  const issues = canMove ? draftIssues(body) : [];

  if (modules.length === 0)
    return (
      <p className="ln-empty" data-testid="outline-empty">
        {stage === 'review' ? '现在没有到期要复习的知识点。' : '还没有大纲。在规划模式里和老师说说想怎么学，老师会排出来。'}
      </p>
    );

  return (
    <ol className="ln-outline" data-testid="outline" data-stage={stage}>
      {modules.map((m, mi) => (
        <li key={m.id} className="ln-module" data-module={m.id}>
          <div className="ln-module-head">
            <Ring value={m.total ? m.mastered / m.total : 0} size={26} showLabel={false} label={`掌握 ${m.mastered} / ${m.total}`} />
            <div className="ln-module-name">
              <strong>{m.name}</strong>
              {m.objective && <span>{m.objective}</span>}
            </div>
            <span className="ln-module-n">
              {m.mastered}/{m.total}
            </span>
            {canMove && (
              <span className="ln-move">
                <button type="button" aria-label={`上移单元「${m.name}」`} disabled={mi === 0} onClick={() => save(moveModule(body, mi, mi - 1))}>
                  ↑
                </button>
                <button type="button" aria-label={`下移单元「${m.name}」`} disabled={mi === modules.length - 1} onClick={() => save(moveModule(body, mi, mi + 1))}>
                  ↓
                </button>
              </span>
            )}
          </div>
          <ul className="ln-points">
            {m.cards.map((c, ci) => (
              <li key={c.id} className={`ln-point${fresh?.has(c.id) ? ' fresh' : ''}${openId === c.id ? ' open' : ''}`} data-testid="outline-point" data-kp={c.id} data-status={c.status} data-next={c.id === nextId ? '1' : undefined}>
                <button type="button" className="ln-point-open" onClick={() => onOpen(c.id)} aria-label={`${c.name}，${STATUS_TEXT[c.status]}，掌握 ${percent(c.mastery_level)}%`}>
                  <span className="ln-dot" aria-hidden="true" />
                  <span className="ln-point-name">{c.name}</span>
                  <span className="ln-point-type">{knowledgeTypeLabel(c.type)}</span>
                  <span className="ln-point-status">{STATUS_TEXT[c.status]}</span>
                  {c.id === nextId && stage !== 'plan' && <span className="ln-next-tag">下一个</span>}
                  {typeof c.next_review_at === 'number' && c.status === 'mastered' && <span className="ln-point-due">复习 {formatRelative(c.next_review_at)}</span>}
                </button>
                {canMove && (
                  <span className="ln-move">
                    <button type="button" aria-label={`上移「${c.name}」`} disabled={ci === 0} onClick={() => save(movePoint(body, mi, ci, ci - 1))}>
                      ↑
                    </button>
                    <button type="button" aria-label={`下移「${c.name}」`} disabled={ci === m.cards.length - 1} onClick={() => save(movePoint(body, mi, ci, ci + 1))}>
                      ↓
                    </button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        </li>
      ))}
      {issues.length > 0 && <li className="ln-issue">{ISSUE_TEXT[issues[0]!.code]}</li>}
    </ol>
  );
}
