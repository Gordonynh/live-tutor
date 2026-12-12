// Generated pictures switch (v0.8, WP8-G; docs/V05-ARCH.md §9.4, TEACH §11): OFF by default. When on, a lesson the
// model writes may carry up to 4 illustrations (`pic gen := 图注`), drawn by an image model at prep time. The caveats say
// what that costs and what the pictures are (and are not) before the teacher switches it on.
// REST: GET / PUT /api/settings/pictures (tutor/prep/pictures.py `build_pictures_router`). Nothing else is sent.
import { useEffect, useId, useState } from 'react';
import { SettingsError, errorMessage } from './api';

/** `GET /api/settings/pictures` (pictures.py `PicSettings`; not in @lt/contracts, see docs/handoff/V08-G.md) */
export interface PicSettings {
  on: boolean;
  /** stored choice "<connection>:<model>"; null = automatic */
  model: string | null;
  /** the model that would draw now; null = none */
  using: string | null;
  /** Chinese: where `using` comes from, or why there is none */
  reason: string;
  candidates: string[];
  timeout_s: number;
  max_per_lesson: number;
}

const URL_ = '/api/settings/pictures';

async function call(init?: RequestInit): Promise<PicSettings> {
  let res: Response;
  try {
    res = await fetch(URL_, init);
  } catch {
    throw new SettingsError(0, '连不上讲题服务。先运行 pnpm dev（或者 tutor 服务）再刷新。');
  }
  if (res.status === 404 || res.status === 501) throw new SettingsError(res.status, '讲题服务还没有这个设置（需要 v0.8 的服务）。');
  if (!res.ok) throw new SettingsError(res.status, await errorMessage(res));
  return (await res.json()) as PicSettings;
}

export const picsApi = {
  load: (): Promise<PicSettings> => call(),
  save: (on: boolean, model: string | null): Promise<PicSettings> =>
    call({ method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on, model }) }),
};
export type PicsApi = typeof picsApi;

const AUTO = '__auto';

export function PicturePanel({ api = picsApi }: { api?: PicsApi }) {
  const [st, setSt] = useState<PicSettings | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const id = useId();

  useEffect(() => {
    let live = true;
    api.load().then(
      (s) => live && setSt(s),
      (e: unknown) => live && setError(e instanceof SettingsError ? e.message : '读取设置失败。'),
    );
    return () => {
      live = false;
    };
  }, [api]);

  const save = async (on: boolean, model: string | null): Promise<void> => {
    setBusy(true);
    setError('');
    try {
      setSt(await api.save(on, model));
    } catch (e) {
      setError(e instanceof SettingsError ? e.message : '保存失败。');
    } finally {
      setBusy(false);
    }
  };

  const max = st?.max_per_lesson ?? 4;
  const wait = st?.timeout_s ?? 15;
  return (
    <div className="st-pictures" data-panel="pictures">
      <label className="st-check" htmlFor={`${id}-on`}>
        <input
          id={`${id}-on`}
          type="checkbox"
          role="switch"
          aria-checked={st?.on ?? false}
          checked={st?.on ?? false}
          disabled={!st || busy}
          onChange={(e) => void save(e.target.checked, st?.model ?? null)}
        />
        备课时生成示意插图（可选，默认关闭）
      </label>

      <p className="st-hint" data-caveat="cost">
        打开后，模型写的讲解里每节课最多可以配 {max} 张示意插图。每张都要调用一次生图模型：服务商通常按张计费，备课也会慢一些；
        每张最多等 {wait} 秒，没生成出来就留一张占位卡，课照常讲。
      </p>
      <p className="st-hint" data-caveat="content">
        插图只作示意，可能画得不准，讲解不会依赖图里的细节；精确的图形、函数图像和数据仍由板书画出。生图提示只取自讲稿里的图注，
        不会带上学生说的话；不画真实人物，提示要求内容适合中学生，但生图结果无法逐张保证。
      </p>
      <p className="st-hint" data-caveat="minors">
        学生多是未成年人：是否打开请由老师或家长决定。关掉以后，新备的课不再生成插图。
      </p>

      {!st && !error && <p className="st-muted">读取设置…</p>}
      {st &&
        (st.using ? (
          <p className="st-result ok" role="status">
            {st.on ? '会用' : '打开后会用'} <code>{st.using}</code> 生成（{st.reason}）
          </p>
        ) : (
          <p className="st-result bad" role="status">
            {st.on ? '已经打开，但不会生成：' : '现在打开也不会生成：'}
            {st.reason}
          </p>
        ))}
      {st && (st.candidates.length > 1 || st.model) && (
        <div className="st-field">
          <label htmlFor={`${id}-model`}>生图模型</label>
          <select
            id={`${id}-model`}
            value={st.model ?? AUTO}
            disabled={busy}
            onChange={(e) => void save(st.on, e.target.value === AUTO ? null : e.target.value)}
          >
            <option value={AUTO}>自动</option>
            {[...new Set([...(st.model ? [st.model] : []), ...st.candidates])].map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </div>
      )}
      {error && (
        <p className="st-result bad" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
