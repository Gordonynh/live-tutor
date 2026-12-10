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
        <h1>讲题导师</h1>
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
      </form>
      <h2>样例课</h2>
      <div className="demos">
        {DEMOS.map((d) => (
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
