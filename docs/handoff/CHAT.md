# Chat client: sessions, background prep, the lesson as a side panel

User request: 「参照 DeepTutor 那样的会话管理迁移他们的代码，做成类似于 AI 聊天（ChatGPT/Claude）客户端，读题部分可有可无，上传题目后应该后台
生成，而不是逼迫用户读题并等待」.

The home page (`/`) is now a chat client. A sent problem becomes a session in the sidebar right away, and its lesson is
prepared in the background; the student stays where they are, can open or start other sessions, and is told when the
lesson is ready. Opening a lesson shows it as a large panel beside the session's thread (like a Claude artifact).
`/?lesson=<id>` (the standalone lesson page) and `/settings` are unchanged. No new dependencies.

## What the student sees

* **Sidebar** (`chat/Sidebar.tsx`): `<Logo/>` 巧课利 Chalkwise, 「新建」, a search box (titles and thread text, on the
  server), the sessions grouped 置顶 / 今天 / 昨天 / 7 天内 / 更早 by last use. Each row: title and a status mark —
  `备课中` (spinner), `可以听了` (ready and not yet opened since), `没讲成` (failed); ready-and-seen rows have no mark.
  The ⋯ menu: 重命名 (inline, Enter / blur commits, Esc cancels), 置顶 / 取消置顶, 删除 (asks 「删除这个会话？」 first).
  Collapsible (the head of the thread column then shows expand and 新建 buttons); 「模型设置」 at the bottom. Under 760 px
  it is a drawer over the page with a scrim.
* **New chat** (`/`): `<Logo size={48}/>`, 「今天想弄懂哪道题？」, the composer (textarea, 照片 / PDF, the 「先读一遍题目」
  switch, the send button named 开始备课; Enter sends, Shift+Enter is a new line, IME composition is respected), the
  general-tier hint, and the ten sample lessons as small cards (`.demo` links to `/?lesson=pXX` or `golden-pXX`).
* **After sending**: the URL becomes `/?s=<session id>` (other query parameters are kept), the session is at the top of
  the sidebar with 备课中, the thread shows the problem (text, or the uploaded page image) and the lesson card with the
  prep steps seen so far (识别题目 / 写课纲 / … from the existing `/api/lessons/{id}/events` stream) and 「备好了会在左边提醒
  你，可以先看别的。」. The list is polled every 2 s while any session prepares (30 s otherwise, and on window focus).
  When a session that is not open turns ready its row says 可以听了 and the tab title becomes `(n) 巧课利 Chalkwise`;
  opening the session clears it. Nothing plays by itself.
* **Failed**: the card says why (the existing `failureText`: 这道题暂时讲不了 / 还没有接入大模型 + 「去接入大模型」 link, …).
* **Opening the lesson**: 「开始听课」 on the card (a user gesture, so it starts playing). The thread narrows to a column
  (≤ 400 px) and the lesson takes the rest: top bar (title, stanza nav, status, ⋯ menu, ✕ 收起课堂), the outline rail
  (SchemeRail) / mic card in a slim left column when the lesson has them, the board, the bottom player. The sidebar folds
  away while the lesson is open and comes back when it closes. Under 900 px the thread goes under the lesson.
* **Questions**: in an open lesson the composer area *is* the lesson's question box (chips + input, drawn there by
  LessonPage through a portal), and the lesson's live chat lines are drawn at the end of the thread — the existing Q&A
  path (local matches, the model, voice interruptions) is unchanged. Typed questions (and chips) and their answers are
  saved to the session as they happen; a spoken question is saved (its recognised text, marked `spoken`, shown with a
  「语音」 tag) together with its answer once the answer turn ends (`chat/qaCapture.ts`). With the lesson closed, the composer is 「有问题直接问，会
  打开课堂来回答」: sending opens the lesson and asks the question once it is ready.
* **「先读一遍题目」** (`lt.pref.readFirst` in localStorage, default off): when off, the lesson panel starts at the stanza
  after the reading stanza `b0` (client side only, `startStanza` in `lesson/prefs.ts`; the lesson data is unchanged and
  the stanza nav / outline can still jump back to 读题). The switch is in the home composer and in the lesson's ⋯ menu
  (only in the panel). The standalone `/?lesson=` page always starts at the beginning, as before.

## Files

