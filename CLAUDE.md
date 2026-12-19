# CLAUDE.md

Bell Tower is a Django 6 shared to-do app for events, part of the Hamlet family (Town Hall, Pavilion, Switchboard, Post Office). Structure: **Project → Lists → Sections (optional) → Tasks**. A list can also stand on its own. Small devices called **pagers** follow a list, one section or one person's tasks and buzz for them. The UI is server-rendered Django templates with one stylesheet and a little vanilla JavaScript; other apps talk to the REST API; AI agents use MCP.

## Commands

```sh
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver        # web UI + REST API + pager API + MCP
python manage.py runscheduler     # housekeeping loop (archiving, nightly resets); --once for cron
python manage.py test             # all apps
python manage.py test pagers      # one app
```

Local database: SQLite (`db.sqlite3`, not committed) when `DJANGO_DEBUG` is on; `DATABASE_URL` otherwise. Deployment uses Nixpacks (`nixpacks.toml`): `collectstatic`, `migrate`, then gunicorn with WhiteNoise serving `static/`.

## Apps

| App | Responsibility | Key models |
| --- | --- | --- |
| `tasks` | Projects, lists, sections, tasks, comments, activity, organization settings, housekeeping, the task pages | `Organization` (singleton), `SectionTemplate`, `Project`, `List`, `Section`, `Task`, `Comment`, `Activity` |
| `pagers` | Pagers, jingles, quiet hours, pairing, the device API, the pager pages | `Pager`, `Jingle`, `QuietPeriod`, `PagerNotice`, `PairingRequest` |
| `accounts` | Sign-in (password, email or username; optional OIDC), roles, connected apps and API keys, the Connected apps and Settings pages | `Profile`, `ApiKey`, `ApiCall`, `ConnectGrant`, `LoginLink`, `SsoIdentity` |
| `mcp` | MCP server at `/mcp` (hand-written JSON-RPC; tools in `mcp/tools.py`) | none |

## Rules that are easy to break

- **Who may do what** lives in `tasks/permissions.py` and applies to the web UI, the REST API and MCP alike. Admins (Django staff) do everything; planners (`accounts.Profile.planner`) manage every project, list and pager; members see only lists shared with them. `is_organizer(user)` means admin or planner. Always query with `.visible_to(user)`.
- **Connected apps** act as the person who approved them, minus the switches on the Connected apps page (`ApiKey.denied`, checked with `app_may(request, permission)`).
- **Nothing is deleted automatically** unless Settings › Archiving says so. `tasks/cleanup.py` archives ended projects and finished standalone lists, and un-checks tasks in projects that reset each night.
- **The pager device API** (`pagers/api.py`, documented at the top of that file) is a contract with firmware that isn't in this repo. Don't change its shapes casually. A sound is sent to a pager once per task (`PagerNotice`).
- `Task.due_at` with `all_day=True` means "due on that day"; the time is the end of that day in the organization's time zone.
- Times are shown and entered in the organization's time zone (`accounts/middleware.py`).

## Front end

- `templates/base.html` is the shell: the rail on desktop; a top bar and bottom tab bar on phones (860px and narrower).
- `static/belltower/app.css` holds every style, with the design's tokens as CSS variables at the top. Classes start with `bt-`.
- `static/belltower/app.js`: forms marked `data-live` post in the background and the fresh `<main>` is swapped in; `data-autosubmit` fields save on change; `data-open="id"` opens a `<dialog>`. Everything still works as plain forms without JavaScript.
- Icons, avatars and due labels come from template tags in `tasks/templatetags/bt.py`.
- Words on screen are plain and direct: say what a thing does, in sentence case.

## Commits and releases

Releases are made by Release Please (`.github/workflows/release-please.yml`) from commit messages, so every commit on
`main` must start with a [Conventional Commits](https://www.conventionalcommits.org/) type, scoped to the app or area:

- `feat(pagers): let a pager follow two lists` - something new a user can see or use (minor: 0.1.1 → 0.2.0)
- `fix(tasks): overdue chip no longer shows on done tasks` - a bug fix (patch: 0.1.1 → 0.1.2)
- `feat(api)!: …` plus a `BREAKING CHANGE: <what the person upgrading has to do>` line in the body - an upgrade that
  needs manual work: a migration that isn't automatic, a renamed or removed env setting, a removed feature, a changed
  `/api/`, pager or `/mcp` contract (a minor bump while the version is 0.x; a major one after 1.0)
- `chore:`, `docs:`, `refactor:`, `style:`, `test:`, `ci:`, `build:`, `perf:` - no release on their own

The description after the colon is what goes into the CHANGELOG, so write it for the people running Bell Tower. Never
edit `version.txt`, `CHANGELOG.md` or `.release-please-manifest.json` by hand.
