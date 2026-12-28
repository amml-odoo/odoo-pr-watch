import { html } from "./html.js";
import { icon } from "./icons.js";
import { leaveOf } from "./leave.js";
import { daysSince, formatDateTime, formatTime, relativeTime } from "./time.js";

const FAILED = new Set(["failure", "error", "cancelled"]);
const SNOOZE_CHOICES = [
  [1, "Tomorrow"],
  [3, "3 days"],
  [7, "1 week"],
];
const REVIEWER_STYLES = {
  approved: { label: "Label--success", glyph: "check", text: "approved" },
  changes: { label: "Label--danger", glyph: "x", text: "requested changes" },
  requested: { label: "Label--secondary", glyph: "dot-fill", text: "review pending" },
};

const externalLink = (href, className, content, title = "") =>
  html`<a class="${className}" href="${href}" target="_blank" rel="noopener noreferrer" title="${title}">${content}</a>`;

const CHANGE_LABELS = {
  commits: "New commits",
  conflict: "Merge conflict",
  conflict_resolved: "Conflict resolved",
  changes_requested: "Changes requested",
  approved: "Approved",
  comment: "New comment",
  threads_resolved: "Threads resolved",
  moved: "Moved here",
};
const REVIEW_GROUP = "to_review";
const BACK_GROUP = "back";
const PANEL_GROUPS = new Set([REVIEW_GROUP, BACK_GROUP]);
const READINESS_ORDER = { ready: 0, running: 1, failing: 2 };
const WAIT_TEXT = {
  running: "Checks still running, review when they pass",
  failing: "Checks failing, wait for the author's fix",
};

export function visibleGroups(state) {
  const visible = state.prs.filter((pr) => !pr.snooze);
  return state.groups.map((group) => ({ ...group, prs: visible.filter((pr) => pr.action === group.key) })).filter((group) => group.prs.length);
}

export function attentionCount(state) {
  return visibleGroups(state)
    .filter((group) => group.needs_you)
    .reduce((total, group) => total + group.prs.length, 0);
}

export function pollStatus(state) {
  if (state.backoff_until) {
    return { failed: true, text: `GitHub is limiting requests, next poll after ${formatTime(state.backoff_until)}` };
  }
  const last = state.last_poll;
  if (last && !last.ok) return { failed: true, text: `Last poll failed ${relativeTime(last.ts)}: ${last.error}` };
  return { failed: false, text: state.last_ok ? `Updated ${relativeTime(state.last_ok)}` : "Never polled" };
}

export function updateBanner(version) {
  if (!version) return "";
  if (version.updating) {
    return html`<div class="flash">Updating prwatch to ${version.latest}. The dashboard restarts and reloads when it's done.</div>`;
  }
  if (!version.latest) return "";
  const action = version.can_update
    ? html`<button class="btn btn-sm btn-primary flash-action" type="button" data-update>${version.error ? "Retry update" : "Update now"}</button>`
    : "";
  const manual = version.can_update ? "" : html`<div class="pw-update-command">Run: <code>${version.command}</code></div>`;
  const failure = version.error
    ? html`<div class="pw-update-error">The last update failed. You can retry, or run <code>${version.command}</code> in a terminal.<pre>${version.error}</pre></div>`
    : "";
  return html`<div class="flash ${version.error ? "flash-error" : ""}">
    ${action}
    prwatch ${version.latest} is available. You have ${version.current}.
    <a href="${version.notes_url}" target="_blank" rel="noopener">What's new</a>
    ${manual}${failure}
  </div>`;
}

export function punBox(pun, hiddenOn) {
  if (!pun || hiddenOn === new Date().toDateString()) return "";
  const credit = pun.source
    ? html`<a class="Link--muted" href="${pun.source}" target="_blank" rel="noopener">JokeAPI</a>`
    : "prwatch";
  return html`<div class="Box pw-pun-box">
    <div class="pw-pun-head">
      <span>${icon("code")} Pun of the day</span>
      <button type="button" class="btn-octicon" data-pun-hide aria-label="Hide until tomorrow" title="Hide until tomorrow">${icon("x")}</button>
    </div>
    ${pun.punchline
      ? html`<details class="pw-pun-joke"><summary>${pun.setup}</summary><p>${pun.punchline}</p></details>`
      : html`<p class="pw-pun-joke">${pun.setup}</p>`}
    <div class="pw-pun-credit">via ${credit}</div>
  </div>`;
}

