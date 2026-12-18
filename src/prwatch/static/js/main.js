import { api } from "./api.js";
import { html } from "./html.js";
import { attentionCount, board, pollStatus, reviewQueue } from "./views.js";

const REFRESH_MS = 30_000;
const TITLE = "PR watch";
const OPEN_KEY = "prwatch.open";
const FAVICONS = { idle: "/static/favicon.svg", attention: "/static/favicon-attention.svg" };

const ui = { state: null, open: loadOpenState() };
const elements = {
  layout: document.getElementById("layout"),
  board: document.getElementById("board"),
  queue: document.getElementById("review-queue"),
  flash: document.getElementById("flash"),
  status: document.getElementById("poll-status"),
  favicon: document.getElementById("favicon"),
  pollButton: document.getElementById("poll-now"),
};

function loadOpenState() {
  try {
    return JSON.parse(localStorage.getItem(OPEN_KEY)) ?? {};
  } catch {
    return {};
  }
}

function render() {
  const { state } = ui;
  elements.board.innerHTML = board(state, ui);
  elements.queue.innerHTML = reviewQueue(state);
  elements.layout.classList.toggle("pw-layout--queue", state.settings.review_queue);
  const count = attentionCount(state);
  document.title = count ? `(${count}) ${TITLE}` : TITLE;
  const favicon = count ? FAVICONS.attention : FAVICONS.idle;
  if (elements.favicon.getAttribute("href") !== favicon) elements.favicon.setAttribute("href", favicon);
  const status = pollStatus(state);
  elements.status.textContent = status.text;
  elements.status.classList.toggle("color-fg-danger", status.failed);
}

function showError(message) {
  elements.flash.innerHTML = message ? html`<div class="flash flash-error">${message}</div>` : "";
}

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

elements.pollButton.addEventListener("click", async () => {
  elements.pollButton.disabled = true;
  elements.pollButton.textContent = "Polling…";
  await run(async () => {
    await api.poll();
    return api.state();
  });
  elements.pollButton.disabled = false;
  elements.pollButton.textContent = "Poll now";
});

elements.layout.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const { action, days, pr } = button.dataset;
  if (action === "unsnooze") run(() => api.unsnooze(pr));
  if (action === "snooze") run(() => api.snooze(pr, days === "change" ? null : Number(days)));
});

elements.board.addEventListener(
  "toggle",
  (event) => {
    const box = event.target;
    if (!box.matches("details[data-collapse]") || ui.open[box.dataset.collapse] === box.open) return;
    ui.open[box.dataset.collapse] = box.open;
    localStorage.setItem(OPEN_KEY, JSON.stringify(ui.open));
  },
  true,
);

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh();
});

setInterval(() => {
  if (!document.hidden && !menuOpen()) refresh();
}, REFRESH_MS);

refresh();
