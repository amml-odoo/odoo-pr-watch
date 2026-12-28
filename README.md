# prwatch

Watches your open GitHub pull requests, the ones assigned to you and the ones waiting on your review, records every check result,
notifies you on the desktop when a result lands, and serves a local dashboard grouped by what needs doing.

Built on the GitHub CLI (`gh`) for authentication and SQLite for state. On Linux it uses systemd user units
for scheduling and `notify-send` for notifications; on macOS, launchd agents and Notification Center. The
runtime has no Python dependencies.

## Getting started

Run the steps in order in a terminal. Every step ends with a check: if a check fails, stop and fix it before
going on. Only `gh auth login` is interactive; everything else runs unattended and can be re-run safely.

Supported: Linux with a systemd user session (Ubuntu, Debian, Fedora…) and macOS. Windows is not supported.

### 1. Prerequisites

```sh
python3 --version                      # expect 3.11 or newer; macOS: brew install python
uv --version                           # missing: curl -LsSf https://astral.sh/uv/install.sh | sh
gh auth status                         # expect "Logged in to github.com"; missing: gh auth login (interactive)
```

Linux only:

```sh
systemctl --user is-system-running     # expect "running" or "degraded"
command -v notify-send                 # optional, for notifications; missing: sudo apt install libnotify-bin
```

macOS only, optional: `brew install terminal-notifier` makes a click on a notification open the pull request.
Without it, notifications still show but clicking them does nothing.

### 2. Install

```sh
uv tool install git+https://github.com/amml-odoo/odoo-pr-watch
prwatch --version                      # expect "prwatch 0.3.0" or newer
```

### 3. Start

Run this from a shell where `gh` works: the background services keep that shell's `PATH`.

```sh
prwatch install                        # poll every 5 min + dashboard service
prwatch poll                           # first poll registers pull requests without notifying
prwatch status                         # expect your open pull requests grouped by action
curl -s http://127.0.0.1:8765/api/state | head -c 80; echo         # expect JSON starting with {"groups"
```

To check the background services: on Linux, `systemctl --user is-active prwatch-ui.service prwatch-poll.timer`
prints "active" twice. On macOS, `launchctl list | grep prwatch` lists `prwatch.ui` and `prwatch.poll`.

Then open <http://127.0.0.1:8765/>.

### Stop, update, reconfigure, remove

