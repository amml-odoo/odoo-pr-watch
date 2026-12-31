# prwatch

Tracks your open GitHub pull requests, the ones assigned to you and the ones waiting for your review. It
sends a desktop notification when something needs you, and serves a local dashboard that groups pull
requests by the next thing to do. Runs on Linux (systemd) and macOS (launchd), with your own `gh` login.

## Install

You need Python 3.11+, [`uv`](https://docs.astral.sh/uv/) and a logged-in GitHub CLI (`gh auth status`).
On Linux, `notify-send` shows notifications (`sudo apt install libnotify-bin`). On macOS,
`brew install terminal-notifier` is optional and makes notifications clickable.

Run this from a shell where `gh` works, since the background services keep its `PATH`:

```sh
uv tool install git+https://github.com/amml-odoo/odoo-pr-watch
prwatch install      # background poll every 5 min + dashboard service
prwatch poll         # first poll registers your pull requests without notifying
```

Then open <http://127.0.0.1:8765/>. `prwatch status` prints the same board in the terminal.

## Everyday use

| Task | How |
|---|---|
| Update | **Update now** in the dashboard banner, or `uv tool install --force git+https://github.com/amml-odoo/odoo-pr-watch && prwatch install` |
| Stop, start, restart the dashboard | `prwatch stop` / `start` / `restart`; polling continues while it is stopped |
| Change settings | **Settings** in the dashboard, or edit `~/.config/prwatch/config.toml` and run `prwatch install` |
| Remove | `prwatch uninstall && uv tool uninstall prwatch`; data stays in `~/.local/share/prwatch/` |

Other commands: `prwatch poll [--auto] [--silent]`, `prwatch ui [--open] [--port N]`, `prwatch config`.

## Troubleshooting

Logs: `journalctl --user -u prwatch-ui.service` or `-u prwatch-poll.service` on Linux;
`~/Library/Logs/prwatch/ui.log` or `poll.log` on macOS.

| Symptom | Fix |
|---|---|
| Dashboard does not load | `prwatch restart`; if the port is taken, set `port = 8766` and run `prwatch install` |
| Board never updates, or "Last poll failed" | `gh auth status`, then `prwatch install` from a shell where `gh` works |
| No notifications | Linux: install `libnotify-bin`. macOS: allow notifications for Script Editor or terminal-notifier |
| "The last update failed" | read `~/.local/share/prwatch/update.log` and run the command shown in the banner |

## Groups

Each pull request goes into the first group that matches:

| Group | When |
|---|---|
| Resolve merge conflicts | GitHub reports a conflict |
| Fix failing checks | a check failed and you didn't ignore it |
| Address requested changes | a reviewer requested changes |
| Reply to comments | someone commented after your last comment, review or commit |
| Checks running | a check is still pending |
| Drafts | the pull request is a draft |
| Ready to merge | approved |
| Assign a reviewer | nobody is asked to review |
| Waiting for review | everything else |
| Review requested from you | sections: Ready to review, Checks running, Checks failing, Changes requested (you requested changes and wait on the author), Back to you (the author pushed or replied after your review) |

Your own groups sit under **Own pull requests**, review requests under **Review requested from you**. Each section
and subsection collapses.

## What it does

- **Notifies** as soon as a check fails, once when all checks pass, and when a pull request is merged or
  closed, a review reaches you, someone waits for your reply or a reviewed pull request is back to you.
- **Highlights** new and updated pull requests until you click them. "Updated" says why: New commits, Merge
  conflict, Conflict resolved, Changes requested, Approved, New comment, Threads resolved or Moved here.
- **Flags CI problems**: a pull request with no checks 5 minutes after a push, or after it was opened, shows "No checks reported".
- **Ignore a failure** with ⊘ on a failed check, until the next push. Undo puts it back. On your own pull
  requests this also adds a visible note to the description, so reviewers see which failures you ignored; PR Watch
  shows them grey with "ignored by the author". Undo or a new push removes the note.
- **Nudge** a reviewer pending longer than 3 days with a comment you confirm first.
- **Snooze** a pull request for some days, or until something changes.
- **Review panel**: sections by check status, oldest request first; each request shows its size, and a link
  opens only the changes since your last review. Requests under 50 changed lines and at most 3 files are marked
  **Quick**, and `review_order = "quick"` lists them first. Pull requests you reviewed say how many of your threads
  are resolved or answered, with a link to the first one still open.
- **Author and Reviewer view**: the switch next to the title puts either your own pull requests or the review
  requests in the main area. The reviewer view shows reviews as a table and your own pull requests as a compact
  side column.
- **What's new**: after an update, a panel at the top lists the changelog from the version you had to the new
  one, until you dismiss it. The same notes are on each GitHub Release.
- **Task links** come from `[1234567]` in commit headlines. Reviewers on leave get a 🌴 when the
  [Reviewer Leave Status](https://github.com/amml-odoo/odoo-github-reviewer-status) extension is installed.
- **Copy summary** copies a standup summary of all groups. There is also a light and dark theme, and a daily coding pun.

When GitHub limits requests, prwatch waits 2 minutes and doubles the wait up to an hour. After 3 failed
polls in a row it notifies you. Records older than 90 days are deleted.

## Configuration

Every key is optional. **Settings** in the dashboard edits all of them except `port`.

```toml
author_query = "is:pr is:open author:@me archived:false"
assignee_query = "is:pr is:open assignee:@me archived:false"            # "" disables
review_query = "is:pr is:open review-requested:@me archived:false"      # "" disables
reviewed_query = "is:pr is:open reviewed-by:@me -author:@me archived:false"  # "Back to you"; "" disables
active_minutes = 5        # poll interval while checks run
idle_minutes = 30         # poll interval otherwise
stale_review_days = 3     # when Nudge appears
stale_pr_days = 14        # when your pull request gets an "Idle" badge
theme = "auto"            # "light" or "dark" to force one
layout = "author"         # "reviewer": review requests take the main area
review_order = "oldest"   # "quick" lists small review requests first
daily_pun = "on"          # "off" hides it
task_url = "https://www.odoo.com/odoo/project.task/{task_id}"  # "" hides task links
port = 8765
```

## API

The dashboard uses a local JSON API on `127.0.0.1:8765`. It refuses writes from other origins.

| Method | Path | Does |
|---|---|---|
| GET | `/api/state` | the whole board |
| POST | `/api/poll` | starts a poll in the background |
| POST | `/api/update` | installs the newest release and restarts the dashboard |
| GET, PUT | `/api/config` | reads or changes settings: `{"values": {"stale_review_days": 5}}` |
| PUT, DELETE | `/api/prs/{id}/snooze` | `{"days": 1..90}`, or `{"days": null}` for "until something changes" |
| PUT | `/api/prs/{id}/ignored-checks` | `{"check": "ci/security", "ignored": true}` |
| POST | `/api/prs/{id}/nudge` | `{"login": "alice", "body": "@alice …"}` posts a GitHub comment |

## Contributing

Open a pull request from a branch. `main` is never force-pushed and published commits are never rewritten.
[CLAUDE.md](CLAUDE.md) describes the code layout and the rules for changes.

```sh
uv sync
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

Note user-visible changes under `## Unreleased` in [CHANGELOG.md](CHANGELOG.md). To release, run
`scripts/release.sh X.Y.Z` on a clean `main`: it tests, bumps the version, tags, pushes and publishes the
GitHub Release. Installed dashboards then show the update banner within 6 hours.

## Third-party assets

- [Primer CSS](https://github.com/primer/css) 21.5.1 and [Octicons](https://github.com/primer/octicons) 19.43.0,
  MIT, in `static/vendor/` and `static/js/icons.js`. Licence texts are in `licenses/`.
- The daily pun comes from [JokeAPI](https://jokeapi.dev) (Programming, safe mode), fetched once a day without
  personal data, with a built-in fallback list.

## Licence

Copyright amml@odoo.com. [PolyForm Internal Use License 1.0.0](https://polyformproject.org/licenses/internal-use/1.0.0),
see [LICENSE](LICENSE).
