// A new guided-learning path (WP13-9, docs/V13-ARCH.md §1.3, §4.7, §7.2 `NewPath`; drawn after DeepTutor's
// CreateTopicWizard, rebuilt in our components with two ways in and no uploads): pick a knowledge point from the
// library's topic tree (`POST /api/mastery/topics/from-library`: the learner's path for that topic, reused when there
// is one, and a conversation on it), or write one sentence of goal (`POST /api/mastery/topics`). Either way the path
// page opens in plan mode and the tutor drafts the outline with the student.
import { useEffect, useMemo, useState } from 'react';
import type { TopicNode } from '@lt/contracts';
import { learnHref } from '../agent/mode';
import { learnApi, LearnFailed, NO_MODEL_TEXT } from './api';

export interface NewPathProps {
  ready: boolean;
  /** a library topic to preselect (`/learn?topic=<id>`, 「带我学这个考点」) */
  topic: string | null;
  onOpen: (href: string) => void;
  onBack: () => void;
}

/** The node with this id and the names on the way to it. */
function findNode(roots: readonly TopicNode[], id: string): { node: TopicNode; trail: string[] } | null {
  for (const n of roots) {
    if (n.id === id) return { node: n, trail: [n.name] };
    const hit = findNode(n.children ?? [], id);
    if (hit) return { node: hit.node, trail: [n.name, ...hit.trail] };
  }
  return null;
}

/** Nodes whose name or alias contains `q`, with their parents (so the tree still reads), or everything for ''. */
function filterTree(roots: readonly TopicNode[], q: string): TopicNode[] {
  const needle = q.trim().toLowerCase();
  if (!needle) return [...roots];
  const walk = (n: TopicNode): TopicNode | null => {
    const self = n.name.toLowerCase().includes(needle) || (n.aliases ?? []).some((a) => a.toLowerCase().includes(needle));
    const kids = (n.children ?? []).map(walk).filter((c): c is TopicNode => !!c);
    return self ? n : kids.length ? { ...n, children: kids } : null;
  };
  return roots.map(walk).filter((n): n is TopicNode => !!n);
}

function Node({ node, depth, picked, open, onPick, onToggle }: { node: TopicNode; depth: number; picked: string | null; open: ReadonlySet<string>; onPick: (id: string) => void; onToggle: (id: string) => void }) {
  const kids = node.children ?? [];
  const expanded = open.has(node.id);
  return (
    <li className="ln-tnode" data-topic={node.id}>
      <div className={`ln-trow${picked === node.id ? ' on' : ''}`} style={{ paddingLeft: 8 + depth * 18 }}>
        {kids.length > 0 ? (
          <button type="button" className="ln-tog" aria-expanded={expanded} aria-label={expanded ? `收起「${node.name}」` : `展开「${node.name}」`} onClick={() => onToggle(node.id)}>
            {expanded ? '▾' : '▸'}
          </button>
        ) : (
          <span className="ln-tog" aria-hidden="true" />
        )}
        <button type="button" className="ln-tpick" role="radio" aria-checked={picked === node.id} onClick={() => onPick(node.id)} data-testid="topic-node">
          {node.name}
          {typeof node.count === 'number' && node.count > 0 && <span className="ln-tcount">{node.count} 题</span>}
        </button>
      </div>
      {kids.length > 0 && expanded && (
        <ul>
          {kids.map((k) => (
            <Node key={k.id} node={k} depth={depth + 1} picked={picked} open={open} onPick={onPick} onToggle={onToggle} />
          ))}
        </ul>
      )}
    </li>
  );
}