export function freshness(pr, seen) {
  if (pr.snooze || !pr.changed_at || !seen) return null;
  if (!(pr.id in seen)) return { kind: "new", changes: [] };
  if (seen[pr.id] === pr.changed_at) return null;
  const kinds = new Set(pr.change_log.filter((entry) => entry.at > seen[pr.id]).flatMap((entry) => entry.kinds));
  return { kind: "updated", changes: Object.keys(CHANGE_LABELS).filter((kind) => kinds.has(kind)) };
}

export function isIdle(pr, settings) {
  return pr.role === "author" && daysSince(pr.updated_at) >= settings.stale_pr_days;
}

export function board(state, ui) {
  const groups = visibleGroups(state).filter((group) => !PANEL_GROUPS.has(group.key));
  const snoozed = state.prs.filter((pr) => pr.snooze);
  if (!groups.length && !snoozed.length) return blankslate(state);
  return html`${groups.map((group) => groupBox(group, state.settings, ui))}${snoozed.length ? snoozedBox(snoozed, state.settings, ui) : ""}`;
}

export function readiness(pr) {
  if (pr.checks.some(isFailing)) return "failing";
  if (pr.checks.some((check) => check.state === "pending")) return "running";
  return "ready";
}

export function reviewQueue(state, ui) {
  if (!state.settings.review_queue) return "";
  const panelPrs = (key) => state.prs.filter((pr) => pr.action === key && !pr.snooze);
  const requested = panelPrs(REVIEW_GROUP).sort((a, b) => READINESS_ORDER[readiness(a)] - READINESS_ORDER[readiness(b)]);
  const back = panelPrs(BACK_GROUP);
  return html`${panelBox(state, ui, REVIEW_GROUP, "eye", requested, html`${icon("check")} Nothing to review`)}
    ${back.length ? panelBox(state, ui, BACK_GROUP, "git-compare", back) : ""}`;
}

function panelBox(state, ui, key, glyph, prs, empty = "") {
  const group = state.groups.find((candidate) => candidate.key === key);
  return html`<section class="Box pw-group pw-group--${key}">
    <div class="Box-header">
      <h2 class="Box-title">${icon(glyph)} ${group.title} <span class="Counter">${prs.length}</span>${freshCount(prs, ui)}</h2>
    </div>
    ${prs.length
      ? prs.map((pr) => reviewCard(pr, state.settings, freshness(pr, ui.seen)))
      : html`<div class="Box-row pw-empty">${empty}</div>`}
  </section>`;
}

function freshCount(prs, ui) {
  const count = prs.filter((pr) => freshness(pr, ui.seen)).length;
  return count ? html` <span class="Label Label--accent pw-fresh-count">${count} unread</span>` : "";
}

const rowAttributes = (pr) => html`data-seen-pr="${pr.id}" data-changed="${pr.changed_at ?? ""}"`;

function freshLabel(fresh) {
  if (!fresh) return "";
  const why = fresh.changes.map((kind) => CHANGE_LABELS[kind]).join(" · ");
  return html`<span class="pw-fresh-label"><span class="Label Label--accent">${fresh.kind === "new" ? "New" : "Updated"}</span>${why ? html`<span class="pw-fresh-why">${why}</span>` : ""}</span>`;
}

