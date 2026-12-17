// The import dialog of the library (docs/V09-ARCH.md §7.2, §3.2): several files at once (each PDF one paper; the photos
// one paper in file-name order, which can be changed, or one paper each), a tab for a pasted whole paper, and the
// 「涂掉卷头的姓名栏」 switch (on by default, §8). 「开始导入」 makes an import batch, uploads the files one by one in the
// order shown (the page order of a photo group is the upload order, docs/handoff/V09-0.md), starts it and closes; the
// progress then shows in the paper list.
import { useEffect, useId, useRef, useState, type DragEvent } from 'react';
import type { ImportBatch, ImportItem } from '@lt/contracts';
import { LessonFailed, studentText } from '../lessonSource';
import { TOO_OLD_TEXT, classify, formatBytes, libraryApi, naturalCompare } from './api';

interface Entry {
  key: string;
  file: File;
}
interface Rejected {
  key: string;
  name: string;
  error: string;
}

let seq = 0;
const keyOf = (): string => `f${++seq}`;

/** Splits added files into PDFs, photos (in natural name order, after the photos already there) and the rejected ones. */
export function sortAdded(files: readonly File[]): { pdfs: Entry[]; photos: Entry[]; rejected: Rejected[] } {
  const pdfs: Entry[] = [];
  const photos: Entry[] = [];
  const rejected: Rejected[] = [];
  for (const file of files) {
    const c = classify(file);
    if ('error' in c) rejected.push({ key: keyOf(), name: file.name, error: c.error });
    else (c.kind === 'pdf' ? pdfs : photos).push({ key: keyOf(), file });
  }
  photos.sort((a, b) => naturalCompare(a.file.name, b.file.name));
  return { pdfs, photos, rejected };
}

export interface ImportDialogProps {
  /** files dropped on the page before the dialog opened */
  initialFiles?: readonly File[];
  onClose: () => void;
  /** the batch started; `items` are the uploaded items (duplicates already say so) */
  onStarted: (batch: ImportBatch, items: ImportItem[]) => void;
}

