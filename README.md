# prwatch

Watches your open GitHub pull requests, the ones assigned to you and the ones waiting on your review, records every check result,
notifies you on the desktop when a result lands, and serves a local dashboard grouped by what needs doing.

Built on the GitHub CLI (`gh`) for authentication, SQLite for state, `notify-send` for notifications and
systemd user units for scheduling. The runtime has no Python dependencies.

## Getting started

Run the steps in order in a terminal. Every step ends with a check: if a check fails, stop and fix it before
going on. Only `gh auth login` is interactive; everything else runs unattended and can be re-run safely.

Supported: Linux with a systemd user session (Ubuntu, Debian, Fedora…). macOS and Windows are not supported.

### 1. Prerequisites

```sh
python3 --version                      # expect 3.11 or newer
uv --version                           # missing: curl -LsSf https://astral.sh/uv/install.sh | sh
gh auth status                         # expect "Logged in to github.com"; missing: gh auth login (interactive)
systemctl --user is-system-running     # expect "running" or "degraded"
command -v notify-send                 # optional, for notifications; missing: sudo apt install libnotify-bin
```

### 2. Install

```sh
uv tool install git+https://github.com/amml-odoo/odoo-pr-watch
prwatch --version                      # expect "prwatch 0.3.0" or newer
```

### 3. Start

Run this from a shell where `gh` works: the units keep that shell's `PATH`.

```sh
prwatch install                        # timer every 5 min + dashboard service
prwatch poll                           # first poll registers pull requests without notifying
prwatch status                         # expect your open pull requests grouped by action
systemctl --user is-active prwatch-ui.service prwatch-poll.timer   # expect "active" twice
curl -s http://127.0.0.1:8765/api/state | head -c 80; echo         # expect JSON starting with {"groups"
```

Then open <http://127.0.0.1:8765/>.

### Update, reconfigure, remove

