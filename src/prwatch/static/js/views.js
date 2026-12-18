import { html } from "./html.js";
import { icon } from "./icons.js";
import { daysSince, formatDateTime, relativeTime } from "./time.js";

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

const REVIEW_GROUP = "to_review";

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
  const last = state.last_poll;
  if (last && !last.ok) return { failed: true, text: `Last poll failed ${relativeTime(last.ts)}: ${last.error}` };
  return { failed: false, text: state.last_ok ? `Updated ${relativeTime(state.last_ok)}` : "Never polled" };
}

export function board(state, ui) {
  const groups = visibleGroups(state).filter((group) => group.key !== REVIEW_GROUP);
  const snoozed = state.prs.filter((pr) => pr.snooze);
  if (!groups.length && !snoozed.length) return blankslate(state);
  return html`${groups.map((group) => groupBox(group, state.settings, ui))}${snoozed.length ? snoozedBox(snoozed, ui) : ""}`;
}

export function reviewQueue(state) {
  if (!state.settings.review_queue) return "";
  const group = state.groups.find((candidate) => candidate.key === REVIEW_GROUP);
  const prs = state.prs.filter((pr) => pr.action === REVIEW_GROUP && !pr.snooze);
  return html`<section class="Box pw-group pw-group--${REVIEW_GROUP}">
    <div class="Box-header">
      <h2 class="Box-title">${icon("eye")} ${group.title} <span class="Counter">${prs.length}</span></h2>
    </div>
    ${prs.length
      ? prs.map((pr) => reviewCard(pr, state.settings))
      : html`<div class="Box-row pw-empty">${icon("check")} Nothing to review</div>`}
  </section>`;
}

function reviewCard(pr, settings) {
  return html`<div class="Box-row pw-review">
    <div class="pw-review-body">
      ${externalLink(pr.url, "Link--primary pw-review-title", pr.title, pr.title)}
      <div class="pw-meta"><span>${pr.repo}#${pr.number}</span>${pr.tasks.map((task) => taskLink(task))}</div>
      <div class="pw-meta">${requestedBy(pr, settings)}</div>
      ${checksCell(pr)}
    </div>
    ${snoozeMenu(pr)}
  </div>`;
}

function collapsibleBox({ key, title, count, className, open }, body) {
  return html`<details class="Box pw-collapsible ${className}" data-collapse="${key}" ${open ? "open" : ""}>
    <summary class="Box-header">
      ${icon("chevron-down", "pw-chevron")}
      <h2 class="Box-title">${title} <span class="Counter">${count}</span></h2>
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
  };
  return collapsibleBox(
    box,
    html`<div class="Box-row pw-row pw-row--head" aria-hidden="true">
        <span>Pull request</span><span>Reviewers</span><span>Checks</span><span></span>
      </div>
      ${group.prs.map((pr) => pullRequestRow(pr, settings))}`,
  );
}

function pullRequestRow(pr, settings) {
  return html`<div class="Box-row pw-row">
    ${pullRequestCell(pr)} ${reviewersCell(pr, settings)} ${checksCell(pr)}
    ${snoozeMenu(pr)}
  </div>`;
}

function pullRequestCell(pr) {
  return html`<div class="pw-pr">
    ${externalLink(pr.url, "Link--primary pw-title", pr.title, pr.title)}
    <div class="pw-meta">
      <span>${pr.repo}#${pr.number}</span>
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
  return html`<div class="pw-labels">${pr.reviewers.map((reviewer) => reviewerLabel(reviewer, settings))}</div>`;
}

function reviewerLabel(reviewer, settings) {
  const style = REVIEWER_STYLES[reviewer.state];
  const pending = reviewer.state === "requested";
  const waited = pending ? daysSince(reviewer.requested_at) : null;
  const stale = waited !== null && waited >= settings.stale_review_days;
  const since = pending && reviewer.requested_at ? `, asked ${relativeTime(reviewer.requested_at)}` : "";
  const glyph = reviewer.is_team ? "people" : style.glyph;
  return html`<span class="Label ${stale ? "Label--attention" : style.label}" title="${reviewer.login}: ${style.text}${since}">
    ${icon(glyph)} ${reviewer.login}${waited ? html`<span class="pw-age">${waited}d</span>` : ""}
  </span>`;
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

function checksCell(pr) {
  if (!pr.checks.length) return html`<div class="pw-empty">No checks</div>`;
  const attention = pr.checks.filter((check) => FAILED.has(check.state) || check.state === "pending");
  if (!attention.length) return html`<div class="pw-passed">${icon("check")} All passed</div>`;
  return html`<div class="pw-labels">${attention.map(checkLabel)}</div>`;
}

function checkLabel(check) {
  const pending = check.state === "pending";
  const className = `Label ${pending ? "Label--accent pw-pending" : "Label--danger"}`;
  const content = html`${icon(pending ? "dot-fill" : "x")} ${check.name}`;
  const title = `${check.name}: ${check.state}`;
  return check.url ? externalLink(check.url, className, content, title) : html`<span class="${className}" title="${title}">${content}</span>`;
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

function snoozedBox(prs, ui) {
  const box = { key: "snoozed", title: "Snoozed", count: prs.length, className: "", open: ui.open.snoozed ?? false };
  return collapsibleBox(
    box,
    prs.map(
      (pr) => html`<div class="Box-row pw-snoozed-row">
        ${pullRequestCell(pr)}
        <span class="pw-snoozed-until">${pr.snooze.until ? `until ${formatDateTime(pr.snooze.until)}` : "until something changes"}</span>
        <button type="button" class="btn btn-sm" data-action="unsnooze" data-pr="${pr.id}">Unsnooze</button>
      </div>`,
    ),
  );
}
