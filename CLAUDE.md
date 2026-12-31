# prwatch

Local Linux and macOS tool that polls the user's GitHub pull requests through `gh`, stores them in SQLite,
sends desktop notifications and serves a dashboard on http://127.0.0.1:8765 that groups pull requests by the action they need.
Python 3.11+ standard library only at runtime. README.md is the user-facing documentation; keep it in step with
behaviour changes.

## Layout

| Path | Role |
|---|---|
| `src/prwatch/github.py` | `GitHubClient`: GraphQL queries through `gh api graphql`, follow-up paging, parsing into models |
| `src/prwatch/models.py` | Dataclasses and enums (`PullRequest`, `Check`, `Reviewer`, `Action`, `Role`) |
| `src/prwatch/rules.py` | Pure grouping rules: which action a pull request needs |
| `src/prwatch/poller.py` | One poll: parallel searches, diffing, notifications, backoff, failure alerts, pruning |
| `src/prwatch/store.py` | SQLite access and migrations |
| `src/prwatch/dashboard.py` | Builds the `/api/state` payload |
| `src/prwatch/server.py` | HTTP server, JSON API, static files, same-origin checks on writes |
| `src/prwatch/config.py` | `~/.config/prwatch/config.toml`, field metadata for the Settings dialog |
| `src/prwatch/updates.py` | Tag check and one-click update for git installs |
| `src/prwatch/puns.py` | Daily coding pun from JokeAPI with a built-in fallback |
| `src/prwatch/service.py` | Picks `systemd.py` (Linux) or `launchd.py` (macOS); both expose the same functions |
| `src/prwatch/systemd.py`, `launchd.py` | Background services, start/stop, the one-click update job |
| `src/prwatch/cli.py`, `terminal.py`, `notifier.py` | Commands, `prwatch status`, notifications (notify-send, osascript, terminal-notifier) |
| `src/prwatch/static/` | Dashboard: `index.html`, `css/app.css`, ES modules in `js/`, vendored Primer CSS and Octicons |
| `tests/` | pytest; `factories.py` holds fake GitHub nodes, `FakeSource`, `RecordingNotifier` and a fixed `Clock` |
| `scripts/release.sh` | Version bump, tag and GitHub Release from the `## Unreleased` changelog section |

Runtime data lives in `~/.local/share/prwatch/` (`prwatch.db`, `pun.json`, `update.log`).

## Develop

```sh
uv run ruff format && uv run ruff check
uv run pytest -q
```

- prwatch is installed in editable mode: `uv tool install --force --editable . && prwatch install`.
- Restart the dashboard after Python changes: `prwatch restart`. Static files are
  served from the source tree, so HTML, CSS and JS changes only need a page reload.
- Run lint and tests once at the end of a change set, not after every edit.

## Rules

- Keep platform code in `systemd.py`, `launchd.py` and `notifier.py`; everything else must run unchanged on
  Linux and macOS. The macOS code is only tested with fakes here, so say so when it changes.
- Verify with fakes: the tests, a copy of the database, and headless Chrome screenshots of a scratch dashboard.
  Do not send test requests to GitHub. When one real call is truly needed, make a single small one and say why.
- Never write code comments; explain reasoning in the reply.
- Database changes are new entries appended to the migration list in `store.py` (`PRAGMA user_version`); never
  edit a published migration.
- Frontend: Primer CSS classes and variables, Octicons for icons, vanilla ES modules with no build step. Build
  markup with the `html` tagged template from `js/html.js`, which escapes values.
- Add changes to the `## Unreleased` section of CHANGELOG.md only when users can't spot them on the page: hidden
  settings, behaviour on GitHub, notification or timing changes, fixes. Skip anything visible at a glance. After an
  update the dashboard shows every release section since the version they had, and the GitHub Release uses the
  same text. One short line per change, written for experienced developers. Show the section to the maintainer
  for approval before committing.
  Keep the `## X.Y.Z - date`, `### Added/Changed/Fixed` and `- item` shape; the dashboard parses it.
- Settings are declared once in `config.py`; the Settings dialog renders from that metadata.

## Git

- Normal commits on top of `main`. Never amend, squash or force-push published commits: teammates clone this
  repository and the dashboard updater installs `vX.Y.Z` tags.
- Show the commit message and wait for approval before committing. Keep it short: a title and one or two lines.
- End commit messages with `Assisted-by: Claude:<model-id>`, not `Co-authored-by`.
- Release with `scripts/release.sh X.Y.Z`, never by tagging by hand.

## Related

The reviewer leave icon comes from the GitHub Reviewer Leave Status browser extension
(`~/vibe_projects/Github Reviewer Leave Status`). Its `src/prwatch.js` answers `window.postMessage` requests from
`js/leave.js`; see the "prwatch dashboard" section of that extension's README for the message format.
