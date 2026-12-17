// The prep queue bar of the library (docs/V09-ARCH.md §6.3, §6.4, §7.2): 「队列：备课中 2 · 排队 38 · 今天 6.2 / 30
// 元  [暂停] [详情]」. It is always there once the service has a queue (idle it says 备课中 0 · 排队 0: the daily cap and
// the pause switch stay in reach). 「详情」 opens the controls: how many lessons at once (1–4), the daily cap, the batches (cancel one) and the next
// jobs. The state is the server's `QueueState`; the page keeps it fresh from the `queue` events and passes it in.
import { useState } from 'react';
import type { PrepJobState, QueuePauseReason, QueueState } from '@lt/contracts';
import { errorText, libraryApi } from './api';
import { capAmount, capUnitText, capValue, costText } from './search';

/** The service has a queue (an older service answers 404: no bar). */
export const queueVisible = (s: QueueState | null): s is QueueState => !!s;

const clock = (sec: number): string => new Date(sec * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });

/** Why the queue is paused, in words (the 「去模型设置」 link is added by the bar). */
export function pauseText(reason: QueuePauseReason | null | undefined, resumeAt?: number | null): string {
  switch (reason) {
    case 'model_auth':
    case 'model_not_configured':
      return '连不上模型，去模型设置看看';
    case 'budget':
      return '今天的花费上限已到';
    case 'rate_limited':
      return resumeAt ? `模型那边太忙，${clock(resumeAt)} 自动继续` : '模型那边太忙，稍后自动继续';
    default:
      return '已暂停';
  }
}

const JOB_TEXT: Record<PrepJobState, string> = { queued: '排队中', running: '备课中', done: '完成', failed: '失败', cancelled: '已取消' };

export interface QueueBarProps {
  state: QueueState;
  onState: (s: QueueState) => void;
}

export function QueueBar({ state: s, onState }: QueueBarProps) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [cap, setCap] = useState<string | null>(null);

  const run = async (fn: () => Promise<QueueState>): Promise<void> => {
    setBusy(true);
    setError('');
    try {
      onState(await fn());
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const running = s.running ?? 0;
  const queued = s.queued ?? 0;
  const paused = !!s.paused;
  const unit = s.daily_cap.unit;
  const modelProblem = s.pause_reason === 'model_auth' || s.pause_reason === 'model_not_configured';
  const capNow = capValue(s.daily_cap);

  const saveCap = (): void => {
    const v = Number(cap);
    if (cap === null || !Number.isFinite(v) || v <= 0) return;
    void run(() => libraryApi.patchQueue({ daily_cap: capAmount(v, unit) })).then(() => setCap(null));
  };

  return (
    <section className={`lib-queue${paused ? ' paused' : ''}`} aria-label="备课队列" data-testid="queue-bar" data-paused={paused ? '1' : '0'}>
      <div className="lib-queue-row">
        <strong>队列</strong>
        <span data-testid="queue-counts">
          {paused ? <span className="lib-queue-pause">{pauseText(s.pause_reason, s.resume_at)}</span> : null}
          {paused ? ' · ' : ''}备课中 {running} · 排队 {queued}
        </span>
        <span className="lib-queue-spend" data-testid="queue-spend">
          今天 {costText(s.today)} / {capNow} {capUnitText(unit)}
        </span>
        {modelProblem && (
          <a className="settings-link" href="/settings">
            去模型设置
          </a>
        )}
        <span className="lib-queue-grow" />
        <button type="button" className="lc-secondary" disabled={busy} onClick={() => void run(() => libraryApi.patchQueue({ paused: !paused }))} data-testid="queue-toggle">
          {paused ? '继续' : '暂停'}
        </button>
        <button type="button" className="lib-link" aria-expanded={open} onClick={() => setOpen((o) => !o)} data-testid="queue-details">
          {open ? '收起' : '看详情'}
        </button>
      </div>
      {error && (
        <p className="lib-error" role="alert">
          {error}
        </p>
      )}
      {open && (
        <div className="lib-queue-more" data-testid="queue-more">
          <div className="lib-queue-ctl">
            <label>
              同时备课
              <select value={s.concurrency ?? 2} disabled={busy} onChange={(e) => void run(() => libraryApi.patchQueue({ concurrency: Number(e.target.value) }))} data-testid="queue-concurrency">
                {[1, 2, 3, 4].map((n) => (
                  <option key={n} value={n}>
                    {n} 节
                  </option>
                ))}
              </select>
            </label>
            <label>
              每天上限
              <input
                type="number"
                min={0}
                step={unit === 'cny' ? 1 : 10}
                value={cap ?? String(capNow)}
                onChange={(e) => setCap(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && saveCap()}
                data-testid="queue-cap"
              />
              {capUnitText(unit)}
            </label>
            <button type="button" className="lc-secondary" disabled={busy || cap === null} onClick={saveCap} data-testid="queue-cap-save">
              保存上限
            </button>
            <span className="lib-remark">
              今天完成 {s.done_today ?? 0} · 失败 {s.failed_today ?? 0}
              {!s.priced && '（没填单价，按用量估算）'}
            </span>
          </div>
          <p className="lib-remark">正在跑的课不会被打断，所以一天的花费最多超出上限一节课。</p>
          {!!s.batches?.length && (
            <ul className="lib-queue-list" aria-label="批次">
              {s.batches.map((b) => (
                <li key={b.id} data-testid="queue-batch">
                  <span>
                    一批 {b.total} 题：完成 {b.done ?? 0}
                    {b.failed ? ` · 失败 ${b.failed}` : ''}
                    {b.cancelled ? ` · 取消 ${b.cancelled}` : ''}
                    {b.spent ? ` · 已花 ${costText(b.spent)}` : ''}
                    {b.cap ? ` / 上限 ${costText(b.cap)}` : ''}
                  </span>
                  <button type="button" className="lib-link" disabled={busy} onClick={() => void run(() => libraryApi.cancelQueue({ batch_id: b.id }))} data-testid="queue-cancel-batch">
                    取消这一批
                  </button>
                </li>
              ))}
            </ul>
          )}
          {!!s.jobs?.length && (
            <ul className="lib-queue-list" aria-label="接下来的课">
              {s.jobs.map((j, n) => (
                <li key={j.id} data-testid="queue-job" data-state={j.state}>
                  <span>
                    {j.label ?? `第 ${n + 1} 节`} · {JOB_TEXT[j.state]}
                    {j.reason === 'budget' ? '（超出批上限）' : ''}
                  </span>
                  {j.question_id != null && (j.state === 'queued' || j.state === 'running') && (
                    <button type="button" className="lib-link" disabled={busy} onClick={() => void run(() => libraryApi.cancelQueue({ question_ids: [j.question_id!] }))}>
                      移出
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
