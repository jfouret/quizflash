# Operations

## Authentication and sessions

- **Local mode** (no `OIDC_ISSUER`): email/password accounts. Passwords are hashed with scrypt. Login attempts are throttled per client IP and email (5 failures per 15 minutes, in-memory per process). Bootstrap the first admin with `uv run python -m app.cli create-admin --email ...`.
- **OIDC mode** (`OIDC_ISSUER` set): `/login` only offers single sign-on (authorization code + PKCE); password login and `/signup` return 404. Users are matched on the `(iss, sub)` pair only, never by email; a new identity whose email is already taken is refused. The role is re-synced from `OIDC_ROLE_CLAIM` at every login (`admin` when it contains `OIDC_ADMIN_ROLE`), and a role change revokes existing sessions. Register `https://<host>/auth/oidc/callback` as redirect URI.
- **Registration policy** (admin setting): `open` (active immediately), `approval` (default; an admin validates the account), or `closed`. It applies to OIDC first logins too; IdP admins are always active.
- **Sessions** are server-side. The cookie holds a random opaque token (only its SHA-256 is stored), is `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`, and named `__Host-session`. A fresh token is issued at every login; logout deletes it. Sessions expire after `SESSION_IDLE_HOURS` of inactivity or `SESSION_MAX_HOURS` in total. Suspending, deleting, or changing the role of a user revokes all their sessions.
- **CSRF**: every unsafe request (`POST`, `PATCH`, `DELETE`) needs the per-session token, sent as the `X-CSRF-Token` header or a `csrf_token` form field, and a cross-site `Origin` header is rejected. `GET /api/auth/me` returns the token for API clients; pages embed it.
- The REST API accepts **only** the browser session. Bearer tokens are rejected there.

## Perimeter rules

| Resource | Owner | Follower (public deck) | Any user (public deck) | Others / admins (private deck) |
|---|---|---|---|---|
| Read deck, cards | yes | yes | yes | 404 |
| Train (`/api/study/*`), stats | yes | yes | 403 until followed | 404 |
| Edit or delete deck, cards | yes | 403 | 403 | 404 |
| Copy | yes | yes | yes | 404 |

Settings, tags, tokens, schedules, answer logs, and stats are always per user: an owner never sees followers' answers. Unpublishing a deck cuts followers' access (their progress stays dormant); deleting it removes every learner's progress.

## HTTP API

All API routes are prefixed with `/api` and require a session (401 otherwise).

### Decks

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/decks` | List decks |
| `POST` | `/api/decks` | Create deck |
| `GET` | `/api/decks/{id}` | Get deck |
| `PATCH` | `/api/decks/{id}` | Update deck (including `eval_mode` override) |
| `DELETE` | `/api/decks/{id}` | Delete deck and all cards, states, and logs |

| `POST` | `/api/decks/{id}/follow` | Follow a public deck |
| `DELETE` | `/api/decks/{id}/follow` | Unfollow |
| `POST` | `/api/decks/{id}/copy` | Copy a readable deck into a new private deck you own |
| `GET` | `/api/public/decks` | Public decks with owner name, card count, and whether you follow them |

Deck fields include `scheduler` (`fsrs` or `sm2`), `scheduler_params`, an optional `eval_mode` (`ai_preselect` or `ai_assess`) that overrides the user setting, `visibility` (`private` or `public`), `owner_id`, and `source_deck_id` for copies.

### Cards

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/cards?deck_id=&tag=` | List cards, optional filters |
| `POST` | `/api/cards` | Create card |
| `GET` | `/api/cards/{id}` | Get card |
| `PATCH` | `/api/cards/{id}` | Update card |
| `DELETE` | `/api/cards/{id}` | Delete card, state, and logs |
| `GET` | `/api/cards/{id}/media` | The question image |
| `GET` | `/api/cards/{id}/target` | The response image of a click card |
| `GET` | `/api/cards/{id}/target/zones` | Its zones: the mask PNG, or the bare shapes of an SVG |

A card carries `question`, `answer`, optional `details`, optional `expected_time_s`, and tags (many-to-many).

