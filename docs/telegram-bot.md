# Telegram bot

`services/diffmind_tg_bot` is an aiogram 3 bot using long polling. It stores no
domain state. All linking, listing, settings and AI operations go through the
API's internal `/internal/telegram/*` endpoints authenticated with the shared
`X-Internal-Token` header.

The bot is optional: the API reports `telegram_enabled` in `GET /features` only
when both `TELEGRAM_BOT_TOKEN` and `TELEGRAM_BOT_USERNAME` are set, and the web
UI hides Telegram controls otherwise. The API and worker also need the same
`TELEGRAM_BOT_TOKEN` to send notifications and digests.

See also: [Configuration](configuration.md#telegram),
[API reference — internal endpoints](api.md#internal-telegram-api-internaltelegram),
[Worker — notifications](worker.md#send_notificationchange_id--queue-notifications).

## Configuration

Read from environment / `.env` by `diffmind_tg_bot/settings.py`:

| Variable | Default | Purpose |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | empty | BotFather token. Empty makes the bot log an error and wait forever without polling |
| `API_URL` | `http://api:8000` | API base URL the bot calls; Compose dev/prod sets `http://api:8000`. For a local API process use `http://localhost:8000` |
| `INTERNAL_TOKEN` | `change-me-internal-token` | Shared secret sent as `X-Internal-Token`; must match the API value. Compose passes the same variable to both |
| `FRONTEND_URL` | `http://localhost:8080` | Used to build the settings link in `/settings` |

`API_URL` is set by the Compose files but is not part of `.env.example`; add it
to your local environment when running the bot outside Compose. The bot's
HTTP client uses a 90 s timeout (10 s connect), disables proxy environment
variables, and requires the API to be reachable.

The bot's API client also expects the API to be configured with
`TELEGRAM_BOT_USERNAME` so `POST /users/me/telegram/link` can build the deep
link `https://t.me/<username>?start=<code>`.

## Account linking

1. A signed-in user presses **Link Telegram** on the dashboard. The frontend
   calls `POST /users/me/telegram/link`, which generates a random code, stores
   it in `users.tg_link_code` with a 15-minute expiry and returns `{code,
   deep_link, expires_at}`.
2. The UI shows the deep link. Opening it starts a chat with the bot using
   `/start <code>`.
3. The bot calls `POST /internal/telegram/link` with `{"code": ..., "tg_id": ...}`.
   On success the API stores `tg_id`, clears the link code and returns the user;
   the bot replies with a summary of available commands.
4. Invalid/expired/used codes return `404`, and the bot asks for a new link. A
   Telegram account already linked to another user yields `409` from the API;
   the bot reports the generic failure message.
5. **Unlink** on the dashboard calls `DELETE /users/me/telegram/link`, clearing
   `tg_link_code`/expiry. `tg_id` is removed automatically when Telegram
   reports the chat is forbidden (for example after blocking the bot) during a
   notification or digest delivery.

A Telegram account can be linked to at most one DiffMind user (`users.tg_id`
is unique). A user has at most one Telegram link.

## Commands

All replies are sent as Telegram HTML with `ParseMode.HTML`; dynamic values are
escaped with `html.escape`. Long replies are split into chunks of at most 4000
characters, preferring newline boundaries.

### `/start [code]`

- Without a code: explains that the bot sends tracked-page change notifications
  and instructs the user to open the DiffMind profile and press **Link
  Telegram**.
- With a code: completes linking as described above. Success reply:

  > Your Telegram account is linked. Use /pages to see tracked pages, /settings
  > for notification preferences, /mute &lt;page_id&gt; and /unmute
  > &lt;page_id&gt; to toggle page notifications, /last &lt;page_id&gt; for the
  > latest change and /ask &lt;page_id&gt; &lt;question&gt; to ask AI about the
  > history.

  Invalid/expired code: "This link is invalid or has expired. Request a new
  link in the web app."

### `/pages`

Calls `GET /internal/telegram/{tg_id}/pages`. If the Telegram account is not
linked (`404`): asks the user to link it. For an empty list: "You have no
tracked pages yet." Otherwise sends a list with one line per page:

`• #<id> <a href="<url>"><display_name or title or url></a> — <last_status or pending>[, muted][, last change: <last_change_at>]`

`last_change_at` is included when present; `, muted` is appended when
`notify_enabled` is false.

### `/settings`

Calls `GET /internal/telegram/{tg_id}/settings` and sends a read-only summary:

- Mode label: `Instant`, `Daily digest` or `Weekly digest`.
- For digest modes: `Digest time: HH:00` (user's local hour).
- For weekly mode: `Digest day: <Monday..Sunday>` (0 = Monday).
- `Quiet hours: HH:MM–HH:MM` or `Quiet hours: off`.
- `Time zone: <IANA name or UTC>`.
- A link to `<FRONTEND_URL>/settings` to change settings in the web app.

Changing notification mode, digest schedule, quiet hours or time zone is only
available in the web settings screen.

### `/mute <page_id>` and `/unmute <page_id>`

Both require a numeric page ID; otherwise they reply with
`Usage: /mute &lt;page_id&gt;` / `Usage: /unmute &lt;page_id&gt;`. The bot calls
`PATCH /internal/telegram/{tg_id}/pages/{page_id}/notifications` with
`{"notify_enabled": false}` or `true`:

- Muted: "Notifications muted for **#<id>** <title>. Use /unmute &lt;page_id&gt;
  to re-enable."
- Enabled: "Notifications enabled for **#<id>** <title>."

Muting suppresses pending notifications and excludes the page from digests;
unmuting only affects future changes. `404` means the account is not linked or
the page does not exist / is not owned by the linked user.

### `/last <page_id>`

Calls `GET /internal/telegram/{tg_id}/pages/{page_id}/last-change`. `404`
replies "Page not found or it has no changes yet." Otherwise sends:

- Header `Latest change (<created_at>)`.
- The stored `summary` if present, otherwise the diff (first 3000 characters)
  inside `<pre>`.

### `/ask <page_id> <question>`

Requires a numeric page ID followed by a non-empty question. Calls
`POST /internal/telegram/{tg_id}/ask` with `{"page_id": ..., "question": ...}`.

- `404`: account not linked or page not found.
- `503`: "AI features are not configured on this server."
- Other non-200: escaped `detail` from the response (fallback "Could not get an
  answer right now.").
- `200`: sends `answer` escaped as plain text (chunked as needed).

The API applies the same AI behaviour and rate limits as
`POST /pages/{id}/ask`: semantic retrieval when embeddings are configured,
otherwise the latest changes; AI calls are rate-limited per user.

## Error handling and logging

- Network/HTTP errors calling the API produce user-friendly "API is
  unavailable" messages and are logged; the bot never crashes on a failed
  update.
- Logging is basic `INFO` with timestamps from `diffmind_tg_bot/__init__.py`.
- If `TELEGRAM_BOT_TOKEN` is empty, `run_bot()` logs an error and idles; it
  does not exit or poll.
- Updating a message or menu is not supported; commands are plain text.

## Running

Compose runs the bot with `python -m diffmind_tg_bot`, depending on the API
being healthy. Locally:

```bash
export API_URL=http://localhost:8000
export INTERNAL_TOKEN=<same value as API>
export TELEGRAM_BOT_TOKEN=<token from BotFather>
export FRONTEND_URL=http://localhost:8080
uv run python -m diffmind_tg_bot
```

The bot calls the internal API with `X-Internal-Token`; never expose
`/internal/telegram/*` publicly (edge nginx only proxies `/api/v1/` and the API
runs on the internal Compose network in production).

For manual verification without a real bot token, unit/integration tests cover
the API side of linking, page listing, muting, last change and ask flows; the
bot itself is a thin HTTP client.