function reviewCard(pr, settings, fresh) {
  const back = pr.action === BACK_GROUP;
  const wait = back ? null : WAIT_TEXT[readiness(pr)];
  return html`<div class="Box-row pw-review ${fresh ? "pw-fresh" : ""}" ${rowAttributes(pr)}>
    <div class="pw-review-body">
      ${externalLink(pr.url, "Link--primary pw-review-title", pr.title, pr.title)}
      <div class="pw-meta">
        ${freshLabel(fresh)}<span>${pr.repo}#${pr.number}</span>${sizeLabel(pr)}${pr.tasks.map((task) => taskLink(task))}
      </div>
      <div class="pw-meta">${back ? backReasons(pr) : requestedBy(pr, settings)}</div>
      ${!back && pr.since_review_url
        ? html`<div class="pw-meta">${externalLink(pr.since_review_url, "pw-since", html`${icon("git-compare")} Changes since your review`)}</div>`
        : ""}
      ${wait ? html`<div class="pw-wait">${icon("clock")} ${wait}</div>` : ""}
      ${checksCell(pr)}
    </div>
    ${snoozeMenu(pr)}
  </div>`;
}

function sizeLabel(pr) {
  if (pr.additions === null || pr.additions === undefined) return "";
  const files = `${pr.changed_files} ${pr.changed_files === 1 ? "file" : "files"}`;
  return html`<span class="pw-size" title="${pr.additions} lines added, ${pr.deletions} removed, ${files} changed"
    >${icon("file-diff")} <span class="pw-additions">+${pr.additions}</span> <span class="pw-deletions">−${pr.deletions}</span> · ${files}</span
  >`;
}

function backReasons(pr) {
  const commits = pr.since_review_url
    ? externalLink(pr.since_review_url, "pw-since", html`${icon("git-compare")} New commits since your review`)
    : html`<span>${icon("git-compare")} New commits since your review</span>`;
  return html`<span class="pw-requester">${icon("person")} ${pr.author}</span>
    ${pr.back_commits ? commits : ""}
    ${pr.back_reply_from
      ? externalLink(pr.back_reply_url, "pw-reply", html`${icon("reply")} ${pr.back_reply_from} replied ${relativeTime(pr.back_reply_at)}`)
      : ""}`;
}

function collapsibleBox({ key, title, count, className, open, extra }, body) {
  return html`<details class="Box pw-collapsible ${className}" data-collapse="${key}" ${open ? "open" : ""}>
    <summary class="Box-header">
      ${icon("chevron-down", "pw-chevron")}
      <h2 class="Box-title">${title} <span class="Counter">${count}</span>${extra ?? ""}</h2>
    </summary>
    ${body}
  </details>`;
}

function blankslate(state) {
  const polled = Boolean(state.last_poll);
  return html`<div class="Box">
    <div class="blankslate">
      ${icon("git-pull-request", "blankslate-icon")}
      <h3 class="blankslate-heading">${polled ? "No open pull requests" : "No poll yet"}</h3>
      <p>${polled ? "Nothing needs you right now." : "Press “Poll now” to load your pull requests."}</p>
    </div>
  </div>`;
}

function groupBox(group, settings, ui) {
  const box = {
    key: group.key,
    title: group.title,
    count: group.prs.length,
    className: `pw-group pw-group--${group.key}`,
    open: ui.open[group.key] ?? true,
    extra: freshCount(group.prs, ui),
  };
  return collapsibleBox(
    box,
    html`<div class="Box-row pw-row pw-row--head" aria-hidden="true">
        <span>Pull request</span><span>Reviewers</span><span>Checks</span><span></span>
      </div>
      ${group.prs.map((pr) => pullRequestRow(pr, settings, freshness(pr, ui.seen)))}`,
  );
}

function rowState(pr, settings, fresh) {
  if (fresh) return "pw-fresh";
  return isIdle(pr, settings) ? "pw-idle" : "";
}

function pullRequestRow(pr, settings, fresh) {
  return html`<div class="Box-row pw-row ${rowState(pr, settings, fresh)}" ${rowAttributes(pr)}>
    ${pullRequestCell(pr, settings, fresh)} ${reviewersCell(pr, settings)} ${checksCell(pr)}
    ${snoozeMenu(pr)}
  </div>`;
}