export function ImportDialog({ initialFiles, onClose, onStarted }: ImportDialogProps) {
  const [tab, setTab] = useState<'files' | 'text'>('files');
  const [pdfs, setPdfs] = useState<Entry[]>([]);
  const [photos, setPhotos] = useState<Entry[]>([]);
  const [rejected, setRejected] = useState<Rejected[]>([]);
  const [photoMode, setPhotoMode] = useState<'one' | 'each'>('one');
  const [redact, setRedact] = useState(true);
  const [text, setText] = useState('');
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState<{ done: number; total: number } | null>(null);
  const [error, setError] = useState('');
  const [over, setOver] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const firstRef = useRef<HTMLButtonElement>(null);
  const id = useId();

  const add = (files: readonly File[]): void => {
    if (!files.length) return;
    const s = sortAdded(files);
    setPdfs((p) => [...p, ...s.pdfs]);
    // new photos join in natural order with the ones already there (a manual order is kept until more are added)
    setPhotos((p) => (s.photos.length ? [...p, ...s.photos].sort((a, b) => naturalCompare(a.file.name, b.file.name)) : p));
    setRejected((r) => [...r, ...s.rejected]);
    setTab('files');
  };

  // the dropped files are taken once (StrictMode runs effects twice in development)
  const initial = useRef(initialFiles);
  useEffect(() => {
    const files = initial.current;
    initial.current = undefined;
    if (files?.length) add(files);
    firstRef.current?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, on open
  }, []);

  useEffect(() => {
    const esc = (e: KeyboardEvent): void => {
      if (e.key === 'Escape' && !busy) onClose();
    };
    document.addEventListener('keydown', esc);
    return () => document.removeEventListener('keydown', esc);
  }, [busy, onClose]);

  const move = (i: number, d: -1 | 1): void =>
    setPhotos((p) => {
      const j = i + d;
      if (j < 0 || j >= p.length) return p;
      const n = [...p];
      [n[i], n[j]] = [n[j]!, n[i]!];
      return n;
    });

  const hasText = !!text.trim();
  const count = pdfs.length + (photoMode === 'one' ? (photos.length ? 1 : 0) : photos.length) + (hasText ? 1 : 0);
  const total = pdfs.length + photos.length + (hasText ? 1 : 0);

  const start = async (): Promise<void> => {
    if (!total || busy) return;
    setError('');
    setBusy({ done: 0, total });
    let batch: ImportBatch | null = null;
    try {
      batch = await libraryApi.createImport({ redact_names: redact, photos: photoMode });
      const group = photoMode === 'one' && photos.length > 1 ? `photos-${batch.id}` : null;
      const items: ImportItem[] = [];
      let done = 0;
      const step = (item: ImportItem): void => {
        items.push(item);
        setBusy({ done: ++done, total });
      };
      for (const e of pdfs) step(await libraryApi.uploadFile(batch.id, e.file));
      for (const e of photos) step(await libraryApi.uploadFile(batch.id, e.file, group));
      if (hasText) step(await libraryApi.uploadText(batch.id, text, title));
      const started = await libraryApi.startImport(batch.id);
      onStarted(started, items);
    } catch (err) {
      if (batch) void libraryApi.cancelImport(batch.id).catch(() => {});
      setBusy(null);
      setError(
        err instanceof LessonFailed
          ? err.reason === 'http_413'
            ? '有文件太大了：PDF 最多 100 MB、200 页，照片 40 MB。'
            : err.reason === 'not_found'
              ? TOO_OLD_TEXT
              : studentText(err.message)
                ? err.message
                : '导入没开始，再试一次。'
          : '导入没开始，再试一次。',
      );
    }
  };

  const onDrop = (e: DragEvent): void => {
    e.preventDefault();
    e.stopPropagation();
    setOver(false);
    add([...e.dataTransfer.files]);
  };

  return (
    <div className="modal-scrim" onPointerDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal lib-import" role="dialog" aria-modal="true" aria-labelledby={`${id}-h`} data-testid="import-dialog">
        <h2 id={`${id}-h`}>导入试卷</h2>
        <div className="lib-tabs" role="tablist" aria-label="导入方式">
          <button ref={firstRef} type="button" role="tab" aria-selected={tab === 'files'} aria-controls={`${id}-files`} onClick={() => setTab('files')}>
            文件
          </button>
          <button type="button" role="tab" aria-selected={tab === 'text'} aria-controls={`${id}-text`} onClick={() => setTab('text')}>
            粘贴整卷文字
          </button>
        </div>

        {tab === 'files' ? (
          <div id={`${id}-files`} role="tabpanel" className="lib-tabpanel">
            <div
              className={`lib-drop${over ? ' over' : ''}`}
              onDragOver={(e) => {
                e.preventDefault();
                setOver(true);
              }}
              onDragLeave={() => setOver(false)}
              onDrop={onDrop}
            >
              <p>把 PDF 或照片拖到这里，或者</p>
              <button type="button" className="lc-secondary" onClick={() => fileRef.current?.click()}>
                选择文件
              </button>
              <input
                ref={fileRef}
                type="file"
                multiple
                accept="application/pdf,image/*"
                hidden
                aria-label="选择试卷文件"
                data-testid="import-files"
                onChange={(e) => {
                  add([...(e.target.files ?? [])]);
                  e.target.value = '';
                }}
              />
              <p className="lib-remark">每份 PDF 是一份卷（最多 100 MB、200 页）；照片缺省合成一份卷，按文件名排页。</p>
            </div>

            {(pdfs.length > 0 || photos.length > 0 || rejected.length > 0) && (
              <div className="lib-files" data-testid="import-list">
                {pdfs.map((e) => (
                  <div key={e.key} className="lib-file" data-kind="pdf">
                    <span className="q-tag">PDF</span>
                    <span className="lib-fname">{e.file.name}</span>
                    <span className="lib-fsize">{formatBytes(e.file.size)}</span>
                    <button type="button" className="sb-icon" aria-label={`移除 ${e.file.name}`} onClick={() => setPdfs((p) => p.filter((x) => x.key !== e.key))} disabled={!!busy}>
                      ✕
                    </button>
                  </div>
                ))}
                {photos.length > 0 && (
                  <fieldset className="lib-photos" data-testid="photo-group">
                    <legend>
                      照片 {photos.length} 张
                      <label className="cp-check">
                        <input type="radio" name={`${id}-mode`} checked={photoMode === 'one'} onChange={() => setPhotoMode('one')} />
                        合成一份卷
                      </label>
                      <label className="cp-check">
                        <input type="radio" name={`${id}-mode`} checked={photoMode === 'each'} onChange={() => setPhotoMode('each')} />
                        每张一份
                      </label>
                    </legend>
                    <ol>
                      {photos.map((e, i) => (
                        <li key={e.key} className="lib-file" data-kind="photo">
                          <span className="lib-page">{photoMode === 'one' ? `第 ${i + 1} 页` : '照片'}</span>
                          <span className="lib-fname">{e.file.name}</span>
                          <span className="lib-fsize">{formatBytes(e.file.size)}</span>
                          {photoMode === 'one' && (
                            <>
                              <button type="button" className="sb-icon" aria-label={`${e.file.name} 上移`} disabled={i === 0 || !!busy} onClick={() => move(i, -1)}>
                                ↑
                              </button>
                              <button type="button" className="sb-icon" aria-label={`${e.file.name} 下移`} disabled={i === photos.length - 1 || !!busy} onClick={() => move(i, 1)}>
                                ↓
                              </button>
                            </>
                          )}
                          <button type="button" className="sb-icon" aria-label={`移除 ${e.file.name}`} onClick={() => setPhotos((p) => p.filter((x) => x.key !== e.key))} disabled={!!busy}>
                            ✕
                          </button>
                        </li>
                      ))}
                    </ol>
                  </fieldset>
                )}
                {rejected.map((r) => (
                  <div key={r.key} className="lib-file bad" data-kind="rejected">
                    <span className="lib-fname">{r.name}</span>
                    <span className="lib-ferr">{r.error}</span>
                    <button type="button" className="sb-icon" aria-label={`移除 ${r.name}`} onClick={() => setRejected((x) => x.filter((y) => y.key !== r.key))}>
                      ✕
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        ) : (
          <div id={`${id}-text`} role="tabpanel" className="lib-tabpanel">
            <input className="lib-input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="卷名（可不填）" aria-label="卷名" maxLength={120} />
            <textarea className="lib-input lib-paste" value={text} onChange={(e) => setText(e.target.value)} placeholder="把整套试卷的文字粘贴到这里，会按题号切成一道道题。" aria-label="整卷文字" />
          </div>
        )}

        <label className="cp-check lib-redact">
          <input type="checkbox" checked={redact} onChange={(e) => setRedact(e.target.checked)} data-testid="redact-names" />
          涂掉卷头的姓名栏（姓名、班级、考号等不进题库）
        </label>
        {error && (
          <p className="cp-error" role="alert">
            {error}
          </p>
        )}
        <div className="modal-actions">
          {busy && (
            <span className="lib-uploading" role="status">
              <i className="spin" aria-hidden="true" /> 上传 {busy.done}/{busy.total}
            </span>
          )}
          <button type="button" onClick={onClose} disabled={!!busy}>
            取消
          </button>
          <button type="button" className="primary" onClick={() => void start()} disabled={!total || !!busy} data-testid="import-start">
            开始导入{count > 0 ? `（${count} 份卷）` : ''}
          </button>
        </div>
      </div>
    </div>
  );
}