| File | Change |
|---|---|
| `packages/contracts/contracts/rest.py`, `__init__.py`, `gen.py` | `ChatStatus`, `ChatSession`, `ChatMessage`, `ChatSessionList`, `ChatSessionDetail`, `ChatSessionCreate`, `ChatSessionPatch`, `ChatMessageCreate`; regenerated `ts/index.ts` and five `schema/chat-*.schema.json`. |
| `services/tutor/tutor/sessions/store.py` (new) | `SessionStore`: stdlib `sqlite3`, `data/sessions.db` (WAL, mode 600), lazy init, one-time import of earlier user lessons. Adapted from DeepTutor. |
| `services/tutor/tutor/sessions/search.py` (new) | query normalising, excerpt around the match. Adapted from DeepTutor. |
| `services/tutor/tutor/sessions/api.py` (new) | `build_session_router(sessions, lessons)`: `/api/sessions` routes; the status comes from the LessonStore on every read. Adapted from DeepTutor. |
| `services/tutor/tutor/app.py` | creates the store, mounts the router; the lesson prune keeps lessons that sessions use. |
| `services/tutor/tutor/api/routes.py` | `build_router(…, keep=)`: the 7-day prune of uploaded lessons also skips `keep()` (the session lessons). |
| `apps/web/src/chat/ChatApp.tsx` (new) | the client: list / polling / unread / tab title, `?s=` routing (pushState, popstate), sending, the thread column, the lesson panel. |
| `apps/web/src/chat/Sidebar.tsx` (new) | the sidebar (above). Adapted from DeepTutor. |
| `apps/web/src/chat/groups.ts` (new) | day buckets (local calendar days, DST-safe) and pinned-first grouping. Adapted from DeepTutor. |
| `apps/web/src/chat/Thread.tsx` (new) | problem message, lesson card (preparing / ready / failed / missing), saved Q&A, the live slot. |
| `apps/web/src/chat/Composer.tsx` (new) | the problem composer and the question composer. |
| `apps/web/src/chat/api.ts` (new) | `sessionsApi` (list, get, create, patch, remove, append) and `sendProblem` (= `createLesson` + create session). |
| `apps/web/src/chat/samples.ts` (new) | the sample lesson list and the general-tier hint, moved out of the old `Home.tsx`. |
| `apps/web/src/chat/chat.css` (new) | all chat styles, only the tokens of `app.css` (light and dark), plus the `.app.embed` rules for the panel. |
| `apps/web/src/Home.tsx` | deleted (replaced by `ChatApp`). |
| `apps/web/src/App.tsx` | `/` renders `ChatApp`. |
| `apps/web/src/LessonPage.tsx` | optional `embed` prop (`LessonEmbed`: thread / composer slots, `onClose`, `onQa`, `autoplay`, `firstAsk`). In embed: no brand, a ✕ button, the chat log and the ask box are portalled into the chat, starts at `startStanza`, reports typed and spoken Q&A through `onQa(kind, text, spoken)` (which ones: `chat/qaCapture.ts`). Without `embed` nothing changes. The prep progress code moved to `lesson/prepInfo.tsx`. |
| `apps/web/src/lesson/prepInfo.tsx` (new) | `STEP_TEXT`, `usePrep`, `prepLine`, `PrepLine`, `PrepInfo` (moved from LessonPage, shared with the lesson card). |
| `apps/web/src/lesson/prefs.ts` | `READ_FIRST_KEY`, `readReadFirst`, `writeReadFirst`, `startStanza`. |
| `apps/web/src/lesson/Menu.tsx` | optional 「先读一遍题目」 switch (`readFirst`, `onReadFirst`). |
| `THIRD_PARTY_NOTICES.md` | six rows for the DeepTutor-derived files. |
| Tests | see below. |

## API

All JSON; ids are `s` + 12 hex. Errors: 404 for an unknown session (or an unknown / invalid lesson id on create), 422 for
bad bodies.

```
GET    /api/sessions?q=          → ChatSessionList {sessions: ChatSession[]}   pinned first, then updated_at desc;
                                   q (≤ 200 chars) searches titles and message text, each hit has `match` (an excerpt)
POST   /api/sessions             ChatSessionCreate {lesson_id, text?, material_id?, title?} → ChatSession
                                   called after POST /api/lessons started the prep; the problem and the lesson card
                                   are its first two messages
GET    /api/sessions/{id}        → ChatSessionDetail {session, messages: ChatMessage[]}
PATCH  /api/sessions/{id}        ChatSessionPatch {title?, pinned?} → ChatSession   (pinning does not move it in time)
DELETE /api/sessions/{id}        → 204; its messages go with it (ON DELETE CASCADE); the lesson files are left to the prune
POST   /api/sessions/{id}/messages   ChatMessageCreate {role: user|tutor, kind: ask|answer, text (1–4000), spoken?} → ChatMessage
```

