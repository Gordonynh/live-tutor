// 「我的导学」 (WP13-9, docs/V13-ARCH.md §1.3, §7.2 `Atlas`; drawn after DeepTutor's learning/mastery page, TopicAtlas
// and TopicMapCard, rebuilt in our components): every active path as a card with its mastery ring, how many reviews
// are due and the engine's next step; one card to start a new path. Without a chat model the new card is greyed out
// with the reason.
import { useEffect, useState } from 'react';
import { learnHref } from '../agent/mode';
import { NEXT_LABELS, topicDisplayName } from '../agent/outline';
import { learnApi, LearnFailed, type TopicPayload } from './api';
import { Ring } from './Ring';

export interface AtlasProps {
  ready: boolean;
  onOpen: (href: string) => void;
  onNew: () => void;
}

export function Atlas({ ready, onOpen, onNew }: AtlasProps) {
  const [topics, setTopics] = useState<TopicPayload[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let dead = false;
    learnApi.topics().then(
      (t) => !dead && setTopics(t),
      (e: LearnFailed) => !dead && (setError(e.message), setTopics([])),
    );
    return () => {
      dead = true;
    };
  }, []);

  return (
    <div className="ln-page" data-testid="atlas">
      <h1 className="ln-h">我的导学</h1>
      <p className="ln-sub">挑一个考点，老师先和你定大纲，再一个知识点一个知识点地带你学，学会了才往下走；学过的到期了会提醒你复习。</p>
      {error && (
        <p className="cp-error" role="alert">
          {error}
        </p>
      )}
      <div className="ln-cards">
        <button type="button" className="ln-card ln-card-new" disabled={!ready} onClick={onNew} data-testid="new-path" title={ready ? '' : '需要在设置里配一个模型'}>
          <span className="ln-plus" aria-hidden="true">
            +
          </span>
          <strong>新建导学</strong>
          <span>{ready ? '从题库的考点树挑一个，或者写一句目标' : '需要在设置里配一个模型'}</span>
        </button>
        {topics === null && <p className="at-muted">加载中…</p>}
        {topics?.map((t) => {
          const total = t.map?.counts?.total ?? 0;
          const mastered = t.map?.counts?.mastered ?? 0;
          const due = t.map?.due_reviews ?? 0;
          const next = t.next?.knowledge_point_name ? `下一个：${t.next.knowledge_point_name}` : total ? (NEXT_LABELS[t.next?.action ?? ''] ?? '') : '还没有大纲';
          return (
            <div key={t.path_id} className="ln-card" data-testid="path-card" data-path={t.path_id}>
              <a
                className="ln-card-main"
                href={learnHref(t.path_id)}
                onClick={(e) => {
                  if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
                  e.preventDefault();
                  onOpen(learnHref(t.path_id));
                }}
              >
                <Ring value={total ? mastered / total : 0} label={`掌握 ${mastered} / ${total}`} />
                <span className="ln-card-text">
                  <strong>{topicDisplayName(t)}</strong>
                  <span>{total ? `已掌握 ${mastered} / ${total}` : ''}</span>
                  <span className="ln-card-next">{next}</span>
                </span>
              </a>
              {due > 0 && (
                <a
                  className="ln-due"
                  href={learnHref(t.path_id, { stage: 'review' })}
                  onClick={(e) => {
                    e.preventDefault();
                    onOpen(learnHref(t.path_id, { stage: 'review' }));
                  }}
                  data-testid="path-due"
                >
                  {due} 个到期复习
                </a>
              )}
            </div>
          );
        })}
      </div>
      {topics?.length === 0 && !error && <p className="at-muted ln-none">还没有导学路径。</p>}
    </div>
  );
}
