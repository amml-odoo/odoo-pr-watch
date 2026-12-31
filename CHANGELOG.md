# Changelog

Each release is a `vX.Y.Z` tag on `main` with a GitHub Release whose notes are the section below. The
dashboard's update banner links to that release.

## 0.7.0 - 2026-12-31

### Added
- Ignoring a failed check on your own PR adds a note to its description so reviewers see it; undo or a push removes it.
- Settings → Display → Review order: list small reviews first.

### Fixed
- "No checks reported" now waits 5 minutes from when the PR was opened, not from its last commit.

## 0.6.0 - 2026-12-28

### Added

- The "Updated" label now says what changed since you last looked, from a fixed list: new commits, merge
  conflict, conflict resolved, changes requested, approved, new comment, threads resolved, or moved here.

- macOS support: `prwatch install` sets up launchd agents for polling and the dashboard, notifications go
  to Notification Center (clickable with `terminal-notifier`), and **Update now** runs as a launchd job.
  Logs are in `~/Library/Logs/prwatch/`.

### Changed

- Check results and newly requested reviewers no longer mark a pull request as updated.

## 0.5.0 - 2026-12-21

### Added

- `prwatch start`, `prwatch stop` and `prwatch restart` control the dashboard service. Polling and
  notifications keep running while the dashboard is stopped.

### Fixed

- The "No checks reported" badge no longer stretches across the whole Checks column.

## 0.4.0 - 2026-12-18

### Added

- A 🌴 on the badge of reviewers who are on leave, with their return date on hover, read from the GitHub
  Reviewer Leave Status browser extension.
- A coding pun of the day in the right column under the review panels, from JokeAPI with a built-in fallback. The ×
  hides it until tomorrow; Settings → Display turns it off.
- A pull request with no checks shows "Waiting for checks" for 5 minutes after the last push, then a "No
  checks reported" flag, since CI should have started by then. While it waits, prwatch polls at the fast
  interval for up to 30 minutes so the checks show up quickly.
- An ignore button (⊘) next to each failed check. An ignored failure stops putting the pull request in "Fix
  failing checks" and stops ❌ notifications, until the next push or until you press Undo.
- A desktop notification when 3 polls in a row fail, saying why the board stopped updating, and another one
  when polling works again.
- When GitHub limits requests, prwatch waits 2 minutes before the next poll, doubling up to an hour while
  GitHub keeps refusing. The dashboard shows when the next poll runs, and Poll now waits too.
- Pull requests with more than 100 review threads, commits or checks are read in full instead of being cut
  at 100.
- Closed pull requests, events and poll records older than 90 days are deleted, so the database stops growing.

### Changed

- Check notifications no longer report progress ("⏳ 1 finished, 2 still running"). A failure is reported as
  soon as it happens; passing checks send one ✅ when the whole run has finished.
- The last 50 reviews of a pull request are read instead of 20, so your own last review is found on busy
  pull requests.

## 0.3.1 - 2026-12-18

- No changes; released to test the update banner.

## 0.3.0 - 2026-12-18

### Added

- Update banner: dashboards installed from git show when a newer release is out, and **Update now** installs
  it and restarts the dashboard.
- For reviewers: the size of each review request, requests with failing or running checks sorted last, a
  link to the changes since your last review, and a "Back to you" section with notifications when the author
  pushes or replies after your review.

### Changed

- Polls run their GitHub searches at the same time, and Poll now runs in the background.

## 0.2.0 and earlier

The first versions: the board grouped by next step, check notifications, the review panel, team review
requests, nudges, snoozes, settings and the light and dark theme.