| Task | Commands |
|---|---|
| Update | **Update now** in the dashboard banner when a new release is out, or `uv tool install --force git+https://github.com/amml-odoo/odoo-pr-watch && prwatch install` |
| Change settings | dashboard **Settings**, or edit `~/.config/prwatch/config.toml` (see [Configuration](#configuration)) and run `prwatch install` |
| Remove | `prwatch uninstall && uv tool uninstall prwatch`; history stays in `~/.local/share/prwatch/` until you delete it |

### Troubleshooting

| Symptom | Look at | Usual fix |
|---|---|---|
| Dashboard does not load | `journalctl --user -u prwatch-ui.service -n 50` | port taken: set `port = 8766`, then `prwatch install` |
| Board never updates | `journalctl --user -u prwatch-poll.service -n 50` | `gh auth status`; then `prwatch install` from a shell where `gh` works |
| "Last poll failed" on the dashboard | the message next to "Poll now" | usually `gh` authentication or network |
| No desktop notifications | `command -v notify-send` | `sudo apt install libnotify-bin` |
| Update banner shows "The last update failed" | the log in the banner, also in `~/.local/share/prwatch/update.log` | run the command shown in the banner in a terminal |
| `Unknown keys in …config.toml` | `prwatch config` | fix the key name; the valid keys are listed under Configuration |

## Commands

| Command | What it does |
|---|---|
| `prwatch poll [--auto] [--silent]` | Fetch pull requests, record checks, notify on changes. `--auto` skips when nothing is running and the idle interval is not over. |
| `prwatch status` | Print the board in the terminal. |
| `prwatch ui [--open] [--port N]` | Serve the dashboard. |
| `prwatch install` / `uninstall` | Add or remove the systemd user units. Re-run `install` after changing the config. |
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
task_url = "https://www.odoo.com/odoo/project.task/{task_id}"  # "" hides task links
port = 8765
```

## How it decides

Each pull request lands in exactly one group, first match wins:

| Group | Rule |
|---|---|
| Resolve merge conflicts | GitHub reports a conflict |
| Fix failing checks | a check failed, errored or was cancelled |
| Address requested changes | a reviewer's latest review requests changes |
| Reply to comments | someone commented after your last comment, review or commit |
| Checks running | a check is still pending |
| Drafts | the pull request is a draft |
| Ready to merge | approved |
| Assign a reviewer | nobody is asked to review |
| Waiting for review | otherwise |
| Review requested from you | from the review query |
| Back to you | from the reviewed query: the author pushed commits or replied after your last review |

Notifications fire when a check reaches a final state it did not have before on the same commit, when a
pull request is merged or closed, when a review request reaches you (again), when someone is waiting for your
reply and when a pull request you reviewed is back to you. The first poll only registers. Snoozed pull requests stay quiet: a date snooze until the date, a
"something changes" snooze until the check results, reviewers, unresolved threads, comments or commit change.

"Waiting for your reply" counts comments, review comments on unresolved threads and reviews with text from
anyone but you or a bot, newer than your own last comment, review or commit.

On the dashboard:

- A pull request that is new or changed since you last clicked its row is highlighted, with a "New" or
  "Updated" label and an "unread" count on its group; clicking anywhere on the row clears it. What you have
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

## Layout

```
src/prwatch/
  models.py      domain types (PullRequest, Check, Reviewer, Action, GROUPS)
  rules.py       pure rules: classification, task ids, change fingerprint
  github.py      GitHub GraphQL client and response parsing
  store.py       SQLite persistence with versioned migrations
  poller.py      fetch → diff → store → notify
  notifier.py    desktop notifications with action buttons
  dashboard.py   view model served to the UI
  server.py      local HTTP server and JSON API
  cli.py         command line entry point
  systemd.py     user unit rendering and installation
  static/        dashboard: Primer CSS 21.5.1, Octicons, vanilla ES modules
tests/           pytest suite with fakes for GitHub and notifications
```

## API

| Method | Path | Body |
|---|---|---|
| GET | `/api/state` | Includes `"polling": true` while a dashboard poll runs, and `version` with the newest release when one is out |
| POST | `/api/update` | Installs the newest release in a `prwatch-update` systemd unit, then runs `prwatch install`, which restarts the dashboard; 409 when no update can be installed from here |
| POST | `/api/poll` | Starts a poll in the background and returns `{"polling": true}` at once; a second call while it runs starts nothing |
| PUT | `/api/prs/{id}/snooze` | `{"days": 1..90}` or `{"days": null}` for "until something changes" |
| POST | `/api/prs/{id}/nudge` | `{"login": "alice", "body": "@alice …"}`; posts a GitHub comment |
| DELETE | `/api/prs/{id}/snooze` | |
| GET | `/api/config` | |
| PUT | `/api/config` | `{"values": {"stale_review_days": 5}}`; invalid values return 400 with `errors` per key |

Writes are refused from other origins.

## Contributing

Work on a branch, then open a pull request.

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

1. Set the new version in `pyproject.toml` and `src/prwatch/__init__.py`, and run `uv lock`.
2. Commit, push to `main`, then tag and push the tag: `git tag -a v0.4.0 -m "prwatch 0.4.0" && git push origin v0.4.0`.

Dashboards installed from git check the repository's tags every 6 hours. When a `vX.Y.Z` tag is newer than
the running version, they show a banner with **Update now**, which installs that tag with the installer that
installed prwatch (uv or pipx) and restarts the dashboard. Editable installs never show the banner.

## Third-party assets

Licence texts are in `licenses/`.

- [Primer CSS](https://github.com/primer/css) 21.5.1, MIT, vendored in `static/vendor/`.
- [Octicons](https://github.com/primer/octicons) 19.43.0, MIT, path data in `static/js/icons.js`;
  `static/favicon.svg` is its git-pull-request icon; `favicon-attention.svg` adds a red dot shown while
  something needs you.

## Licence

Copyright amml@odoo.com. Licensed under the
[PolyForm Internal Use License 1.0.0](https://polyformproject.org/licenses/internal-use/1.0.0), see
[LICENSE](LICENSE). Third-party assets keep their own licences, see [Third-party assets](#third-party-assets).
