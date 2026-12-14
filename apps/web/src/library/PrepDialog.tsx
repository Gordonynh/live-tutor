// The confirmation of a batch prep (docs/V09-ARCH.md §6.4, §7.3): asks the server what the batch would cost
// (`POST /prep/estimate`), shows the numbers (how many lessons really get written, how many are the same question as one
// that is ready and are reused, the price, the batch cap, today's spending against the daily cap), and on 「开始备课」
// sends the same request with the cap the user saw (`POST /prep`, `PrepRequest.cap`).
import { useEffect, useRef, useState } from 'react';
import type { PrepEstimate, PrepQueued, PrepRequest } from '@lt/contracts';
import { errorText, libraryApi } from './api';
import { capUnitText, capValue, costText } from './search';

export interface PrepDialogProps {
  /** what to prepare: ids or a paper; `force` redoes lessons that exist */
  request: PrepRequest;
  /** the heading, e.g. 「备课 5 道题」 or the paper name */
  title: string;
  onClose: () => void;
  onQueued: (q: PrepQueued) => void;
}

export function PrepDialog({ request, title, onClose, onQueued }: PrepDialogProps) {
  const [est, setEst] = useState<PrepEstimate | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const okRef = useRef<HTMLButtonElement>(null);
  const req: PrepRequest = { only_missing: true, force: false, ...request, cap: undefined };

  useEffect(() => {
    let dead = false;
    libraryApi
      .estimate(req)
      .then((e) => !dead && setEst(e))
      .catch((e) => !dead && setError(errorText(e)));
    return () => {
      dead = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per dialog
  }, []);
  useEffect(() => {
    if (est && est.to_prep > 0) okRef.current?.focus();
  }, [est]);

  const confirm = async (): Promise<void> => {
    if (!est || busy) return;
    setBusy(true);
    setError('');
    try {
      onQueued(await libraryApi.prep({ ...req, cap: est.cap }));
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  };

  const none = !!est && est.to_prep === 0;
  return (
    <div className="modal-scrim" onPointerDown={(e) => e.target === e.currentTarget && !busy && onClose()} onKeyDown={(e) => e.key === 'Escape' && !busy && onClose()}>
      <div className="modal lib-prep" role="dialog" aria-modal="true" aria-labelledby="lib-prep-h" data-testid="prep-dialog">
        <h2 id="lib-prep-h">{request.force ? '重新备课' : '批量备课'}：{title}</h2>
        {!est && !error && (
          <p role="status">
            <i className="spin" aria-hidden="true" /> 正在估算花费…
          </p>
        )}
        {est && (
          <dl className="lib-prep-dl" data-testid="prep-estimate">
            <div>
              <dt>选中</dt>
              <dd data-testid="est-selected">{est.selected} 道</dd>
            </div>
            <div>
              <dt>要新备的课</dt>
              <dd data-testid="est-to-prep">{est.to_prep} 节</dd>
            </div>
            <div>
              <dt>直接复用</dt>
              <dd data-testid="est-reused">
                其中 {est.reused} 道与已备好的题相同，直接复用
              </dd>
            </div>
            <div>
              <dt>跳过</dt>
              <dd data-testid="est-skipped">{est.skipped} 道（已经有课、已在队列里，或没有题图）</dd>
            </div>
            <div>
              <dt>预计花费</dt>
              <dd data-testid="est-total">
                {costText(est.total)}
                <span className="lib-prep-remark">
                  每节约 {costText(est.per_lesson)}，{est.history ? `按最近 ${est.history} 节课的中位数` : '还没有历史，按缺省值'}
                </span>
              </dd>
            </div>
            <div>
              <dt>本批上限</dt>
              <dd data-testid="est-cap">
                {costText(est.cap)}
                <span className="lib-prep-remark">到了上限，这一批剩下的会取消（预计的 1.5 倍）</span>
              </dd>
            </div>
            <div>
              <dt>今天</dt>
              <dd data-testid="est-today">
                已花 {costText(est.today)} / 每天上限 {capValue(est.daily_cap)} {capUnitText(est.daily_cap.unit)}
              </dd>
            </div>
          </dl>
        )}
        {est?.over_daily && (
          <p className="lib-prep-warn" role="alert" data-testid="est-over-daily">
            加上这一批会超过每天的上限，队列会暂停；可以在队列条里调高上限，或者明天继续。
          </p>
        )}
        {est && !est.priced && (
          <p className="lib-prep-remark" data-testid="est-unpriced">
            还没有给写课模型填单价，花费按加权 token 估算（不是人民币）。可以在<a href="/settings">设置页</a>的模型表里填单价。
          </p>
        )}
        {none && <p className="lib-prep-remark">没有需要新备的课。</p>}
        {error && (
          <p className="lib-error" role="alert">
            {error}
          </p>
        )}
        <div className="modal-actions">
          <button type="button" onClick={onClose} disabled={busy} data-testid="prep-cancel">
            取消
          </button>
          <button type="button" className="primary" ref={okRef} disabled={!est || none || busy} onClick={() => void confirm()} data-testid="prep-confirm">
            {busy ? '正在加入队列…' : est ? `开始备课（${est.to_prep} 节）` : '开始备课'}
          </button>
        </div>
      </div>
    </div>
  );
}
