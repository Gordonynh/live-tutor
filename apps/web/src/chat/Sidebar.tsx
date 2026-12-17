// The session sidebar of the chat client (docs/handoff/CHAT.md): brand, 「新建」, search, the sessions grouped by day
// (pinned on top) with a status mark each, a per-item menu (rename, pin, delete with a confirmation) and the link to
// the model settings. On a narrow screen the same column is a drawer.
//
// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Sources: web/components/SessionList.tsx (day buckets with headings, inline rename that commits on Enter / blur and
// cancels on Escape, row actions that do not select the row), web/components/sessions/OrganizedSessionList.tsx (one
// open row menu at a time, closed by a click outside or Escape) and web/components/sessions/SessionActionsMenu.tsx
// (rename / pin-unpin / delete items; the menu closes before the delete confirmation opens). Changes: plain React and
// the app's CSS tokens (no Tailwind, lucide or i18next), a status mark per row, no archive / workspaces / threads.
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import type { ChatSession } from '@lt/contracts';
import { Logo } from '../Logo';
import { groupSessions } from './groups';

export interface SidebarProps {
  sessions: ChatSession[] | null;
  activeId: string | null;
  /** sessions that became ready while not open (their mark says 可以听了) */
  unread: ReadonlySet<string>;
  /** a problem being uploaded / sent right now (shown on top until its session exists) */
  sending: string | null;
  query: string;
  onQuery: (q: string) => void;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => void;
  onPin: (id: string, pinned: boolean) => void;
  onDelete: (id: string) => void;
  onCollapse: () => void;
  /** v0.9 (docs/V09-ARCH.md §7.1): the 「题库」 entry under 「新建」 */
  library?: LibraryEntry;
  /** v1.0 (docs/V10-ARCH.md §7.4): the learner switch under the brand (only drawn with a second learner) */
  learner?: ReactNode;
  /** v1.0 (§5.5): the 「我的学习」 entry at the bottom */
  me?: MeEntry;
}

export interface MeEntry {
  /** the view is shown */
  active: boolean;
  onOpen: () => void;
}

export interface LibraryEntry {
  /** the library view is shown (the entry is highlighted) */
  active: boolean;
  /** number of papers; null while unknown or without a library API */
  count: number | null;
  /** more papers than counted (shown as 「100+」) */
  more?: boolean;
  /** an import is running */
  busy?: boolean;
  onOpen: () => void;
}

export function StatusMark({ session, unread }: { session: ChatSession; unread: boolean }) {
  if (session.status === 'preparing')
    return (
      <span className="sb-mark prep" data-mark="preparing">
        <i className="spin" aria-hidden="true" />
        备课中
      </span>
    );
  if (session.status === 'failed' || session.status === 'missing')
    return (
      <span className="sb-mark bad" data-mark="failed">
        没讲成
      </span>
    );
  // v1.4 (WP14-4, docs/V14-ARCH.md §7.2): a practice session (a set of generated questions) says so
  if (session.status === 'practice')
    return (
      <span className="sb-mark practice" data-mark="practice">
        练习
      </span>
    );
  return unread ? (
    <span className="sb-mark ready" data-mark="ready">
      可以听了
    </span>
  ) : null;
}

