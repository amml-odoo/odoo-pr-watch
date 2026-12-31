import { api } from "./api.js";
import { html } from "./html.js";
import { initLeave, watchLeave } from "./leave.js";
import { initNudges } from "./nudge.js";
import { initSettings } from "./settings.js";
import { standupSummary } from "./summary.js";
import { applyTheme, cachedTheme } from "./theme.js";
import { attentionCount, board, changelogPanel, layoutSwitch, ownColumn, pollStatus, punBox, reviewQueue, reviewerBoard, updateBanner } from "./views.js";

const REFRESH_MS = 30_000;
const POLL_WATCH_MS = 1_000;
const UPDATE_WATCH_MS = 2_000;
const TITLE = "PR Watch";
const OPEN_KEY = "prwatch.open";
const SEEN_KEY = "prwatch.seen";
const PUN_KEY = "prwatch.punHidden";
const FAVICONS = { idle: "/static/favicon.svg", attention: "/static/favicon-attention.svg" };

applyTheme(cachedTheme());

const ui = { state: null, version: null, open: load(OPEN_KEY) ?? {}, seen: load(SEEN_KEY) };
const elements = {
  layout: document.getElementById("layout"),
  layoutSwitch: document.getElementById("layout-switch"),
  board: document.getElementById("board"),
  queue: document.getElementById("review-queue"),
  flash: document.getElementById("flash"),
  update: document.getElementById("update"),
  pun: document.getElementById("pun"),
  changelog: document.getElementById("changelog"),
  status: document.getElementById("poll-status"),
  favicon: document.getElementById("favicon"),
  pollButton: document.getElementById("poll-now"),
  summaryButton: document.getElementById("copy-summary"),
};

function load(key) {
  try {
    return JSON.parse(localStorage.getItem(key));
  } catch {
    return null;
  }
}

const save = (key, value) => localStorage.setItem(key, JSON.stringify(value));

function syncSeen(prs) {
  const open = new Map(prs.map((pr) => [pr.id, pr.changed_at]));
  if (ui.seen === null) {
    ui.seen = Object.fromEntries(open);
  } else {
    ui.seen = Object.fromEntries(Object.entries(ui.seen).filter(([id]) => open.has(id)));
  }
  save(SEEN_KEY, ui.seen);
}

function markSeen(row) {
  if (!row.classList.contains("pw-fresh")) return;
  ui.seen[row.dataset.seenPr] = row.dataset.changed;
  save(SEEN_KEY, ui.seen);
  row.classList.remove("pw-fresh");
  row.querySelector(".pw-fresh-label")?.remove();
  const box = row.closest(".Box");
  const remaining = box.querySelectorAll(".pw-fresh").length;
  const counter = box.querySelector(".pw-fresh-count");
  if (counter && remaining) counter.textContent = `${remaining} unread`;
  if (counter && !remaining) counter.remove();
}

function render() {
  const { state } = ui;
  if (ui.version && state.version.current !== ui.version) return location.reload();
  ui.version = state.version.current;
  syncSeen(state.prs);
  watchLeave(state.prs.flatMap((pr) => pr.reviewers.filter((reviewer) => !reviewer.is_team).map((reviewer) => reviewer.login)));
  elements.update.innerHTML = updateBanner(state.version);
  elements.changelog.innerHTML = changelogPanel(state.changelog);
  const pun = punBox(state.pun, localStorage.getItem(PUN_KEY));
  if (elements.pun.dataset.text !== String(pun)) {
    elements.pun.innerHTML = pun;
    elements.pun.dataset.text = String(pun);
  }
  syncUpdateWatch();
  applyTheme(state.settings.theme);
  const reviewer = state.settings.layout === "reviewer" && state.settings.review_queue;
  elements.layoutSwitch.hidden = !state.settings.review_queue;
  elements.layoutSwitch.innerHTML = layoutSwitch(reviewer ? "reviewer" : "author");
  elements.board.innerHTML = reviewer ? reviewerBoard(state, ui) : board(state, ui);
  elements.queue.innerHTML = reviewer ? ownColumn(state, ui) : reviewQueue(state, ui);
  elements.queue.setAttribute("aria-label", reviewer ? "Your pull requests" : "Review requested from you");
  elements.layout.classList.toggle("pw-layout--queue", state.settings.review_queue);
  elements.layout.classList.toggle("pw-layout--reviewer", reviewer);
  const count = attentionCount(state);
  document.title = count ? `(${count}) ${TITLE}` : TITLE;
  const favicon = count ? FAVICONS.attention : FAVICONS.idle;
  if (elements.favicon.getAttribute("href") !== favicon) elements.favicon.setAttribute("href", favicon);
  const status = pollStatus(state);
  elements.status.textContent = status.text;
  elements.status.classList.toggle("color-fg-danger", status.failed);
  syncPollButton();
}