function pullRequestCell(pr, settings, fresh = null) {
  const idleDays = isIdle(pr, settings) ? daysSince(pr.updated_at) : null;
  return html`<div class="pw-pr">
    ${externalLink(pr.url, "Link--primary pw-title", pr.title, pr.title)}
    <div class="pw-meta">
      ${freshLabel(fresh)}
      <span>${pr.repo}#${pr.number}</span>
      ${pr.reply_from
        ? externalLink(pr.reply_url, "pw-reply", html`${icon("reply")} ${pr.reply_from} is waiting for your reply`, `Commented ${formatDateTime(pr.reply_at)}`)
        : ""}
      ${idleDays !== null
        ? html`<span class="Label Label--secondary" title="No activity since ${formatDateTime(pr.updated_at)}">${icon("clock")} Idle ${idleDays}d</span>`
        : ""}
      ${pr.tasks.map((task) => taskLink(task))}
      ${pr.unresolved_threads
        ? externalLink(pr.unresolved_url || pr.url, "pw-unresolved", html`${icon("comment-discussion")} ${pr.unresolved_threads} unresolved`)
        : ""}
      ${pr.behind_by
        ? html`<span class="Label Label--attention" title="${pr.behind_by} commits on ${pr.base_ref} are not in this branch"
            >${icon("arrow-down")} ${pr.behind_by} behind ${pr.base_ref}</span
          >`
        : ""}
    </div>
  </div>`;
}

function taskLink(task) {
  const hint = task.commits.map((summary) => `• ${summary}`).join("\n");
  return externalLink(task.url, "Link--muted", html`${icon("tasklist")} Task ${task.id}`, hint);
}

function reviewersCell(pr, settings) {
  if (!pr.reviewers.length) return html`<div class="pw-empty">No reviewer</div>`;
  return html`<div class="pw-labels">${pr.reviewers.map((reviewer) => reviewerLabel(reviewer, settings, pr))}</div>`;
}

function nudgeControl(pr, reviewer, waited) {
  const nudged = pr.nudges[reviewer.login];
  if (nudged && daysSince(nudged) < 1) {
    return html`<span class="pw-nudged" title="Nudge posted ${formatDateTime(nudged)}">nudged ${relativeTime(nudged)}</span>`;
  }
  return html`<button type="button" class="btn-link pw-nudge" data-action="nudge" data-pr="${pr.id}" data-login="${reviewer.login}" data-waited="${waited}">
    Nudge
  </button>`;
}

function leaveIcon(reviewer) {
  if (reviewer.is_team || leaveOf(reviewer.login)?.status !== "on_leave") return "";
  const { returnDate } = leaveOf(reviewer.login);
  const back = returnDate
    ? `, back ${new Date(`${returnDate}T00:00:00`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}`
    : "";
  return html`<span class="pw-leave" role="img" aria-label="On leave${back}" title="On leave${back}">🌴</span>`;
}

function reviewerLabel(reviewer, settings, pr) {
  const style = REVIEWER_STYLES[reviewer.state];
  const pending = reviewer.state === "requested";
  const waited = pending ? daysSince(reviewer.requested_at) : null;
  const stale = waited !== null && waited >= settings.stale_review_days;
  const since = pending && reviewer.requested_at ? `, asked ${relativeTime(reviewer.requested_at)}` : "";
  const glyph = reviewer.is_team ? "people" : style.glyph;
  const label = html`<span class="Label ${stale ? "Label--attention" : style.label}" title="${reviewer.login}: ${style.text}${since}">
    ${icon(glyph)} ${reviewer.login}${leaveIcon(reviewer)}${waited ? html`<span class="pw-age">${waited}d</span>` : ""}
  </span>`;
  if (!stale || reviewer.is_team || pr.role !== "author") return label;
  return html`<span class="pw-reviewer">${label}${nudgeControl(pr, reviewer, waited)}</span>`;
}

function requestedBy(pr, settings) {
  const waited = daysSince(pr.requested_me_at);
  const stale = waited !== null && waited >= settings.stale_review_days;
  return html`<span class="pw-requester">${icon("person")} ${pr.author}</span>
    ${pr.requested_teams.length
      ? html`<span class="Label Label--secondary" title="Requested from your team">${icon("people")} ${pr.requested_teams.join(", ")}</span>`
      : ""}
    ${pr.requested_me_at
      ? html`<span class="${stale ? "pw-stale" : ""}" title="Requested ${formatDateTime(pr.requested_me_at)}"
          >${icon("clock")} ${relativeTime(pr.requested_me_at)}</span
        >`
      : ""}`;
}

