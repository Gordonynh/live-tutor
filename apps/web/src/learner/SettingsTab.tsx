// 「我的学习 → 设置」 (docs/V10-ARCH.md §4.4, §4.5, §5.3, §7): the profile, the playback preferences with the
// adjustments the tutor made or suggests (each with 「因为…」 and a switch), the recording switches (「记住我问过的原话」,
// 「暂停记录」, how long evidence is kept), the model consolidation (automatic or not, its daily cap; v1.0b,
// docs/handoff/V10-C.md §2), export / import / clear, and the learners of this computer.
import { useEffect, useState, type ChangeEvent, type FormEvent, type ReactNode } from 'react';
import type { Adjustment, ConsolidateEstimate, Cost, Learner, LearnerExport, LearnerPrefs, LearnerProfile, LearnerSettings, LearnerStyle, Subject } from '@lt/contracts';
import { LEARNER_NAME_MAX } from '@lt/contracts';
import { SUBJECT_TEXT } from '../library/api';
import { capAmount, capValue } from '../library/search';
import { SPEEDS } from '../lesson/prefs';
import { GRADES, STYLE_TEXT, errorText, learnersApi } from './api';
import { initial } from './LearnerSwitch';
import { adjustmentOn, savePrefs, setDeclined, withAdjustment } from './prefs';

export interface SettingsTabProps {
  learner: Learner;
  list: Learner[];
  onUpdate: (l: Learner) => void;
  onReload: () => Promise<void>;
  onSwitch: (id: string) => void;
}

const RETENTION: { v: LearnerSettings['retention_days']; text: string }[] = [
  { v: 30, text: '30 天' },
  { v: 90, text: '90 天' },
  { v: 365, text: '365 天' },
  { v: null, text: '一直保留' },
];
const SCALES: { v: number | null; text: string }[] = [
  { v: null, text: '按题目设定' },
  { v: 1.5, text: '1.5 倍' },
  { v: 2, text: '2 倍' },
];