### Tags

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/tags` | List tags |
| `DELETE` | `/api/tags/{id}` | Delete tag and its card links |

### Study

A study session does not start on its own: the user picks one or more decks and optional tags, then presses **Start**. Both `deck_id` and `tag` query parameters may be repeated; a card is included when it belongs to one of the given decks and carries at least one of the given tag names (no `deck_id` means every trainable deck). `GET /api/study/tags` lists the available names for the current selection, including tags on followed decks; the menu refreshes them, and the due count, when the selection changes.

Each answer is graded on its deck's scale: integer levels from `0` to `grading_scale.max`. New decks start on the shipped notation, `0..5` labelled `0=False or absent, 1=Bad, 2=Average, 3=Better than average, 4=Good, 5=Perfect`; both the maximum and the labels are per deck, and labels are optional and may cover only some levels. The judge is told the scale, and the level is mapped to the scheduler's fixed `1..4` quality before rescheduling. Changing a deck's `grading_scale` is refused once any learner has answered a card of that deck; copy the deck to start a new scale.

Batch mode is a per-user setting (`batch_enabled`, `batch_size`, default on at 5). The study view fetches up to `batch_size` due cards with `GET /api/study/batch`, then answers them back to back. After each submission the review is judged and saved in the background while the next card is shown; a voice answer is transcribed in the background too, and the teacher explanation and its speech are prefetched. A review card whose background work is still running says so and lets **Next** move on; the card fills in when that work lands, if the user is still on it. After the last card the view loops back over the batch, showing each explanation and waiting for **Next** (or Enter) before the next one. A judge failure pauses that card for a manual rating during the review loop. The review card repeats the question it belongs to, above the answer that was judged. When every card in the batch has been reviewed, a completion screen offers **Continue** (a new batch with the same decks and tags) or **Back to menu**. When batch mode is off, the view falls back to the single-card flow. With **Read questions aloud** on (per-user setting `auto_speak_questions`, also a button on the study page), each question is spoken when its card appears, the questions two cards ahead are synthesized in advance, and the recording starts when the clip ends instead of when the card appears. While a recording or a clip runs, a pause control sits next to it (the recorder pauses the recording and freezes its elapsed counter; the floating player pauses or stops the spoken clip, and Space toggles the same thing), and both meters draw the same mirrored bars inside a framed box. The microphone is authorized and tested on the start screen before the session (the **Microphone** panel, shown when voice answers are allowed): an explicit button asks for permission, an optional test records three seconds and plays them back through the same meter, and **Start** works either way. The answer phase is the only phase that touches the microphone: entering the review releases it and stops every track, and a single-card review does the same for that card. The screen wake lock is held while a clip plays or a recording runs, so a phone does not sleep mid-answer. Every transport control is an icon button that carries its label for screen readers and tooltips: the recorder is a mic that becomes a stop square, the recorder pause toggles between pause and play, the player bar pauses, resumes and stops, and the review panel repeats the question with its own play button. That button plays the clip cached for the record, and the explanation button plays the explanation that is on screen (reusing the prefetched clip when there is one) rather than running the teacher again.

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/study/next?deck_id=&tag=` | Next due card, or `null` when the queue is empty |
| `GET` | `/api/study/batch?size=&deck_id=&tag=` | Up to `size` due cards (max 50), for the batch flow |
| `GET` | `/api/study/tags?deck_id=` | Distinct tag names available for the current deck selection |
| `GET` | `/api/study/due?deck_id=&tag=` | `{count}` of due cards under the current filters |
| `POST` | `/api/study/transcribe` | Multipart audio upload, remote STT, editable transcript |
| `POST` | `/api/study/answer` | Judge, confirm, or save a review |
| `POST` | `/api/study/explain` | Teacher explanation; with a matching `log_id` it is stored with that answer |
| `POST` | `/api/study/speak` | Synthesize `{text, vocal}` to audio without re-running the teacher |

`/api/study/answer` behavior by mode:

- `ai_assess`: the judge result is persisted immediately by default. With `preview: true`, it returns `status: "pending"` without persisting; a second call with `confirmed: true` and the final `rating`/`is_correct` persists it. The study UI uses this preview so the input can be corrected and judged again before saving.
- `ai_preselect`: the first call returns `status: "pending"` with the AI proposal; a second call with `confirmed: true` and the final `rating`/`is_correct` persists it.
- Multiple-choice and click cards never reach the judge: the server grades them and saves at once (mode `choice` or `click`), whatever `rating` or `confirmed` say; `preview: true` still grades without saving. Send `selected: [indices]` for choices, or `click: {x, y, classes}` for a click, with `x` and `y` in fractions of the image (0 to 1) and, for an SVG, the classes of the shape clicked. No click is graded wrong.
- Judge failure: the first call returns `status: "fallback_required"` with a single-use `fallback_token`; a manual rating is then saved as mode `self_fallback`.

