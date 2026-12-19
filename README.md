# Bell Tower

Shared to-do lists for events, with pagers. Part of Hamlet.

**Project → Lists → Sections (optional) → Tasks.** A project groups every list for one
event or job; a list can also stand on its own. Who sees a list, and which pager follows
it, is decided per list. Tasks have an assignee, a due time, notes, subtasks, comments, a
tag and a note of where they came from. Other Hamlet apps (Town Hall, Pavilion) send
their tasks here through the API, and small devices called pagers show and buzz for them.

## Running it

```sh
python -m venv .venv
.venv/bin/pip install -r requirements.txt          # .venv/Scripts/pip on Windows
python manage.py migrate
python manage.py createsuperuser                   # the first admin
python manage.py runserver                         # web UI + API + MCP
python manage.py runscheduler                      # housekeeping loop (separate process)
python manage.py test
```

`runscheduler --once` runs one housekeeping pass and exits, if you'd rather drive it from
cron. In production, run `python manage.py collectstatic` at build time (`nixpacks.toml`
does); WhiteNoise serves the files.

## The screens

| Path | What |
| --- | --- |
| `/` | My tasks: what's assigned to you, by project or by date |
| `/projects/` | Projects and lists: search, filter by where they came from, archived ones |
| `/projects/<id>/` | A project: its lists, pagers and activity |
| `/lists/<id>/` | A list, with or without sections |
| `/tasks/<id>/` | A task: assignee, due, section, tag, subtasks, notes, comments, send to pager |
| `/pagers/`, `/pagers/<slug>/`, `/pagers/jingles/` | Pagers, one pager's settings, the jingle editor (admins and planners) |
| `/apps/` | Connected apps, API keys and recent calls (admins) |
| `/settings/` | Organization, archiving, section templates, pager defaults, people (admins); your own password and token (everyone) |
| `/admin/` | Django admin |

## Who can do what

Across the organization (Settings › People):

- **Admins** do everything, including Settings, Connected apps and people. An admin is a
  Django staff user; `createsuperuser` makes the first one.
- **Planners** see and manage every project, list and pager.
- **Members** see only the lists shared with them. Anyone can make a list of their own.

Inside a list, members see its tasks, check them off, comment, and take a task on (or let
go of one they hold). People with "Can edit" on a list, and all admins and planners, also
add, change, assign and delete tasks, and manage the list, its sections and who it's
shared with. The rules live in `tasks/permissions.py` and apply to the web UI, the API
and MCP alike.

## Housekeeping

`runscheduler` does this every few minutes (Settings › Archiving):

- A project archives itself a number of days (2 unless changed) after its end date.
  Projects with no dates never do.
- A list on its own archives once every task in it has been done for 7 days (lists made
  with `persistent: true` never do).
- Projects marked "start fresh each night" (daily checklists) get every task un-checked
  overnight, and never archive themselves.
- Archived projects and lists can be restored from the Projects page. Nothing is deleted
  unless "Delete archived projects for good" is switched on.

## REST API

Send `Authorization: Bearer <key>`. A key is a personal token (Settings › Your account,
or `POST /api/auth/token/` with `username` and `password`), a key made on the Connected
apps page, or one an app got by connecting (below). The API is browsable at `/api/` when
signed in.

| Path | What |
| --- | --- |
| `/api/projects/` | Projects. `?archived=true` for archived ones. `POST …/<id>/archive/`, `…/restore/` |
| `/api/lists/` | Lists. `?project=<id>`, `?archived=true`. `POST …/<id>/members/`, `…/merge/` |
| `/api/sections/` | Sections of lists |
| `/api/tasks/` | Tasks. `GET`/`POST …/<id>/comments/`, `POST …/<id>/page/` (send to pager) |
| `/api/users/?search=` | Active usernames, for sharing pickers |
| `/api/me/` | Who the key acts as |

**Projects.** Create with `name` and optionally `starts_on`, `ends_on`, `location`,
`schedule_note`, `resets_nightly`, `source_label`, `source_url`, and `lists`: lists to
make inside it in one go, each with `name`, `kind` (`list`, `planning` or `role`),
`sections` (names), `users`, `admins`, `source_label`, `source_url`. A project made with
an app's key shows as coming from that app.

**Lists.** `project` is optional. `users` and `admins` are usernames. `members` gives
each member's username, name, email and role; `is_admin` says whether you can manage the
list. `POST /api/lists/<id>/members/` with `email` (or `username`) and `admin` adds
someone or changes their role; `DELETE /api/lists/<id>/members/<username>/` removes them.
`POST /api/lists/<id>/merge/` with `list` folds another list into this one.