export function SettingsTab({ learner, list, onUpdate, onReload, onSwitch }: SettingsTabProps) {
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');
  const [adjustments, setAdjustments] = useState<Adjustment[]>([]);
  /** the consolidation estimate: whether a model is configured and in which unit it is priced (null: no route) */
  const [est, setEst] = useState<ConsolidateEstimate | null>(null);
  const lid = learner.id;
  useEffect(() => {
    let dead = false;
    learnersApi
      .overview(lid)
      .then((o) => !dead && setAdjustments(o.adjustments ?? []))
      .catch(() => !dead && setAdjustments([]));
    learnersApi
      .estimate(lid)
      .then((e) => !dead && setEst(e))
      .catch(() => !dead && setEst(null));
    return () => {
      dead = true;
    };
  }, [lid]);

  const act = async (fn: () => Promise<void>, done = ''): Promise<void> => {
    setError('');
    setSaved('');
    try {
      await fn();
      if (done) setSaved(done);
    } catch (e) {
      setError(errorText(e));
    }
  };
  const patchPrefs = (prefs: LearnerPrefs): Promise<void> =>
    act(async () => {
      onUpdate(await savePrefs(learner, prefs));
    });
  const patchSettings = (s: Partial<LearnerSettings>): Promise<void> =>
    act(async () => onUpdate(await learnersApi.patch(lid, { settings: { ...learner.settings, ...s } })));

  const prefs = learner.prefs ?? {};
  const settings = learner.settings ?? {};
  return (
    <div className="lr-tab lr-settings" data-testid="tab-settings">
      {error && <p className="lib-error">{error}</p>}
      {saved && (
        <p className="lib-remark" role="status">
          {saved}
        </p>
      )}

      <Group title="关于我" remark="只用来调整讲法；不填也可以。没有年龄、学校、姓名这些项。">
        <ProfileForm key={lid} profile={learner.profile ?? {}} onSave={(profile) => act(async () => onUpdate(await learnersApi.patch(lid, { profile })), '已保存。')} />
      </Group>

      <Group title="播放" remark="每个学习者一份；换了学习者就换成他的设置。">
        <div className="lr-fields">
          <label>
            语速
            <select value={prefs.speed ?? ''} onChange={(e) => void patchPrefs({ ...prefs, speed: e.target.value ? Number(e.target.value) : null })}>
              <option value="">缺省（1×）</option>
              {SPEEDS.map((s) => (
                <option key={s} value={s}>
                  {s}×
                </option>
              ))}
            </select>
          </label>
          <label className="lr-check">
            <input type="checkbox" checked={!!prefs.read_first} onChange={(e) => void patchPrefs({ ...prefs, read_first: e.target.checked })} />
            先读一遍题目
          </label>
          <label>
            音量
            <input type="range" min={0} max={1} step={0.05} value={prefs.volume ?? 1} onChange={(e) => void patchPrefs({ ...prefs, volume: Number(e.target.value) })} aria-label="音量" />
          </label>
          <label>
            检查题等待
            <select value={prefs.poll_wait_scale ?? ''} onChange={(e) => void patchPrefs({ ...prefs, poll_wait_scale: e.target.value ? Number(e.target.value) : null })}>
              {SCALES.map((s) => (
                <option key={String(s.v)} value={s.v ?? ''}>
                  {s.text}
                </option>
              ))}
            </select>
          </label>
        </div>
        {adjustments.length > 0 && (
          <ul className="lr-adjust" data-testid="adjustments">
            {adjustments.map((a) => (
              <li key={a.key}>
                <label className="lr-check">
                  <input
                    type="checkbox"
                    checked={adjustmentOn(a.key, prefs)}
                    onChange={(e) => {
                      const on = e.target.checked;
                      const next = withAdjustment(a.key, on, prefs);
                      setDeclined(lid, a.key, !on); // turned off here: not applied or asked again by itself
                      if (next) void patchPrefs(next);
                    }}
                  />
                  {a.text}
                </label>
                <small className="lr-why">因为{a.because.replace(/^因为/, '')}</small>
              </li>
            ))}
          </ul>
        )}
      </Group>

      <Group title="记录" remark="记录只存在这台电脑上；除了你提问时发给你自己配的模型，不会发到别处。">
        <div className="lr-fields col">
          <label className="lr-check">
            <input type="checkbox" checked={settings.keep_words ?? true} onChange={(e) => void patchSettings({ keep_words: e.target.checked })} data-testid="keep-words" />
            记住我问过的原话（关掉以后只记在哪一段问、问了几次）
          </label>
          <label className="lr-check">
            <input type="checkbox" checked={!!settings.paused} onChange={(e) => void patchSettings({ paused: e.target.checked })} data-testid="pause-recording" />
            暂停记录（开着时什么都不记）
          </label>
          <label>
            记录保留
            <select
              value={settings.retention_days === null ? 'none' : String(settings.retention_days ?? 365)}
              onChange={(e) => void patchSettings({ retention_days: e.target.value === 'none' ? null : (Number(e.target.value) as 30 | 90 | 365) })}
            >
              {RETENTION.map((r) => (
                <option key={String(r.v)} value={r.v === null ? 'none' : String(r.v)}>
                  {r.text}
                </option>
              ))}
            </select>
          </label>
          <Consolidation settings={settings} est={est} onPatch={patchSettings} />
        </div>
      </Group>

      <Group title="导出、导入、清空">
        <DataTools learner={learner} onDone={async (l) => {
          if (l) onUpdate(l);
          await onReload();
        }} />
      </Group>

      <Group title="学习者" remark="切换不设密码，同一台电脑上的人都能看到每个人的记录。题库和课是大家共用的。">
        <LearnerList list={list} current={learner} onReload={onReload} onSwitch={onSwitch} />
      </Group>
    </div>
  );
}

function Group({ title, remark, children }: { title: string; remark?: string; children: ReactNode }) {
  return (
    <section className="lr-group">
      <h3>{title}</h3>
      {remark && <p className="lib-remark">{remark}</p>}
      {children}
    </section>
  );
}