### Stats, history and settings

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/stats?scope=deck|card|tag&id=` | Aggregates: total, correct, incorrect, correct rate, average response time, counts by mode |
| `GET` | `/api/stats/breakdown?group=card|tag&deck_id=` | Per-card or per-tag mean rating, mean normalized out of 10, and correct rate |
| `GET` | `/api/history?deck_id=&limit=&offset=` | Your past answers, newest first, with rating, feedback and stored explanation |
| `DELETE` | `/api/history?deck_id=` | Delete your history, for one deck or everywhere (no `deck_id`) |
| `GET` | `/api/settings` | Your settings |
| `PATCH` | `/api/settings` | Update evaluation mode, voice auto-judging, languages, and daily limits |
| `GET` | `/api/settings/tokens` | Your MCP tokens (metadata only) |
| `POST` | `/api/settings/tokens` | Create an MCP token; the raw value is returned once |
| `DELETE` | `/api/settings/tokens/{id}` | Revoke an MCP token |
| `GET` | `/api/auth/me` | Current user and CSRF token |

### Admin (role `admin`, 403 otherwise)

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/admin/users` | List users |
| `PATCH` | `/api/admin/users/{id}` | Set `status` (`pending`, `active`, `disabled`) or `role` (local mode only) |
| `DELETE` | `/api/admin/users/{id}` | Delete a user, their decks, and all their progress |
| `GET`/`PATCH` | `/api/admin/settings` | `registration`, `allow_public_decks`, `teacher_allowed`, `voice_allowed`, `default_settings` (applied to new users) |
| `POST` | `/api/admin/decks/{id}/unpublish` | Make a public deck private |

Admins cannot modify their own account, and the last active admin cannot be removed. `teacher_allowed: false` and `voice_allowed: false` override every user's settings.

Agent models, base URLs, voices and prompts are configured on `/admin/agents` (HTML only). Each step stores the *name* of its API key environment variable; key values are read from the environment at request time and are never stored in the database or shown in the UI. Saving a step fails when neither the named variable nor `OPENROUTER_API_KEY` is set. A **Restore default prompts** button resets the two prompt fields of the current step to the shipped defaults. The Verbalizer step is optional and only runs when a user enables a vocal-ready setting.

TTS audio is streamed from OpenRouter to the browser: the server opens the provider request and reads its first chunk before it answers, so a provider failure is still a `502` rather than an empty `200`, then proxies the audio bytes as they arrive and the study view starts playback before the clip is complete (falling back to buffering the whole clip when the browser cannot stream that format). A transient upstream failure (429, 5xx, timeout) is retried twice, waiting 1 s then 3 s, and a short `Retry-After` header is honoured.

## MCP endpoint

The FastMCP server is mounted at `/mcp` (stateless streamable HTTP, JSON responses). Every request needs a personal token created on `/settings`:

```
Authorization: Bearer qd_...
```

Tokens never expire, are stored hashed, are shown only once, and act with exactly the owner's perimeter. Revoke them from `/settings`; a suspended user's tokens stop working. Browser cookies are not accepted on `/mcp`.

Tools:

- `list_decks`, `get_deck`, `create_deck`, `update_deck`, `delete_deck`
- `list_cards`, `get_card`, `create_card`, `update_card`, `delete_card`
- `list_tags`
- `list_due(deck_id?)`
- `get_stats(scope, target)` — `target` is a deck/card ID or tag name
- `explain_card(card_id)`
- `list_public_decks`, `follow_deck(deck_id)`, `copy_deck(deck_id)`

Example client URL: `http://127.0.0.1:8000/mcp/`.

### Card types through MCP

`create_card` always needs `deck_id` and `question`. What else is sent decides how the card is answered:

| Card | Fields | Graded by |
|---|---|---|
| Free text or voice | `answer` | AI judge |
| Multiple choice | `choices: [{"text", "correct"}]` (`answer` is derived) | Server |
| Click on an image | `answer`, `target`, and `target_mask` or `target_classes` | Server |

Any card can also have a question image (`media`, `media_alt`). Images are data URIs, `data:image/png;base64,...`: PNG, JPEG, WebP or GIF up to 10 MB, SVG up to 1 MB. They cannot be read back through MCP (`get_card` only returns `has_media` and `has_target`), so an agent should keep its source files.

**Click card on an SVG.** Name the shapes with classes, and list the right ones. This SVG, base64-encoded into `target`:

```xml
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">
  <rect class="right-atrium" x="10" y="10" width="80" height="80" fill="#69c"/>
  <rect class="left-atrium" x="110" y="10" width="80" height="80" fill="#c66"/>
</svg>
```

```json
{
  "deck_id": 1,
  "question": "Click the right atrium",
  "answer": "Right atrium",
  "target": "data:image/svg+xml;base64,...",
  "target_classes": ["right-atrium"],
  "target_alt": "Two chambers of the heart, side by side"
}
```

- A class may be on a shape or on a `<g>` around it. A click on any listed class is right.
- The topmost shape with a class wins; unclassed shapes and text let the click through.
- Give the wrong shapes a class too: the one clicked is kept in the history and given to the teacher.
- Set a `viewBox`. Shapes placed or hidden by CSS, or drawn with `<use>`, cannot be clicked.

**Click card on a photo.** Send `target` with `target_mask`, a black and white image with the same proportions (any size, PNG is best): white where a click is right, black or transparent elsewhere. A photo is masked as it is seen, after its EXIF rotation.

**Corrections with `update_card`:**

