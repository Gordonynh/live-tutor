// Sending a problem from the chat home (src/chat): the composer, then the session it makes. Tests that send problems
// delete their sessions afterwards (the tutor's real data/sessions.db is used): call `dropSessions` in an afterEach.
import { expect, type APIRequestContext, type Page } from '@playwright/test';

const made: string[] = [];

export interface Sent {
  session: string;
  lesson: string;
  material: string | null;
}

/** Sends a problem (text, or the path of a photo / PDF) from the home composer; returns the new session and lesson. */
export async function sendProblem(page: Page, input: { text?: string; file?: string }, home = '/'): Promise<Sent> {
  await page.goto(home);
  if (input.text !== undefined) await page.getByRole('textbox', { name: '题目' }).fill(input.text);
  if (input.file !== undefined) await page.locator('input[type=file]').setInputFiles(input.file);
  await page.getByRole('button', { name: '开始备课' }).click();
  await expect(page).toHaveURL(/[?&]s=s[0-9a-f]{12}/, { timeout: 30_000 });
  const session = new URL(page.url()).searchParams.get('s')!;
  made.push(session);
  const card = page.getByTestId('lesson-card');
  await expect(card).toHaveAttribute('data-lesson', /^l[0-9a-f]{10}$/);
  const lesson = (await card.getAttribute('data-lesson'))!;
  const detail = (await (await page.request.get(`/api/sessions/${session}`)).json()) as { messages: { kind: string; material_id?: string | null }[] };
  const material = detail.messages.find((m) => m.kind === 'problem')?.material_id ?? null;
  return { session, lesson, material };
}

/** The standalone lesson page of a sent problem (as the home page used to open it). */
export const lessonUrl = (s: Sent, extra = ''): string => `/?lesson=${s.lesson}${s.material ? `&material=${s.material}` : ''}${extra}`;

/** Sends a problem and opens its standalone lesson page at once (it streams while being prepared). */
export async function sendAndOpen(page: Page, input: { text?: string; file?: string }, extra = ''): Promise<Sent> {
  const s = await sendProblem(page, input);
  await page.goto(lessonUrl(s, extra));
  return s;
}

export function remember(id: string): void {
  made.push(id);
}

/** Deletes the sessions this worker made (their lessons stay; the uploaded-lesson prune clears them later). */
export async function dropSessions(request: APIRequestContext): Promise<void> {
  for (const id of made.splice(0)) await request.delete(`/api/sessions/${id}`);
}

/**
 * Why a test that needs real lesson audio cannot run, or null when it can: a lesson prepared with `--tts silent`
 * (DEVELOPMENT.md's second stack) has no audio file on any sentence. Unknown when the tutor does not answer (null:
 * the test's own checks report that).
 */
export async function silentLesson(request: APIRequestContext, id: string): Promise<string | null> {
  const state = (await request.get(`/api/lessons/${id}`).then((r) => (r.ok() ? r.json() : null), () => null)) as {
    status?: string;
    lesson?: { stanzas: { utts: { audio: string | null }[] }[] } | null;
  } | null;
  if (state?.status !== 'ready' || !state.lesson) return null;
  const utts = state.lesson.stanzas.flatMap((s) => s.utts);
  return utts.length && utts.every((u) => !u.audio) ? `lesson ${id} is silent (prepared with --tts silent): this test needs real audio (tutor-prep ${id} with a voice)` : null;
}

/** Now, in the server's evidence clock (seconds): pass it to `dropEvidenceSince` at the end. */
export const evidenceClock = (): number => Date.now() / 1000;

/**
 * Deletes the default learner's evidence recorded since `since` (graded checks and quiz answers of guided learning
 * land there), so learner.spec's 「依据 1 条」 still holds on the next run of the suite.
 */
export async function dropEvidenceSince(request: APIRequestContext, since: number): Promise<void> {
  const list = (await request.get('/api/learners').then((r) => (r.ok() ? r.json() : []), () => [])) as { id: string; default?: boolean }[];
  const me = list.find((l) => l.default);
  if (me) await request.post(`/api/learners/${me.id}/evidence/delete`, { data: { after: since } });
}