export const isFailing = (check) => FAILED.has(check.state) && !check.ignored;
const isIgnored = (check) => FAILED.has(check.state) && check.ignored;

const CHECKS_EXPECTED_MS = 5 * 60_000;

function noChecks(pr) {
  if (!pr.head_at) return html`<div class="pw-empty">No checks</div>`;
  if (Date.now() - Date.parse(pr.head_at) < CHECKS_EXPECTED_MS) {
    return html`<div class="pw-waiting">${icon("clock")} Waiting for checks</div>`;
  }
  const title = `Last push ${relativeTime(pr.head_at)} and no CI check has reported. Check the CI configuration of ${pr.repo}.`;
  return html`<span class="Label Label--attention pw-no-checks" title="${title}">${icon("alert")} No checks reported</span>`;
}

function checksCell(pr) {
  if (!pr.checks.length) return noChecks(pr);
  const attention = pr.checks.filter((check) => FAILED.has(check.state) || check.state === "pending");
  if (!attention.length) return html`<div class="pw-passed">${icon("check")} All passed</div>`;
  return html`<div class="pw-labels">${attention.map((check) => checkLabel(pr, check))}</div>`;
}

function checkLabel(pr, check) {
  const pending = check.state === "pending";
  const ignored = isIgnored(check);
  const style = pending ? "Label--accent pw-pending" : ignored ? "Label--secondary pw-ignored" : "Label--danger";
  const content = html`${icon(pending ? "dot-fill" : ignored ? "skip" : "x")} ${check.name}`;
  const title = ignored ? `${check.name}: ${check.state}, ignored until the next push` : `${check.name}: ${check.state}`;
  const label = check.url
    ? externalLink(check.url, `Label ${style}`, content, title)
    : html`<span class="Label ${style}" title="${title}">${content}</span>`;
  if (pending) return label;
  const [action, glyph, hint] = ignored
    ? ["unignore", "undo", `Count ${check.name} as failing again`]
    : ["ignore", "skip", `Ignore this ${check.name} failure until the next push`];
  return html`<span class="pw-check pw-check--${ignored ? "ignored" : "failed"}">${label}<button
      type="button" class="pw-check-action" data-action="${action}" data-pr="${pr.id}" data-check="${check.name}"
      aria-label="${hint}" title="${hint}">${icon(glyph)}</button></span>`;
}

function snoozeMenu(pr) {
  const item = (value, label) => html`<button type="button" class="dropdown-item pw-menu-item" data-action="snooze" data-days="${value}" data-pr="${pr.id}">
    ${label}
  </button>`;
  return html`<details class="dropdown details-reset details-overlay">
    <summary class="btn-octicon" aria-label="Snooze ${pr.repo}#${pr.number}" title="Snooze">${icon("bell-slash")}</summary>
    <div class="dropdown-menu dropdown-menu-sw pw-menu">
      <div class="dropdown-header">Snooze until</div>
      ${SNOOZE_CHOICES.map(([days, label]) => item(days, label))}
      <div class="dropdown-divider" role="none"></div>
      ${item("change", "Something changes")}
    </div>
  </details>`;
}

function snoozedBox(prs, settings, ui) {
  const box = { key: "snoozed", title: "Snoozed", count: prs.length, className: "", open: ui.open.snoozed ?? false };
  return collapsibleBox(
    box,
    prs.map(
      (pr) => html`<div class="Box-row pw-snoozed-row">
        ${pullRequestCell(pr, settings)}
        <span class="pw-snoozed-until">${pr.snooze.until ? `until ${formatDateTime(pr.snooze.until)}` : "until something changes"}</span>
        <button type="button" class="btn btn-sm" data-action="unsnooze" data-pr="${pr.id}">Unsnooze</button>
      </div>`,
    ),
  );
}