| To | Send in `data` |
|---|---|
| Fix a wrong zone | `target_mask` alone (photo) or `target_classes` alone (SVG); it replaces the previous one |
| Replace the image | `target` with its own mask or classes; the previous ones are dropped |
| Go back to free text | `target: ""` |
| Turn a multiple-choice card into a click card | `choices: []`, `answer` and the `target*` fields |

A card that could not be graded is refused with the reason: missing mask or classes, a class no shape has, different proportions, or a mask of a single colour.

## Study flow (voice)

1. `GET /api/study/next` returns the card and starts the browser timer.
2. If the Permissions API reports an authorized microphone, recording starts automatically; otherwise the Record voice button requests access. An elapsed-time counter is visible while recording.
3. `POST /api/study/transcribe` measures audio duration from the uploaded container, calls the remote STT API, and returns `{text, stt_duration_ms, audio_duration_ms}`.
4. The transcript stays editable. The `voice_auto_judge` setting chooses between immediate judging and waiting for transcript validation.
5. `POST /api/study/answer` sends the final answer text, `input_method: "voice"`, all timing values, and `preview: true` from the study UI.
6. The OpenRouter Decisions API (`POST /api/alpha/decisions`) maps the answer to a level on the deck's scale (`0`..`max`, default `0..4`) and to `is_correct` independently. It returns no prose feedback.
7. The teacher prompt receives the question, the expected answer, the learner text, the judgement and the rating with its label and the deck scale, and is told not to repeat the expected answer the learner already reads. The input can be corrected and judged again. In `ai_assess`, Next card saves the latest preview; in `ai_preselect`, Confirm review saves it. The deck's scheduler then reschedules the card (the level is mapped to its `1..4` quality) and an `AnswerLog` row is persisted. A teacher explanation generated with that answer's `log_id` is stored on the same row; no audio is ever written to disk.

If the STT call fails, the voice attempt is logged server-side and the user can still answer by text. Speech-to-text calls are queued and start two seconds apart, because a batch of voice answers otherwise reaches the provider as a burst and comes back rate-limited; the recording stays in the browser tab, so a transcription that still failed can be retried from the review card (**Retry transcription**), and retries wait 2 s, 5 s, then 15 s before they give up. Speech synthesis calls queue the same way, one second apart. If the judge fails or times out (5 s), manual self-assessment is offered through a single-use fallback token.

## Schedulers

- `fsrs` (default): wraps the `fsrs` package. Deck parameters: `desired_retention`, `max_interval_days`.
- `sm2`: classic SM-2. Deck parameters: `ease_start`, `min_interval_days`.

Changing a deck's scheduler resets that card's scheduler state on its next review. Low ratings (`Again`, `Hard` for SM-2) are always rescheduled by the scheduler.

## Deployment notes

- Serve over HTTPS. Behind a TLS-terminating reverse proxy, keep the original `Host` header and run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy ip>` so OIDC redirect URIs use `https`.
- Every response carries `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, `Permissions-Policy`, `Strict-Transport-Security` (when `COOKIE_SECURE=1`) and a strict `Content-Security-Policy` (`script-src 'self'`, `style-src 'self'`; no inline script, style or event handler). htmx's indicator styles are disabled through the `htmx-config` meta tag and live in `style.css`, so htmx injects nothing. The generated docs at `/docs` and `/redoc` get a relaxed policy because Swagger UI loads from a CDN.
- `GET /healthz` is public and returns `{"status": "ok", "version": "x.y.z"}`; the image uses it for its `HEALTHCHECK`. It is the only unauthenticated application route besides login, signup, the OIDC endpoints and the API docs.
- The container runs as uid 1000 and can run with a read-only root filesystem:

  ```bash
  docker run --read-only --cap-drop ALL --security-opt no-new-privileges \
    --tmpfs /data:uid=1000,gid=1000,mode=0750 --tmpfs /tmp -p 127.0.0.1:8000:8000 \
    --env-file .env ghcr.io/jfouret/quizflash:0.2.0
  ```

- Voice uploads are capped at 25 MB server-side; raise `client_max_body_size` on the reverse proxy if you proxy them.
- The login throttle and judge-fallback tokens live in process memory: run a single worker, or move them to a shared store first.
- Schema migrations are managed by Alembic (`app/migrations`) and run automatically at startup. After a model change: `uv run alembic revision --autogenerate -m "..."`. Databases from the single-user version are not migrated; start from a new file.
- Default database is `./quizdeck.db`; the Docker image uses `sqlite:////data/quizdeck.db` on a `/data` volume.
- Judge and STT endpoints are read from environment variables at runtime; no keys are stored in the database.
- `ffmpeg`/`ffprobe` must be available on bare-metal deployments for voice duration measurement.
- Config is environment-only: there is no local model download and no AI-off mode in v1.