function ProfileForm({ profile, onSave }: { profile: LearnerProfile; onSave: (p: LearnerProfile) => Promise<void> }) {
  const [p, setP] = useState<LearnerProfile>(profile);
  const subjects = p.subjects ?? [];
  const submit = (e: FormEvent): void => {
    e.preventDefault();
    void onSave({ ...p, textbook: p.textbook?.trim() || null, goal: p.goal?.trim() || null });
  };
  return (
    <form className="lr-fields col" onSubmit={submit}>
      <label>
        年级
        <select value={p.grade ?? ''} onChange={(e) => setP({ ...p, grade: e.target.value || null })}>
          <option value="">不填</option>
          {GRADES.map((g) => (
            <option key={g} value={g}>
              {g}
            </option>
          ))}
        </select>
      </label>
      <fieldset className="lr-subjects">
        <legend>学科（不选就是不限）</legend>
        {(Object.keys(SUBJECT_TEXT) as Subject[]).map((s) => (
          <label key={s} className="lr-check">
            <input type="checkbox" checked={subjects.includes(s)} onChange={(e) => setP({ ...p, subjects: e.target.checked ? [...subjects, s] : subjects.filter((x) => x !== s) })} />
            {SUBJECT_TEXT[s]}
          </label>
        ))}
      </fieldset>
      <label>
        教材版本
        <input value={p.textbook ?? ''} maxLength={40} onChange={(e) => setP({ ...p, textbook: e.target.value })} placeholder="例如 人教 A 版" />
      </label>
      <label>
        目标
        <input value={p.goal ?? ''} maxLength={80} onChange={(e) => setP({ ...p, goal: e.target.value })} placeholder="例如 立体几何拿满分" />
      </label>
      <fieldset className="lr-subjects">
        <legend>讲法</legend>
        <label className="lr-check">
          <input type="radio" name="lr-style" checked={!p.style} onChange={() => setP({ ...p, style: null })} />
          不指定
        </label>
        {(Object.keys(STYLE_TEXT) as LearnerStyle[]).map((s) => (
          <label key={s} className="lr-check">
            <input type="radio" name="lr-style" checked={p.style === s} onChange={() => setP({ ...p, style: s })} />
            {STYLE_TEXT[s]}
          </label>
        ))}
      </fieldset>
      <div>
        <button type="submit" className="lc-primary">
          保存
        </button>
      </div>
    </form>
  );
}