export function Sidebar(props: SidebarProps) {
  const { sessions, activeId, unread, sending, query, onQuery, onSelect, onNew, onRename, onPin, onDelete, onCollapse, library, learner, me } = props;
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [confirm, setConfirm] = useState<ChatSession | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  // one open menu at a time; a click outside or Escape closes it
  useEffect(() => {
    if (!menuFor) return;
    const away = (e: Event): void => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setMenuFor(null);
    };
    const esc = (e: globalThis.KeyboardEvent): void => {
      if (e.key === 'Escape') setMenuFor(null);
    };
    document.addEventListener('pointerdown', away);
    document.addEventListener('keydown', esc);
    return () => {
      document.removeEventListener('pointerdown', away);
      document.removeEventListener('keydown', esc);
    };
  }, [menuFor]);

  const startEdit = (s: ChatSession): void => {
    setMenuFor(null);
    setEditing(s.id);
    setDraft(s.title);
  };
  const commit = (): void => {
    const id = editing;
    const title = draft.trim();
    setEditing(null);
    setDraft('');
    const old = sessions?.find((s) => s.id === id);
    if (id && title && old && title !== old.title) onRename(id, title);
  };
  const onEditKey = (e: KeyboardEvent<HTMLInputElement>): void => {
    if (e.key === 'Enter' && !e.nativeEvent.isComposing && e.keyCode !== 229) commit();
    if (e.key === 'Escape') {
      setEditing(null);
      setDraft('');
    }
  };

  const groups = sessions ? groupSessions(sessions) : [];
  return (
    <aside className="sb" aria-label="会话列表">
      <div className="sb-head">
        <a
          className="brand"
          href="/"
          onClick={(e) => {
            e.preventDefault();
            onNew();
          }}
        >
          <Logo size={22} />
          巧课利 <span className="brand-en">Chalkwise</span>
        </a>
        <button type="button" className="sb-icon" onClick={onCollapse} aria-label="收起侧栏" title="收起侧栏">
          <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
            <rect x="3.5" y="4.5" width="17" height="15" rx="3" fill="none" stroke="currentColor" strokeWidth="1.6" />
            <path d="M9.5 4.5v15" stroke="currentColor" strokeWidth="1.6" />
          </svg>
        </button>
      </div>
      {learner}
      <button type="button" className="sb-new" onClick={onNew} data-testid="new-session">
        <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
          <path d="M12 5v14M5 12h14" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </svg>
        新建
      </button>
      {library && (
        <a
          className={`sb-lib${library.active ? ' on' : ''}`}
          href="/library"
          aria-current={library.active ? 'page' : undefined}
          data-testid="library-entry"
          onClick={(e) => {
            e.preventDefault();
            library.onOpen();
          }}
        >
          <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
            <path d="M5 4.5h4v15H5zM10.5 4.5h4v15h-4zM16 5.2l3.6-.9 3 14.6-3.6.8z" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" transform="translate(-1 0)" />
          </svg>
          <span>题库</span>
          {library.busy && <i className="spin" aria-label="正在导入" />}
          {library.count !== null && library.count > 0 && (
            <span className="sb-lib-n" aria-label={`${library.count}${library.more ? ' 份以上' : ' 份'}试卷`}>
              {library.count}
              {library.more ? '+' : ''}
            </span>
          )}
        </a>
      )}
      {/* v1.3 (docs/V13-ARCH.md §1.3, WP13-9): 「导学」, the guided-learning page (its own page at /learn) */}
      <a className="sb-lib" href="/learn" data-testid="learn-entry">
        <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
          <path d="M4 18.5l5-6 4 3.5 7-9" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
          <circle cx="20" cy="7" r="1.6" fill="currentColor" />
        </svg>
        <span>导学</span>
      </a>
      <input className="sb-search" type="search" value={query} onChange={(e) => onQuery(e.target.value)} placeholder="搜索会话" aria-label="搜索会话" />

      <nav className="sb-list" data-testid="session-list">
        {sending && (
          <div className="sb-group">
            <ul>
              <li className="sb-item on sending">
                <span className="sb-title">{sending}</span>
                <span className="sb-mark prep">
                  <i className="spin" aria-hidden="true" />
                  上传中
                </span>
              </li>
            </ul>
          </div>
        )}
        {sessions === null && <p className="sb-empty">加载中…</p>}
        {sessions?.length === 0 && !sending && <p className="sb-empty">{query.trim() ? '没有找到' : '还没有会话'}</p>}
        {groups.map((g) => (
          <section key={g.key} className="sb-group" data-group={g.key}>
            <h3>{g.label}</h3>
            <ul>
              {g.items.map((s) => (
                <li key={s.id} className={`sb-item${s.id === activeId ? ' on' : ''}${menuFor === s.id ? ' menu-open' : ''}`} data-session={s.id} data-status={s.status}>
                  {editing === s.id ? (
                    <input className="sb-rename" value={draft} autoFocus maxLength={100} onChange={(e) => setDraft(e.target.value)} onBlur={commit} onKeyDown={onEditKey} aria-label="会话名称" />
                  ) : (
                    <button type="button" className="sb-open" onClick={() => onSelect(s.id)} title={s.title} aria-current={s.id === activeId ? 'page' : undefined}>
                      <span className="sb-title">
                        {s.pinned && (
                          <svg className="sb-pin" viewBox="0 0 24 24" width="12" height="12" aria-label="已置顶">
                            <path d="M14 3l7 7-3 1-3 3 1 5-2 1-4-5-5 5-1-1 5-5-5-4 1-2 5 1 3-3z" fill="currentColor" />
                          </svg>
                        )}
                        {s.title}
                      </span>
                      {s.match && <span className="sb-match">{s.match}</span>}
                      <StatusMark session={s} unread={unread.has(s.id)} />
                    </button>
                  )}
                  {editing !== s.id && (
                    <div className="sb-more" ref={menuFor === s.id ? menuRef : undefined}>
                      <button type="button" className="sb-icon" aria-label="更多操作" aria-haspopup="menu" aria-expanded={menuFor === s.id} onClick={() => setMenuFor((m) => (m === s.id ? null : s.id))} data-testid="session-menu">
                        <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
                          <circle cx="5" cy="12" r="1.7" fill="currentColor" />
                          <circle cx="12" cy="12" r="1.7" fill="currentColor" />
                          <circle cx="19" cy="12" r="1.7" fill="currentColor" />
                        </svg>
                      </button>
                      {menuFor === s.id && (
                        <div className="sb-menu" role="menu" aria-label="会话操作">
                          <button type="button" role="menuitem" onClick={() => startEdit(s)}>
                            重命名
                          </button>
                          <button
                            type="button"
                            role="menuitem"
                            onClick={() => {
                              setMenuFor(null);
                              onPin(s.id, !s.pinned);
                            }}
                          >
                            {s.pinned ? '取消置顶' : '置顶'}
                          </button>
                          <hr />
                          <button
                            type="button"
                            role="menuitem"
                            className="danger"
                            onClick={() => {
                              // close first: the confirmation must not sit on top of a menu still open behind it
                              setMenuFor(null);
                              setConfirm(s);
                            }}
                          >
                            删除
                          </button>
                        </div>
                      )}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </section>
        ))}
      </nav>

      <div className="sb-foot">
        {me && (
          <a
            className={`settings-link${me.active ? ' on' : ''}`}
            href="/me"
            aria-current={me.active ? 'page' : undefined}
            data-testid="me-entry"
            onClick={(e) => {
              e.preventDefault();
              me.onOpen();
            }}
          >
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
              <circle cx="12" cy="8.5" r="3.5" fill="none" stroke="currentColor" strokeWidth="1.7" />
              <path d="M5 20c1.2-3.6 3.8-5.5 7-5.5s5.8 1.9 7 5.5" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
            </svg>
            我的学习
          </a>
        )}
        <a className="settings-link" href="/settings">
          <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
            <circle cx="12" cy="12" r="3" fill="none" stroke="currentColor" strokeWidth="1.7" />
            <path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
          </svg>
          模型设置
        </a>
      </div>

      {confirm && (
        <ConfirmDelete
          title={confirm.title}
          onCancel={() => setConfirm(null)}
          onConfirm={() => {
            onDelete(confirm.id);
            setConfirm(null);
          }}
        />
      )}
    </aside>
  );
}

function ConfirmDelete({ title, onCancel, onConfirm }: { title: string; onCancel: () => void; onConfirm: () => void }) {
  const cancel = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    cancel.current?.focus();
    const esc = (e: globalThis.KeyboardEvent): void => {
      if (e.key === 'Escape') onCancel();
    };
    document.addEventListener('keydown', esc);
    return () => document.removeEventListener('keydown', esc);
  }, [onCancel]);
  return (
    <div className="modal-scrim" onPointerDown={(e) => e.target === e.currentTarget && onCancel()}>
      <div className="modal" role="alertdialog" aria-modal="true" aria-labelledby="confirm-del-h" aria-describedby="confirm-del-p">
        <h2 id="confirm-del-h">删除这个会话？</h2>
        <p id="confirm-del-p">
          「{title}」和里面的对话会一起删除，不能恢复。
        </p>
        <div className="modal-actions">
          <button type="button" ref={cancel} onClick={onCancel}>
            取消
          </button>
          <button type="button" className="danger" onClick={onConfirm}>
            删除
          </button>
        </div>
      </div>
    </div>
  );
}
