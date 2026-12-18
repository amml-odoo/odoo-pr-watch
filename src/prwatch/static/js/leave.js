const PAGE = "prwatch";
const EXTENSION = "prwatch-leave";
const FRESH_MS = 30 * 60_000;
const RETRY_MS = 5 * 60_000;

const statuses = new Map();
const pending = new Set();
let connected = false;
let wanted = [];
let changed = () => {};

export const leaveOf = (login) => statuses.get(login.toLowerCase());

export function initLeave(onChange) {
  changed = onChange;
  window.addEventListener("message", (event) => {
    if (event.source !== window || event.origin !== location.origin || event.data?.source !== EXTENSION) return;
    if (event.data.type === "ready") {
      connected = true;
      request();
    }
    if (event.data.type === "status") receive(event.data);
  });
  post({ type: "hello" });
}

export function watchLeave(logins) {
  wanted = [...new Set(logins.map((login) => login.toLowerCase()))];
  if (connected) request();
}

function post(message) {
  window.postMessage({ source: PAGE, ...message }, location.origin);
}

function request() {
  const now = Date.now();
  const due = wanted.filter((login) => !pending.has(login) && !(statuses.get(login)?.until > now));
  if (!due.length) return;
  due.forEach((login) => pending.add(login));
  post({ type: "leave-request", logins: due });
}

function receive({ ok, logins = [], results = [] }) {
  const now = Date.now();
  const found = new Map(results.map((result) => [String(result.username).toLowerCase(), result]));
  logins.forEach((login) => {
    const key = String(login).toLowerCase();
    pending.delete(key);
    const result = ok ? found.get(key) : null;
    statuses.set(key, {
      status: result?.status ?? (ok ? "unknown" : "error"),
      returnDate: result?.returnDate ?? null,
      until: now + (ok ? FRESH_MS : RETRY_MS),
    });
  });
  changed();
}