`ChatSession`: `id, title, lesson_id, pinned, created_at, updated_at` (epoch seconds), `status` (`preparing` | `ready` |
`failed` | `missing`, computed from the lesson store on each read: ocr / model / script / tts → preparing), `reason` (the
lesson's failure reason), `match` (search only). The title: the user's name if renamed, else the lesson title once ready,
else the first 20 characters of the text (+ …) or 「图片题目」.

The voice router's `/api/sessions/{sid}/audio/{name}` (spoken answers) is a different path and is not touched.

## Data model (`data/sessions.db`)

```
sessions(id TEXT PK, title, title_set INT, lesson_id, created_at REAL, updated_at REAL, preferences_json)   -- pinned in preferences
messages(id INTEGER PK, session_id → sessions ON DELETE CASCADE, role, kind, content, material_id, lesson_id, spoken, created_at)
meta(key PK, value)                                                                                       -- imported_lessons
```

Stored: problem text or material id, lesson id, typed questions and answers, the recognised text of answered spoken
questions and their answers (`spoken = 1`; the column is added to older databases on start), titles, timestamps. Not
stored: audio, spoken turns without an answer, poll replies. Nothing logs problem, question or answer text. On first start the store imports every ready
user lesson (`l…` with `lesson.json`) as a session, once (meta key `imported_lessons`): on this machine that made 21
sessions, including the 八面体 lesson `lb85c40b0f2` and many 「四棱锥二面角」 copies left by earlier e2e runs (they can
be deleted from the sidebar).

## Tests

* pytest: `services/tutor/tests/sessions/test_session_store.py` (titles, create / get / messages, file mode, order, pin,
  rename, auto title, search, spoken messages on an older database, cascade, one-time import) and `services/tutor/tests/prep/test_sessions_api.py` (lifecycle
  with the p01 replay, unknown ids, samples, failed prep reason, the prune keeps session lessons).
* vitest: `chat/groups.test.ts` (calendar days, a DST change, grouping), `chat/Sidebar.test.tsx` (groups, marks, select,
  new, search, rename, pin, delete with confirmation, loading / empty), `chat/Thread.test.tsx` (card states, failure text,
  photo problem, live slot, the 语音 tag), `chat/qaCapture.test.ts` (which typed / spoken Q&A is kept), `chat/ChatApp.test.ts` (`newlyReady`, tab title, the readFirst pref, `startStanza`).
* e2e: `e2e/chat.spec.ts` (new): send P01 → 备课中 (the session API answers are held at preparing by `page.route`, the p01
  replay is otherwise too fast to see) → second session meanwhile → the first turns 可以听了 and the title is `(1) …` →
  open → 开始听课 → the panel plays from the stanza after `b0` (the p01 lesson's first stanza is served as `b0` for this) →
  a chip question shows in the thread and is saved → close → rename, pin, search, delete → reload keeps it; and the
  readFirst-on case. Updated: `demo.spec.ts`, `v04-flow.spec.ts`, `v05-general.spec.ts` send problems through the chat
  composer (`e2e/chat.ts`: `sendProblem`, `sendAndOpen`) and then open `/?lesson=…` as the old home page did; failure
  cases are checked on the lesson card. Every test that makes a session deletes it afterwards (`dropSessions`).

## Not done / known limits

* Spoken questions are saved only once answered: a spoken turn that is cancelled, answered by the lesson's `_fallback`
  branch, cut off by the next question or ended without a sentence saves nothing (not even the question). Poll answers
  are not saved. Audio is never stored. Sessions are per machine, no accounts.
* Sending the same problem twice gives two sessions sharing one lesson. When that lesson is ready and complete and the
  writing prompts and models have not changed, the second send links it at once without any model call (the lesson
  cache, `docs/handoff/CACHE.md`); otherwise the tutor re-runs that lesson's prep (the model-answer cache replays the
  unchanged steps), and the older session shows 备课中 again for a moment. `{"force": true}` on `POST /api/lessons`
  always re-runs it.
* Search is literal (`INSTR`), no ranking. No archive, folders or export.
* The panel's autoplay relies on the 开始听课 click; when the browser blocks audio anyway, the play button is there.
* The standalone `?lesson=` page keeps playing from `b0` (the readFirst switch only applies in the panel) so that the old
  links and tests behave as before.
* Lessons deleted by the prune leave a 「这节课的文件已经不在了」 card (status `missing`); the prune skips lessons that a
  session uses, so this only happens for files removed by hand.