export function NewPath({ ready, topic, onOpen, onBack }: NewPathProps) {
  const [way, setWay] = useState<'topic' | 'goal'>('topic');
  const [roots, setRoots] = useState<TopicNode[] | null>(null);
  const [picked, setPicked] = useState<string | null>(topic);
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const [query, setQuery] = useState('');
  const [goal, setGoal] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let dead = false;
    learnApi.libraryTopics().then(
      (r) => {
        if (dead) return;
        setRoots(r);
        // the roots open; a preselected topic opens the way to it
        const ids = new Set(r.map((n) => n.id));
        const walk = (ns: readonly TopicNode[], trail: string[]): void => {
          for (const n of ns) {
            if (n.id === topic) trail.forEach((t) => ids.add(t));
            walk(n.children ?? [], [...trail, n.id]);
          }
        };
        if (topic) walk(r, []);
        setOpen(ids);
      },
      (e: LearnFailed) => !dead && (setRoots([]), setError(e.message)),
    );
    return () => {
      dead = true;
    };
  }, [topic]);

  const tree = useMemo(() => filterTree(roots ?? [], query), [roots, query]);
  const shownOpen = useMemo(() => {
    if (!query.trim()) return open;
    const all = new Set<string>();
    const walk = (ns: readonly TopicNode[]): void => ns.forEach((n) => (all.add(n.id), walk(n.children ?? [])));
    walk(tree);
    return all;
  }, [query, tree, open]);
  const pick = picked && roots ? findNode(roots, picked) : null;

  const start = async (): Promise<void> => {
    if (busy || !ready) return;
    setBusy(true);
    setError('');
    try {
      if (way === 'topic') {
        if (!picked) return;
        const r = await learnApi.fromLibrary(picked);
        onOpen(learnHref(r.topic.path_id, { session: r.session_id, stage: r.created || !r.topic.map?.counts?.total ? 'plan' : undefined }));
      } else {
        if (!goal.trim()) return;
        const t = await learnApi.create(goal.trim());
        onOpen(learnHref(t.path_id, { stage: 'plan' }));
      }
    } catch (e) {
      setError(e instanceof LearnFailed ? e.message : '没建成，再试一次。');
    } finally {
      setBusy(false);
    }
  };

  const can = ready && !busy && (way === 'topic' ? !!picked : !!goal.trim());
  return (
    <div className="ln-page" data-testid="new-path-page">
      <button type="button" className="ln-back" onClick={onBack}>
        ← 我的导学
      </button>
      <h1 className="ln-h">新建导学</h1>
      <div className="ln-ways" role="tablist" aria-label="怎么开始">
        <button type="button" role="tab" aria-selected={way === 'topic'} className={way === 'topic' ? 'on' : ''} onClick={() => setWay('topic')}>
          挑一个考点
        </button>
        <button type="button" role="tab" aria-selected={way === 'goal'} className={way === 'goal' ? 'on' : ''} onClick={() => setWay('goal')} data-testid="way-goal">
          写一句目标
        </button>
      </div>
      {way === 'topic' ? (
        <div className="ln-tree-box">
          <input className="sb-search" type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索考点，比如「二面角」" aria-label="搜索考点" />
          {roots === null && <p className="at-muted">加载中…</p>}
          {roots?.length === 0 && !error && <p className="at-muted">题库里还没有考点。可以换「写一句目标」开始。</p>}
          <ul className="ln-tree" role="radiogroup" aria-label="考点" data-testid="topic-tree">
            {tree.map((n) => (
              <Node key={n.id} node={n} depth={0} picked={picked} open={shownOpen} onPick={setPicked} onToggle={(id) => setOpen((s) => (s.has(id) ? new Set([...s].filter((x) => x !== id)) : new Set([...s, id])))} />
            ))}
          </ul>
          {pick && (
            <p className="ln-picked" data-testid="topic-picked">
              要学：{pick.trail.join(' › ')}
            </p>
          )}
        </div>
      ) : (
        <textarea className="ln-goal" value={goal} onChange={(e) => setGoal(e.target.value)} maxLength={2000} rows={3} placeholder="比如：月考前把空间向量求角弄熟" aria-label="学习目标" />
      )}
      {error && (
        <p className="cp-error" role="alert">
          {error}
        </p>
      )}
      <div className="lc-actions">
        <button type="button" className="lc-primary" disabled={!can} onClick={() => void start()} data-testid="start-path">
          {busy ? '正在建…' : '开始导学'}
        </button>
        {!ready && (
          <span className="at-muted" data-testid="learn-no-model">
            {NO_MODEL_TEXT}。
            <a className="settings-link" href="/settings">
              去模型设置
            </a>
          </span>
        )}
      </div>
    </div>
  );
}