function DataTools({ learner, onDone }: { learner: Learner; onDone: (l: Learner | null) => Promise<void> }) {
  const [file, setFile] = useState<LearnerExport | null>(null);
  const [mode, setMode] = useState<'new' | 'replace'>('new');
  const [clearing, setClearing] = useState(false);
  const [keepProfile, setKeepProfile] = useState(true);
  const [msg, setMsg] = useState('');
  const [error, setError] = useState('');

  const pick = (e: ChangeEvent<HTMLInputElement>): void => {
    setError('');
    const f = e.target.files?.[0];
    e.target.value = '';
    if (!f) return;
    f.text()
      .then((t) => {
        const data = JSON.parse(t) as LearnerExport;
        if (data?.v !== 1 || !data.learner) throw new Error('不是本项目导出的学习记录文件。');
        setFile(data);
      })
      .catch((err) => setError(err instanceof SyntaxError ? '文件不是 JSON。' : errorText(err)));
  };
  const doImport = async (): Promise<void> => {
    if (!file) return;
    setError('');
    try {
      const target = mode === 'new' ? await learnersApi.create(file.learner.name.slice(0, LEARNER_NAME_MAX) || '导入的学习者') : learner;
      const l = await learnersApi.importInto(target.id, file);
      setFile(null);
      setMsg(mode === 'new' ? `已导入为新的学习者「${l.name}」。` : '已导入，覆盖了当前学习者的记录。');
      await onDone(mode === 'replace' ? l : null);
    } catch (e) {
      setError(errorText(e));
    }
  };
  const doClear = async (): Promise<void> => {
    setClearing(false);
    setError('');
    try {
      const l = await learnersApi.reset(learner.id, keepProfile);
      setMsg('记忆已清空。');
      await onDone(l);
    } catch (e) {
      setError(errorText(e));
    }
  };

  return (
    <div className="lr-fields col">
      <p className="lr-row">
        <a className="lc-secondary" href={learnersApi.exportUrl(learner.id)} download={`learner-${learner.id}.json`}>
          导出全部（JSON）
        </a>
        <a className="lc-secondary" href={learnersApi.exportUrl(learner.id, 'md')} download={`learner-${learner.id}.md`}>
          导出记忆（Markdown）
        </a>
      </p>
      <label>
        导入（只收本项目导出的 JSON）
        <input type="file" accept="application/json,.json" onChange={pick} aria-label="导入文件" />
      </label>
      {file && (
        <div className="lr-import">
          <p>
            「{file.learner.name}」：{file.evidence?.length ?? 0} 条记录、{file.entries?.length ?? 0} 条记忆。
          </p>
          <label className="lr-check">
            <input type="radio" name="lr-import" checked={mode === 'new'} onChange={() => setMode('new')} />
            导入为新的学习者
          </label>
          <label className="lr-check">
            <input type="radio" name="lr-import" checked={mode === 'replace'} onChange={() => setMode('replace')} />
            覆盖当前学习者「{learner.name}」的记录
          </label>
          <p className="lr-row">
            <button type="button" className="lc-primary" onClick={() => void doImport()}>
              导入
            </button>
            <button type="button" className="lc-secondary" onClick={() => setFile(null)}>
              取消
            </button>
          </p>
        </div>
      )}
      <p className="lr-row">
        <button type="button" className="lc-secondary danger" onClick={() => setClearing(true)} data-testid="reset-memory">
          清空记忆…
        </button>
      </p>
      {msg && (
        <p className="lib-remark" role="status">
          {msg}
        </p>
      )}
      {error && <p className="lib-error">{error}</p>}
      {clearing && (
        <div className="modal-scrim" onPointerDown={(e) => e.target === e.currentTarget && setClearing(false)}>
          <div className="modal" role="alertdialog" aria-modal="true" aria-labelledby="lr-clear-h">
            <h2 id="lr-clear-h">清空「{learner.name}」的记忆？</h2>
            <p>记录、考点统计、记忆条目都会删除，不能恢复。会话和题库不受影响。</p>
            <label className="lr-check">
              <input type="checkbox" checked={keepProfile} onChange={(e) => setKeepProfile(e.target.checked)} />
              保留「关于我」和播放设置
            </label>
            <div className="modal-actions">
              <button type="button" onClick={() => setClearing(false)}>
                取消
              </button>
              <button type="button" className="danger" onClick={() => void doClear()}>
                清空
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function LearnerList({ list, current, onReload, onSwitch }: { list: Learner[]; current: Learner; onReload: () => Promise<void>; onSwitch: (id: string) => void }) {
  const [name, setName] = useState('');
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [removing, setRemoving] = useState<Learner | null>(null);
  const [sessions, setSessions] = useState<'move' | 'delete'>('move');
  const [error, setError] = useState('');
  const act = async (fn: () => Promise<unknown>): Promise<void> => {
    setError('');
    try {
      await fn();
      await onReload();
    } catch (e) {
      setError(errorText(e));
    }
  };
  const add = (e: FormEvent): void => {
    e.preventDefault();
    const n = name.trim();
    if (!n) return;
    void act(async () => {
      await learnersApi.create(n);
      setName('');
    });
  };
  const rename = (l: Learner): void => {
    const n = draft.trim();
    setEditing(null);
    if (n && n !== l.name) void act(() => learnersApi.patch(l.id, { name: n }));
  };
  return (
    <div className="lr-fields col">
      <ul className="lr-list lr-learners" data-testid="learner-list">
        {list.map((l) => (
          <li key={l.id} className="lr-learner" data-learner={l.id}>
            <span className="lr-avatar" aria-hidden="true">
              {initial(l.name)}
            </span>
            {editing === l.id ? (
              <input
                value={draft}
                autoFocus
                maxLength={LEARNER_NAME_MAX}
                onChange={(e) => setDraft(e.target.value)}
                onBlur={() => rename(l)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.nativeEvent.isComposing) rename(l);
                  if (e.key === 'Escape') setEditing(null);
                }}
                aria-label="学习者名字"
              />
            ) : (
              <span className="lr-grow">
                {l.name}
                {l.id === current.id && <small className="lr-muted">（当前）</small>}
              </span>
            )}
            {l.id !== current.id && (
              <button type="button" className="lib-link" onClick={() => onSwitch(l.id)}>
                切换到这里
              </button>
            )}
            <button
              type="button"
              className="lib-link"
              onClick={() => {
                setDraft(l.name);
                setEditing(l.id);
              }}
            >
              改名
            </button>
            {!l.default && (
              <button type="button" className="lib-link danger" onClick={() => setRemoving(l)}>
                删除
              </button>
            )}
          </li>
        ))}
      </ul>
      <form className="lr-add" onSubmit={add}>
        <input value={name} maxLength={LEARNER_NAME_MAX} onChange={(e) => setName(e.target.value)} placeholder="名字，只用来切换" aria-label="新学习者的名字" />
        <button type="submit" className="lc-primary" disabled={!name.trim()} data-testid="add-learner">
          添加学习者
        </button>
      </form>
      {error && <p className="lib-error">{error}</p>}
      {removing && (
        <div className="modal-scrim" onPointerDown={(e) => e.target === e.currentTarget && setRemoving(null)}>
          <div className="modal" role="alertdialog" aria-modal="true" aria-labelledby="lr-del-h">
            <h2 id="lr-del-h">删除学习者「{removing.name}」？</h2>
            <p>档案、记录和记忆会一起删除，不能恢复。</p>
            <label className="lr-check">
              <input type="radio" name="lr-sessions" checked={sessions === 'move'} onChange={() => setSessions('move')} />
              会话转给缺省学习者
            </label>
            <label className="lr-check">
              <input type="radio" name="lr-sessions" checked={sessions === 'delete'} onChange={() => setSessions('delete')} />
              会话一起删除
            </label>
            <div className="modal-actions">
              <button type="button" onClick={() => setRemoving(null)}>
                取消
              </button>
              <button
                type="button"
                className="danger"
                onClick={() => {
                  const l = removing;
                  setRemoving(null);
                  const def = list.find((x) => x.default);
                  void act(() => learnersApi.remove(l.id, sessions)).then(() => {
                    if (l.id === current.id && def) onSwitch(def.id);
                  });
                }}
              >
                删除
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/** The default daily cap of consolidation (LearnerSettings.daily_cap null): 0.5 yuan, or 100 000 wtok. */
export const DEFAULT_CAP: Record<Cost['unit'], Cost> = { cny: { amount: 0.5, unit: 'cny' }, wtok: { amount: 100_000, unit: 'wtok' } };

/** 「自动整理记忆」 (null = on when a model is configured) and the daily cap in the unit of the `task` model. */
export function Consolidation({ settings, est, onPatch }: { settings: Partial<LearnerSettings>; est: ConsolidateEstimate | null; onPatch: (s: Partial<LearnerSettings>) => Promise<void> }) {
  const hasModel = !!est && est.reason !== 'no_model';
  const unit: Cost['unit'] = est?.cost?.unit ?? settings.daily_cap?.unit ?? 'cny';
  // a cap saved in the other unit is not used by the server (it falls back to the default)
  const cap = settings.daily_cap && settings.daily_cap.unit === unit ? settings.daily_cap : null;
  const [draft, setDraft] = useState(cap ? String(capValue(cap)) : '');
  useEffect(() => setDraft(cap ? String(capValue(cap)) : ''), [cap?.amount, cap?.unit]); // only when the saved cap changes
  const why = !est ? '模型整理还没有开放' : hasModel ? '' : '需要在设置里配一个模型';
  const save = (ev: FormEvent): void => {
    ev.preventDefault();
    const v = draft.trim() === '' ? null : Number(draft);
    if (v !== null && !(Number.isFinite(v) && v >= 0)) return;
    void onPatch({ daily_cap: v === null ? null : { amount: capAmount(v, unit), unit } });
  };
  return (
    <>
      <label className="lr-check" title={why || undefined}>
        <input
          type="checkbox"
          checked={hasModel && (settings.auto_consolidate ?? true)}
          disabled={!hasModel}
          onChange={(e) => void onPatch({ auto_consolidate: e.target.checked })}
          data-testid="auto-consolidate"
        />
        自动整理记忆（下课后空闲时，每天最多一次，只把新的记录交给你配的模型）{why && `：${why}`}
      </label>
      <form className="lr-cap" onSubmit={save}>
        每天整理花费上限
        <input
          type="number"
          min={0}
          step={unit === 'cny' ? 0.1 : 1}
          value={draft}
          placeholder={String(capValue(DEFAULT_CAP[unit]))}
          onChange={(e) => setDraft(e.target.value)}
          aria-label="每天整理花费上限"
          disabled={!hasModel}
          data-testid="daily-cap"
        />
        {unit === 'cny' ? '元' : '万 token'}
        <button type="submit" className="lc-secondary" disabled={!hasModel}>
          保存
        </button>
        <small className="lr-why">空着就用缺省（{unit === 'cny' ? '0.5 元' : '10 万 token'}）</small>
      </form>
    </>
  );
}
