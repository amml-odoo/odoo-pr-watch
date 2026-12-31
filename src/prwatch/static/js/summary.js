import { isIdle, visibleGroups } from "./views.js";
import { daysSince } from "./time.js";

const FAILED = new Set(["failure", "error", "cancelled"]);
const TITLES = { to_review: "Reviews to do", back: "Back to you after your review", sent_changes: "Changes you requested" };
const dateFormat = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short" });

const shortLabel = (pr) => `${pr.repo.split("/").pop()}#${pr.number}`;

function waitingOn(pr) {
  return pr.reviewers
    .filter((reviewer) => reviewer.state === "requested")
    .map((reviewer) => {
      const days = daysSince(reviewer.requested_at);
      return days ? `${reviewer.login} ${days}d` : reviewer.login;
    })
    .join(", ");
}

const DETAILS = {
  failing: (pr) => pr.checks.filter((check) => FAILED.has(check.state) && !check.ignored && !check.by_author).map((check) => check.name).join(", "),
  changes: (pr) => pr.reviewers.filter((reviewer) => reviewer.state === "changes").map((reviewer) => reviewer.login).join(", "),
  reply: (pr) => pr.reply_from,
  waiting: waitingOn,
  to_review: (pr) => `from ${pr.author}`,
  sent_changes: (pr) => `waiting on ${pr.author}`,
  back: (pr) => [pr.back_commits && "new commits", pr.back_reply_from && `${pr.back_reply_from} replied`].filter(Boolean).join(", "),
};

function item(pr) {
  const detail = DETAILS[pr.action]?.(pr);
  return detail ? `  - ${shortLabel(pr)}: ${detail}` : `  - ${shortLabel(pr)}`;
}

export function standupSummary(state, now = new Date()) {
  const lines = [`PR status, ${dateFormat.format(now)}`];
  for (const group of visibleGroups(state)) {
    lines.push(`${TITLES[group.key] ?? group.title} (${group.prs.length})`, ...group.prs.map(item));
  }
  const idle = state.prs.filter((pr) => !pr.snooze && isIdle(pr, state.settings));
  if (idle.length) {
    lines.push(`Idle (${idle.length})`, ...idle.map((pr) => `  - ${shortLabel(pr)}: no activity for ${daysSince(pr.updated_at)} days`));
  }
  if (lines.length === 1) lines.push("No open pull requests");
  return lines.join("\n");
}
