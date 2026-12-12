import { useEffect, useState, type FormEvent } from 'react';
import { LessonFailed, createLesson } from './lessonSource';

// `id` is the lesson prepared by `tutor-prep` (voiced, answered through the session); when the tutor
// service does not have it, the card opens the silent golden fixture instead.
const DEMOS = [
  { id: 'p01', title: '四棱锥二面角', blurb: '求二面角 B-PC-D 的大小' },
  { id: 'p02', title: '直三棱柱线面角', blurb: '求直线 A₁M 与平面 ABC 所成角的正弦值' },
  { id: 'p03', title: '函数的单调性与最值', blurb: 'f(x)=x³−3x+1 的单调区间和 [−2,2] 上的最值' },
  { id: 'p04', title: '氧化还原配平', blurb: '配平 KMnO₄ 与浓盐酸的反应，画双线桥' },
  { id: 'p05', title: '遗传系谱与患病概率', blurb: '常染色体隐性遗传病：求孩子患病的概率' },
  { id: 'p06', title: '分子的空间结构与键角', blurb: 'CH₄、NH₃、H₂O、CO₂ 的空间结构和键角' },
];

// v0.5 general-tier samples (hand-written, docs/V05-ARCH.md WP5-H). Like the six above, a card opens
// the prepared lesson when the tutor has it, else the silent golden fixture
// (fixtures/golden/p08|p09.lesson.json, compiled by fixtures/tools/build_golden_v05.py).
const GENERAL_DEMOS = [
  { id: 'p08', title: '等差数列', blurb: '求通项和前 n 项和 · 通用讲法，带核验标记' },
  { id: 'p09', title: '一元二次不等式', blurb: '解不等式并在数轴上表示 · 通用讲法，带核验标记' },
];

// v0.8 samples (hand-written): an exact plane-geometry figure (plane2d: foot of an altitude, midpoints, the
// circumcircle, right-angle / equal / parallel marks) and a physics problem whose quantities carry units
// (fixtures/golden/p10|p11.lesson.json, compiled by fixtures/tools/build_golden_v08.py / build_golden_p11.py).
const V08_DEMOS = [
  { id: 'p10', title: '三角形的高与外接圆', blurb: '13-14-15 三角形：高、面积、中位线与外接圆半径 · 平面几何图' },
  { id: 'p11', title: '竖直上抛', blurb: '最大高度、落地时间与离地 15 m 的时刻 · 带单位的演算与量纲核对' },
];

/** What happens to a problem none of the templates fits (v0.5): said under the form. */
export const GENERAL_HINT = '模板之外的题也能讲：用通用讲法讲解。';

export function Home() {
  const [text, setText] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [hosted, setHosted] = useState<string[]>([]);

  useEffect(() => {
    let dead = false;
    fetch('/api/lessons')
      .then((r) => (r.ok ? r.json() : []))
      .then((ids: unknown) => !dead && Array.isArray(ids) && setHosted(ids as string[]))
      .catch(() => {});
    return () => {
      dead = true;
    };
  }, []);

  const submit = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    if (busy || (!file && !text.trim())) return;
    setBusy(true);
    setError('');
    try {
      const { lessonId, materialId } = await createLesson(file ? { file } : { text });
      location.href = `/?lesson=${encodeURIComponent(lessonId)}${materialId ? `&material=${encodeURIComponent(materialId)}` : ''}`;
    } catch (err) {
      setError(err instanceof LessonFailed && err.message ? err.message : '连不上讲题服务。先运行 pnpm dev，或者直接看下面的样例。');
      setBusy(false);
    }
  };

  return (
    <div className="home">
      <header>
        <a className="settings-link" href="/settings">
          模型设置
        </a>
        <h1>巧课利 <span className="brand-en">Chalkwise</span></h1>
        <p>上传一道题，听老师边讲边写、边画图；听不懂随时打断。</p>
      </header>
      <form className="card upload" onSubmit={(e) => void submit(e)}>
        <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder="把题目文字粘贴到这里，或者在下面选一张照片 / PDF" rows={5} disabled={busy || !!file} />
        <div className="row">
          <label className="file">
            <input type="file" accept="image/*,application/pdf" onChange={(e) => setFile(e.target.files?.[0] ?? null)} disabled={busy} />
            {file ? file.name : '选择照片或 PDF'}
          </label>
          <button type="submit" disabled={busy || (!file && !text.trim())}>
            {busy ? '提交中…' : '开始备课'}
          </button>
        </div>
        {error && <p className="error">{error}</p>}
        <p style={{ margin: 0, color: 'var(--muted)', fontSize: 13 }} data-testid="general-hint">
          {GENERAL_HINT}
        </p>
      </form>
      <h2>样例课</h2>
      <div className="demos">
        {[...DEMOS, ...GENERAL_DEMOS, ...V08_DEMOS].map((d) => (
          <a key={d.id} className="card demo" href={`/?lesson=${hosted.includes(d.id) ? d.id : `golden-${d.id}`}`}>
            <strong>{d.title}</strong>
            <span>{d.blurb}</span>
            <span className="tag">{hosted.includes(d.id) ? '有配音 · 可打断提问' : '无声样例（讲题服务未就绪）'}</span>
          </a>
        ))}
      </div>
    </div>
  );
}