let pollWatch = null;

function syncPollButton() {
  const polling = Boolean(ui.state?.polling);
  elements.pollButton.disabled = polling;
  elements.pollButton.textContent = polling ? "Polling…" : "Poll now";
  clearTimeout(pollWatch);
  if (polling) pollWatch = setTimeout(refresh, POLL_WATCH_MS);
}

let updateWatch = null;

function syncUpdateWatch() {
  clearTimeout(updateWatch);
  if (ui.state?.version.updating) updateWatch = setTimeout(watchUpdate, UPDATE_WATCH_MS);
}

async function watchUpdate() {
  try {
    ui.state = await api.state();
  } catch {
    updateWatch = setTimeout(watchUpdate, UPDATE_WATCH_MS);
    return;
  }
  render();
}

elements.pun.addEventListener("click", (event) => {
  if (!event.target.closest("[data-pun-hide]")) return;
  localStorage.setItem(PUN_KEY, new Date().toDateString());
  render();
});

elements.update.addEventListener("click", (event) => {
  if (!event.target.closest("[data-update]")) return;
  event.target.closest("[data-update]").disabled = true;
  run(api.update);
});

function showFlash(message, kind = "error") {
  elements.flash.innerHTML = message ? html`<div class="flash flash-${kind}">${message}</div>` : "";
}

const showError = (message) => showFlash(message);

async function run(task) {
  try {
    ui.state = await task();
    showError("");
    render();
  } catch (error) {
    showError(error.message);
  }
}

const refresh = () => run(api.state);
const menuOpen = () => elements.layout.querySelector("details.dropdown[open]") !== null;
const findPr = (id) => ui.state.prs.find((pr) => pr.id === id);

const nudges = initNudges({
  dialog: document.getElementById("nudge"),
  onPosted: (result, login) => {
    ui.state = result.state;
    render();
    const link = html`<a href="${result.url}" target="_blank" rel="noopener noreferrer">View comment</a>`;
    elements.flash.innerHTML = html`<div class="flash flash-success">Nudge posted to ${login}. ${link}</div>`;
  },
});

elements.pollButton.addEventListener("click", async () => {
  elements.pollButton.disabled = true;
  elements.pollButton.textContent = "Polling…";
  await run(async () => {
    await api.poll();
    return api.state();
  });
  syncPollButton();
});

elements.summaryButton.addEventListener("click", async () => {
  if (!ui.state) return;
  try {
    await navigator.clipboard.writeText(standupSummary(ui.state));
    showFlash("Summary copied, paste it in your team chat", "success");
  } catch (error) {
    showError(`Could not copy the summary: ${error.message}`);
  }
});

elements.layout.addEventListener("click", (event) => {
  const row = event.target.closest("[data-seen-pr]");
  if (row) markSeen(row);
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const { action, days, pr, login, waited, check } = button.dataset;
  if (action === "ignore" || action === "unignore") run(() => api.ignoreCheck(pr, check, action === "ignore"));
  if (action === "unsnooze") run(() => api.unsnooze(pr));
  if (action === "snooze") run(() => api.snooze(pr, days === "change" ? null : Number(days)));
  if (action === "nudge") nudges.open(findPr(pr), login, Number(waited));
});

elements.changelog.addEventListener("click", (event) => {
  if (event.target.closest("[data-action=dismiss-changelog]")) run(api.dismissChangelog);
});

elements.layoutSwitch.addEventListener("click", async (event) => {
  const choice = event.target.closest("button[data-layout]")?.dataset.layout;
  if (!choice || !ui.state || choice === ui.state.settings.layout) return;
  const previous = ui.state.settings.layout;
  ui.state.settings.layout = choice;
  render();
  try {
    await api.saveSettings({ layout: choice });
  } catch (error) {
    ui.state.settings.layout = previous;
    render();
    showError(`Could not switch the layout: ${error.message}`);
  }
});

elements.layout.addEventListener(
  "toggle",
  (event) => {
    const box = event.target;
    if (!box.matches("details[data-collapse]") || ui.open[box.dataset.collapse] === box.open) return;
    ui.open[box.dataset.collapse] = box.open;
    save(OPEN_KEY, ui.open);
  },
  true,
);

initSettings({
  dialog: document.getElementById("settings"),
  button: document.getElementById("open-settings"),
  onPreview: (theme) => applyTheme(theme ?? ui.state?.settings.theme),
  onSaved: async ({ message, error }) => {
    if (error) return showError(error);
    await refresh();
    showFlash(message, "success");
  },
});

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !ui.state?.version.updating) refresh();
});

setInterval(() => {
  if (!document.hidden && !menuOpen() && !ui.state?.version.updating) refresh();
}, REFRESH_MS);

initLeave(() => ui.state && render());
refresh();