| Task | Commands |
|---|---|
| Stop or start the dashboard | `prwatch stop` / `prwatch start`; polling and notifications keep running while it is stopped, and it starts again at login |
| Restart the dashboard | `prwatch restart` |
| Update | **Update now** in the dashboard banner when a new release is out, or `uv tool install --force git+https://github.com/amml-odoo/odoo-pr-watch && prwatch install` |
| Change settings | dashboard **Settings**, or edit `~/.config/prwatch/config.toml` (see [Configuration](#configuration)) and run `prwatch install` |
| Remove | `prwatch uninstall && uv tool uninstall prwatch`; history stays in `~/.local/share/prwatch/` until you delete it |

### Troubleshooting

Logs are in the journal on Linux (`journalctl --user -u prwatch-ui.service`, `-u prwatch-poll.service`) and in
`~/Library/Logs/prwatch/ui.log` and `poll.log` on macOS.

| Symptom | Look at | Usual fix |
|---|---|---|
| Dashboard does not load | the dashboard log | `prwatch restart`; port taken: set `port = 8766`, then `prwatch install` |
| Board never updates | the poll log | `gh auth status`; then `prwatch install` from a shell where `gh` works |
| "Last poll failed" on the dashboard | the message next to "Poll now" | usually `gh` authentication or network |
| No desktop notifications | Linux: `command -v notify-send`; macOS: System Settings → Notifications | Linux: `sudo apt install libnotify-bin`; macOS: allow notifications for Script Editor, or for terminal-notifier if installed |
| "prwatch can't poll GitHub" notification | the error in the notification, or the poll log | `gh auth status`; on a rate limit prwatch retries on its own |
| Update banner shows "The last update failed" | the log in the banner, also in `~/.local/share/prwatch/update.log` | run the command shown in the banner in a terminal |
| `Unknown keys in …config.toml` | `prwatch config` | fix the key name; the valid keys are listed under Configuration |

## Commands

| Command | What it does |
|---|---|
| `prwatch poll [--auto] [--silent]` | Fetch pull requests, record checks, notify on changes. `--auto` skips when nothing is running and the idle interval is not over. |
| `prwatch status` | Print the board in the terminal. |
| `prwatch ui [--open] [--port N]` | Serve the dashboard. |
| `prwatch install` / `uninstall` | Add or remove the background services (systemd user units on Linux, launchd agents on macOS). Re-run `install` after changing the config. |
| `prwatch start` / `stop` / `restart` | Start, stop or restart the dashboard service. Polling and notifications keep running while it is stopped, and it starts again at login. |
| `prwatch config` | Show the effective configuration. |

## Configuration

Use **Settings** in the dashboard header, or edit `~/.config/prwatch/config.toml` directly; every key is
optional. The dashboard checks each value, writes only the keys that differ from the defaults and applies them
at once, including the timer interval. The port and the database path are read-only there: change them in the
file, then run `prwatch install`.

```toml
author_query = "is:pr is:open author:@me archived:false"
assignee_query = "is:pr is:open assignee:@me archived:false"  # listed like your own; "" disables
review_query = "is:pr is:open review-requested:@me archived:false"  # you or your teams; "" disables
reviewed_query = "is:pr is:open reviewed-by:@me -author:@me archived:false"  # for "Back to you"; "" disables
active_minutes = 5        # timer interval; a poll runs at this pace while checks are running
idle_minutes = 30         # otherwise a full poll at most this often
stale_review_days = 3     # pending reviewers turn amber after this many days
stale_pr_days = 14        # your pull requests with no activity get an "Idle" badge after this many days
theme = "auto"            # "auto" follows your system; "light" or "dark" forces one
daily_pun = "on"          # "off" hides the coding pun of the day
task_url = "https://www.odoo.com/odoo/project.task/{task_id}"  # "" hides task links
port = 8765
```

## How it decides

Each pull request lands in exactly one group, first match wins:

| Group | Rule |
|---|---|
| Resolve merge conflicts | GitHub reports a conflict |
| Fix failing checks | a check failed, errored or was cancelled, and you did not ignore it (⊘) |
| Address requested changes | a reviewer's latest review requests changes |
| Reply to comments | someone commented after your last comment, review or commit |
| Checks running | a check is still pending |
| Drafts | the pull request is a draft |
| Ready to merge | approved |
| Assign a reviewer | nobody is asked to review |
| Waiting for review | otherwise |
| Review requested from you | from the review query |
| Back to you | from the reviewed query: the author pushed commits or replied after your last review |

A check notification fires as soon as a check fails, even while others still run; a passing result waits until
every check on the commit has finished and sends one ✅. Notifications also fire when a
pull request is merged or closed, when a review request reaches you (again), when someone is waiting for your
reply and when a pull request you reviewed is back to you. The first poll only registers. Snoozed pull requests stay quiet: a date snooze until the date, a
"something changes" snooze until the check results, reviewers, unresolved threads, comments or commit change.

A pull request without checks shows **Waiting for checks** for 5 minutes after its last push, then a
**No checks reported** flag: CI should have reported by then, so its configuration needs a look. The push
time is the last commit's time, or the previous poll's time when prwatch sees a new commit arrive, so a push
of an old commit is not flagged at once. While a fresh push of yours has no checks, polls run at the fast
interval for up to 30 minutes.

The ⊘ button next to a failed check ignores that failure on the pull request's last commit: the check shows
greyed out with Undo, the pull request moves to the group it would be in without that failure, and a failure
of that check no longer sends ❌. A push clears it, since the new commit runs the checks again. The board
updates after a background poll that starts with the click.

When 3 polls in a row fail, a notification says the board stopped updating and why; another one follows when
a poll works again. When GitHub limits requests, prwatch waits 2 minutes before the next poll, doubling up
to an hour while GitHub keeps refusing; the dashboard shows the time of the next try. Review threads,
commits and checks past the first 100 are fetched with follow-up queries. Closed pull requests, events and
poll records older than 90 days are deleted after each successful poll.

"Waiting for your reply" counts comments, review comments on unresolved threads and reviews with text from
anyone but you or a bot, newer than your own last comment, review or commit.

On the dashboard:

- A pull request that is new or changed since you last clicked its row is highlighted, with a "New" or
  "Updated" label and an "unread" count on its group; clicking anywhere on the row clears it. Next to
  "Updated" the dashboard lists what changed since you last looked: New commits, Merge conflict, Conflict
  resolved, Changes requested, Approved, New comment, Threads resolved, or Moved here when the pull request
  changed group for another reason. Check results and newly requested reviewers don't mark a pull request
  as updated, since the row already shows them. What you have
  seen is kept in the browser.
- **Nudge** appears next to a reviewer who has been pending longer than `stale_review_days`. It opens the
  comment to post, editable, and posts it on the pull request from your account only after you confirm.
- The review panel shows each pull request's size (lines added and removed, files changed). Requests whose
  checks are failing or still running sort last and say so, since the code may still change.
- **Changes since your review** links to the diff between the commit you last reviewed and the current head.
- **Copy summary** copies a plain-text standup summary of every group, with failing checks, pending reviewers
  and idle pull requests, ready to paste in a team chat.

Task links come from the pull request's commit headlines (`[ADD][6815122] module: …` or `[6815122][ADD] …`),
newest commit first, so a pull request spanning several tasks links each of them. Hovering a task link lists
that task's commit headlines. The branch name and the title are not used.

Reviewers on leave get a 🌴 on their badge, with their return date on hover. The status comes from the
GitHub Reviewer Leave Status browser extension, which looks it up on odoo.com with your own browser session.
The dashboard asks the extension through `window.postMessage`, refreshes each reviewer every 30 minutes, and
shows nothing when the extension is missing or you are logged out of odoo.com. prwatch itself never contacts
odoo.com.

## Layout

```
src/prwatch/
  models.py      domain types (PullRequest, Check, Reviewer, Action, GROUPS)
  rules.py       pure rules: classification, task ids, change fingerprint
  github.py      GitHub GraphQL client and response parsing
  store.py       SQLite persistence with versioned migrations
  poller.py      fetch → diff → store → notify
  notifier.py    desktop notifications: notify-send on Linux, osascript or terminal-notifier on macOS
  dashboard.py   view model served to the UI
  server.py      local HTTP server and JSON API
  cli.py         command line entry point
  service.py     picks systemd.py on Linux or launchd.py on macOS
  systemd.py     user unit rendering and installation
  launchd.py     launch agent rendering and installation
  static/        dashboard: Primer CSS 21.5.1, Octicons, vanilla ES modules
tests/           pytest suite with fakes for GitHub and notifications
```

## API

| Method | Path | Body |
|---|---|---|
| GET | `/api/state` | Includes `"polling": true` while a dashboard poll runs, `version` with the newest release when one is out, `backoff_until` while GitHub is limiting requests, and `pun` (null when turned off) |
| POST | `/api/update` | Installs the newest release in a `prwatch-update` systemd unit (a `prwatch.update` launchd job on macOS), then runs `prwatch install`, which restarts the dashboard; 409 when no update can be installed from here |
| POST | `/api/poll` | Starts a poll in the background and returns `{"polling": true}` at once; a second call while it runs starts nothing |
| PUT | `/api/prs/{id}/snooze` | `{"days": 1..90}` or `{"days": null}` for "until something changes" |
| POST | `/api/prs/{id}/nudge` | `{"login": "alice", "body": "@alice …"}`; posts a GitHub comment |
| DELETE | `/api/prs/{id}/snooze` | |
| PUT | `/api/prs/{id}/ignored-checks` | `{"check": "ci/security", "ignored": true}`; only a failed check on the last commit; starts a poll; `false` counts it again |
| GET | `/api/config` | |
| PUT | `/api/config` | `{"values": {"stale_review_days": 5}}`; invalid values return 400 with `errors` per key |

Writes are refused from other origins.

## Contributing

Work on a branch, then open a pull request. `main` is never force-pushed and published commits are never
amended or squashed: other clones, open pull requests and release tags all point into its history.

```sh
uv sync                                # dev environment with pytest and ruff
uv tool install --editable .           # optional: run your checkout as the installed prwatch
uv run ruff check . && uv run ruff format --check .
uv run pytest
```

All three must pass before a pull request. Rules for changes:

- The runtime uses the Python standard library only; dev tools go in `[dependency-groups]`.
- Database changes append a new entry to `MIGRATIONS` in `store.py`; never edit an existing one.
- New behaviour comes with a test; GitHub and notifications are faked in `tests/factories.py`.
- The dashboard is plain ES modules and Primer CSS, with no build step; dynamic text goes through the `html`
  template in `static/js/html.js`, which escapes it.

### Releasing

Note every user-visible change under `## Unreleased` in [CHANGELOG.md](CHANGELOG.md) as you make it. To
release, run `scripts/release.sh 0.4.0` from a clean `main` that matches `origin/main`. It runs the checks, sets
the version in `pyproject.toml`, `src/prwatch/__init__.py` and `uv.lock`, turns `## Unreleased` into the version
heading, commits, tags `v0.4.0`, pushes both and creates the GitHub Release with that section as its notes.

Dashboards installed from git check the repository's tags every 6 hours. When a `vX.Y.Z` tag is newer than
the running version, they show a banner with **Update now**, which installs that tag with the installer that
installed prwatch (uv or pipx) and restarts the dashboard. Editable installs never show the banner.

## Third-party assets

Licence texts are in `licenses/`.

- The coding pun of the day comes from [JokeAPI](https://jokeapi.dev) (Programming category, safe mode), fetched
  once a day by the dashboard and cached in `~/.local/share/prwatch/pun.json`; the request carries no personal
  data. When JokeAPI cannot be reached, a pun from a short built-in list is shown instead.

- [Primer CSS](https://github.com/primer/css) 21.5.1, MIT, vendored in `static/vendor/`.
- [Octicons](https://github.com/primer/octicons) 19.43.0, MIT, path data in `static/js/icons.js`;
  `static/favicon.svg` is its git-pull-request icon; `favicon-attention.svg` adds a red dot shown while
  something needs you.

## Licence

Copyright amml@odoo.com. Licensed under the
[PolyForm Internal Use License 1.0.0](https://polyformproject.org/licenses/internal-use/1.0.0), see
[LICENSE](LICENSE). Third-party assets keep their own licences, see [Third-party assets](#third-party-assets).
