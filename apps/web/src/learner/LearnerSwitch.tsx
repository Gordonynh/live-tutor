// The page's learners (docs/V10-ARCH.md §7.4): `useLearners` loads them once, settles the current one and its
// preferences (prefs.ts), and switches; `LearnerSwitch` is the switch at the top of the sidebar. With only the default
// learner the page shows nothing of this (no switch, no name): the switch appears once a second learner is added.
// Switching is not a security boundary, and the menu says so.
import { useCallback, useEffect, useRef, useState } from 'react';
import type { Learner } from '@lt/contracts';
import { learnersApi, missing } from './api';
import { settleLearner, switchLearner } from './prefs';

export interface Learners {
  /** null while loading, or when the tutor has no learner API */
  list: Learner[] | null;
  current: Learner | null;
  /** the tutor answers /api/learners */
  available: boolean;
}

export interface UseLearners extends Learners {
  /** reloads the list (after adding, renaming or deleting one) */
  reload: () => Promise<void>;
  /** puts a changed learner (a PATCH answer) into the state */
  update: (l: Learner) => void;
  /** switches the page to another learner; `then` reloads the page's data */
  switchTo: (id: string) => void;
}

export function useLearners(onSwitched: () => void): UseLearners {
  const [state, setState] = useState<Learners>({ list: null, current: null, available: false });
  const switched = useRef(onSwitched);
  switched.current = onSwitched;

  const reload = useCallback(async (): Promise<void> => {
    try {
      const all = await learnersApi.list();
      const { list, current } = await settleLearner(all);
      setState({ list, current, available: true });
    } catch (err) {
      setState({ list: null, current: null, available: !missing(err) });
    }
  }, []);
  useEffect(() => void reload(), [reload]);

  const update = useCallback((l: Learner): void => {
    setState((s) => ({ ...s, list: s.list?.map((x) => (x.id === l.id ? l : x)) ?? s.list, current: s.current?.id === l.id ? l : s.current }));
  }, []);

  const switchTo = useCallback(
    (id: string): void => {
      const to = state.list?.find((l) => l.id === id);
      if (!to || to.id === state.current?.id) return;
      switchLearner(to);
      setState((s) => ({ ...s, current: to }));
      switched.current();
    },
    [state.list, state.current],
  );

  return { ...state, reload, update, switchTo };
}

/** The first character of a name, for the round badge. */
export const initial = (name: string): string => Array.from(name.trim())[0] ?? '?';

export function LearnerSwitch({ list, current, onSwitch, onManage }: { list: Learner[]; current: Learner; onSwitch: (id: string) => void; onManage: () => void }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event): void => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('pointerdown', away);
    document.addEventListener('keydown', esc);
    return () => {
      document.removeEventListener('pointerdown', away);
      document.removeEventListener('keydown', esc);
    };
  }, [open]);
  if (list.length < 2) return null;
  return (
    <div className="lr-switch" ref={box}>
      <button type="button" className="lr-current" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)} data-testid="learner-switch" title="切换学习者">
        <span className="lr-avatar" aria-hidden="true">
          {initial(current.name)}
        </span>
        <span className="lr-name">{current.name}</span>
        <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
          <path d="M7 10l5 5 5-5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {open && (
        <div className="sb-menu lr-menu" role="menu" aria-label="切换学习者">
          {list.map((l) => (
            <button
              key={l.id}
              type="button"
              role="menuitemradio"
              aria-checked={l.id === current.id}
              className={l.id === current.id ? 'on' : undefined}
              onClick={() => {
                setOpen(false);
                onSwitch(l.id);
              }}
            >
              <span className="lr-avatar" aria-hidden="true">
                {initial(l.name)}
              </span>
              {l.name}
            </button>
          ))}
          <hr />
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOpen(false);
              onManage();
            }}
          >
            管理学习者
          </button>
          <p className="lr-remark">切换不设密码，同一台电脑上的人都能看到每个人的记录。</p>
        </div>
      )}
    </div>
  );
}
