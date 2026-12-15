// 「我的学习」 (`/me`, docs/V10-ARCH.md §4.5, §5.5): a view of the chat shell like the library, with the tabs
// 「概况」「考点」「记忆」「记录」「设置」 (`?tab=topics|memory|evidence|settings`). Everything here works without a model
// (§0 item 3): the only model-backed control, 「现在整理」, is disabled with its reason.
import { useEffect, useState, type ReactNode } from 'react';
import type { LearnerOverview, TopicStat } from '@lt/contracts';
import { STATE_TEXT, basisText, dueText, errorText, learnersApi, timeText } from './api';
import { EvidenceTab, type EvidenceFilter } from './EvidenceTab';
import type { UseLearners } from './LearnerSwitch';
import { MemoryTab } from './MemoryTab';
import { SettingsTab } from './SettingsTab';
import { TopicsTab } from './TopicsTab';
import './learner.css';

export type MeTab = 'overview' | 'topics' | 'memory' | 'evidence' | 'settings';
export const TABS: [MeTab, string][] = [
  ['overview', '概况'],
  ['topics', '考点'],
  ['memory', '记忆'],
  ['evidence', '记录'],
  ['settings', '设置'],
];

export const isMePath = (path: string): boolean => path.replace(/\/$/, '') === '/me';

export function readTab(search: string = typeof location === 'undefined' ? '' : location.search): MeTab {
  const t = new URLSearchParams(search).get('tab');
  return TABS.some(([k]) => k === t) ? (t as MeTab) : 'overview';
}

/** `/me?tab=…`, keeping the page parameters (voice=local, mic=0, …) and dropping the chat's and library's. */
export function meUrl(tab: MeTab, search: string = typeof location === 'undefined' ? '' : location.search): string {
  const p = new URLSearchParams(search);
  for (const k of ['s', 'lesson', 'q', 'tab']) p.delete(k);
  if (tab !== 'overview') p.set('tab', tab);
  const q = p.toString();
  return q ? `/me?${q}` : '/me';
}

export function MeView({ learners, headStart }: { learners: UseLearners; headStart?: ReactNode }) {
  const [tab, setTab] = useState<MeTab>(() => readTab());
  const [filter, setFilter] = useState<EvidenceFilter>({});
  /** bumped when evidence is deleted: the overview and topics load again */
  const [gen, setGen] = useState(0);
  useEffect(() => {
    const onPop = (): void => setTab(readTab());
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);
  const go = (t: MeTab): void => {
    const url = meUrl(t);
    if (url !== location.pathname + location.search) history.pushState(null, '', url);
    setTab(t);
  };
  const { current, list } = learners;

  let body: ReactNode;
  if (!current || !list) {
    body = learners.available ? <p className="lib-remark">加载中…</p> : <p className="lr-empty">讲题服务还没有学习记录功能（/api/learners 没有回应）。更新并重启 tutor 以后再来。</p>;
  } else if (tab === 'overview') body = <OverviewTab key={`${current.id}.${gen}`} learner={current.id} onTopics={() => go('topics')} />;
  else if (tab === 'topics')
    body = (
      <TopicsTab
        key={`${current.id}.${gen}`}
        learner={current.id}
        onEvidence={(t: TopicStat) => {
          setFilter({ topic: { id: t.topic_id, name: t.name } });
          go('evidence');
        }}
      />
    );
  else if (tab === 'memory') body = <MemoryTab key={current.id} learner={current.id} />;
  else if (tab === 'evidence') body = <EvidenceTab key={current.id} learner={current.id} filter={filter} onFilter={setFilter} onChanged={() => setGen((g) => g + 1)} />;
  else body = <SettingsTab learner={current} list={list} onUpdate={learners.update} onReload={learners.reload} onSwitch={learners.switchTo} />;

  return (
    <section className="lib-col lr-me" aria-label="我的学习">
      <header className="tc-head lib-head">
        {headStart}
        <h1 className="tc-title lib-title">
          我的学习
          {current && list && list.length > 1 && <span className="lr-muted"> · {current.name}</span>}
        </h1>
      </header>
      <nav className="lr-tabs" role="tablist" aria-label="我的学习">
        {TABS.map(([k, text]) => (
          <button key={k} type="button" role="tab" aria-selected={tab === k} className={tab === k ? 'on' : undefined} onClick={() => go(k)} data-tab={k}>
            {text}
          </button>
        ))}
      </nav>
      <div className="tc-scroll lr-scroll">
        {current?.settings?.paused && tab !== 'settings' && <PausedBar onSettings={() => go('settings')} />}
        {body}
      </div>
    </section>
  );
}

/** 「暂停记录」 is on (§3.3): a bar at the top of the page. */
export function PausedBar({ onSettings }: { onSettings: () => void }) {
  return (
    <div className="lr-paused" role="status" data-testid="paused-bar">
      已暂停记录：现在学的内容不会记下来。
      <button type="button" className="lib-link" onClick={onSettings}>
        去设置
      </button>
    </div>
  );
}

function OverviewTab({ learner, onTopics }: { learner: string; onTopics: () => void }) {
  const [o, setO] = useState<LearnerOverview | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let dead = false;
    learnersApi
      .overview(learner)
      .then((r) => !dead && setO(r))
      .catch((e) => {
        if (dead) return;
        setO({});
        setError(errorText(e));
      });
    return () => {
      dead = true;
    };
  }, [learner]);
  if (!o) return <p className="lib-remark">加载中…</p>;
  const c = o.counts ?? {};
  const weak = o.weak ?? [];
  const due = o.due ?? [];
  return (
    <div className="lr-tab" data-testid="tab-overview">
      {error && <p className="lib-error">{error}</p>}
      <div className="lr-counts">
        <Count n={c.questions ?? 0} text="学过的题" />
        <Count n={c.lessons ?? 0} text="听过的课" />
        <Count n={c.graded ?? 0} text="检查题与自评" />
        <Count n={c.entries ?? 0} text="记忆条目" />
      </div>
      {!(c.evidence ?? 0) && <p className="lr-empty">还没有记录。听一节课、答检查题、课末自评以后，这里会显示哪些考点薄弱、哪些该复习。</p>}
      <TopicList title="薄弱" items={weak} onMore={onTopics} />
      <TopicList title="该复习" items={due} onMore={onTopics} />
      {(o.recent ?? []).length > 0 && (
        <section className="lr-section">
          <h3>最近学的</h3>
          <ul className="lr-list">
            {(o.recent ?? []).slice(0, 5).map((r, i) => (
              <li key={i} className="lr-ev">
                <span className="lr-ev-time">{timeText(r.ts)}</span>
                <span className="lr-ev-text">
                  {r.question_id != null ? `题 #${r.question_id}` : '一节课'}
                  {r.finished ? '，听完了' : '，没听完'}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function Count({ n, text }: { n: number; text: string }) {
  return (
    <div className="lr-count">
      <b>{n}</b>
      <span>{text}</span>
    </div>
  );
}

function TopicList({ title, items, onMore }: { title: string; items: TopicStat[]; onMore: () => void }) {
  if (!items.length) return null;
  return (
    <section className="lr-section">
      <h3>
        {title}
        <button type="button" className="lib-link" onClick={onMore}>
          全部考点
        </button>
      </h3>
      <ul className="lr-list">
        {items.slice(0, 5).map((t) => (
          <li key={t.topic_id} className="lr-ev">
            <span className="lr-ev-text">
              {t.name}
              <small className="lr-why">
                {STATE_TEXT[t.state]} · {basisText(t.graded)}
                {t.due_at != null ? ` · 复习 ${dueText(t.due_at)}` : ''}
              </small>
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