**Tasks.** Fields: `title`, `description` (notes), `completed`, `due_at`, `all_day` (due
on that day rather than at that time), `list`, `section`, `parent` (makes it a subtask),
`position`, `tag`, `assignee` (username). Read-only: `is_overdue`, `came_from`,
`paged_at`, `subtasks`, `completed_at`. Changing `list` moves a task with its subtasks.
Filters: `?list=`, `?project=`, `?section=`, `?completed=true|false`, `?active=true`
(open, in lists that aren't archived), `?overdue=true`, `?assignee=me|none|<username>`,
`?since=<ISO datetime>` (created after).

### Changes from the earlier API

- `expires_at` on tasks is now `due_at`. Tasks are no longer deleted when that time
  passes; they show as overdue.
- Completed tasks and empty lists are no longer deleted after a while. Finished things
  are archived (see Housekeeping), and the `BELLTOWER_*_RETENTION_MINUTES` settings are
  gone.
- Admins and planners see every list, not only the ones they're a member of.
- List responses have new fields (`project`, `kind`, `sections`, `archived`, counts).

### Connecting an app

Apps get an API key through a small OAuth-style handshake instead of copy-pasted tokens
(details in `accounts/connect.py`):

1. `GET /.well-known/belltower` returns the endpoints.
2. The app sends the browser to `/connect/authorize/?client_name=…&redirect_uri=…&state=…`;
   the person signs in and approves (always asked, even when already signed in).
3. Bell Tower redirects to `redirect_uri?code=…&state=…` (or `?error=access_denied`).
4. The app POSTs `code` + `redirect_uri` to `/connect/token/` and gets `{"api_key", "username"}`.
   Codes last five minutes and work once.

The app then acts as the person who approved it. On **Connected apps** an admin can
switch off parts of that per app (create projects and lists, add and remove people,
archive projects, reset lists on a schedule), disconnect it, and see its recent calls. An
app can revoke its own key with `POST /api/connect/revoke/`.

**Accounts for an app's people.** If the connected account is an admin, the app can also
link its users to Bell Tower accounts (`POST /api/users/link/` with `email`: finds the
account with that email or creates one without a password) and hand them one-time sign-in
links (`POST /api/users/<username>/login-link/` with `next`, a path). Links last two
minutes, work once, and are never issued for admins. See `accounts/provisioning.py`.

Session and CSRF cookies are named `belltower_sessionid` / `belltower_csrftoken`, so
running Bell Tower next to another Django app on the same host doesn't sign you out of
the other one.

## Pagers

A pager is a small device (for example an ESP32 with a screen, three buttons and a
buzzer). Each one follows a list, one section of a list, or one person's tasks. Its
settings page decides what's on the screen, which jingle plays for a new task, an overdue
task and a reminder, and its quiet hours. **The firmware isn't in this repository yet**;
this is the server side it will talk to (`pagers/api.py`):

| Call | What |
| --- | --- |
| `POST /api/pagers/pair` | A new pager sends `model`, `buzzer` (`passive` or `active`), `firmware`; gets a six-digit `code` to show and a `device_secret` |
| `POST /api/pagers/pair/claim` | With `device_secret`: `202` until someone types the code on the Pagers page, then once `200` with `slug`, `token`, `tasks_url`, `ack_url` |
| `GET /api/pagers/<slug>/tasks` | What to draw (`pager`, `tasks`, `open`, `quiet`) and which `sounds` to play now. Optional `?battery=92&firmware=0.3.1` |
| `POST /api/pagers/<slug>/ack` | The middle button: `{"task": 12}` acknowledges; with `"done": true` (and "Let the pager check tasks off" on) marks it done |

The pager sends `Authorization: Bearer <token>`. Each sound is sent once per task. During
quiet hours sounds wait, except overdue ones if the pager allows them. A jingle is 16
steps of one note each; a passive buzzer gets
`{"type": "tones", "notes": [[hz, ms], …]}` (0 Hz is a rest) and an active buzzer, which
can only beep, gets `{"type": "beeps", "pattern": [ms, -ms, …]}` (negative is silence).
An admin's or planner's API key can read the tasks address too (for a kitchen display,
say) without using up the pager's sounds. "Add pager" on the Pagers page makes a pager
with a device key by hand, for testing without pairing.

## Connecting an AI agent

```sh
claude mcp add --transport http belltower http://localhost:8000/mcp \
  --header "Authorization: Bearer <token>"
```

Tools: `list_projects`, `create_project`, `archive_project`, `list_lists`, `create_list`,
`rename_list`, `add_section`, `merge_lists`, `delete_list`, `list_tasks`, `create_task`,
`update_task`, `complete_task`, `take_task`, `move_task`, `add_comment`,
`send_task_to_pager`, `delete_task`.

## Configuration (environment variables)

| Variable | Default | |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | dev key | Set in production |
| `DJANGO_DEBUG` | `1` | With it on, a local `db.sqlite3` is used |
| `DATABASE_URL` | | The database when debug is off |
| `DJANGO_ALLOWED_HOSTS` | | Comma-separated |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | | Comma-separated, with scheme |
| `DJANGO_TIME_ZONE` | `UTC` | Only the starting value; the time zone is set in Settings |
| `BELLTOWER_CLEANUP_INTERVAL_SECONDS` | `300` | How often `runscheduler` runs |
| `OIDC_PROVIDER_NAME` | `Authentik` | The name on the "Sign in with …" button |

The organization's name, archiving rules, section templates and pager defaults are on the
Settings page, not in the environment.

## Single sign-on with Authentik (optional)

Email or username and password always work. To add a "Sign in with …" button next to them:

1. In Authentik, create an **OAuth2/OpenID Provider** (confidential client, signing key
   set so tokens are RS256) and an **Application** using it. Redirect URI:
   `https://<belltower-host>/oidc/callback/`.
2. Set:

   ```sh
   OIDC_ENABLED=1
   AUTHENTIK_URL=https://auth.example.com
   AUTHENTIK_APP_SLUG=belltower          # the application's slug
   OIDC_RP_CLIENT_ID=...
   OIDC_RP_CLIENT_SECRET=...
   ```

SSO users are linked by Authentik's `sub` claim (see `accounts.SsoIdentity`). On first SSO
login, an existing local account with the same username is linked; otherwise a new user
is created as a member. Individual endpoints can be overridden with `OIDC_OP_*_ENDPOINT`
variables.

## Releases

Release Please keeps a release pull request open on `main` and writes `CHANGELOG.md`
from commit messages; see "Commits and releases" in `CLAUDE.md`.
